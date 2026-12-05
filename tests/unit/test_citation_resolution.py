"""G4 PR 3: what the tree says about each citation edit (``accessor.resolve_nodes``).

Criteria carried here: C-1 (own list only, identical refusal for absent,
nested-only and private-nested, ambiguity, a mismatched ``from_kind``, privacy
by name), C-2 (the delete's count over every holder class, public and private,
net of this graph's removals; naming only public holders, OQ-D's part
sentence), C-3 at proposal and at the re-resolve, and the agreement twins: the
accessor's count and the writer's count over the same fakes.

⭐ **The REAL accessor**, over the fakes in ``tests/fixtures/citation_edits.py``.

⚠️ Every name and ID is invented; fixtures are keyword arguments.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from gramps_live_api.host import accessor, document
from tests.fixtures.citation_edits import (
    CitationTree,
    CitedEvent,
    CitedPerson,
    CitedPlace,
    MediaRef,
    Part,
    TreeCitation,
    TreeSource,
    citation_world,
)
from tests.fixtures.edits import Log, writer_module
from tests.fixtures.host import FakeDbState, running_host
from tests.fixtures.link_edits import LinkRecord
from tests.unit.test_citation_shape import delcite, uncite
from tests.unit.test_edit_resolution import _post_resolve

WRITER = writer_module("a_writer_for_citation_counts")


def resolve(
    tree: CitationTree, *edits: dict[str, Any], bound: bool = False, **groups: Any
) -> document.Resolution:
    accessor.forget()
    accessor.bind(FakeDbState(db=tree))
    try:
        return accessor.resolve_nodes(dict(edits=list(edits), **groups), bound=bound)
    finally:
        accessor.forget()


def bound(tree: CitationTree, edit: dict[str, Any]) -> dict[str, Any]:
    """The edit with ``matched`` as the server binds it: the citation's digest."""
    return {
        **edit,
        "matched": accessor._digest(tree.get_citation_from_gramps_id(edit["gramps_id"])),
    }


def state(resolution: document.Resolution, local: str) -> document.EditState:
    return resolution.edit_states()[local]


# ---------------------------------------------------------------------------
# C-1: remove_citation, the own list only
# ---------------------------------------------------------------------------


def test_a_removal_binds_the_citation_and_its_own_position() -> None:
    tree = citation_world()
    tree.families["H_F1"].citation_list[:] = ["H_C3", "H_C2"]
    resolution = resolve(tree, uncite())
    assert resolution.refusal() is None
    shown = state(resolution, "u1")
    assert shown.matched == accessor._digest(tree.citations["H_C2"]) and shown.index == 1
    nodes = resolution.by_local_id()
    assert nodes["u1:from"].found and nodes["u1:from"].kind == "family"
    assert nodes["u1:from"].purpose == "edit" and nodes["u1"].kind == "citation"


@pytest.mark.parametrize("kind", ["person", "event", "family", "place"])
def test_a_removal_from_each_kind_resolves(kind: str) -> None:
    tree = citation_world()
    holder = dict(
        person=tree.people["H_P1"],
        event=tree.events["H_E1"],
        family=tree.families["H_F1"],
        place=tree.places["H_PL1"],
    )[kind]
    holder.citation_list[:] = ["H_C2"]
    resolution = resolve(tree, uncite(**{"from": holder.gramps_id}, from_kind=kind))
    assert resolution.refusal() is None and state(resolution, "u1").index == 0


def _the_refusal_with(parts: tuple[Part, ...]) -> str:
    tree = citation_world()
    tree.families["H_F1"].citation_list[:] = []
    tree.families["H_F1"].parts = list(parts)
    return str(resolve(tree, uncite()).refusal())


def test_c1_absent_nested_and_private_nested_answer_identically() -> None:
    """⛔ The C2 private-name precedent: no part is named, a private one least of all."""
    absent = _the_refusal_with(())
    nested = _the_refusal_with((Part("H_C2", label="child reference"),))
    deeper = _the_refusal_with((Part(parts=(Part("H_C2", label="attribute"),)),))
    private = _the_refusal_with((Part("H_C2", private=True),))
    assert absent == nested == deeper == private
    assert "F9001 holds no citation reference to it that this tool can remove" in absent
    assert "private" not in absent and "part" not in absent


