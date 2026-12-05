"""G4 PR 2 (M6): the writer's child-link pass, over fake Gramps objects.

Criteria carried here: G4-4 (an exact round trip per field, comparing the whole
fake state), G4-7 (a ``ChildRef`` and the child's parent-family entry go together
or not at all), G4-9 (never ``remove_person`` or ``remove_family``), and, at the
writer, the ChildRef match's pre-flight: privacy changed, the link changed, a
stale ``was``, a custom side, both sides on one link, and G4-8's drift check.

⭐ **Undo lives HERE and in ``docs/restoring.md``**, never in shipped code: ``undo``
applies the journal's ``restore`` payloads in REVERSE apply order.

⚠️ Every name and ID is invented; fixtures are keyword arguments.
"""

from __future__ import annotations

import copy
from typing import Any

import pytest

from gramps_live_api.host import accessor, document
from tests.fixtures.edits import DbState, Log
from tests.fixtures.link_edits import (
    FakeChildRefType,
    LinkChildRef,
    LinkFamily,
    LinkPerson,
    LinkRecord,
    LinkTree,
    install_link_gramps,
    state_of,
    state_to_child_ref,
)
from tests.unit.test_link_writer import WRITER, mutations, share, world
from tests.unit.test_link_writer import undo as undo_events


def kin(log: Log) -> LinkTree:
    """Two families. F8001 holds I8003, I8002 and I8004, in that order; F8002 holds I8002.

    I8002 lists F8002 then F8001, so F8001 sits at index 1 of its parent families
    and its ``ChildRef`` at index 1 of F8001's children, with a citation of its own.
    """
    families = [
        LinkFamily(
            "H_F1",
            "F8001",
            children=(
                LinkChildRef("H_P3", log=log),
                LinkChildRef("H_P2", "Birth", "Birth", citations=("H_C1",), log=log),
                LinkChildRef("H_P4", "Stepchild", "Birth", log=log),
            ),
            log=log,
        ),
        LinkFamily(
            "H_F2", "F8002", children=(LinkChildRef("H_P2", "Adopted", "", log=log),), log=log
        ),
    ]
    people = [
        LinkPerson("H_P2", "I8002", "Ashwen", parent_families=("H_F2", "H_F1"), log=log),
        LinkPerson("H_P3", "I8003", "Brindle", parent_families=("H_F1",), log=log),
        LinkPerson("H_P4", "I8004", "Covey", parent_families=("H_F1",), log=log),
    ]
    return LinkTree(*families, *people, LinkRecord("H_C1", "C8001"), log=log)


def bound(tree: LinkTree, edit: dict[str, Any]) -> dict[str, Any]:
    """The edit with the server's binding: the digest of the ONE public ChildRef."""
    family = tree.get_family_from_gramps_id(edit["gramps_id"])
    handle = tree.get_person_from_gramps_id(edit["child"]).handle
    (ref,) = [r for r in family.child_ref_list if r.ref == handle and not r.private]
    return {**edit, "matched": accessor._digest(ref)}


def unchild(tree: LinkTree, **fields: Any) -> dict[str, Any]:
    edit: dict[str, Any] = dict(id="c1", gramps_id="F8001", field="remove_child", child="I8002")
    edit.update(fields)
    return edit if "matched" in fields else bound(tree, edit)


def relate(tree: LinkTree, **fields: Any) -> dict[str, Any]:
    edit: dict[str, Any] = dict(
        id="k1",
        gramps_id="F8001",
        field="child_relation",
        child="I8002",
        side="father",
        was="Birth",
        now="Adopted",
    )
    edit.update(fields)
    return edit if "matched" in fields else bound(tree, edit)


def write(
    monkeypatch: pytest.MonkeyPatch, log: Log, tree: LinkTree, *edits: dict[str, Any]
) -> dict[str, Any]:
    install_link_gramps(monkeypatch, log)
    stored = document.parse(dict(edits=list(edits)), bound=True).as_dict()
    log.calls.clear()
    return dict(WRITER.write(DbState(tree), stored))


