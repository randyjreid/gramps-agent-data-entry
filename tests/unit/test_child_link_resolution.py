"""G4 PR 2 (M6): what the tree says about each child edit (``accessor.resolve_nodes``).

Criteria carried here: the ChildRef match for EACH of ``remove_child`` and
``child_relation`` (r1 findings 2 and 3): a private-only link answers exactly as
no link does and nothing of it reaches ``/resolve``; two public links are
ambiguous; bound, the match is by digest and a link changed by hand is stale.
And ``child_relation``'s comparison by VALUE (the owner's ruling): a custom side
is refused first, whatever its text.

⭐ **The REAL accessor**, over the fakes in ``tests/fixtures/link_edits.py``.

⚠️ Every name and ID is invented; fixtures are keyword arguments.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from gramps_live_api.host import accessor
from tests.fixtures.edits import Log
from tests.fixtures.host import FakeDbState, running_host
from tests.fixtures.link_edits import FakeChildRefType, LinkChildRef, LinkPerson, LinkTree
from tests.unit.test_child_link_writer import child_ref, kin, relate, unchild
from tests.unit.test_edit_resolution import _post_resolve
from tests.unit.test_link_resolution import resolve, state, unbound

FIELDS = ["remove_child", "child_relation"]


def edit_for(field_name: str, tree: LinkTree, **fields: Any) -> dict[str, Any]:
    return unchild(tree, **fields) if field_name == "remove_child" else relate(tree, **fields)


def private_only(tree: LinkTree) -> None:
    """F8001's ONE link to I8002 becomes private, with a custom relation and a citation."""
    hidden = child_ref(tree, "F8001", 1)
    hidden.private = True
    hidden.frel = FakeChildRefType((FakeChildRefType.CUSTOM, "Wardship"))
    hidden.citation_list = ["H_C9"]


# ---------------------------------------------------------------------------
# What a clean resolution carries
# ---------------------------------------------------------------------------


def test_remove_child_resolves_the_family_and_the_child_for_the_dialog() -> None:
    tree = kin(Log())
    resolution = resolve(tree, unbound(unchild(tree)))
    assert resolution.refusal() is None
    nodes = resolution.by_local_id()
    assert nodes["c1"].found and nodes["c1"].kind == "family" and nodes["c1"].purpose == "edit"
    assert nodes["c1:child"].found and nodes["c1:child"].kind == "person"
    assert nodes["c1:child"].purpose == "edit"
    shown = state(resolution, "c1")
    assert shown.matched == unchild(tree)["matched"]
    assert (shown.index, shown.family_index) == (1, 1)
    assert shown.relations == ("Birth", "Birth")
    assert shown.references == ("citation C8001",)


def test_child_relation_resolves_its_before_from_the_tree() -> None:
    tree = kin(Log())
    shown = state(resolve(tree, unbound(relate(tree))), "k1")
    assert shown.problem is None and shown.before == "Birth" and shown.index == 1
    assert shown.matched == relate(tree)["matched"]


def test_a_none_side_reads_as_the_empty_key() -> None:
    tree = kin(Log())
    edit = relate(tree, gramps_id="F8002", side="mother", was="", now="Birth")
    shown = state(resolve(tree, unbound(edit)), "k1")
    assert shown.problem is None and shown.before == ""


def test_a_custom_relation_shows_its_own_text_in_the_removal() -> None:
    tree = kin(Log())
    child_ref(tree, "F8001", 1).mrel = FakeChildRefType((FakeChildRefType.CUSTOM, "Wardship"))
    shown = state(resolve(tree, unbound(unchild(tree))), "c1")
    assert shown.relations == ("Birth", "Wardship")


# ---------------------------------------------------------------------------
# The ChildRef match, for EACH field (r1 findings 2 and 3)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("field_name", FIELDS)
def test_a_private_only_link_answers_exactly_as_no_link(field_name: str) -> None:
    with_none = kin(Log())
    with_none.families["H_F1"].child_ref_list.pop(1)
    with_private = kin(Log())
    edit = unbound(edit_for(field_name, with_private))
    private_only(with_private)
    no_link = str(resolve(with_none, edit).refusal())
    hidden = str(resolve(with_private, edit).refusal())
    assert hidden == no_link
    assert f"{field_name} on F8001: matches no child link for I8002" in hidden
    assert "Wardship" not in hidden and "H_C9" not in hidden