def test_c1_an_own_list_holding_it_twice_is_ambiguous() -> None:
    tree = citation_world()
    tree.families["H_F1"].citation_list[:] = ["H_C2", "H_C3", "H_C2"]
    message = str(resolve(tree, uncite()).refusal())
    assert "F9001 holds it 2 times in its own list" in message and "ambiguous" in message


def test_c1_a_from_kind_that_does_not_match_the_record_is_reported_missing() -> None:
    message = str(resolve(citation_world(), uncite(from_kind="person")).refusal())
    assert "not in the open tree" in message and "F9001 (person)" in message


def test_c1_a_private_holder_is_refused_by_name() -> None:
    tree = citation_world()
    tree.families["H_F1"].private = True
    message = str(resolve(tree, uncite()).refusal())
    assert "marked private" in message and "F9001 (family)" in message


@pytest.mark.parametrize("make", [uncite, delcite])
def test_c1_a_private_citation_is_refused_by_name(make: Any) -> None:
    tree = citation_world()
    tree.citations["H_C2"].private = True
    message = str(resolve(tree, make()).refusal())
    assert "marked private" in message and "C9002 (citation)" in message


# ---------------------------------------------------------------------------
# C-2: delete_citation, every holder counted
# ---------------------------------------------------------------------------


def test_c2_a_public_holder_that_remains_is_named() -> None:
    message = str(resolve(citation_world(), delcite()).refusal())
    assert "it is still cited by I9001 (person), F9001 (family); remove it from those first" in (
        message
    )
    assert document.unappliable_message([]) not in message
    assert accessor.CITATION_IN_A_PART not in message


def test_c2_remove_plus_delete_in_one_graph_succeeds() -> None:
    tree = citation_world()
    resolution = resolve(
        tree, uncite(), uncite(id="u2", **{"from": "I9001"}, from_kind="person"), delcite()
    )
    assert resolution.refusal() is None
    shown = state(resolution, "x1")
    assert shown.removals_first and shown.matched == accessor._digest(tree.citations["H_C2"])
    assert shown.references == ("source S9001", "note N9001", "media O9001")


def test_c2_an_unused_citation_needs_no_removals() -> None:
    tree = citation_world()
    tree.families["H_F1"].citation_list[:] = []
    tree.people["H_P1"].citation_list[:] = []
    shown = state(resolve(tree, delcite()), "x1")
    assert shown.problem is None and not shown.removals_first


def test_c2_removing_from_one_of_two_holders_names_the_other() -> None:
    message = str(resolve(citation_world(), uncite(), delcite()).refusal())
    assert "still cited by I9001 (person); remove it from those first" in message
    assert "F9001" not in message.split("x1:")[1]


def test_c2_oqd_a_holder_citing_it_inside_a_public_part_is_named_with_the_sentence() -> None:
    tree = citation_world()
    tree.people["H_P1"].citation_list[:] = []
    tree.families["H_F1"].parts = [Part("H_C2", label="event reference")]
    message = str(resolve(tree, uncite(), delcite()).refusal())
    assert "still cited by F9001 (family); remove it from those first; " in message
    assert accessor.CITATION_IN_A_PART in message


def test_c2_two_levels_deep_counts() -> None:
    tree = citation_world()
    tree.people["H_P1"].citation_list[:] = []
    tree.families["H_F1"].citation_list[:] = []
    tree.events["H_E1"].parts = [Part(parts=(Part("H_C2", label="attribute"),))]
    message = str(resolve(tree, delcite()).refusal())
    assert "still cited by E9001 (event)" in message and accessor.CITATION_IN_A_PART in message


