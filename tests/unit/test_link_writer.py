"""G4 PR 1: the writer's link pass, over fake Gramps objects (G4-1, G4-3 to G4-6, share's role).

⭐ **Undo lives HERE and in ``docs/restoring.md``, never in shipped code** (no
trigger for an undo tool). ``undo`` below applies the journal's ``restore``
payloads in REVERSE apply order, and each round trip compares the whole fake
state before and after.

⛔ **Write-path care**: a graph without link edits takes exactly the path it took
on ``main``; ``test_a_graph_without_links_makes_no_link_call`` is the control.

⚠️ Every name and ID is invented; fixtures are keyword arguments.
"""

from __future__ import annotations

import copy
from typing import Any

import pytest

from gramps_live_api.host import accessor, document
from tests.fixtures.edits import DbState, Log, writer_module
from tests.fixtures.link_edits import (
    FakeRoleType,
    LinkChildRef,
    LinkEvent,
    LinkEventRef,
    LinkFamily,
    LinkPerson,
    LinkTree,
    install_link_gramps,
    state_of,
    state_to_event,
    state_to_ref,
)

WRITER = writer_module("a_writer_for_links")


def world(log: Log, **extra: Any) -> LinkTree:
    """Four events; I8001 holds birth, a census, a residence and death; I8002 holds none.

    ⭐ G4 PR 2 adds one family, F8001, whose one child is I8002 (Birth, Birth), so
    every link field has a record to name here. It holds no event reference, so
    no PR 1 event check sees it.
    """
    events = [
        LinkEvent("H_E1", "E8001", kind="Census", log=log),
        LinkEvent("H_E2", "E8002", kind="Birth", log=log),
        LinkEvent("H_E3", "E8003", kind="Residence", notes=("H_N1",), log=log),
        LinkEvent("H_E4", "E8004", kind="Death", log=log),
    ]
    first = LinkPerson(
        "H_P1",
        "I8001",
        "Quorvane",
        LinkEventRef("H_E2", log=log),
        LinkEventRef("H_E1", "Witness", citations=("H_C1",), log=log),
        LinkEventRef("H_E3", log=log),
        LinkEventRef("H_E4", log=log),
        birth=0,
        death=3,
        log=log,
    )
    second = LinkPerson("H_P2", "I8002", "Ashwen", parent_families=("H_F1",), log=log)
    family = LinkFamily("H_F1", "F8001", children=(LinkChildRef("H_P2", log=log),), log=log)
    return LinkTree(*events, first, second, family, *extra.get("more", ()), log=log)


def share(**fields: Any) -> dict[str, Any]:
    edit: dict[str, Any] = dict(
        id="s1", gramps_id="I8002", field="share_event", event="E8001", role="Witness"
    )
    edit.update(fields)
    return edit


def remove(tree: LinkTree, **fields: Any) -> dict[str, Any]:
    """A removal bound to the reference it names, the way the server binds it."""
    edit: dict[str, Any] = dict(id="r1", gramps_id="I8001", field="remove_event", event="E8001")
    edit.update(fields)
    if "matched" not in fields:
        person = tree.get_person_from_gramps_id(edit["gramps_id"])
        handle = tree.get_event_from_gramps_id(edit["event"]).handle
        (ref,) = [r for r in person.event_ref_list if r.ref == handle and not r.private]
        edit["matched"] = accessor._digest(ref)
    return edit


def delete(tree: LinkTree, **fields: Any) -> dict[str, Any]:
    edit: dict[str, Any] = dict(id="d1", gramps_id="E8001", field="delete_event")
    edit.update(fields)
    if "matched" not in fields:
        edit["matched"] = accessor._digest(tree.get_event_from_gramps_id(edit["gramps_id"]))
    return edit


def _bound_child_link(tree: LinkTree, edit: dict[str, Any]) -> str:
    """The digest the server would bind: the family's ONE public ChildRef to the child."""
    family = tree.get_family_from_gramps_id(edit["gramps_id"])
    handle = tree.get_person_from_gramps_id(edit["child"]).handle
    (ref,) = [r for r in family.child_ref_list if r.ref == handle and not r.private]
    return accessor._digest(ref)


