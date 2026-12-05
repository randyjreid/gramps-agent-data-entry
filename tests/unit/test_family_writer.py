"""M7 PR A: the writer's family step, over fake Gramps objects (F-1's write half, F-7's twin).

⭐ **Undo lives HERE and in ``docs/restoring.md``, never in shipped code.** ``undo``
below applies the journal's ``restore`` payloads in REVERSE apply order, and
each round trip compares the whole fake state before and after.

⛔ **The family and the person change together or not at all**: one commit
each, in the one transaction, and the pre-flight checks both.

⚠️ Every name and ID is invented; fixtures are keyword arguments.
"""

from __future__ import annotations

from typing import Any

import pytest

from gramps_live_api.host import accessor, document
from tests.fixtures.edits import DbState, Log, writer_module
from tests.fixtures.family_edits import ParentPerson, add_parent, family_world, snapshot
from tests.fixtures.link_edits import LinkChildRef, LinkEvent, LinkTree, install_link_gramps

WRITER = writer_module("a_writer_for_families")


def bound(tree: LinkTree, edit: dict[str, Any]) -> dict[str, Any]:
    return {**edit, "matched": accessor._digest(tree.get_family_from_gramps_id(edit["gramps_id"]))}


def write(
    monkeypatch: pytest.MonkeyPatch, log: Log, tree: LinkTree, graph: dict[str, Any]
) -> dict[str, Any]:
    install_link_gramps(monkeypatch, log)
    stored = document.parse(graph, bound=True).as_dict()
    log.calls.clear()
    return dict(WRITER.write(DbState(tree), stored))


def write_raw(
    monkeypatch: pytest.MonkeyPatch, log: Log, tree: LinkTree, graph: dict[str, Any]
) -> dict[str, Any]:
    """The writer on a graph the package did NOT validate (its twins' reason to exist)."""
    install_link_gramps(monkeypatch, log)
    log.calls.clear()
    return dict(WRITER.write(DbState(tree), graph))


def undo(tree: LinkTree, result: dict[str, Any]) -> None:
    """``docs/restoring.md``'s procedure: clear the side, pop the recorded index."""
    for entry in reversed(result.get("edits") or []):
        restore = entry["restore"]
        assert entry["field"] == "add_parent"
        family = tree.get_family_from_gramps_id(restore["family"])
        person = tree.get_person_from_gramps_id(restore["person"])
        if restore["side"] == "father":
            family.father_handle = None
        else:
            family.mother_handle = None
        assert person.family_list[restore["index"]] == family.handle
        person.family_list.pop(restore["index"])


def mutations(log: Log) -> list[tuple[str, str]]:
    return [(owner, method) for owner, method, _ in log.calls]


# ---------------------------------------------------------------------------
# The write
# ---------------------------------------------------------------------------


def test_f1_the_mother_is_added_and_the_family_appended_to_her_own_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Y2's add_parent half: ``[F2]`` becomes ``[F2, F]``, never reordered."""
    log = Log()
    tree = family_world(log)
    result = write(monkeypatch, log, tree, dict(edits=[bound(tree, add_parent())]))
    assert tree.families["H_F1"].mother_handle == "H_P2"
    assert tree.families["H_F1"].father_handle == "H_P1"
    assert tree.people["H_P2"].family_list == ["H_F2", "H_F1"]
    assert result["edited"] == {"people": ["I9002"], "families": ["F9001"]}
    (applied,) = result["edits"]
    assert applied["restore"] == dict(family="F9001", side="mother", person="I9002", index=1)
    assert (applied["before"], applied["after"]) == ("", "mother I9002")
    assert "deleted" not in result