def snapshot(tree: LinkTree) -> Any:
    return (
        {h: state_of(p) for h, p in sorted(tree.people.items())},
        {h: state_of(f) for h, f in sorted(tree.families.items())},
        {h: state_of(e) for h, e in sorted(tree.events.items())},
    )


def undo(tree: LinkTree, result: dict[str, Any]) -> None:
    """The journal's ``restore`` payloads, in REVERSE apply order (G4-4), every link field."""
    for entry in reversed(result.get("edits") or []):
        restore = entry["restore"]
        if entry["field"] == "remove_child":
            family = tree.get_family_from_gramps_id(entry["gramps_id"])
            ref = state_to_child_ref(restore["ref"])
            family.child_ref_list.insert(restore["index"], ref)
            child = tree.get_person_from_handle(ref.ref)
            child.parent_family_list.insert(restore["family_index"], family.handle)
        elif entry["field"] == "child_relation":
            family = tree.get_family_from_gramps_id(entry["gramps_id"])
            held = family.child_ref_list[restore["index"]]
            before = FakeChildRefType((restore["relation"]["value"], restore["relation"]["string"]))
            if restore["side"] == "father":
                held.frel = before
            else:
                held.mrel = before
        else:
            undo_events(tree, {"edits": [entry]})


def child_ref(tree: LinkTree, family_id: str, index: int) -> LinkChildRef:
    ref: LinkChildRef = tree.get_family_from_gramps_id(family_id).child_ref_list[index]
    return ref


# ---------------------------------------------------------------------------
# The table and the writer's twins
# ---------------------------------------------------------------------------


def test_the_writer_relation_key_is_the_packages_for_every_value() -> None:
    """``_relation_key`` agrees with ``document.child_relation_key``, custom first."""
    for value in range(-1, 10):
        for custom in (False, True):
            relation = FakeChildRefType((value, "Wardship") if custom else value)
            if custom:
                relation.value = value
                relation.is_custom = lambda: True  # type: ignore[method-assign]
            expected = document.child_relation_key(value, custom)
            assert WRITER._relation_key(relation) == expected, (value, custom)


def test_the_writer_relation_keys_are_the_packages() -> None:
    assert {
        key: value for key, (_attribute, value) in WRITER._child_relation_attributes().items()
    } == document.CHILD_RELATION_KEYS


# ---------------------------------------------------------------------------
# G4-7 / G4-9: both or neither, and nothing deleted
# ---------------------------------------------------------------------------