def unchild(tree: LinkTree, **fields: Any) -> dict[str, Any]:
    """A ``remove_child`` (G4 PR 2), bound the way the server binds it."""
    edit: dict[str, Any] = dict(id="c1", gramps_id="F8001", field="remove_child", child="I8002")
    edit.update(fields)
    if "matched" not in fields:
        edit["matched"] = _bound_child_link(tree, edit)
    return edit


def relate(tree: LinkTree, **fields: Any) -> dict[str, Any]:
    """A ``child_relation`` (G4 PR 2), bound the way the server binds it."""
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
    if "matched" not in fields:
        edit["matched"] = _bound_child_link(tree, edit)
    return edit


def write(
    monkeypatch: pytest.MonkeyPatch, log: Log, tree: LinkTree, graph: dict[str, Any]
) -> dict[str, Any]:
    install_link_gramps(monkeypatch, log)
    stored = document.parse(graph, bound=True).as_dict()
    log.calls.clear()
    return dict(WRITER.write(DbState(tree), stored))


def snapshot(tree: LinkTree) -> Any:
    return (
        {h: state_of(p) for h, p in sorted(tree.people.items())},
        {h: state_of(e) for h, e in sorted(tree.events.items())},
    )


def undo(tree: LinkTree, result: dict[str, Any]) -> None:
    """The journal's ``restore`` payloads, in REVERSE apply order (G4-4)."""
    for entry in reversed(result.get("edits") or []):
        restore = entry["restore"]
        if entry["field"] == "share_event":
            who = tree.get_person_from_gramps_id(entry["gramps_id"])
            held = who.event_ref_list[restore["index"]]
            assert state_of(held) == restore["ref"], "the tree has moved on: stop"
            del who.event_ref_list[restore["index"]]
            if restore["slot"]:
                setattr(who, restore["slot"] + "_ref_index", -1)
        elif entry["field"] == "remove_event":
            who = tree.get_person_from_gramps_id(entry["gramps_id"])
            who.event_ref_list.insert(restore["index"], state_to_ref(restore["ref"]))
            who.birth_ref_index = restore["birth_ref_index"]
            who.death_ref_index = restore["death_ref_index"]
        elif entry["field"] == "delete_event":
            tree.add_event(state_to_event(restore["event"]), None, set_gid=False)


def mutations(log: Log) -> list[tuple[str, str]]:
    return [(owner, method) for owner, method, _ in log.calls]


# ---------------------------------------------------------------------------
# The table, the twins
# ---------------------------------------------------------------------------


def test_the_writer_link_fields_are_the_packages() -> None:
    assert tuple(WRITER.LINK_FIELDS) == tuple(document.LINK_FIELDS)


def test_the_writer_citation_fields_are_the_packages() -> None:
    """G4 PR 3: the sibling table's copy, bound beside ``LINK_FIELDS``' own."""
    assert tuple(WRITER.CITATION_FIELDS) == tuple(document.CITATION_FIELDS)
    assert tuple(WRITER._ALL_LINK_FIELDS) == tuple(document.LINK_FIELDS) + tuple(
        document.CITATION_FIELDS
    )


def test_the_writer_family_fields_are_the_packages() -> None:
    """M7 PR A: the fourth table's copy, and the link pass's whole set beside it."""
    assert tuple(WRITER.FAMILY_FIELDS) == tuple(document.FAMILY_FIELDS)
    assert tuple(WRITER._LINK_PASS_FIELDS) == (
        tuple(document.LINK_FIELDS)
        + tuple(document.CITATION_FIELDS)
        + tuple(document.FAMILY_FIELDS)
    )


def test_the_writer_digest_agrees_with_the_accessors() -> None:
    log = Log()
    tree = world(log)
    for obj in [*tree.events.values(), *tree.people["H_P1"].event_ref_list]:
        assert WRITER._digest(obj) == accessor._digest(obj)