def test_f1_the_father_side(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree = family_world(log)
    tree.families["H_F1"].father_handle, tree.families["H_F1"].mother_handle = None, "H_P2"
    tree.people["H_P1"].family_list[:] = []
    result = write(
        monkeypatch, log, tree, dict(edits=[bound(tree, add_parent(person="I9004", side="father"))])
    )
    assert tree.families["H_F1"].father_handle == "H_P4"
    assert tree.people["H_P4"].family_list == ["H_F1"]
    assert result["edits"][0]["restore"] == dict(
        family="F9001", side="father", person="I9004", index=0
    )


def test_f1_the_childrens_relationships_are_not_touched(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree = family_world(log)
    tree.families["H_F1"].child_ref_list[:] = [LinkChildRef("H_P3", "Birth", "Adopted", log=log)]
    write(monkeypatch, log, tree, dict(edits=[bound(tree, add_parent())]))
    ref = tree.families["H_F1"].child_ref_list[0]
    assert (ref.frel.value, ref.mrel.value) == (1, 2)
    assert not any(owner == "childref" for owner, _method in mutations(log))


def test_the_family_and_the_person_are_each_committed_once_in_the_writers_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """⭐ The dialog's "added at the end" follows this order: the side, then the append."""
    log = Log()
    tree = family_world(log)
    write(monkeypatch, log, tree, dict(edits=[bound(tree, add_parent())]))
    assert mutations(log) == [
        ("family", "set_mother_handle"),
        ("person", "add_family_handle"),
        ("tree", "commit_family"),
        ("tree", "commit_person"),
    ]


def test_one_person_added_to_two_families_is_fetched_again_and_appended_twice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = family_world(log)
    tree.families["H_F2"].mother_handle = None
    tree.people["H_P2"].family_list[:] = []
    edits = [
        bound(tree, add_parent()),
        bound(tree, add_parent(id="a2", gramps_id="F9002")),
    ]
    result = write(monkeypatch, log, tree, dict(edits=edits))
    assert tree.people["H_P2"].family_list == ["H_F1", "H_F2"]
    assert [e["restore"]["index"] for e in result["edits"]] == [0, 1]
    assert result["edited"] == {"people": ["I9002"], "families": ["F9001", "F9002"]}


# ---------------------------------------------------------------------------
# Undo by the restore payloads
# ---------------------------------------------------------------------------


def test_f1_written_then_restored_gives_the_whole_tree_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = family_world(log)
    before = snapshot(tree)
    result = write(monkeypatch, log, tree, dict(edits=[bound(tree, add_parent())]))
    assert snapshot(tree) != before
    undo(tree, result)
    assert snapshot(tree) == before


def test_y2_the_restore_gives_the_persons_list_back_exactly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = family_world(log)
    tree.people["H_P2"].family_list[:] = ["H_F2", "H_F7", "H_F8"]
    result = write(monkeypatch, log, tree, dict(edits=[bound(tree, add_parent())]))
    assert tree.people["H_P2"].family_list == ["H_F2", "H_F7", "H_F8", "H_F1"]
    undo(tree, result)
    assert tree.people["H_P2"].family_list == ["H_F2", "H_F7", "H_F8"]


# ---------------------------------------------------------------------------
# The pre-flight: refused before the transaction, nothing written
# ---------------------------------------------------------------------------


def _stale(monkeypatch: pytest.MonkeyPatch, log: Log, tree: LinkTree, edit: dict[str, Any]) -> str:
    before = snapshot(tree)
    with pytest.raises(WRITER.StaleEdit) as refused:
        write(monkeypatch, log, tree, dict(edits=[edit]))
    assert snapshot(tree) == before
    assert not any(method.startswith(("commit_", "set_", "add_")) for _o, method in mutations(log))
    return str(refused.value)


@pytest.mark.parametrize(
    "change", ["a child added", "the side filled", "the person listed", "a relation changed"]
)
def test_f4_a_change_since_the_proposal_is_refused_with_nothing_written(
    monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    log = Log()
    tree = family_world(log)
    edit = bound(tree, add_parent())
    if change == "a child added":
        tree.families["H_F1"].child_ref_list.append(LinkChildRef("H_P4"))
    elif change == "the side filled":
        tree.families["H_F1"].mother_handle = "H_P4"
    elif change == "the person listed":
        tree.people["H_P2"].family_list.append("H_F1")
    else:
        tree.families["H_F1"].child_ref_list[0] = LinkChildRef("H_P3", "Birth", "Foster")
    text = _stale(monkeypatch, log, tree, edit)
    assert "the family this proposal matched has changed, or the person is already in it" in text
    for value in ("I9003", "I9004", "Tamsin", "Foster"):
        assert value not in text


def test_a_missing_family_or_person_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree = family_world(log)
    edit = bound(tree, add_parent())
    assert "is not in this tree" in _stale(monkeypatch, log, tree, {**edit, "gramps_id": "F9999"})
    assert "the person it names is not in this tree" in _stale(
        monkeypatch, log, tree, {**edit, "person": "I9999"}
    )


def test_an_unbound_add_parent_reaching_the_writer_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = family_world(log)
    with pytest.raises(WRITER.StaleEdit, match="carries no 'matched'"):
        write_raw(monkeypatch, log, tree, dict(edits=[add_parent()]))


def test_a_reorder_of_the_persons_other_families_is_not_stale(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = family_world(log)
    tree.people["H_P2"].family_list[:] = ["H_F2", "H_F7"]
    edit = bound(tree, add_parent())
    tree.people["H_P2"].family_list[:] = ["H_F7", "H_F2"]
    write(monkeypatch, log, tree, dict(edits=[edit]))
    assert tree.people["H_P2"].family_list == ["H_F7", "H_F2", "H_F1"]


def test_the_binding_is_rechecked_inside_the_transaction(monkeypatch: pytest.MonkeyPatch) -> None:
    """⛔ An earlier pass that changes the family fails the family step, which aborts.

    Unreachable through the tools (``propose_family_edits`` refuses a
    ``remove_child``); a graph the package did not route. The pre-flight passes
    on the tree as it was; the child pass then changes F9001; the family step's
    re-check refuses inside the transaction, before setting anything.
    """
    log = Log()
    tree = family_world(log)
    tree.people["H_P5"] = ParentPerson("H_P5", "I9005", "Elsbet", parent_families=("H_F1",))
    tree.families["H_F1"].child_ref_list.append(LinkChildRef("H_P5", log=log))
    child_ref = tree.families["H_F1"].child_ref_list[1]
    removal = dict(
        id="r1",
        gramps_id="F9001",
        field="remove_child",
        child="I9005",
        matched=accessor._digest(child_ref),
    )
    with pytest.raises(WRITER.StaleEdit, match="the family this proposal matched has changed"):
        write(monkeypatch, log, tree, dict(edits=[removal, bound(tree, add_parent())]))
    assert ("family", "set_mother_handle") not in mutations(log)


def test_the_family_step_runs_before_every_delete(monkeypatch: pytest.MonkeyPatch) -> None:
    """The link pass's fixed order: the family step, then the deletes (a hand-built graph)."""
    log = Log()
    tree = family_world(log)
    unused = LinkEvent("H_E9", "E9009", log=log)
    tree.events["H_E9"] = unused
    deletion = dict(
        id="d1", gramps_id="E9009", field="delete_event", matched=accessor._digest(unused)
    )
    result = write(monkeypatch, log, tree, dict(edits=[deletion, bound(tree, add_parent())]))
    calls = mutations(log)
    assert calls.index(("family", "set_mother_handle")) < calls.index(("tree", "remove_event"))
    assert [entry["field"] for entry in result["edits"]] == ["add_parent", "delete_event"]


# ---------------------------------------------------------------------------
# F-7's writer twin (Y4): a graph the package did not validate
# ---------------------------------------------------------------------------

_FAMILIES_NODES: dict[str, dict[str, Any]] = dict(
    existing=dict(families=[dict(id="f1", gramps_id="F9001")]),
    existing_with_a_new_child=dict(
        people=[dict(id="p1", given="Wenna", surname="Larkwell")],
        families=[dict(id="f1", gramps_id="F9001", children=["p1"])],
    ),
    new=dict(people=[dict(id="p1", gramps_id="I9004")], families=[dict(id="f1", parents=["p1"])]),
    family_event=dict(
        families=[dict(id="f1", gramps_id="F9002")],
        events=[dict(id="e1", type="Marriage", family="f1")],
    ),
)


@pytest.mark.parametrize("case", sorted(_FAMILIES_NODES))
def test_f7_the_writer_refuses_a_families_node_beside_a_family_edit(
    monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    log = Log()
    tree = family_world(log)
    before = snapshot(tree)
    graph = dict(edits=[bound(tree, add_parent())], **_FAMILIES_NODES[case])
    with pytest.raises(ValueError) as refused:
        write_raw(monkeypatch, log, tree, graph)
    assert str(refused.value).startswith(document.family_edit_with_families_node("a1", "f1"))
    assert "Nothing has been written" in str(refused.value)
    assert snapshot(tree) == before
    assert not any(method.startswith("commit_") for _o, method in mutations(log))


def test_f7_the_writer_twin_refuses_on_its_own(monkeypatch: pytest.MonkeyPatch) -> None:
    """Called directly, so it is shown refusing without ``parse`` or the pre-flight."""
    edits = [add_parent()]
    with pytest.raises(ValueError, match="cannot share a proposal with a families node"):
        WRITER._family_edits_without_families_or_refuse(
            dict(families=[dict(id="f1", gramps_id="F9001")]), edits
        )
    WRITER._family_edits_without_families_or_refuse(dict(people=[dict(id="p1")]), edits)
    WRITER._family_edits_without_families_or_refuse(
        dict(families=[dict(id="f1", gramps_id="F9001")]), []
    )


def test_the_writer_refuses_two_family_edits_on_one_family(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both would pass the pre-flight against the same empty side; refused before DbTxn."""
    log = Log()
    tree = family_world(log)
    before = snapshot(tree)
    edits = [
        bound(tree, add_parent()),
        bound(tree, add_parent(id="a2", person="I9004")),
    ]
    with pytest.raises(ValueError, match="both change the family F9001"):
        write_raw(monkeypatch, log, tree, dict(edits=edits))
    assert snapshot(tree) == before


def test_the_y4_text_has_one_wording() -> None:
    assert WRITER._family_edit_with_families_node(
        "a1", "f1"
    ) == document.family_edit_with_families_node("a1", "f1")
