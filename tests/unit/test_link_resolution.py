"""G4 PR 1: what the tree says about each link edit (``accessor.resolve_nodes``).

Criteria carried here: G4-1 (the delete's reference count, public and private,
net of this graph's removals, at proposal and at the re-resolve), G4-2's data
(who is left on an event), G4-3 at proposal and re-resolve, G4-5's data (the
slot), and privacy: a private record or reference is never named, on the agent's
wire (``/resolve``) or in a stored refusal.

⭐ **The REAL accessor**, over the fakes in ``tests/fixtures/link_edits.py``.

⚠️ Every name and ID is invented; fixtures are keyword arguments.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from gramps_live_api.host import accessor, document
from tests.fixtures.edits import Log
from tests.fixtures.host import FakeDbState, running_host
from tests.fixtures.link_edits import (
    FakeRoleType,
    LinkEvent,
    LinkEventRef,
    LinkFamily,
    LinkPerson,
    LinkRecord,
    LinkTree,
)
from tests.unit.test_edit_resolution import _post_resolve
from tests.unit.test_link_writer import delete, remove, share, world


def resolve(tree: LinkTree, *edits: dict[str, Any], bound: bool = False) -> document.Resolution:
    accessor.forget()
    accessor.bind(FakeDbState(db=tree))
    try:
        return accessor.resolve_nodes(dict(edits=list(edits)), bound=bound)
    finally:
        accessor.forget()


def unbound(edit: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in edit.items() if key != "matched"}


def state(resolution: document.Resolution, local: str) -> document.EditState:
    return resolution.edit_states()[local]


# ---------------------------------------------------------------------------
# share_event
# ---------------------------------------------------------------------------


def test_a_share_resolves_its_person_and_its_event_for_the_dialog() -> None:
    tree = world(Log())
    resolution = resolve(tree, share())
    assert resolution.refusal() is None
    nodes = resolution.by_local_id()
    assert nodes["s1"].found and nodes["s1"].kind == "person" and nodes["s1"].purpose == "edit"
    assert nodes["s1:event"].found and nodes["s1:event"].kind == "event"
    assert nodes["s1:event"].purpose == "edit"
    shown = state(resolution, "s1")
    assert shown.role == "Witness" and shown.slot == ""
    assert shown.participants == ("I8001  Larkwell, Quorvane (Witness)",)


def test_a_share_onto_an_event_already_held_publicly_is_refused() -> None:
    tree = world(Log())
    resolution = resolve(tree, share(gramps_id="I8001"))
    assert "already on E8001" in str(resolution.refusal())


def test_a_share_of_a_birth_to_a_person_with_none_takes_the_slot() -> None:
    assert state(resolve(world(Log()), share(event="E8002")), "s1").slot == "birth"


def test_a_share_of_a_birth_to_a_person_with_one_takes_no_slot() -> None:
    tree = world(Log())
    tree.events["H_E5"] = LinkEvent("H_E5", "E8005", kind="Birth")
    assert state(resolve(tree, share(gramps_id="I8001", event="E8005")), "s1").slot == ""


def test_a_share_naming_a_private_event_is_refused_by_name() -> None:
    tree = world(Log())
    tree.events["H_E1"].private = True
    message = str(resolve(tree, share()).refusal())
    assert "marked private" in message and "E8001 (event)" in message


def test_a_share_naming_a_missing_event_is_reported_missing() -> None:
    message = str(resolve(world(Log()), share(event="E8999")).refusal())
    assert "not in the open tree" in message and "E8999 (event)" in message


# ---------------------------------------------------------------------------
# remove_event
# ---------------------------------------------------------------------------


def test_a_removal_matches_one_public_reference_and_binds_it() -> None:
    tree = world(Log())
    resolution = resolve(tree, unbound(remove(tree)))
    assert resolution.refusal() is None
    shown = state(resolution, "r1")
    ref = tree.people["H_P1"].event_ref_list[1]
    assert shown.matched == accessor._digest(ref) and shown.index == 1
    assert shown.role == "Witness" and shown.slot == ""


def test_a_removal_lists_the_references_own_citations_and_withholds_a_private_one() -> None:
    tree = world(Log())
    tree.others["H_C1"] = LinkRecord("H_C1", "C8001")
    tree.people["H_P1"].event_ref_list[1].note_list.append("H_N9")
    tree.others["H_N9"] = LinkRecord("H_N9", "N8999", private=True)
    shown = state(resolve(tree, unbound(remove(tree))), "r1")
    assert shown.references == ("citation C8001", "note " + accessor.WITHHELD_REFERENCE)


def test_a_removal_with_no_reference_and_a_private_only_one_answer_the_same() -> None:
    """⛔ The C2 private-name ruling: a private reference is never revealed."""
    tree = world(Log())
    none = str(resolve(tree, unbound(remove(tree, gramps_id="I8002", matched="x"))).refusal())
    hidden = world(Log())
    hidden.people["H_P2"].event_ref_list.append(LinkEventRef("H_E1", private=True))
    private = str(resolve(hidden, unbound(remove(tree, gramps_id="I8002", matched="x"))).refusal())
    assert none == private
    assert "matches no event reference to E8001" in private and "private" not in private


def test_a_removal_matching_two_public_references_is_ambiguous() -> None:
    tree = world(Log())
    tree.people["H_P1"].event_ref_list.append(LinkEventRef("H_E1", "Clergy"))
    message = str(resolve(tree, unbound(remove(tree, matched="x"))).refusal())
    assert "matches 2 references" in message and "ambiguous" in message


def test_a_removal_of_the_birth_reference_says_so() -> None:
    tree = world(Log())
    assert state(resolve(tree, unbound(remove(tree, event="E8002"))), "r1").slot == "birth"


def test_g4_2_nobody_is_left_after_removing_the_only_participant() -> None:
    tree = world(Log())
    shown = state(resolve(tree, unbound(remove(tree))), "r1")
    assert shown.left_on_event == () and not shown.left_hidden


def test_g4_2_a_move_leaves_the_person_it_was_shared_with() -> None:
    tree = world(Log())
    shown = state(resolve(tree, share(), unbound(remove(tree))), "r1")
    assert shown.left_on_event == ("I8002  Larkwell, Ashwen (Witness, shared by this proposal)",)


def test_g4_2_a_private_participant_left_is_flagged_never_named() -> None:
    tree = world(Log())
    tree.people["H_P3"] = LinkPerson("H_P3", "I8003", "Hidden", LinkEventRef("H_E1"), private=True)
    shown = state(resolve(tree, unbound(remove(tree))), "r1")
    assert shown.left_on_event == () and shown.left_hidden
    assert "I8003" not in repr(shown)


def test_g4_3_a_changed_reference_is_stale_at_the_re_resolve() -> None:
    tree = world(Log())
    edit = remove(tree)
    tree.people["H_P1"].event_ref_list[1].role = FakeRoleType(FakeRoleType.CLERGY)
    message = str(resolve(tree, edit, bound=True).refusal())
    assert "r1" in message and "changed or is gone" in message
    assert "Clergy" not in message and "Witness" not in message


# ---------------------------------------------------------------------------
# delete_event (G4-1; r1 finding 1)
# ---------------------------------------------------------------------------


def test_g4_1_a_public_referrer_is_named() -> None:
    tree = world(Log())
    message = str(resolve(tree, unbound(delete(tree))).refusal())
    assert "still referred to by I8001 (person)" in message


def test_g4_1_a_family_referrer_is_named() -> None:
    tree = world(Log(), more=(LinkFamily("H_F1", "F8001", LinkEventRef("H_E1", "Family")),))
    message = str(resolve(tree, unbound(remove(tree)), unbound(delete(tree))).refusal())
    assert "F8001 (family)" in message and "I8001" not in message


def test_g4_1_remove_then_delete_in_one_graph_succeeds() -> None:
    tree = world(Log())
    tree.others["H_C1"] = LinkRecord("H_C1", "C8001")
    resolution = resolve(tree, unbound(remove(tree)), unbound(delete(tree)))
    assert resolution.refusal() is None
    shown = state(resolution, "d1")
    assert shown.matched == accessor._digest(tree.events["H_E1"])
    assert shown.removals_first


def test_g4_1_the_events_own_records_are_listed_a_private_one_withheld() -> None:
    tree = world(Log())
    event = LinkEvent("H_E9", "E8009", citations=("H_C2",), notes=("H_N2",), place="H_L1")
    tree.events["H_E9"] = event
    tree.others.update(
        H_C2=LinkRecord("H_C2", "C8002"),
        H_N2=LinkRecord("H_N2", "N8002", private=True),
        H_L1=LinkRecord("H_L1", "P8001"),
    )
    shown = state(resolve(tree, unbound(delete(tree, gramps_id="E8009"))), "d1")
    assert shown.references == (
        "citation C8002",
        "note " + accessor.WITHHELD_REFERENCE,
        "place P8001",
    )
    assert not shown.removals_first


def test_g4_1_a_private_referrer_gives_the_generic_refusal() -> None:
    tree = world(Log())
    tree.people["H_P3"] = LinkPerson("H_P3", "I8003", "Hidden", LinkEventRef("H_E1"), private=True)
    message = str(resolve(tree, unbound(remove(tree)), unbound(delete(tree))).refusal())
    assert accessor._still_in_use("E8001") in message
    assert "I8003" not in message and "I8001" not in message


def test_g4_1_a_private_person_referrer_with_every_public_ref_removed_is_generic() -> None:
    tree = world(Log())
    tree.people["H_P3"] = LinkPerson("H_P3", "I8003", "Hidden", LinkEventRef("H_E1"), private=True)
    message = str(resolve(tree, unbound(remove(tree)), unbound(delete(tree))).refusal())
    assert accessor._still_in_use("E8001") in message


def test_g4_1_a_public_and_a_private_reference_on_one_person_is_generic_both_times() -> None:
    """r1 finding 1: the graph removes the public one; the private one remains."""
    tree = world(Log())
    tree.people["H_P1"].event_ref_list.append(LinkEventRef("H_E1", private=True))
    for edits, bound in (
        ((unbound(remove(tree)), unbound(delete(tree))), False),
        ((remove(tree), delete(tree)), True),
    ):
        message = str(resolve(tree, *edits, bound=bound).refusal())
        assert accessor._still_in_use("E8001") in message
        assert "I8001" not in message


def test_g4_1_a_mixed_public_and_private_remainder_names_nobody() -> None:
    tree = world(Log())
    tree.people["H_P3"] = LinkPerson("H_P3", "I8003", "Hidden", LinkEventRef("H_E1"), private=True)
    message = str(resolve(tree, unbound(delete(tree))).refusal())
    assert accessor._still_in_use("E8001") in message and "I8001" not in message


def test_g4_1_a_failing_backlink_lookup_refuses() -> None:
    tree = world(Log())
    events = {h: e for h, e in tree.events.items() if h != "H_E1"}
    lone = LinkTree(
        LinkEvent("H_E1", "E8001"), *events.values(), *tree.people.values(), backlinks_fail=True
    )
    message = str(resolve(lone, unbound(delete(lone))).refusal())
    assert "could not be read" in message and "not deleted" in message


def test_g4_3_a_changed_event_is_stale_at_the_re_resolve() -> None:
    tree = world(Log())
    edits = (remove(tree), delete(tree))
    tree.events["H_E1"].citation_list.append("H_C9")
    message = str(resolve(tree, *edits, bound=True).refusal())
    assert "d1" in message and "has changed" in message


def test_a_problem_names_no_tree_value() -> None:
    """⛔ ``problem`` reaches the ended record and host.log: edit field and IDs only."""
    tree = world(Log())
    tree.people["H_P1"].event_ref_list.append(LinkEventRef("H_E1", "Clergy"))
    for edit in (remove(tree, matched="x"), share(gramps_id="I8001"), delete(tree)):
        for one in resolve(tree, unbound(edit)).unappliable:
            assert "Larkwell" not in one[1] and "Quorvane" not in one[1]
            assert "Witness" not in one[1] and "Clergy" not in one[1]


# ---------------------------------------------------------------------------
# The agent's wire: /resolve names no private record and returns each binding
# ---------------------------------------------------------------------------


def test_resolve_returns_matched_for_bound_fields_and_no_private_id(tmp_path: Path) -> None:
    tree = world(Log())
    with running_host(tmp_path, FakeDbState(db=tree)) as (host, loop):
        status, answer = _post_resolve(
            host,
            loop,
            dict(edits=[unbound(remove(tree)), unbound(delete(tree)), share(event="E8003")]),
        )
    assert status == 200
    assert {row["id"] for row in answer["matched"]} == {"r1", "d1"}
    assert answer["unappliable"] == []


def test_resolve_refuses_a_hidden_referrer_without_naming_it(tmp_path: Path) -> None:
    tree = world(Log())
    tree.people["H_P1"].event_ref_list.append(LinkEventRef("H_E1", private=True))
    tree.people["H_P3"] = LinkPerson("H_P3", "I8003", "Hidden", LinkEventRef("H_E1"), private=True)
    with running_host(tmp_path, FakeDbState(db=tree)) as (host, loop):
        status, answer = _post_resolve(
            host, loop, dict(edits=[unbound(remove(tree)), unbound(delete(tree))])
        )
    assert status == 200
    text = repr(answer)
    assert "I8003" not in text and "Hidden" not in text
    assert [row["id"] for row in answer["unappliable"]] == ["d1"]


# ---------------------------------------------------------------------------
# /code-review r1 finding 1: a share's slot claim, in the writer's order
# ---------------------------------------------------------------------------


def resolve_graph(tree: LinkTree, graph: dict[str, Any]) -> document.Resolution:
    accessor.forget()
    accessor.bind(FakeDbState(db=tree))
    try:
        return accessor.resolve_nodes(graph)
    finally:
        accessor.forget()


def test_r3_f1_a_second_birth_share_to_one_person_claims_no_slot() -> None:
    tree = world(Log())
    tree.events["H_E5"] = LinkEvent("H_E5", "E8005", kind="Birth")
    resolution = resolve(tree, share(event="E8002"), share(id="s2", event="E8005"))
    assert [resolution.edit_states()[k].slot for k in ("s1", "s2")] == ["birth", ""]


def test_r3_f1_a_share_after_a_created_birth_claims_no_slot() -> None:
    graph = dict(
        people=[dict(id="p", gramps_id="I8002")],
        events=[dict(id="e", type=" birth ", people=["p"])],
        edits=[share(event="E8002")],
    )
    assert resolve_graph(world(Log()), graph).edit_states()["s1"].slot == ""


def test_r3_f1_a_death_share_beside_a_created_birth_still_claims_death() -> None:
    """The control: a created event takes only ITS slot."""
    graph = dict(
        people=[dict(id="p", gramps_id="I8002")],
        events=[dict(id="e", type="Birth", people=["p"])],
        edits=[share(event="E8004")],
    )
    assert resolve_graph(world(Log()), graph).edit_states()["s1"].slot == "death"


def test_r3_f1_a_created_birth_for_someone_else_leaves_the_slot() -> None:
    graph = dict(
        people=[dict(id="p", gramps_id="I8001")],
        events=[dict(id="e", type="Birth", people=["p"])],
        edits=[share(event="E8002")],
    )
    assert resolve_graph(world(Log()), graph).edit_states()["s1"].slot == "birth"


# ---------------------------------------------------------------------------
# /code-review r1 finding 2: any other backlink refuses a delete, generically
# ---------------------------------------------------------------------------


def note_linked(tree: LinkTree, handle: str = "H_E1") -> LinkTree:
    """A Note whose text links to the event: a backlink of class Note (probed on 6.0.8)."""
    tree.extra_backlinks[handle] = [("Note", "H_N7")]
    return tree


def test_r3_f2_a_note_backlink_refuses_a_delete_generically() -> None:
    tree = note_linked(world(Log()))
    tree.events["H_E9"] = LinkEvent("H_E9", "E8009")
    tree.extra_backlinks["H_E9"] = [("Note", "H_N7")]
    message = str(resolve(tree, unbound(delete(tree, gramps_id="E8009"))).refusal())
    assert accessor._still_in_use("E8009") in message
    assert "H_N7" not in message and "N8" not in message


def test_r3_f2_the_d7_shape_with_a_note_link_is_refused() -> None:
    tree = note_linked(world(Log()))
    message = str(resolve(tree, unbound(remove(tree)), unbound(delete(tree))).refusal())
    assert accessor._still_in_use("E8001") in message and "I8001" not in message


def test_r3_f2_a_note_link_is_not_a_participant_left_on_the_event() -> None:
    tree = note_linked(world(Log()))
    shown = state(resolve(tree, unbound(remove(tree))), "r1")
    assert shown.left_on_event == () and not shown.left_hidden


# ---------------------------------------------------------------------------
# /code-review r2: the created-event slot rule carries Gramps' alias
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("spelling", ["_default", "_DEFAULT", " _default "])
def test_r4_a_share_after_a_created_default_event_claims_no_slot(spelling: str) -> None:
    """The reviewer's case: ``_DEFAULT = BIRTH`` in Gramps 6.0.8, so the new event fills it."""
    graph = dict(
        people=[dict(id="p", gramps_id="I8002")],
        events=[dict(id="e", type=spelling, people=["p"])],
        edits=[share(event="E8002")],
    )
    assert resolve_graph(world(Log()), graph).edit_states()["s1"].slot == ""