@pytest.mark.parametrize("field_name", FIELDS)
def test_two_public_links_to_one_child_are_ambiguous(field_name: str) -> None:
    tree = kin(Log())
    edit = unbound(edit_for(field_name, tree))
    tree.families["H_F1"].child_ref_list.append(LinkChildRef("H_P2"))
    assert "matches 2 child links for I8002" in str(resolve(tree, edit).refusal())


def hidden_second_link(tree: LinkTree) -> None:
    """F8001 gains a PRIVATE second link to I8002, with a custom type and a citation."""
    tree.families["H_F1"].child_ref_list.append(
        LinkChildRef("H_P2", "custom:Wardship", "Foster", private=True, citations=("H_C9",))
    )


@pytest.mark.parametrize("field_name", FIELDS)
def test_a_hidden_second_link_refuses_generically(field_name: str) -> None:
    """/code-review r1 finding A: one public and one private link to the child is refused.

    Replaces ``test_a_private_second_link_is_not_a_candidate``, which pinned the
    defect (the public link matched and the edit went through). ⛔ The text names
    nothing of the other link: no ID, no count, no type, no citation.
    """
    tree = kin(Log())
    edit = unbound(edit_for(field_name, tree))
    hidden_second_link(tree)
    resolution = resolve(tree, edit)
    assert state(resolution, edit["id"]).problem == (
        f"{field_name} on F8001: the link to I8002 cannot be changed by this tool"
    )
    refusal = str(resolution.refusal())
    for withheld in ("Wardship", "Foster", "H_C9", "private", "child links", "ambiguous"):
        assert withheld not in refusal, withheld


@pytest.mark.parametrize("field_name", FIELDS)
def test_bound_a_hidden_second_link_added_after_binding_is_refused(field_name: str) -> None:
    tree = kin(Log())
    edit = edit_for(field_name, tree)
    hidden_second_link(tree)
    refusal = str(resolve(tree, edit, bound=True).refusal())
    assert "the link to I8002 cannot be changed by this tool" in refusal
    assert "Wardship" not in refusal and "H_C9" not in refusal


@pytest.mark.parametrize("field_name", FIELDS)
def test_two_public_links_keep_the_ambiguous_text(field_name: str) -> None:
    """The owner's ruling: two texts. Two PUBLIC links stay "ambiguous", counting them."""
    tree = kin(Log())
    edit = unbound(edit_for(field_name, tree))
    tree.families["H_F1"].child_ref_list.append(LinkChildRef("H_P2", "Foster"))
    refusal = str(resolve(tree, edit).refusal())
    assert "matches 2 child links for I8002" in refusal
    assert "cannot be changed by this tool" not in refusal


def test_a_second_link_to_ANOTHER_child_changes_nothing() -> None:
    tree = kin(Log())
    edit = unbound(unchild(tree))
    tree.families["H_F1"].child_ref_list.append(LinkChildRef("H_P3", private=True))
    assert resolve(tree, edit).refusal() is None


@pytest.mark.parametrize("field_name", FIELDS)
def test_bound_the_match_is_by_digest(field_name: str) -> None:
    tree = kin(Log())
    assert resolve(tree, edit_for(field_name, tree), bound=True).refusal() is None


@pytest.mark.parametrize("field_name", FIELDS)
def test_bound_the_other_side_edited_by_hand_is_stale(field_name: str) -> None:
    tree = kin(Log())
    edit = edit_for(field_name, tree)
    child_ref(tree, "F8001", 1).mrel = FakeChildRefType(FakeChildRefType.FOSTER)
    refusal = str(resolve(tree, edit, bound=True).refusal())
    assert "the child link to I8002 this proposal matched has changed or is gone" in refusal


@pytest.mark.parametrize("field_name", FIELDS)
def test_bound_the_link_made_private_is_stale_and_generic(field_name: str) -> None:
    tree = kin(Log())
    edit = edit_for(field_name, tree)
    private_only(tree)
    refusal = str(resolve(tree, edit, bound=True).refusal())
    assert "has changed or is gone" in refusal and "Wardship" not in refusal


@pytest.mark.parametrize("field_name", FIELDS)
def test_a_private_child_is_refused_by_name(field_name: str) -> None:
    tree = kin(Log())
    edit = unbound(edit_for(field_name, tree))
    tree.people["H_P2"].private = True
    refusal = str(resolve(tree, edit).refusal())
    assert "I8002" in refusal and "Ashwen" not in refusal


@pytest.mark.parametrize("field_name", FIELDS)
def test_a_missing_child_is_reported_missing(field_name: str) -> None:
    tree = kin(Log())
    edit = unbound(edit_for(field_name, tree))
    edit["child"] = "I8999"
    assert "I8999" in str(resolve(tree, edit).refusal())


