"""G4 PR 3: the writer's citation step, over fake Gramps objects (C-1 to C-4, the merge).

⭐ **Undo lives HERE and in ``docs/restoring.md``, never in shipped code.** ``undo``
below applies the journal's ``restore`` payloads in REVERSE apply order (and
first takes the merge's attached citation off again), and each round trip
compares the whole fake state before and after.

⛔ **Write-path care**: the attach of the kept citation is the citations pass,
unchanged; these tests check only that it runs AFTER the citation step.

⚠️ Every name and ID is invented; fixtures are keyword arguments.
"""

from __future__ import annotations

from typing import Any

import pytest

from gramps_live_api.host import accessor, document
from tests.fixtures.citation_edits import (
    CitationTree,
    CitedPerson,
    Part,
    citation_world,
    snapshot,
    state_to_citation,
)
from tests.fixtures.edits import DbState, Log, writer_module
from tests.fixtures.link_edits import install_link_gramps, state_of
from tests.unit.test_citation_shape import delcite, uncite

WRITER = writer_module("a_writer_for_citations")


def bound(tree: CitationTree, edit: dict[str, Any]) -> dict[str, Any]:
    return {
        **edit,
        "matched": accessor._digest(tree.get_citation_from_gramps_id(edit["gramps_id"])),
    }


def write(
    monkeypatch: pytest.MonkeyPatch, log: Log, tree: CitationTree, graph: dict[str, Any]
) -> dict[str, Any]:
    install_link_gramps(monkeypatch, log)
    stored = document.parse(graph, bound=True).as_dict()
    log.calls.clear()
    return dict(WRITER.write(DbState(tree), stored))


def holder(tree: CitationTree, kind: str, gramps_id: str) -> Any:
    getter = dict(
        person=tree.get_person_from_gramps_id,
        event=tree.get_event_from_gramps_id,
        family=tree.get_family_from_gramps_id,
        place=tree.get_place_from_gramps_id,
    )[kind]
    return getter(gramps_id)


def undo(
    tree: CitationTree, result: dict[str, Any], attached_to: tuple[str, str] | None = None
) -> None:
    """The merge undone by hand, as ``docs/restoring.md`` says: the attach first, then
    the journal's ``restore`` payloads in REVERSE apply order."""
    if attached_to is not None:
        kind, gramps_id = attached_to
        for kept in result["attached"]["citations"]:
            handle = tree.get_citation_from_gramps_id(kept).handle
            record = holder(tree, kind, gramps_id)
            record.citation_list.remove(handle)
    for entry in reversed(result.get("edits") or []):
        restore = entry["restore"]
        if entry["field"] == "remove_citation":
            record = holder(tree, restore["kind"], restore["from"])
            record.citation_list.insert(restore["index"], restore["citation"])
        elif entry["field"] == "delete_citation":
            tree.add_citation(state_to_citation(restore["citation"]), None, set_gid=False)


def mutations(log: Log) -> list[tuple[str, str]]:
    return [(owner, method) for owner, method, _ in log.calls]


def merge_world(log: Log) -> CitationTree:
    """``citation_world`` with C9002 cited only by F9001, in its own list."""
    tree = citation_world(log)
    tree.people["H_P1"].citation_list[:] = []
    return tree


def merge_graph(tree: CitationTree, **extra: Any) -> dict[str, Any]:
    """The merge: attach C9001 to F9001, remove C9002 from F9001, delete C9002."""
    return dict(
        families=[dict(id="f", gramps_id="F9001")],
        citations=[dict(id="c", gramps_id="C9001", attach_to=["f"])],
        edits=[bound(tree, uncite()), bound(tree, delcite())],
        **extra,
    )


# ---------------------------------------------------------------------------
# The merge, end to end through ``write``
# ---------------------------------------------------------------------------


