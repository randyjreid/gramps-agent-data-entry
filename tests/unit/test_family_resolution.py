"""M7 PR A: what the tree says about an ``add_parent`` (``accessor.resolve_nodes``).

Criteria carried here: F-1's refusals (one test each: the side not empty, the
person the other parent or a child, the person's own list already holding the
family, a private or missing family or person, by name), the privacy forms
(a record the caller did not name gives ``document.family_edit_hidden``,
naming and counting nothing), the binding at proposal and at the re-resolve,
and the agreement twin: the accessor's verdict and the writer's
``_bound_empty_side`` over the same fakes.

⭐ **The REAL accessor**, over the fakes in ``tests/fixtures/family_edits.py``.

⚠️ Every name and ID is invented; fixtures are keyword arguments.
"""

from __future__ import annotations

from typing import Any

import pytest

from gramps_live_api.host import accessor, document
from tests.fixtures.edits import writer_module
from tests.fixtures.family_edits import (
    FEMALE,
    OTHER,
    ParentPerson,
    add_parent,
    family_world,
)
from tests.fixtures.host import FakeDbState
from tests.fixtures.link_edits import LinkChildRef, LinkTree

WRITER = writer_module("a_writer_for_family_resolution")


def resolve(
    tree: LinkTree, *edits: dict[str, Any], bound: bool = False, **groups: Any
) -> document.Resolution:
    accessor.forget()
    accessor.bind(FakeDbState(db=tree))
    try:
        return accessor.resolve_nodes(dict(edits=list(edits), **groups), bound=bound)
    finally:
        accessor.forget()


def bound(tree: LinkTree, edit: dict[str, Any]) -> dict[str, Any]:
    """The edit with ``matched`` as the server binds it: the family's digest."""
    return {**edit, "matched": accessor._digest(tree.get_family_from_gramps_id(edit["gramps_id"]))}


def state(resolution: document.Resolution, local: str = "a1") -> document.EditState:
    return resolution.edit_states()[local]


def refusal(tree: LinkTree, *edits: dict[str, Any], bound: bool = False) -> str:
    return str(resolve(tree, *edits, bound=bound).refusal())


# ---------------------------------------------------------------------------
# The success path: matched, and the dialog's facts read from the tree
# ---------------------------------------------------------------------------


def test_an_add_parent_binds_the_family_digest_and_reads_the_dialog_facts() -> None:
    tree = family_world()
    resolution = resolve(tree, add_parent())
    assert resolution.refusal() is None
    shown = state(resolution)
    assert shown.matched == accessor._digest(tree.families["H_F1"])
    assert shown.gender == "female"
    assert shown.other_parent == "father I9001"
    assert shown.children == ("I9003  Larkwell, Tamsin: relationship to mother Birth",)
    assert shown.hidden_children is False
    nodes = resolution.by_local_id()
    assert nodes["a1:person"].found and nodes["a1:person"].kind == "person"
    assert nodes["a1:person"].purpose == "edit" and nodes["a1"].kind == "family"


def test_the_father_side_reads_the_father_relation_and_names_the_mother() -> None:
    tree = family_world()
    family = tree.families["H_F1"]
    family.father_handle, family.mother_handle = None, "H_P2"
    family.child_ref_list[:] = [LinkChildRef("H_P3", "Adopted", "Birth")]
    shown = state(resolve(tree, add_parent(person="I9004", side="father")))
    assert shown.problem is None
    assert shown.other_parent == "mother I9002" and shown.gender == "male"
    assert shown.children == ("I9003  Larkwell, Tamsin: relationship to father Adopted",)


def test_a_family_with_no_other_parent_says_so() -> None:
    tree = family_world()
    tree.families["H_F1"].father_handle = None
    assert state(resolve(tree, add_parent())).other_parent == "no father"


@pytest.mark.parametrize(
    ("gender", "shown"),
    [
        (0, "female"),
        (1, "male"),
        (2, "unknown"),
        (3, "other"),
        (9, "a value this tool does not name"),
    ],
)
def test_oq5_the_recorded_gender_is_shown_and_never_checked(gender: int, shown: str) -> None:
    tree = family_world()
    tree.people["H_P2"].gender = gender
    resolution = resolve(tree, add_parent())
    assert resolution.refusal() is None
    assert state(resolution).gender == shown


def test_oq5_a_male_person_may_be_added_as_mother() -> None:
    assert resolve(family_world(), add_parent(person="I9004")).refusal() is None


def test_oq6_a_custom_relationship_is_shown_as_its_text() -> None:
    tree = family_world()
    tree.families["H_F1"].child_ref_list[:] = [LinkChildRef("H_P3", "Birth", "custom:Guardian")]
    assert state(resolve(tree, add_parent())).children == (
        "I9003  Larkwell, Tamsin: relationship to mother Guardian",
    )