def test_g4_7_remove_child_pops_the_link_and_the_parent_family_together(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = kin(log)
    result = write(monkeypatch, log, tree, unchild(tree))
    assert [r.ref for r in tree.families["H_F1"].child_ref_list] == ["H_P3", "H_P4"]
    assert tree.people["H_P2"].parent_family_list == ["H_F2"]
    assert ("tree", "commit_family") in mutations(log)
    assert ("tree", "commit_person") in mutations(log)
    assert result["edited"] == {"people": ["I8002"], "families": ["F8001"]}
    (entry,) = result["edits"]
    assert entry["field"] == "remove_child" and entry["before"] == "I8002"
    assert entry["restore"]["index"] == 1 and entry["restore"]["family_index"] == 1


@pytest.mark.parametrize("make", ["unchild", "relate"])
def test_g4_9_no_person_and_no_family_is_ever_removed(
    monkeypatch: pytest.MonkeyPatch, make: str
) -> None:
    log = Log()
    tree = kin(log)
    edit = unchild(tree) if make == "unchild" else relate(tree)
    write(monkeypatch, log, tree, edit)
    removed = [method for _owner, method in mutations(log) if method.startswith("remove_")]
    assert removed == []
    assert set(tree.people) == {"H_P2", "H_P3", "H_P4"}
    assert set(tree.families) == {"H_F1", "H_F2"}


def test_g4_7_a_refusal_in_pre_flight_leaves_both(monkeypatch: pytest.MonkeyPatch) -> None:
    """The child no longer lists the family: refused before ``DbTxn``, nothing changed."""
    log = Log()
    tree = kin(log)
    edit = unchild(tree)
    tree.people["H_P2"].parent_family_list.remove("H_F1")
    before = snapshot(tree)
    with pytest.raises(WRITER.StaleEdit):
        write(monkeypatch, log, tree, edit)
    assert snapshot(tree) == before
    assert mutations(log) == []


def test_g4_7_the_link_changed_by_hand_leaves_both(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree = kin(log)
    edit = unchild(tree)
    child_ref(tree, "F8001", 1).mrel = FakeChildRefType(FakeChildRefType.FOSTER)
    before = snapshot(tree)
    with pytest.raises(WRITER.StaleEdit):
        write(monkeypatch, log, tree, edit)
    assert snapshot(tree) == before and mutations(log) == []


# ---------------------------------------------------------------------------
# G4-4: exact round trips
# ---------------------------------------------------------------------------


def test_g4_4_remove_a_middle_child_round_trips_exactly(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree = kin(log)
    before = snapshot(tree)
    result = write(monkeypatch, log, tree, unchild(tree))
    assert snapshot(tree) != before
    undo(tree, result)
    assert snapshot(tree) == before


def test_g4_4_two_children_of_one_family_go_in_descending_index_and_round_trip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = kin(log)
    before = snapshot(tree)
    first = unchild(tree, child="I8003")
    last = unchild(tree, id="c2", child="I8004")
    result = write(monkeypatch, log, tree, first, last)
    assert [e["id"] for e in result["edits"]] == ["c2", "c1"]
    assert [e["restore"]["index"] for e in result["edits"]] == [2, 0]
    assert [r.ref for r in tree.families["H_F1"].child_ref_list] == ["H_P2"]
    assert [call for call in mutations(log) if call[1] == "commit_family"] == [
        ("tree", "commit_family")
    ]
    undo(tree, result)
    assert snapshot(tree) == before


def test_g4_4_one_child_from_two_families_round_trips(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree = kin(log)
    before = snapshot(tree)
    result = write(monkeypatch, log, tree, unchild(tree), unchild(tree, id="c2", gramps_id="F8002"))
    assert tree.people["H_P2"].parent_family_list == []
    assert result["edited"] == {"people": ["I8002"], "families": ["F8001", "F8002"]}
    assert [call for call in mutations(log) if call[1] == "commit_person"] == [
        ("tree", "commit_person")
    ]
    undo(tree, result)
    assert snapshot(tree) == before


def test_g4_4_child_relation_round_trips_exactly(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree = kin(log)
    before = snapshot(tree)
    result = write(monkeypatch, log, tree, relate(tree))
    held = child_ref(tree, "F8001", 1)
    assert held.frel.value == FakeChildRefType.ADOPTED and held.mrel.value == 1
    assert result["edited"] == {"families": ["F8001"]}
    (entry,) = result["edits"]
    assert entry["restore"] == {
        "index": 1,
        "side": "father",
        "relation": {"_class": "ChildRefType", "value": 1, "string": ""},
    }
    undo(tree, result)
    assert snapshot(tree) == before


def test_g4_4_setting_none_round_trips(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree = kin(log)
    before = snapshot(tree)
    result = write(monkeypatch, log, tree, relate(tree, side="mother", now=""))
    assert child_ref(tree, "F8001", 1).mrel.value == FakeChildRefType.NONE
    undo(tree, result)
    assert snapshot(tree) == before


def test_g4_4_a_mixed_graph_round_trips(monkeypatch: pytest.MonkeyPatch) -> None:
    """A share, a relation on one family and a removal from another, undone in reverse."""
    log = Log()
    tree = kin(log)
    other = world(log)
    tree.people["H_P1"] = other.people["H_P1"]
    tree.events.update(other.events)
    before = snapshot(tree)
    result = write(
        monkeypatch,
        log,
        tree,
        share(),
        relate(tree, child="I8004", was="Stepchild"),
        unchild(tree, gramps_id="F8002"),
    )
    assert [e["field"] for e in result["edits"]] == [
        "share_event",
        "child_relation",
        "remove_child",
    ]
    undo(tree, result)
    assert snapshot(tree) == before


# ---------------------------------------------------------------------------
# Both sides on one link
# ---------------------------------------------------------------------------


def test_both_sides_on_one_link_apply_with_one_commit_family(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = kin(log)
    before = snapshot(tree)
    father = relate(tree)
    mother = relate(tree, id="k2", side="mother", now="Foster")
    result = write(monkeypatch, log, tree, father, mother)
    held = child_ref(tree, "F8001", 1)
    assert (held.frel.value, held.mrel.value) == (FakeChildRefType.ADOPTED, FakeChildRefType.FOSTER)
    assert [call for call in mutations(log) if call[1] == "commit_family"] == [
        ("tree", "commit_family")
    ]
    undo(tree, result)
    assert snapshot(tree) == before


# ---------------------------------------------------------------------------
# Pre-flight: privacy changed, the link changed, a stale was, a custom side
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("make", ["unchild", "relate"])
def test_the_bound_link_made_private_is_refused_and_nothing_is_written(
    monkeypatch: pytest.MonkeyPatch, make: str
) -> None:
    """r1 finding 2's writer half: the bounded privacy exception, generic."""
    log = Log()
    tree = kin(log)
    edit = unchild(tree) if make == "unchild" else relate(tree)
    child_ref(tree, "F8001", 1).private = True
    before = snapshot(tree)
    with pytest.raises(WRITER.StaleEdit) as refused:
        write(monkeypatch, log, tree, edit)
    assert "has changed or is gone" in str(refused.value)
    assert snapshot(tree) == before and mutations(log) == []


def test_the_privacy_recheck_holds_even_when_the_digest_would_match(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The privacy re-check is its own line, not a side effect of the digest."""
    log = Log()
    tree = kin(log)
    child_ref(tree, "F8001", 1).private = True
    edit = {**unchild(tree, matched="0" * 64)}
    edit["matched"] = accessor._digest(child_ref(tree, "F8001", 1))
    install_link_gramps(monkeypatch, log)
    with pytest.raises(WRITER.StaleEdit):
        WRITER.edit_befores(DbState(tree), dict(edits=[edit]))


def test_the_other_side_edited_by_hand_is_stale(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree = kin(log)
    edit = relate(tree)
    child_ref(tree, "F8001", 1).mrel = FakeChildRefType(FakeChildRefType.UNKNOWN)
    before = snapshot(tree)
    with pytest.raises(WRITER.StaleEdit):
        write(monkeypatch, log, tree, edit)
    assert snapshot(tree) == before and mutations(log) == []


def test_a_stale_was_is_refused_by_the_writer(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree = kin(log)
    edit = relate(tree, was="Foster")
    with pytest.raises(WRITER.StaleEdit) as refused:
        write(monkeypatch, log, tree, edit)
    assert "no longer holds the relation" in str(refused.value)
    assert "Birth" not in str(refused.value) and "Foster" not in str(refused.value)


def test_a_custom_side_named_like_a_built_in_is_refused_by_the_writer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The VALUE decides (the owner's ruling): a custom "Adopted" is not Adopted."""
    log = Log()
    tree = kin(log)
    child_ref(tree, "F8001", 1).frel = FakeChildRefType((FakeChildRefType.CUSTOM, "Adopted"))
    edit = relate(tree, was="Adopted", now="Foster")
    with pytest.raises(WRITER.StaleEdit):
        write(monkeypatch, log, tree, edit)


def test_two_public_links_to_one_child_are_refused_by_the_writer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = kin(log)
    edit = unchild(tree)
    tree.families["H_F1"].child_ref_list.append(copy.deepcopy(child_ref(tree, "F8001", 1)))
    with pytest.raises(WRITER.StaleEdit):
        write(monkeypatch, log, tree, edit)


# ---------------------------------------------------------------------------
# G4-8: the drift check
# ---------------------------------------------------------------------------


class _Drifted(FakeChildRefType):
    """A Gramps whose ChildRefType grew a type."""

    GUARDIAN = 8


class _Realiased(FakeChildRefType):
    """A Gramps whose new ChildRefType defaults to Unknown."""

    _DEFAULT = 6


@pytest.mark.parametrize("drifted", [_Drifted, _Realiased])
def test_g4_8_a_drifted_child_ref_type_refuses_before_the_transaction(
    monkeypatch: pytest.MonkeyPatch, drifted: type
) -> None:
    log = Log()
    tree = kin(log)
    edit = relate(tree)
    install_link_gramps(monkeypatch, log)
    import sys

    monkeypatch.setattr(sys.modules["gramps.gen.lib"], "ChildRefType", drifted)
    stored = document.parse(dict(edits=[edit]), bound=True).as_dict()
    before = snapshot(tree)
    log.calls.clear()
    with pytest.raises(ValueError, match="child relationship types"):
        WRITER.write(DbState(tree), stored)
    assert snapshot(tree) == before and mutations(log) == []


def test_g4_8_the_running_fake_passes_the_drift_check() -> None:
    WRITER._child_ref_types_or_refuse(dict(edits=[dict(field="child_relation")]), FakeChildRefType)


def test_g4_8_a_graph_without_a_child_relation_does_not_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    WRITER._child_ref_types_or_refuse(dict(edits=[dict(field="remove_child")]), _Drifted)


# ---------------------------------------------------------------------------
# Write-path care
# ---------------------------------------------------------------------------


def test_a_graph_without_child_links_makes_no_family_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = world(log)
    result = write(monkeypatch, log, tree, share())
    assert not [call for call in mutations(log) if "family" in call[1]]
    assert "families" not in result["edited"]


# ---------------------------------------------------------------------------
# /code-review r1 finding A: a second link to the same child, any privacy
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("make", ["unchild", "relate"])
@pytest.mark.parametrize("second", ["private", "public, another type"])
def test_a_second_link_refuses_in_pre_flight(
    monkeypatch: pytest.MonkeyPatch, make: str, second: str
) -> None:
    """Exactly one link to the child, any privacy: else refused, generic, nothing written.

    ⭐ The public case is one the writer allowed until now: its digest matches
    only the bound link, so the digest check alone let it through.
    """
    log = Log()
    tree = kin(log)
    edit = unchild(tree) if make == "unchild" else relate(tree)
    tree.families["H_F1"].child_ref_list.append(
        LinkChildRef("H_P2", "custom:Wardship", "Foster", private=second == "private", log=log)
    )
    before = snapshot(tree)
    with pytest.raises(WRITER.StaleEdit) as refused:
        write(monkeypatch, log, tree, edit)
    assert "the link to this child cannot be changed by this tool" in str(refused.value)
    assert "Wardship" not in str(refused.value) and "Foster" not in str(refused.value)
    assert snapshot(tree) == before and mutations(log) == []


# ---------------------------------------------------------------------------
# /code-review r1 finding B: a families node listing a child the graph removes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("named", ["F8001", 8001])
def test_the_writer_refuses_a_listed_removed_child_before_the_transaction(
    monkeypatch: pytest.MonkeyPatch, named: Any
) -> None:
    """The writer's twin of parse's check, keyed as ``_existing`` keys: ``str(gramps_id)``."""
    log = Log()
    tree = kin(log)
    if named == 8001:
        tree.families["H_F1"].gramps_id = "8001"
    edit = unchild(tree, gramps_id=str(named))
    graph = dict(
        people=[dict(id="p", gramps_id="I8002")],
        families=[dict(id="f", gramps_id=named, children=["p"])],
        edits=[edit],
    )
    install_link_gramps(monkeypatch, log)
    before = snapshot(tree)
    log.calls.clear()
    with pytest.raises(ValueError, match="removes from it"):
        WRITER.write(DbState(tree), graph)
    assert snapshot(tree) == before and mutations(log) == []


def test_the_writer_twin_lets_a_node_listing_another_child_through() -> None:
    graph = dict(
        people=[dict(id="p", gramps_id="I8003")],
        families=[dict(id="f", gramps_id="F8001", children=["p"])],
    )
    edit = dict(id="c1", gramps_id="F8001", field="remove_child", child="I8002")
    WRITER._removed_children_not_attached_or_refuse(graph, [edit])