@pytest.mark.parametrize("how", ["private record", "private part", "private part of a part"])
def test_c2_anything_private_gives_the_generic_text_naming_nothing(how: str) -> None:
    tree = citation_world()
    tree.people["H_P1"].citation_list[:] = []
    if how == "private record":
        tree.people["H_P9"] = CitedPerson("H_P9", "I9099", "Hidden", "H_C2", private=True)
    elif how == "private part":
        tree.people["H_P1"].parts.append(Part("H_C2", private=True))
    else:
        tree.people["H_P1"].parts.append(Part(parts=(Part("H_C2"),), private=True))
    resolution = resolve(tree, uncite(), delcite())
    message = str(resolution.refusal())
    assert accessor._citation_still_in_use("C9002") in message
    assert "I9099" not in message and "I9001" not in message and "Hidden" not in message
    assert "still cited by" not in message


def test_c2_a_note_backlink_gives_the_generic_text() -> None:
    tree = citation_world()
    tree.people["H_P1"].citation_list[:] = []
    tree.extra_backlinks["H_C2"] = [("Note", "H_N7")]
    message = str(resolve(tree, uncite(), delcite()).refusal())
    assert accessor._citation_still_in_use("C9002") in message and "N9" not in message


@pytest.mark.parametrize("class_name", ["Media", "Source", "Citation", "Repository"])
def test_c2_any_other_backlink_class_remains(class_name: str) -> None:
    tree = citation_world()
    tree.people["H_P1"].citation_list[:] = []
    tree.extra_backlinks["H_C2"] = [(class_name, "H_X1")]
    message = str(resolve(tree, uncite(), delcite()).refusal())
    assert accessor._citation_still_in_use("C9002") in message


@pytest.mark.parametrize("class_name", ["Media", "Source", "Citation", "Repository", "Note"])
def test_c2_a_public_present_backlink_of_another_class_gives_the_generic_text(
    class_name: str,
) -> None:
    """/code-review r1 (fix round 3, option D): PUBLIC and present, still unnamed.

    The test above uses a handle the tree does not hold, so it cannot tell
    "public" from "missing". The description says the generic form follows
    anything but a visible person, event, family or place, and this is that.
    """
    tree = citation_world()
    tree.people["H_P1"].citation_list[:] = []
    tree.others["H_X1"] = LinkRecord("H_X1", "X9001")
    tree.extra_backlinks["H_C2"] = [(class_name, "H_X1")]
    message = str(resolve(tree, uncite(), delcite()).refusal())
    assert accessor._citation_still_in_use("C9002") in message
    assert "X9001" not in message and "still cited by" not in message


def test_c2_a_failing_lookup_refuses_and_never_reads_as_unused() -> None:
    tree = citation_world()
    tree.backlinks_fail = True
    message = str(resolve(tree, delcite()).refusal())
    assert "delete_citation on C9002: what cites it could not be read" in message


def test_c2_a_private_source_note_and_media_are_withheld() -> None:
    tree = citation_world()
    tree.people["H_P1"].citation_list[:] = []
    tree.families["H_F1"].citation_list[:] = []
    tree.others["H_S1"] = TreeSource("H_S1", "S9001", "Hidden register", private=True)
    tree.others["H_N1"].private = True
    tree.others["H_O2"] = LinkRecord("H_O2", "O9002")
    tree.citations["H_C2"].media_list = [MediaRef("H_O1"), MediaRef("H_O2", private=True)]
    tree.others["H_O1"].private = True
    shown = state(resolve(tree, delcite()), "x1")
    withheld = accessor.WITHHELD_REFERENCE
    assert shown.references == (
        "source " + withheld,
        "note " + withheld,
        "media " + withheld,
        "media " + withheld,
    )


# ---------------------------------------------------------------------------
# C-3: stale, at proposal and at the re-resolve
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("make", [uncite, delcite])
def test_c3_a_changed_page_is_stale_at_the_re_resolve(make: Any) -> None:
    tree = citation_world()
    tree.people["H_P1"].citation_list[:] = []
    edits = [bound(tree, uncite()), bound(tree, delcite())]
    tree.citations["H_C2"].set_page("folio 4")
    resolution = resolve(tree, *edits, bound=True)
    local = make()["id"]
    assert "has changed" in str(state(resolution, local).problem)