# ---------------------------------------------------------------------------
# F-1: one test per refusal
# ---------------------------------------------------------------------------


def test_f1_a_side_holding_a_public_person_is_refused_naming_them() -> None:
    tree = family_world()
    tree.families["H_F1"].mother_handle = "H_P4"
    assert "its mother side is not empty, it holds I9004" in refusal(tree, add_parent())


def test_f1_the_person_already_on_the_side_is_refused() -> None:
    tree = family_world()
    tree.families["H_F1"].mother_handle = "H_P2"
    assert "I9002 is already its mother" in refusal(tree, add_parent())


def test_f1_the_other_parent_is_refused() -> None:
    assert "I9001 is already its father" in refusal(family_world(), add_parent(person="I9001"))


def test_f1_a_child_of_the_family_is_refused() -> None:
    assert "I9003 is a child in this family" in refusal(family_world(), add_parent(person="I9003"))


def test_f1_a_person_whose_own_list_already_holds_the_family_is_refused() -> None:
    tree = family_world()
    tree.people["H_P2"].family_list.append("H_F1")
    assert "I9002's own family list already holds F9001" in refusal(tree, add_parent())


def test_f1_a_private_family_is_refused_by_name() -> None:
    tree = family_world()
    tree.families["H_F1"].private = True
    text = refusal(tree, add_parent())
    assert "marked private in this tree: F9001 (family)" in text


def test_f1_a_private_person_is_refused_by_name() -> None:
    tree = family_world()
    tree.people["H_P2"].private = True
    assert "marked private in this tree: I9002 (person)" in refusal(tree, add_parent())


def test_f1_a_missing_person_and_family_are_reported_missing() -> None:
    text = refusal(family_world(), add_parent(gramps_id="F9999", person="I9999"))
    assert "not in the open tree" in text and "F9999 (family)" in text
    assert "I9999 (person)" in text


# ---------------------------------------------------------------------------
# Privacy the caller did not name: the generic text, naming and counting nothing
# ---------------------------------------------------------------------------


def test_a_side_holding_a_private_person_gives_the_generic_text() -> None:
    tree = family_world()
    tree.people["H_P9"] = ParentPerson("H_P9", "I9099", "Hidden", private=True)
    tree.families["H_F1"].mother_handle = "H_P9"
    text = refusal(tree, add_parent())
    assert document.family_edit_hidden("add_parent", "F9001") in text
    assert "I9099" not in text and "Hidden" not in text


def test_a_person_in_the_family_only_through_a_private_link_gives_the_generic_text() -> None:
    tree = family_world()
    tree.families["H_F1"].child_ref_list.append(LinkChildRef("H_P2", private=True))
    text = refusal(tree, add_parent())
    assert document.family_edit_hidden("add_parent", "F9001") in text
    assert "child" not in text


def test_the_two_generic_cases_are_one_text() -> None:
    hidden_side = family_world()
    hidden_side.people["H_P9"] = ParentPerson("H_P9", "I9099", "Hidden", private=True)
    hidden_side.families["H_F1"].mother_handle = "H_P9"
    hidden_link = family_world()
    hidden_link.families["H_F1"].child_ref_list.append(LinkChildRef("H_P2", private=True))
    assert refusal(hidden_side, add_parent()) == refusal(hidden_link, add_parent())


def test_a_private_child_link_is_flagged_never_named() -> None:
    tree = family_world()
    tree.people["H_P8"] = ParentPerson("H_P8", "I9088", "Unseen")
    tree.families["H_F1"].child_ref_list.append(LinkChildRef("H_P8", private=True))
    shown = state(resolve(tree, add_parent()))
    assert shown.problem is None and shown.hidden_children is True
    assert all("I9088" not in child for child in shown.children)


def test_a_private_child_is_flagged_never_named() -> None:
    tree = family_world()
    tree.people["H_P8"] = ParentPerson("H_P8", "I9088", "Unseen", private=True)
    tree.families["H_F1"].child_ref_list.append(LinkChildRef("H_P8"))
    shown = state(resolve(tree, add_parent()))
    assert shown.hidden_children is True and len(shown.children) == 1


def test_a_private_other_parent_is_not_named() -> None:
    tree = family_world()
    tree.people["H_P1"].private = True
    shown = state(resolve(tree, add_parent()))
    assert shown.problem is None
    assert shown.other_parent == "a father marked private, not named here"


# ---------------------------------------------------------------------------
# The binding: the re-resolve after approval
# ---------------------------------------------------------------------------


