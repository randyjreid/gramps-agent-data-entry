"""M7 PR A: the dialog and the caller's preview for ``add_parent`` (F-6's PR A half).

⭐ **The dialog renders from the REAL accessor's resolution**, over the fakes in
``tests/fixtures/family_edits.py``, so every line asserted here is what the
owner would read. ⛔ A private record is never named; the marker is asserted
instead.

⚠️ Every name and ID is invented; fixtures are keyword arguments.
"""

from __future__ import annotations

from typing import Any

import pytest

from gramps_live_api.host import document
from tests.fixtures.family_edits import ParentPerson, add_parent, family_world
from tests.fixtures.link_edits import LinkChildRef, LinkTree
from tests.unit.test_family_resolution import bound, resolve


def dialog(tree: LinkTree, *edits: dict[str, Any], **groups: Any) -> str:
    """The dialog for a STORED graph: bound, as the plugin renders it."""
    stored = [bound(tree, edit) for edit in edits]
    resolution = resolve(tree, *stored, bound=True, **groups)
    assert resolution.refusal() is None, resolution.refusal()
    graph = dict(edits=stored, **groups)
    return document.preview(document.parse(graph, bound=True), resolution)


def flat(text: str) -> str:
    return " ".join(text.split())


def shows(text: str, line: str) -> bool:
    """``line`` is in ``text``, both with whitespace collapsed (the dialog wraps)."""
    return flat(line) in flat(text)


# ---------------------------------------------------------------------------
# The E4a twin: every declared family field renders a line
# ---------------------------------------------------------------------------

_LINE_OF = {
    "add_parent": "+ mother: I9002  Larkwell, Velda (recorded gender: female)",
}


@pytest.mark.parametrize("field_name", list(document.FAMILY_FIELDS))
def test_f6_every_declared_family_field_renders_a_line(field_name: str) -> None:
    """⛔ A field added to ``FAMILY_FIELDS`` later cannot ship without a dialog line."""
    assert field_name in _LINE_OF, f"no expected line for {field_name}: add one here"
    edits = {"add_parent": [add_parent()]}[field_name]
    assert shows(dialog(family_world(), *edits), _LINE_OF[field_name])


# ---------------------------------------------------------------------------
# The lines
# ---------------------------------------------------------------------------


def test_the_m6_step_1_dialog() -> None:
    text = dialog(family_world(), add_parent())
    assert shows(
        text,
        "+ mother: I9002  Larkwell, Velda (recorded gender: female)  joins family F9001 "
        "(father I9001)",
    )
    assert shows(text, "and F9001 is added at the end of I9002's own families")
    assert shows(text, "child I9003  Larkwell, Tamsin: relationship to mother Birth (unchanged)")
    assert shows(text, document.EDITED_FOOTER)


def test_the_heading_is_the_family_as_the_tree_shows_it() -> None:
    text = dialog(family_world(), add_parent())
    assert "  F9001  Larkwell, Orrin  [1 children]" in text.splitlines()


def test_oq6_every_childs_relationship_to_the_side_is_shown_unchanged() -> None:
    tree = family_world()
    tree.people["H_P5"] = ParentPerson("H_P5", "I9005", "Elsbet")
    tree.families["H_F1"].child_ref_list.append(LinkChildRef("H_P5", "Birth", "Stepchild"))
    text = dialog(tree, add_parent())
    assert shows(text, "child I9003  Larkwell, Tamsin: relationship to mother Birth (unchanged)")
    assert shows(
        text, "child I9005  Larkwell, Elsbet: relationship to mother Stepchild (unchanged)"
    )


def test_oq5_a_male_mother_is_shown_with_the_recorded_gender() -> None:
    text = dialog(family_world(), add_parent(person="I9004"))
    assert shows(text, "+ mother: I9004  Larkwell, Brannoc (recorded gender: male)")


def test_a_family_with_no_children_says_so() -> None:
    tree = family_world()
    tree.families["H_F1"].child_ref_list[:] = []
    assert "this family has no children" in flat(dialog(tree, add_parent()))


def test_a_private_child_link_is_said_to_exist_never_named() -> None:
    tree = family_world()
    tree.people["H_P8"] = ParentPerson("H_P8", "I9088", "Unseen")
    tree.families["H_F1"].child_ref_list.append(LinkChildRef("H_P8", private=True))
    text = flat(dialog(tree, add_parent()))
    assert "also a child link marked private, not named here; it is unchanged" in text
    assert "I9088" not in text and "Unseen" not in text


def test_a_private_other_parent_is_not_named() -> None:
    tree = family_world()
    tree.people["H_P1"].private = True
    text = flat(dialog(tree, add_parent()))
    assert "(a father marked private, not named here)" in text
    assert "I9001" not in text and "Orrin" not in text


def test_without_a_resolution_the_tree_facts_are_said_unread() -> None:
    graph = document.parse(dict(edits=[{**add_parent(), "matched": "a" * 64}]), bound=True)
    text = flat(document.preview(graph))
    assert f"(recorded gender: {document.NOT_READ})" in text
    assert f"the children's relationships to the mother: {document.NOT_READ}" in text


# ---------------------------------------------------------------------------
# The caller's preview, from the graph alone
# ---------------------------------------------------------------------------


def test_the_caller_preview_names_the_side_and_the_person_and_looks_nothing_up() -> None:
    text = document.caller_preview(document.parse(dict(edits=[add_parent()])))
    assert "EDITING EXISTING RECORDS" in text
    assert "  family  F9001  + mother: person I9002" in text
    assert (
        "+ mother: person I9002 (refused unless that side is empty; the children's "
        "relationships are not changed)"
    ) in flat(text)