# ---------------------------------------------------------------------------
# remove_child: the family in the child's parent-family list
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("listed", [(), ("H_F1", "H_F1")])
def test_the_family_must_be_listed_once_by_the_child(listed: tuple[str, ...]) -> None:
    tree = kin(Log())
    edit = unbound(unchild(tree))
    tree.people["H_P2"].parent_family_list = list(listed)
    refusal = str(resolve(tree, edit).refusal())
    assert f"lists F8001 {len(listed)} times among its parent families" in refusal


# ---------------------------------------------------------------------------
# child_relation: by VALUE (the owner's ruling, item 2)
# ---------------------------------------------------------------------------


def test_a_stale_was_is_refused_value_free_with_the_current_for_the_agent() -> None:
    tree = kin(Log())
    resolution = resolve(tree, unbound(relate(tree, was="Foster")))
    shown = state(resolution, "k1")
    assert shown.problem is not None and "no longer the one this edit expects" in shown.problem
    assert "Birth" not in shown.problem and "Foster" not in shown.problem
    assert shown.current == "Birth"


@pytest.mark.parametrize("text", ["Adopted", "Birth", ""])
def test_a_custom_side_is_refused_first_whatever_its_text(text: str) -> None:
    """A custom "Adopted" has ``xml_str`` "Adopted" (measured): the VALUE decides."""
    tree = kin(Log())
    edit = unbound(relate(tree, was="Adopted", now="Foster"))
    child_ref(tree, "F8001", 1).frel = FakeChildRefType((FakeChildRefType.CUSTOM, text))
    refusal = str(resolve(tree, edit).refusal())
    assert "the father relation of I8002 is not one this tool changes" in refusal


def test_a_value_outside_the_table_is_refused() -> None:
    """A value Gramps' map does not hold has ``xml_str`` "Unknown" (measured): not Unknown."""
    tree = kin(Log())
    edit = unbound(relate(tree, was="Unknown", now="Foster"))
    child_ref(tree, "F8001", 1).frel = FakeChildRefType(99)
    assert "not one this tool changes" in str(resolve(tree, edit).refusal())


# ---------------------------------------------------------------------------
# /resolve, on the agent's wire
# ---------------------------------------------------------------------------


def test_resolve_binds_both_child_fields(tmp_path: Path) -> None:
    tree = kin(Log())
    with running_host(tmp_path, FakeDbState(db=tree)) as (host, loop):
        status, answer = _post_resolve(
            host,
            loop,
            dict(
                edits=[
                    unbound(unchild(tree)),
                    unbound(relate(tree, child="I8004", was="Stepchild")),
                ]
            ),
        )
    assert status == 200
    matched = {row["id"]: row for row in answer["matched"]}
    assert set(matched) == {"c1", "k1"}
    assert answer["unappliable"] == []


@pytest.mark.parametrize("field_name", FIELDS)
def test_resolve_never_carries_a_private_link(tmp_path: Path, field_name: str) -> None:
    tree = kin(Log())
    edit = unbound(edit_for(field_name, tree))
    private_only(tree)
    tree.people["H_P5"] = LinkPerson("H_P5", "I8005", "Hidden", private=True)
    with running_host(tmp_path, FakeDbState(db=tree)) as (host, loop):
        status, answer = _post_resolve(host, loop, dict(edits=[edit]))
    assert status == 200
    text = repr(answer)
    assert "Wardship" not in text and "H_C9" not in text and "Hidden" not in text
    assert [row["id"] for row in answer["unappliable"]] == [edit["id"]]


@pytest.mark.parametrize("field_name", FIELDS)
def test_resolve_never_carries_a_hidden_second_link(tmp_path: Path, field_name: str) -> None:
    """/code-review r1 finding A, on the agent's wire: unappliable, nothing of the link."""
    tree = kin(Log())
    edit = unbound(edit_for(field_name, tree))
    hidden_second_link(tree)
    with running_host(tmp_path, FakeDbState(db=tree)) as (host, loop):
        status, answer = _post_resolve(host, loop, dict(edits=[edit]))
    assert status == 200
    text = repr(answer)
    assert "Wardship" not in text and "H_C9" not in text and "Foster" not in text
    assert [row["id"] for row in answer["unappliable"]] == [edit["id"]]
    assert answer["matched"] == []


def test_accessor_digest_is_the_writers_for_a_child_ref() -> None:
    from tests.unit.test_link_writer import WRITER

    tree = kin(Log())
    for ref in tree.families["H_F1"].child_ref_list:
        assert accessor._digest(ref) == WRITER._digest(ref)