def test_the_merge_removes_deletes_then_attaches_in_one_transaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = merge_world(log)
    result = write(monkeypatch, log, tree, merge_graph(tree))
    assert tree.families["H_F1"].citation_list == ["H_C1"]
    assert "H_C2" not in tree.citations
    assert result["edited"] == {"families": ["F9001"]}
    assert result["deleted"] == {"citations": ["C9002"]}
    assert result["attached"]["citations"] == ["C9001"]
    calls = mutations(log)
    # ⛔ NC5's check: the citation step precedes the citations pass.
    assert calls.index(("family", "set_citation_list")) < calls.index(("tree", "remove_citation"))
    assert calls.index(("tree", "remove_citation")) < calls.index(("family", "add_citation"))
    assert ("family", "remove_citation_references") not in calls


def test_the_merge_undone_by_its_payloads_restores_the_whole_tree(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = merge_world(log)
    before = snapshot(tree)
    result = write(monkeypatch, log, tree, merge_graph(tree))
    undo(tree, result, attached_to=("family", "F9001"))
    assert snapshot(tree) == before


def test_the_restore_payloads_carry_what_docs_restoring_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = merge_world(log)
    whole = state_of(tree.citations["H_C2"])
    result = write(monkeypatch, log, tree, merge_graph(tree))
    removal, deletion = result["edits"]
    assert removal["restore"] == dict(
        kind="family", **{"from": "F9001"}, index=0, citation="H_C2", citation_id="C9002"
    )
    assert deletion["restore"] == {"citation": whole}
    assert [removal["field"], deletion["field"]] == ["remove_citation", "delete_citation"]


@pytest.mark.parametrize("kind", ["person", "event", "family", "place"])
def test_a_removal_from_each_kind_commits_that_record_once(
    monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    log = Log()
    tree = citation_world(log)
    record = holder(
        tree, kind, dict(person="I9001", event="E9001", family="F9001", place="P9001")[kind]
    )
    record.citation_list[:] = ["H_C3", "H_C2"]
    edit = bound(tree, uncite(**{"from": record.gramps_id}, from_kind=kind))
    result = write(monkeypatch, log, tree, dict(edits=[edit]))
    assert record.citation_list == ["H_C3"]
    assert mutations(log).count(("tree", f"commit_{kind}")) == 1
    plural = dict(person="people", event="events", family="families", place="places")[kind]
    assert result["edited"] == {plural: [record.gramps_id]}
    assert "deleted" not in result
    assert "H_C2" in tree.citations


# ---------------------------------------------------------------------------
# C-1: the own list only, nested occurrences untouched
# ---------------------------------------------------------------------------


def test_c1_a_removal_leaves_every_nested_occurrence_byte_identical(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """⛔ NC1's test: ``remove_citation_references`` would strip the parts too."""
    log = Log()
    tree = citation_world(log)
    family = tree.families["H_F1"]
    family.parts = [
        Part("H_C2", label="name"),
        Part(parts=(Part("H_C2", label="attribute"),), label="event reference"),
        Part("H_C2", private=True, label="private event reference"),
    ]
    parts_before = state_of(family.parts)
    write(monkeypatch, log, tree, dict(edits=[bound(tree, uncite())]))
    assert family.citation_list == []
    assert state_of(family.parts) == parts_before


def test_c4_removing_the_middle_of_three_restores_the_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = citation_world(log)
    tree.families["H_F1"].citation_list[:] = ["H_C1", "H_C2", "H_C3"]
    before = snapshot(tree)
    result = write(monkeypatch, log, tree, dict(edits=[bound(tree, uncite())]))
    assert tree.families["H_F1"].citation_list == ["H_C1", "H_C3"]
    assert result["edits"][0]["restore"]["index"] == 1
    undo(tree, result)
    assert snapshot(tree) == before


def test_c4_two_removals_from_one_record_pop_descending_and_undo_exactly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = citation_world(log)
    tree.families["H_F1"].citation_list[:] = ["H_C2", "H_C1", "H_C3"]
    before = snapshot(tree)
    edits = [bound(tree, uncite()), bound(tree, uncite(id="u2", gramps_id="C9003"))]
    result = write(monkeypatch, log, tree, dict(edits=edits))
    assert tree.families["H_F1"].citation_list == ["H_C1"]
    assert mutations(log).count(("tree", "commit_family")) == 1
    assert [entry["restore"]["index"] for entry in result["edits"]] == [2, 0]
    undo(tree, result)
    assert snapshot(tree) == before


def test_c4_undoing_a_delete_restores_the_handle_the_id_and_the_whole_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = citation_world(log)
    tree.people["H_P1"].parts = []
    tree.citations["H_C3"].note_list = ["H_N1"]
    before = snapshot(tree)
    result = write(monkeypatch, log, tree, dict(edits=[bound(tree, delcite(gramps_id="C9003"))]))
    assert "H_C3" in result["edits"][0]["restore"]["citation"]["handle"]
    assert ("tree", "remove_citation") in mutations(log)
    undo(tree, result)
    restored = tree.get_citation_from_gramps_id("C9003")
    assert restored.handle == "H_C3"
    assert snapshot(tree) == before


def test_c4_one_citation_off_three_records_then_deleted_undoes_exactly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = citation_world(log)
    tree.events["H_E1"].citation_list[:] = ["H_C2", "H_C1"]
    before = snapshot(tree)
    edits = [
        bound(tree, uncite()),
        bound(tree, uncite(id="u2", **{"from": "I9001"}, from_kind="person")),
        bound(tree, uncite(id="u3", **{"from": "E9001"}, from_kind="event")),
        bound(tree, delcite()),
    ]
    result = write(monkeypatch, log, tree, dict(edits=edits))
    assert "H_C2" not in tree.citations
    assert result["edited"] == dict(people=["I9001"], events=["E9001"], families=["F9001"])
    undo(tree, result)
    assert snapshot(tree) == before


# ---------------------------------------------------------------------------
# C-2 and C-3 in the writer's own pre-flight: nothing is written
# ---------------------------------------------------------------------------


def _refused(
    monkeypatch: pytest.MonkeyPatch, log: Log, tree: CitationTree, graph: dict[str, Any]
) -> str:
    before = snapshot(tree)
    with pytest.raises(WRITER.StaleEdit) as refused:
        write(monkeypatch, log, tree, graph)
    assert snapshot(tree) == before
    assert log.calls == []
    return str(refused.value)


@pytest.mark.parametrize("make", [uncite, delcite])
def test_c3_a_page_changed_after_binding_is_refused_in_pre_flight(
    monkeypatch: pytest.MonkeyPatch, make: Any
) -> None:
    log = Log()
    tree = merge_world(log)
    graph = dict(edits=[bound(tree, make())] + ([bound(tree, uncite())] if make is delcite else []))
    tree.citations["H_C2"].set_page("folio 4")
    assert "has changed" in _refused(monkeypatch, log, tree, graph)


def test_c3_the_own_occurrence_removed_by_hand_is_refused_in_pre_flight(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = citation_world(log)
    graph = dict(edits=[bound(tree, uncite())])
    tree.families["H_F1"].citation_list[:] = []
    assert "or its one reference on that record, has changed or is gone" in _refused(
        monkeypatch, log, tree, graph
    )


def test_c3_a_second_own_occurrence_added_by_hand_is_refused_in_pre_flight(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """⛔ NC4's test: without the exactly-one check the first occurrence would be popped."""
    log = Log()
    tree = citation_world(log)
    graph = dict(edits=[bound(tree, uncite())])
    tree.families["H_F1"].citation_list.append("H_C2")
    assert "has changed or is gone" in _refused(monkeypatch, log, tree, graph)


@pytest.mark.parametrize(
    "late",
    ["own list", "public part", "private part", "private record", "note link"],
)
def test_c2_a_holder_added_after_the_re_resolve_refuses_generically_and_deletes_nothing(
    monkeypatch: pytest.MonkeyPatch, late: str
) -> None:
    log = Log()
    tree = merge_world(log)
    graph = merge_graph(tree)
    if late == "own list":
        tree.places["H_PL1"].citation_list.append("H_C2")
    elif late == "public part":
        tree.events["H_E1"].parts.append(Part("H_C2"))
    elif late == "private part":
        tree.events["H_E1"].parts.append(Part(parts=(Part("H_C2"),), private=True))
    elif late == "private record":
        tree.people["H_P9"] = CitedPerson("H_P9", "I9099", "Hidden", "H_C2", private=True)
    else:
        tree.extra_backlinks["H_C2"] = [("Note", "H_N7")]
    message = _refused(monkeypatch, log, tree, graph)
    assert message == WRITER._citation_still_in_use("C9002") + ". Nothing was written."
    assert "H_C2" in tree.citations


def test_c2_a_removal_whose_record_still_cites_it_inside_a_part_refuses_the_delete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = merge_world(log)
    tree.families["H_F1"].parts = [Part("H_C2", label="child reference")]
    message = _refused(monkeypatch, log, tree, merge_graph(tree))
    assert "still in use" in message


def test_a_citation_gone_before_the_write_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree = merge_world(log)
    graph = merge_graph(tree)
    del tree.citations["H_C2"]
    assert "C9002 is not in this tree" in _refused(monkeypatch, log, tree, graph)


def test_a_holder_gone_before_the_write_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree = citation_world(log)
    graph = dict(edits=[bound(tree, uncite())])
    del tree.families["H_F1"]
    assert "the record it names is not in this tree" in _refused(monkeypatch, log, tree, graph)


def test_an_unbound_edit_is_refused_by_the_writer(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree = citation_world(log)
    install_link_gramps(monkeypatch, log)
    with pytest.raises(WRITER.StaleEdit, match="carries no 'matched'"):
        WRITER.write(DbState(tree), dict(edits=[uncite()]))
    assert log.calls == []


# ---------------------------------------------------------------------------
# The writer's twin of parse's node refusals, before the transaction
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("named", ["C9002", 9002])
def test_the_writer_refuses_a_citations_node_naming_a_deleted_citation(
    monkeypatch: pytest.MonkeyPatch, named: Any
) -> None:
    log = Log()
    tree = merge_world(log)
    tree.families["H_F1"].citation_list[:] = []
    install_link_gramps(monkeypatch, log)
    gramps_id = "9002" if named == 9002 else "C9002"
    tree.citations["H_C2"].gramps_id = gramps_id
    graph = dict(
        families=[dict(id="f", gramps_id="F9001")],
        citations=[dict(id="c", gramps_id=named, attach_to=["f"])],
        edits=[bound(tree, delcite(gramps_id=gramps_id))],
    )
    with pytest.raises(ValueError, match="which the edit 'x1' deletes"):
        WRITER.write(DbState(tree), graph)
    assert log.calls == []


def test_the_writer_refuses_attaching_and_removing_one_pair(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = citation_world(log)
    install_link_gramps(monkeypatch, log)
    graph = dict(
        families=[dict(id="f", gramps_id="F9001")],
        citations=[dict(id="c", gramps_id="C9002", attach_to=["f"])],
        edits=[bound(tree, uncite())],
    )
    with pytest.raises(ValueError, match="which the edit 'u1' removes it from"):
        WRITER.write(DbState(tree), graph)
    assert log.calls == []


# ---------------------------------------------------------------------------
# The journal's before-values
# ---------------------------------------------------------------------------


def test_edit_befores_records_each_fields_before_value(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree = merge_world(log)
    install_link_gramps(monkeypatch, log)
    graph = document.parse(merge_graph(tree), bound=True).as_dict()
    removal, deletion = WRITER.edit_befores(DbState(tree), graph)
    assert removal["before"] == dict(kind="family", **{"from": "F9001"}, index=0, citation="H_C2")
    assert deletion["before"] == {"citation": state_of(tree.citations["H_C2"])}
    assert log.calls == []