def test_c3_the_own_occurrence_removed_by_hand_is_stale_at_the_re_resolve() -> None:
    tree = citation_world()
    edit = bound(tree, uncite())
    tree.families["H_F1"].citation_list[:] = []
    problem = str(state(resolve(tree, edit, bound=True), "u1").problem)
    assert "the citation this proposal matched, or its one reference on F9001" in problem


def test_c3_a_second_occurrence_added_by_hand_is_stale_at_the_re_resolve() -> None:
    tree = citation_world()
    edit = bound(tree, uncite())
    tree.families["H_F1"].citation_list.append("H_C2")
    problem = str(state(resolve(tree, edit, bound=True), "u1").problem)
    assert "has changed or is gone" in problem


def test_c3_at_proposal_the_hand_edits_refuse_as_absent_and_ambiguous() -> None:
    """At proposal the digest is read fresh, so a page change binds the new one."""
    tree = citation_world()
    tree.families["H_F1"].citation_list[:] = []
    assert "holds no citation reference" in str(resolve(tree, uncite()).refusal())
    tree.families["H_F1"].citation_list[:] = ["H_C2", "H_C2"]
    assert "ambiguous" in str(resolve(tree, uncite()).refusal())


def test_c3_a_holder_added_after_binding_refuses_the_delete_at_the_re_resolve() -> None:
    tree = citation_world()
    tree.people["H_P1"].citation_list[:] = []
    edits = [bound(tree, uncite()), bound(tree, delcite())]
    tree.places["H_PL1"].citation_list.append("H_C2")
    message = str(resolve(tree, *edits, bound=True).refusal())
    assert "still cited by P9001 (place)" in message


# ---------------------------------------------------------------------------
# The wire: /resolve names no private record
# ---------------------------------------------------------------------------


def test_resolve_answers_matched_for_both_and_names_no_private_holder(tmp_path: Path) -> None:
    tree = citation_world()
    tree.people["H_P1"].citation_list[:] = []
    with running_host(tmp_path / "a", FakeDbState(db=tree)) as (host, loop):
        status, answer = _post_resolve(host, loop, dict(edits=[uncite(), delcite()]))
    assert status == 200 and answer["unappliable"] == []
    assert {row["id"] for row in answer["matched"]} == {"u1", "x1"}
    tree.people["H_P9"] = CitedPerson("H_P9", "I9099", "Hidden", "H_C2", private=True)
    with running_host(tmp_path / "b", FakeDbState(db=tree)) as (host, loop):
        status, answer = _post_resolve(host, loop, dict(edits=[uncite(), delcite()]))
    assert status == 200 and [row["id"] for row in answer["unappliable"]] == ["x1"]
    assert "I9099" not in repr(answer) and "Hidden" not in repr(answer)


# ---------------------------------------------------------------------------
# The twins: the writer agrees with the accessor
# ---------------------------------------------------------------------------


def test_the_writers_generic_text_is_the_accessors() -> None:
    assert WRITER._citation_still_in_use("C9002") == accessor._citation_still_in_use("C9002")


def _agreement_trees() -> list[CitationTree]:
    """Trees whose holders are all public, so the accessor reads every occurrence."""
    trees = []
    plain = citation_world()
    trees.append(plain)
    nested = citation_world()
    nested.families["H_F1"].parts = [
        Part("H_C2", private=True),
        Part(parts=(Part("H_C2"), Part("H_C2", private=True))),
    ]
    trees.append(nested)
    doubled = citation_world()
    doubled.people["H_P1"].citation_list[:] = ["H_C2", "H_C2"]
    doubled.extra_backlinks["H_C2"] = [("Note", "H_N7"), ("Media", "H_O1")]
    trees.append(doubled)
    spread = citation_world(
        more=(
            CitedEvent("H_E2", "E9002", "H_C2", parts=(Part("H_C2"),)),
            CitedPlace("H_PL2", "P9002", "Wrenhollow", parts=(Part(parts=(Part("H_C2"),)),)),
        )
    )
    trees.append(spread)
    return trees