def test_bound_an_unchanged_family_resolves() -> None:
    tree = family_world()
    assert resolve(tree, bound(tree, add_parent()), bound=True).refusal() is None


@pytest.mark.parametrize(
    "change",
    ["a child added", "the side filled", "a relation changed", "made private elsewhere"],
)
def test_bound_a_changed_family_is_refused_value_free(change: str) -> None:
    tree = family_world()
    edit = bound(tree, add_parent())
    family = tree.families["H_F1"]
    if change == "a child added":
        family.child_ref_list.append(LinkChildRef("H_P4"))
    elif change == "the side filled":
        family.mother_handle = "H_P4"
    elif change == "a relation changed":
        family.child_ref_list[0] = LinkChildRef("H_P3", "Birth", "Adopted")
    else:
        family.child_ref_list[0].private = True
    text = refusal(tree, edit, bound=True)
    assert "add_parent on F9001: the family this proposal matched has changed" in text
    for value in ("I9003", "I9004", "Tamsin", "Brannoc", "Adopted"):
        assert value not in text


def test_bound_the_person_listing_the_family_since_is_refused() -> None:
    tree = family_world()
    edit = bound(tree, add_parent())
    tree.people["H_P2"].family_list.append("H_F1")
    assert "already holds F9001" in refusal(tree, edit, bound=True)


def test_bound_a_reorder_of_the_persons_other_families_changes_nothing() -> None:
    """Plan item 3: the person's list is not bound; the writer appends."""
    tree = family_world()
    tree.people["H_P2"].family_list[:] = ["H_F2", "H_F7"]
    edit = bound(tree, add_parent())
    tree.people["H_P2"].family_list[:] = ["H_F7", "H_F2"]
    assert resolve(tree, edit, bound=True).refusal() is None


# ---------------------------------------------------------------------------
# The agreement twin: accessor and writer over the same fakes
# ---------------------------------------------------------------------------


def _mutated(case: str) -> LinkTree:
    tree = family_world()
    family, mother = tree.families["H_F1"], tree.people["H_P2"]
    if case == "side filled":
        family.mother_handle = "H_P4"
    elif case == "already on the side":
        family.mother_handle = "H_P2"
    elif case == "the other parent":
        family.father_handle = "H_P2"
    elif case == "a public child":
        family.child_ref_list.append(LinkChildRef("H_P2"))
    elif case == "a private child link":
        family.child_ref_list.append(LinkChildRef("H_P2", private=True))
    elif case == "already listed":
        mother.family_list.append("H_F1")
    elif case == "gender other":
        mother.gender = OTHER
    return tree


_CASES = [
    "unchanged",
    "side filled",
    "already on the side",
    "the other parent",
    "a public child",
    "a private child link",
    "already listed",
    "gender other",
]


@pytest.mark.parametrize("case", _CASES)
def test_f5_the_accessor_and_the_writer_agree_on_every_case(case: str) -> None:
    """Bound to the UNCHANGED family's digest, then changed: both refuse, or neither."""
    tree = family_world()
    edit = bound(tree, add_parent())
    changed = _mutated(case)
    accessor_ok = resolve(changed, edit, bound=True).refusal() is None
    family = changed.get_family_from_gramps_id("F9001")
    person = changed.get_person_from_gramps_id("I9002")
    try:
        WRITER._bound_empty_side(family, person, edit, "edit 'a1'")
        writer_ok = True
    except WRITER.StaleEdit:
        writer_ok = False
    assert accessor_ok == writer_ok
    assert accessor_ok == (case in ("unchanged", "gender other"))


@pytest.mark.parametrize("case", _CASES)
def test_f5_unbound_the_accessor_refuses_exactly_the_writers_cases(case: str) -> None:
    """Unbound, each case is bound to ITS OWN digest: the refusal is the rule, not staleness."""
    changed = _mutated(case)
    edit = bound(changed, add_parent())
    accessor_ok = resolve(changed, add_parent()).refusal() is None
    try:
        WRITER._bound_empty_side(
            changed.get_family_from_gramps_id("F9001"),
            changed.get_person_from_gramps_id("I9002"),
            edit,
            "edit 'a1'",
        )
        writer_ok = True
    except WRITER.StaleEdit:
        writer_ok = False
    assert accessor_ok == writer_ok


def test_the_writer_digest_agrees_with_the_accessors_on_families_and_people() -> None:
    tree = family_world()
    for record in (*tree.families.values(), *tree.people.values()):
        assert WRITER._digest(record) == accessor._digest(record)


def test_the_female_constant_is_gramps() -> None:
    """The fixture's constant is the probe's measurement, so the gender test means it."""
    assert FEMALE == 0