def test_the_generic_delete_refusal_has_one_wording() -> None:
    assert WRITER._still_in_use("E8001") == accessor._still_in_use("E8001")


def test_the_writer_slot_index_agrees_with_the_accessors() -> None:
    person = world(Log()).people["H_P1"]
    for slot in ("birth", "death"):
        assert WRITER._slot_index(person, slot) == accessor._slot_index(person, slot)


# ---------------------------------------------------------------------------
# G4-4: a round trip per field, comparing whole fake state
# ---------------------------------------------------------------------------


def test_g4_4_share_round_trips(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree = world(log)
    before = snapshot(tree)
    result = write(monkeypatch, log, tree, dict(edits=[share()]))
    assert [r.ref for r in tree.people["H_P2"].event_ref_list] == ["H_E1"]
    assert result["edited"] == {"people": ["I8002"]} and "deleted" not in result
    undo(tree, result)
    assert snapshot(tree) == before


def test_g4_4_removing_a_middle_ref_restores_the_order_and_both_slots(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The census at index 1 of four, with birth at 0 (below) and death at 3 (above)."""
    log = Log()
    tree = world(log)
    before = snapshot(tree)
    result = write(monkeypatch, log, tree, dict(edits=[remove(tree)]))
    person = tree.people["H_P1"]
    assert [r.ref for r in person.event_ref_list] == ["H_E2", "H_E3", "H_E4"]
    # ⭐ G4-5's other half: the slot above the removal still names the SAME ref.
    assert person.birth_ref_index == 0 and person.get_birth_ref().ref == "H_E2"
    assert person.death_ref_index == 2 and person.get_death_ref().ref == "H_E4"
    (entry,) = result["edits"]
    assert entry["restore"]["index"] == 1
    assert entry["restore"]["birth_ref_index"] == 0 and entry["restore"]["death_ref_index"] == 3
    undo(tree, result)
    assert snapshot(tree) == before


def test_g4_4_delete_round_trips_with_its_handle_and_gramps_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The D7 shape: remove the only reference, then delete, in one graph."""
    log = Log()
    tree = world(log)
    # ⭐ Every part of the event carries a value, so a restore payload that
    # dropped one would not compare equal (a negative control found the empty
    # description hid exactly that).
    tree.events["H_E1"].description = "an invented census row"
    tree.events["H_E1"].citation_list.append("H_C7")
    tree.events["H_E1"].place = "H_L7"
    before = snapshot(tree)
    result = write(monkeypatch, log, tree, dict(edits=[remove(tree), delete(tree)]))
    assert "H_E1" not in tree.events
    assert result["deleted"] == {"events": ["E8001"]}
    assert [e["field"] for e in result["edits"]] == ["remove_event", "delete_event"]
    undo(tree, result)
    assert snapshot(tree) == before
    assert tree.events["H_E1"].gramps_id == "E8001"


def test_g4_4_a_move_undoes_removal_first_then_the_share(monkeypatch: pytest.MonkeyPatch) -> None:
    """T1's shape: share to I8002 and remove from I8001, in one graph."""
    log = Log()
    tree = world(log)
    before = snapshot(tree)
    result = write(monkeypatch, log, tree, dict(edits=[share(), remove(tree)]))
    assert [e["field"] for e in result["edits"]] == ["share_event", "remove_event"]
    assert result["edited"] == {"people": ["I8002", "I8001"]}
    undo(tree, result)
    assert snapshot(tree) == before


def test_g4_4_a_share_and_a_removal_on_one_person_round_trip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Shares first, then removals: the share's slot and index survive the undo."""
    log = Log()
    tree = world(log)
    # I8001's birth slot is empty, so a shared Birth fills it, appended at index 4;
    # the removal of index 2 then moves it to 3.
    tree.people["H_P1"].birth_ref_index = -1
    tree.events["H_E5"] = LinkEvent("H_E5", "E8005", kind="Birth", log=log)
    before = snapshot(tree)
    graph = dict(edits=[share(gramps_id="I8001", event="E8005"), remove(tree, event="E8003")])
    result = write(monkeypatch, log, tree, graph)
    person = tree.people["H_P1"]
    assert person.get_birth_ref().ref == "H_E5" and person.birth_ref_index == 3
    undo(tree, result)
    assert snapshot(tree) == before


# ---------------------------------------------------------------------------
# G4-5: birth and death slots
# ---------------------------------------------------------------------------


def test_g4_5_removing_the_birth_ref_leaves_no_birth(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree = world(log)
    write(monkeypatch, log, tree, dict(edits=[remove(tree, event="E8002")]))
    person = tree.people["H_P1"]
    assert person.get_birth_ref() is None and person.birth_ref_index == -1
    assert person.get_death_ref().ref == "H_E4"


def test_g4_5_share_fills_an_empty_birth_slot_like_the_create_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = world(log)
    result = write(monkeypatch, log, tree, dict(edits=[share(event="E8002")]))
    person = tree.people["H_P2"]
    assert person.get_birth_ref() is not None and person.get_birth_ref().ref == "H_E2"
    assert result["edits"][0]["restore"]["slot"] == "birth"


def test_g4_5_share_does_not_take_a_filled_slot(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree = world(log)
    tree.events["H_E5"] = LinkEvent("H_E5", "E8005", kind="Birth", log=log)
    result = write(monkeypatch, log, tree, dict(edits=[share(gramps_id="I8001", event="E8005")]))
    person = tree.people["H_P1"]
    assert person.get_birth_ref().ref == "H_E2"
    assert result["edits"][0]["restore"]["slot"] == ""


def test_g4_5_a_custom_type_named_birth_takes_no_slot(monkeypatch: pytest.MonkeyPatch) -> None:
    """The probe's finding: a CUSTOM "Birth" is not ``EventType.BIRTH``."""
    log = Log()
    tree = world(log)
    tree.events["H_E5"] = LinkEvent("H_E5", "E8005", kind="custom:Birth", log=log)
    write(monkeypatch, log, tree, dict(edits=[share(event="E8005")]))
    assert tree.people["H_P2"].get_birth_ref() is None


def test_g4_5_share_mirrors_the_create_paths_slot_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    """The create path, on the same fake: a NEW Birth event naming I8002 takes the slot."""
    created_log, shared_log = Log(), Log()
    created_tree, shared_tree = world(created_log), world(shared_log)
    write(
        monkeypatch,
        created_log,
        created_tree,
        dict(
            people=[dict(id="p", gramps_id="I8002")],
            events=[dict(id="e", type="Birth", people=["p"])],
        ),
    )
    write(monkeypatch, shared_log, shared_tree, dict(edits=[share(event="E8002")]))
    created = created_tree.people["H_P2"]
    shared = shared_tree.people["H_P2"]
    assert (created.birth_ref_index, shared.birth_ref_index) == (0, 0)


# ---------------------------------------------------------------------------
# Share's role (r1 finding 4): the create path's own function
# ---------------------------------------------------------------------------

ROLE_CORPUS = ("", "Primary", "primary", " Clergy ", "Godparent", "Aunt of the bride", "a  b")


@pytest.mark.parametrize("role", ROLE_CORPUS)
def test_share_role_is_the_create_paths_role(monkeypatch: pytest.MonkeyPatch, role: str) -> None:
    """(a) both parses accept it; (b) both writes store the same role."""
    create_graph = dict(
        people=[dict(id="p", gramps_id="I8002")],
        events=[dict(id="e", type="Census", people=["p"], role=role)],
    )
    share_graph = dict(edits=[share(role=role)])
    document.parse(create_graph)
    document.parse(share_graph)
    created_log, shared_log = Log(), Log()
    created_tree, shared_tree = world(created_log), world(shared_log)
    write(monkeypatch, created_log, created_tree, create_graph)
    write(monkeypatch, shared_log, shared_tree, share_graph)
    (created,) = created_tree.people["H_P2"].event_ref_list
    (shared,) = shared_tree.people["H_P2"].event_ref_list
    assert isinstance(shared.role, FakeRoleType)
    assert state_of(shared.role) == state_of(created.role)


def test_share_refuses_a_non_string_role() -> None:
    """(d) the edits doctrine: every value in an edit is a string."""
    with pytest.raises(document.GraphInvalid) as refused:
        document.parse(dict(edits=[share(role=5)]))
    assert "'s1'" in str(refused.value) and "string" in str(refused.value)


# ---------------------------------------------------------------------------
# G4-6, and the write-path control
# ---------------------------------------------------------------------------


def test_g4_6_a_removal_alone_never_deletes(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree = world(log)
    write(monkeypatch, log, tree, dict(edits=[remove(tree)]))
    assert "remove_event" not in [method for _, method in mutations(log)]
    assert "H_E1" in tree.events


def test_a_removal_commits_the_person_once(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree = world(log)
    write(monkeypatch, log, tree, dict(edits=[remove(tree), remove(tree, id="r2", event="E8003")]))
    assert mutations(log).count(("tree", "commit_person")) == 1
    assert [r.ref for r in tree.people["H_P1"].event_ref_list] == ["H_E2", "H_E4"]


def test_a_graph_without_links_makes_no_link_call(monkeypatch: pytest.MonkeyPatch) -> None:
    """⛔ The write-path control: a created event writes exactly as on main."""
    log = Log()
    tree = world(log)
    write(
        monkeypatch,
        log,
        tree,
        dict(
            people=[dict(id="p", gramps_id="I8002")],
            events=[dict(id="e", type="Census", people=["p"])],
        ),
    )
    methods = [method for _, method in mutations(log)]
    assert "remove_event" not in methods and "set_event_ref_list" not in methods


# ---------------------------------------------------------------------------
# G4-1 and G4-3 in the writer's pre-flight: refused before the transaction
# ---------------------------------------------------------------------------


def _refused_before_txn(
    monkeypatch: pytest.MonkeyPatch, log: Log, tree: LinkTree, graph: dict[str, Any]
) -> str:
    install_link_gramps(monkeypatch, log)
    stored = document.parse(graph, bound=True).as_dict()
    before = snapshot(tree)
    log.calls.clear()
    with pytest.raises(WRITER.StaleEdit) as refused:
        WRITER.write(DbState(tree), stored)
    assert log.calls == [], "the writer mutated something before refusing"
    assert snapshot(tree) == before
    return str(refused.value)


def test_g4_1_a_referrer_added_after_resolution_refuses_in_the_writer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = world(log)
    graph = dict(edits=[remove(tree), delete(tree)])
    tree.people["H_P2"].event_ref_list.append(LinkEventRef("H_E1", log=log))
    message = _refused_before_txn(monkeypatch, log, tree, graph)
    assert message.startswith(accessor._still_in_use("E8001"))
    assert "I8002" not in message


def test_g4_1_a_public_and_a_private_ref_refuses_in_the_writer_generically(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """r1 finding 1: removing the public ref leaves the private one; no delete, no removal."""
    log = Log()
    tree = world(log)
    tree.people["H_P1"].event_ref_list.append(LinkEventRef("H_E1", private=True, log=log))
    message = _refused_before_txn(monkeypatch, log, tree, dict(edits=[remove(tree), delete(tree)]))
    assert message.startswith(accessor._still_in_use("E8001"))
    assert "I8001" not in message


def test_g4_1_a_family_referrer_refuses_in_the_writer(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    family = LinkFamily("H_F1", "F8001", LinkEventRef("H_E1", "Family"))
    tree = world(log, more=(family,))
    message = _refused_before_txn(monkeypatch, log, tree, dict(edits=[remove(tree), delete(tree)]))
    assert message.startswith(accessor._still_in_use("E8001"))


def test_g4_3_a_changed_ref_refuses_the_removal_in_the_writer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = world(log)
    graph = dict(edits=[remove(tree)])
    tree.people["H_P1"].event_ref_list[1].role = FakeRoleType(FakeRoleType.CLERGY)
    message = _refused_before_txn(monkeypatch, log, tree, graph)
    assert "r1" in message and "changed or is gone" in message
    assert "Witness" not in message and "Clergy" not in message


def test_g4_3_a_changed_event_refuses_the_delete_in_the_writer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = world(log)
    graph = dict(edits=[remove(tree), delete(tree)])
    tree.events["H_E1"].citation_list.append("H_C9")
    message = _refused_before_txn(monkeypatch, log, tree, graph)
    assert "d1" in message and "changed" in message


def test_g4_3_a_ref_made_private_refuses_the_removal(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree = world(log)
    graph = dict(edits=[remove(tree)])
    tree.people["H_P1"].event_ref_list[1].private = True
    _refused_before_txn(monkeypatch, log, tree, graph)


def test_a_share_onto_an_event_the_person_holds_publicly_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = world(log)
    graph = dict(edits=[share()])
    tree.people["H_P2"].event_ref_list.append(LinkEventRef("H_E1", log=log))
    message = _refused_before_txn(monkeypatch, log, tree, graph)
    assert "already on" in message


def test_oq_8_a_private_ref_does_not_refuse_a_share(monkeypatch: pytest.MonkeyPatch) -> None:
    """Accepted residual: refusing would reveal the private reference."""
    log = Log()
    tree = world(log)
    tree.people["H_P2"].event_ref_list.append(LinkEventRef("H_E1", private=True, log=log))
    write(monkeypatch, log, tree, dict(edits=[share()]))
    assert [r.private for r in tree.people["H_P2"].event_ref_list] == [True, False]


def test_a_removal_without_matched_is_refused_by_the_writer() -> None:
    log = Log()
    tree = world(log)
    edit = remove(tree)
    del edit["matched"]
    with pytest.raises(WRITER.StaleEdit):
        WRITER.edit_befores(DbState(tree), dict(edits=[edit]))


def test_edit_befores_records_each_link_edits_before_value() -> None:
    log = Log()
    tree = world(log)
    befores = WRITER.edit_befores(
        DbState(tree), dict(edits=[share(), remove(tree), copy.deepcopy(delete(tree))])
    )
    assert befores[0]["before"] == ""
    assert befores[1]["before"]["index"] == 1
    assert befores[1]["before"]["birth_ref_index"] == 0
    assert befores[2]["before"]["event"]["gramps_id"] == "E8001"


def test_codex_r1_an_unparsed_attachment_to_a_deleted_event_is_refused_before_the_txn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The reviewer's case, handed to the writer without ``parse``: refused, nothing written."""
    log = Log()
    tree = world(log)
    graph = dict(
        events=[dict(id="e1", gramps_id="E8001")],
        citations=[dict(id="c1", gramps_id="C8001", attach_to=["e1"])],
        edits=[remove(tree), delete(tree)],
    )
    install_link_gramps(monkeypatch, log)
    before = snapshot(tree)
    log.calls.clear()
    with pytest.raises(ValueError) as refused:
        WRITER.write(DbState(tree), graph)
    assert "'e1'" in str(refused.value) and "'d1'" in str(refused.value)
    assert log.calls == [] and snapshot(tree) == before


def test_codex_r2_an_unparsed_numeric_node_id_is_refused_before_the_txn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The reviewer's numeric case, handed to the writer without ``parse``."""
    log = Log()
    tree = world(log)
    tree.events["H_E9"] = LinkEvent("H_E9", "8001", log=log)
    graph = dict(
        events=[dict(id="e1", gramps_id=8001)],
        citations=[dict(id="c1", gramps_id="C8001", attach_to=["e1"])],
        edits=[delete(tree, gramps_id="8001")],
    )
    install_link_gramps(monkeypatch, log)
    before = snapshot(tree)
    log.calls.clear()
    with pytest.raises(ValueError) as refused:
        WRITER.write(DbState(tree), graph)
    assert "'e1'" in str(refused.value) and "'d1'" in str(refused.value)
    assert log.calls == [] and snapshot(tree) == before


class _AskedFor:
    """A database that records the Gramps ID ``_existing`` looks an event up by."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    def get_event_from_gramps_id(self, gramps_id: str) -> Any:
        self.asked.append(gramps_id)
        return LinkEvent("H_X", gramps_id)


@pytest.mark.parametrize("node_id", [8001, 8001.0, True, False, 0, None, "8001", [8001], "E8001"])
def test_codex_r2_the_writer_twin_refuses_exactly_what_existing_would_look_up(
    node_id: Any,
) -> None:
    """⛔ The binding: the guard's key IS ``_existing``'s key, for every probed value."""
    database = _AskedFor()
    WRITER._existing(database, "event", dict(id="e1", gramps_id=node_id))
    looked_up = database.asked
    for deleted in ("8001", "8001.0", "True", "False", "0", "None", "[8001]", "E8001"):
        edits = [dict(id="d1", gramps_id=deleted, field="delete_event")]
        graph = dict(events=[dict(id="e1", gramps_id=node_id)], edits=edits)
        refuses = True
        try:
            WRITER._deleted_events_not_attached_or_refuse(graph, edits)
            refuses = False
        except ValueError:
            pass
        assert refuses == (looked_up == [deleted]), (node_id, deleted, looked_up)


# ---------------------------------------------------------------------------
# /code-review r1 finding 1: the dialog's slot claim IS the writer's
# ---------------------------------------------------------------------------


def _claims_and_writes(
    monkeypatch: pytest.MonkeyPatch, graph: dict[str, Any], extra: Any = None
) -> tuple[list[str], list[str]]:
    log = Log()
    tree = world(log)
    if extra is not None:
        extra(tree, log)
    accessor.forget()
    accessor.bind(DbState(tree))
    try:
        resolution = accessor.resolve_nodes(graph)
    finally:
        accessor.forget()
    claims = [s.slot for s in resolution.edits if s.field == "share_event"]
    result = write(monkeypatch, log, tree, graph)
    writes = [e["restore"]["slot"] for e in result["edits"] if e["field"] == "share_event"]
    return claims, writes


def test_r3_f1_two_birth_shares_the_dialog_and_the_writer_agree(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def birth(tree: LinkTree, log: Log) -> None:
        tree.events["H_E5"] = LinkEvent("H_E5", "E8005", kind="Birth", log=log)

    graph = dict(edits=[share(event="E8002"), share(id="s2", event="E8005")])
    assert _claims_and_writes(monkeypatch, graph, birth) == (["birth", ""], ["birth", ""])


def test_r3_f1_a_created_birth_then_a_share_the_dialog_and_the_writer_agree(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph = dict(
        people=[dict(id="p", gramps_id="I8002")],
        events=[dict(id="e", type="Birth", people=["p"])],
        edits=[share(event="E8002")],
    )
    assert _claims_and_writes(monkeypatch, graph) == ([""], [""])


@pytest.mark.parametrize(
    ("spelling", "slot"),
    [
        ("Birth", "birth"),
        (" birth ", "birth"),
        ("BIRTH", "birth"),
        ("Death", "death"),
        ("Birth record", ""),
        ("Census", ""),
    ],
)
def test_r3_f1_the_created_type_rule_is_the_writers(
    monkeypatch: pytest.MonkeyPatch, spelling: str, slot: str
) -> None:
    """⛔ The binding: the accessor's copy of ``_event_type``'s slot rule, against the writer."""
    log = Log()
    tree = world(log)
    write(
        monkeypatch,
        log,
        tree,
        dict(
            people=[dict(id="p", gramps_id="I8002")],
            events=[dict(id="e", type=spelling, people=["p"])],
        ),
    )
    person = tree.people["H_P2"]
    written = (
        "birth"
        if person.birth_ref_index != -1
        else ("death" if person.death_ref_index != -1 else "")
    )
    assert accessor._created_vital_slot(spelling) == written == slot


# ---------------------------------------------------------------------------
# /code-review r1 finding 2: the writer's recount counts every other backlink
# ---------------------------------------------------------------------------


def test_r3_f2_a_note_backlink_refuses_the_delete_in_the_writer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = world(log)
    graph = dict(edits=[remove(tree), delete(tree)])
    tree.extra_backlinks["H_E1"] = [("Note", "H_N7")]
    message = _refused_before_txn(monkeypatch, log, tree, graph)
    assert message.startswith(accessor._still_in_use("E8001"))
    assert "H_N7" not in message


# ---------------------------------------------------------------------------
# /code-review r2: the slot rule over the DERIVED names, with Gramps' alias
# ---------------------------------------------------------------------------

from gramps_live_api.core import _event_slot_names  # noqa: E402
from tests.fixtures.link_edits import FakeEventType  # noqa: E402

_SPELLINGS = sorted(
    {name for name, _slot in _event_slot_names.VITAL_SLOT_NAMES}
    | {"_default", "_DEFAULT", " birth ", "_custom", "_CUSTOM", "Birth record", "Census"}
)


@pytest.mark.parametrize("spelling", _SPELLINGS)
def test_r4_the_created_type_rule_is_the_writers_over_the_derived_names(
    monkeypatch: pytest.MonkeyPatch, spelling: str
) -> None:
    """⛔ The binding, against a type carrying the real class's aliases (``_DEFAULT``)."""
    assert FakeEventType._DEFAULT == FakeEventType.BIRTH  # type: ignore[attr-defined]
    log = Log()
    tree = world(log)
    write(
        monkeypatch,
        log,
        tree,
        dict(
            people=[dict(id="p", gramps_id="I8002")],
            events=[dict(id="e", type=spelling, people=["p"])],
        ),
    )
    person = tree.people["H_P2"]
    written = (
        "birth"
        if person.birth_ref_index != -1
        else ("death" if person.death_ref_index != -1 else "")
    )
    assert accessor._created_vital_slot(spelling) == written


def test_r4_the_writers_copy_is_the_derived_table() -> None:
    assert tuple(WRITER.VITAL_SLOT_NAMES) == tuple(_event_slot_names.VITAL_SLOT_NAMES)


def test_r4_the_fake_type_carries_exactly_the_derived_names() -> None:
    """The fake mirrors the real class, so the drift check passes for the right reason."""
    WRITER._slot_names_or_refuse(dict(edits=[share()]), FakeEventType)


class _WithoutTheAlias(FakeEventType):
    _DEFAULT = FakeEventType.CUSTOM  # type: ignore[attr-defined]


class _WithAnotherBirthName(FakeEventType):
    NATIVITY = FakeEventType.BIRTH  # type: ignore[attr-defined]


@pytest.mark.parametrize("drifted", [_WithoutTheAlias, _WithAnotherBirthName])
def test_r4_a_drifted_event_type_refuses_a_share_before_the_transaction(
    monkeypatch: pytest.MonkeyPatch, drifted: type
) -> None:
    log = Log()
    tree = world(log)
    install_link_gramps(monkeypatch, log)
    import sys

    monkeypatch.setattr(sys.modules["gramps.gen.lib"], "EventType", drifted)
    stored = document.parse(dict(edits=[share()]), bound=True).as_dict()
    before = snapshot(tree)
    log.calls.clear()
    with pytest.raises(ValueError) as refused:
        WRITER.write(DbState(tree), stored)
    assert "birth or death" in str(refused.value)
    assert log.calls == [] and snapshot(tree) == before


def test_r4_a_graph_without_a_share_does_not_check_the_slot_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only share graphs: a removal writes as before even on a drifted class."""
    log = Log()
    tree = world(log)
    install_link_gramps(monkeypatch, log)
    import sys

    monkeypatch.setattr(sys.modules["gramps.gen.lib"], "EventType", _WithoutTheAlias)
    stored = document.parse(dict(edits=[remove(tree)]), bound=True).as_dict()
    WRITER.write(DbState(tree), stored)
    assert [r.ref for r in tree.people["H_P1"].event_ref_list] == ["H_E2", "H_E3", "H_E4"]