@pytest.mark.parametrize("index", range(4))
@pytest.mark.parametrize("with_removal", [False, True])
def test_the_accessors_count_and_the_writers_count_agree(index: int, with_removal: bool) -> None:
    tree = _agreement_trees()[index]
    edits = [uncite(), delcite()] if with_removal else [delcite()]
    citation = tree.citations["H_C2"]
    referrers = accessor._citation_referrers(tree, citation)
    assert all(r.gramps_id is not None or r.kind == "other" for r in referrers)
    removed = {("family", "F9001")} if with_removal else set()
    total = 0
    for r in referrers:
        if r.kind == "other":
            total += 1
            continue
        own = r.own - (1 if (r.kind, r.gramps_id) in removed and r.own else 0)
        total += own + r.nested + r.nested_private
    assert total == WRITER._citation_references_left(tree, "H_C2", "C9002", edits)


def test_the_counts_never_call_gramps_get_all_citation_lists() -> None:
    """⛔ It mutates the record's own list (PR 3 probe); both walkers avoid it."""
    import inspect

    for source in (
        inspect.getsource(accessor._citations_in_parts),
        inspect.getsource(accessor._citation_referrers),
        inspect.getsource(WRITER._citations_in_parts),
        inspect.getsource(WRITER._citation_references_left),
    ):
        assert "get_all_citation_lists(" not in source
        assert "has_citation_reference(" not in source


def test_a_citation_record_backs_the_display() -> None:
    tree = citation_world()
    tree.citations["H_C9"] = TreeCitation("H_C9", "C9009", page="folio 9")
    resolution = resolve(tree, delcite(gramps_id="C9009"))
    assert resolution.by_local_id()["x1"].display == "Larkspur parish register  p.folio 9"


def test_a_log_is_never_written_by_resolution() -> None:
    log = Log()
    resolve(citation_world(log), uncite(), delcite())
    assert log.calls == []


# ---------------------------------------------------------------------------
# Codex r1 finding 1: #328's warning is net of this proposal's removals (W4)
# ---------------------------------------------------------------------------

REPLACEMENT = dict(
    source=dict(id="s", gramps_id="S9001"),
    families=[dict(id="f", gramps_id="F9001")],
    citations=[dict(id="cnew", page="folio 3", attach_to=["f"])],
)
"""A NEW citation of S9001 attached to F9001, which cites S9001 through C9002."""


def _sourced(tree: CitationTree, *edits: dict[str, Any]) -> list[tuple[str, str, tuple[str, ...]]]:
    resolution = resolve(tree, *edits, **REPLACEMENT)
    assert resolution.refusal() is None, resolution.refusal()
    return [(e.citation, e.target, e.through) for e in resolution.already_sourced]


def _replacing() -> CitationTree:
    tree = citation_world()
    tree.people["H_P1"].citation_list[:] = []
    return tree


def test_f1_a_removed_duplicate_is_not_counted_for_its_target() -> None:
    assert _sourced(_replacing(), uncite(), delcite()) == []


def test_f1_a_removal_without_a_delete_is_netted_too() -> None:
    assert _sourced(_replacing(), uncite()) == []


def test_f1_a_target_keeping_another_citation_of_the_source_still_warns() -> None:
    tree = _replacing()
    tree.families["H_F1"].citation_list.append("H_C1")
    assert _sourced(tree, uncite(), delcite()) == [("cnew", "F9001", ("C9001",))]


def test_f1_a_removal_from_another_record_does_not_net() -> None:
    tree = citation_world()
    assert _sourced(tree, uncite(**{"from": "I9001"}, from_kind="person")) == [
        ("cnew", "F9001", ("C9002",))
    ]


def test_f1_control_no_removal_still_warns() -> None:
    assert _sourced(_replacing()) == [("cnew", "F9001", ("C9002",))]
