"""G4 PR 1: the dialog and the caller's preview for link edits (G4-2, G4-5, share's role).

⭐ **The dialog renders from the REAL accessor's resolution**, over the fakes in
``tests/fixtures/link_edits.py``, so every line asserted here is what the owner
would read. ⛔ A private record or reference is never named; the withheld
marker and the hidden-participant line are asserted instead.

⚠️ Every name and ID is invented; fixtures are keyword arguments.
"""

from __future__ import annotations

from typing import Any

import pytest

from gramps_live_api.host import accessor, document
from tests.fixtures.edits import Log
from tests.fixtures.link_edits import LinkEvent, LinkEventRef, LinkPerson, LinkRecord, LinkTree
from tests.unit.test_link_resolution import resolve, unbound
from tests.unit.test_link_writer import (
    ROLE_CORPUS,
    delete,
    relate,
    remove,
    share,
    unchild,
    world,
)


def dialog(tree: LinkTree, *edits: dict[str, Any]) -> str:
    """The dialog for a STORED graph: bound, as the plugin renders it."""
    graph = dict(edits=list(edits))
    resolution = resolve(tree, *edits, bound=True)
    assert resolution.refusal() is None, resolution.refusal()
    return document.preview(document.parse(graph, bound=True), resolution)


def flat(text: str) -> str:
    """The dialog with its wrapping undone, for phrase assertions."""
    return " ".join(text.split())


# ---------------------------------------------------------------------------
# The E4a twin: every declared link field renders a line
# ---------------------------------------------------------------------------

_LINE_OF = {
    "share_event": "+ event:",
    "remove_event": "- event:",
    "delete_event": "x DELETE this event from the tree",
    "remove_child": "- child:",
    "child_relation": "father relation: Birth -> Adopted",
}


@pytest.mark.parametrize("field_name", list(document.LINK_FIELDS))
def test_every_declared_link_field_renders_a_line(field_name: str) -> None:
    """⛔ A field added to ``LINK_FIELDS`` later cannot ship without a dialog line."""
    assert field_name in _LINE_OF, f"no expected line for {field_name}: add one here"
    tree = world(Log())
    edits = {
        "share_event": [share()],
        "remove_event": [remove(tree)],
        "delete_event": [remove(tree), delete(tree)],
        "remove_child": [unchild(tree)],
        "child_relation": [relate(tree)],
    }[field_name]
    assert _LINE_OF[field_name] in dialog(tree, *edits)


# ---------------------------------------------------------------------------
# share
# ---------------------------------------------------------------------------


def test_a_share_line_names_the_event_from_the_tree_and_who_is_on_it() -> None:
    text = flat(dialog(world(Log()), share()))
    assert "I8002 Larkwell, Ashwen" in text
    assert "+ event: E8001 Census as Witness" in text
    assert "on this event: I8001 Larkwell, Quorvane (Witness)" in text


def test_a_share_of_a_birth_says_it_becomes_the_birth_event() -> None:
    text = flat(dialog(world(Log()), share(event="E8002")))
    assert "this becomes this person's birth event" in text


def test_a_share_with_a_private_participant_says_one_exists() -> None:
    tree = world(Log())
    tree.people["H_P3"] = LinkPerson("H_P3", "I8003", "Hidden", LinkEventRef("H_E1"), private=True)
    text = flat(dialog(tree, share()))
    assert "also on this event: a record marked private, not named here" in text
    assert "I8003" not in text and "Hidden" not in text


@pytest.mark.parametrize("role", ROLE_CORPUS)
def test_share_role_c_the_dialog_shows_the_stored_role(role: str) -> None:
    """(c) the stripped role, and ``Primary`` for an empty one."""
    text = dialog(world(Log()), share(role=role))
    shown = role.strip() or "Primary"
    assert f" as {shown}" in text


# ---------------------------------------------------------------------------
# remove (G4-2, G4-5)
# ---------------------------------------------------------------------------


def test_a_removal_line_names_the_event_and_role_from_the_tree() -> None:
    tree = world(Log())
    text = flat(dialog(tree, remove(tree)))
    assert "- event: E8001 Census (role Witness)" in text


def test_g4_2_a_removal_leaving_nobody_says_the_event_is_not_deleted() -> None:
    tree = world(Log())
    text = flat(dialog(tree, remove(tree)))
    assert (
        "nobody will be on this event: it stays in the tree, unreferenced, and is NOT deleted"
        in text
    )


def test_g4_2_a_move_says_who_is_left() -> None:
    tree = world(Log())
    text = flat(dialog(tree, share(), remove(tree)))
    assert "left on this event: I8002 Larkwell, Ashwen (Witness, shared by this proposal)" in text
    assert "nobody will be on this event" not in text


def test_g4_2_a_private_participant_left_is_said_never_named() -> None:
    tree = world(Log())
    tree.people["H_P3"] = LinkPerson("H_P3", "I8003", "Hidden", LinkEventRef("H_E1"), private=True)
    text = flat(dialog(tree, remove(tree)))
    assert "also left on this event: a record marked private, not named here" in text
    assert "nobody will be on this event" not in text
    assert "I8003" not in text and "Hidden" not in text


def test_g4_5_removing_a_birth_reference_is_shown() -> None:
    tree = world(Log())
    text = flat(dialog(tree, remove(tree, event="E8002")))
    assert "this is this person's BIRTH reference: after this they have no birth event" in text


def test_g4_2_the_references_own_records_go_with_it_a_private_one_withheld() -> None:
    tree = world(Log())
    tree.others["H_C1"] = LinkRecord("H_C1", "C8001")
    tree.people["H_P1"].event_ref_list[1].note_list.append("H_N9")
    tree.others["H_N9"] = LinkRecord("H_N9", "N8999", private=True)
    text = flat(dialog(tree, remove(tree)))
    assert (
        "the reference's own citation C8001; note " + accessor.WITHHELD_REFERENCE + " go with it"
        in text
    )
    assert "N8999" not in text


# ---------------------------------------------------------------------------
# delete
# ---------------------------------------------------------------------------


def test_a_delete_is_headed_by_the_event_and_marked_delete() -> None:
    tree = world(Log())
    text = dialog(tree, remove(tree), delete(tree))
    assert "  E8001  Census\n      x DELETE this event from the tree" in text
    assert "nothing else refers to it once the removals in this proposal are made" in flat(text)


def test_a_delete_of_an_unreferenced_event_says_nothing_refers_to_it() -> None:
    tree = world(Log())
    tree.events["H_E9"] = LinkEvent("H_E9", "E8009", citations=("H_C2",), notes=("H_N2",))
    tree.others.update(H_C2=LinkRecord("H_C2", "C8002"), H_N2=LinkRecord("H_N2", "N8002"))
    text = flat(dialog(tree, delete(tree, gramps_id="E8009")))
    assert "x DELETE this event from the tree nothing else refers to it" in text
    assert (
        "its citation C8002; note N8002 stay in the tree, and may become unreferenced "
        "(find_orphans shows them)" in text
    )


def test_a_delete_withholds_a_private_citation() -> None:
    tree = world(Log())
    tree.events["H_E9"] = LinkEvent("H_E9", "E8009", citations=("H_C2",))
    tree.others["H_C2"] = LinkRecord("H_C2", "C8002", private=True)
    text = flat(dialog(tree, delete(tree, gramps_id="E8009")))
    assert "citation " + accessor.WITHHELD_REFERENCE in text and "C8002" not in text


def test_the_footer_says_deleted_events_are_removed() -> None:
    tree = world(Log())
    text = flat(dialog(tree, remove(tree), delete(tree)))
    assert flat(document.EDITED_AND_DELETED_FOOTER) in text
    assert "Nothing already in your tree is modified." not in text


def test_the_footer_without_a_delete_is_the_edited_footer() -> None:
    tree = world(Log())
    text = flat(dialog(tree, remove(tree)))
    assert flat(document.EDITED_FOOTER) in text
    assert "DELETE" not in text


# ---------------------------------------------------------------------------
# The caller's preview: from the graph alone
# ---------------------------------------------------------------------------


def test_the_caller_preview_names_ids_and_no_looked_up_name() -> None:
    graph = document.parse(
        dict(
            edits=[
                share(),
                unbound(remove(world(Log()))),
                dict(id="d2", gramps_id="E8009", field="delete_event"),
            ]
        )
    )
    text = document.caller_preview(graph)
    assert "person  I8002  + event E8001 as Witness" in text
    assert "person  I8001  - event E8001" in text
    assert "event   E8009  x DELETE this event from the tree" in text
    assert "Larkwell" not in text and "Census" not in text
    assert document.summary(graph).endswith("3 edits")


def test_g4_2_a_removal_from_an_event_the_graph_deletes_says_it_is_deleted() -> None:
    """⛔ "is NOT deleted" above a DELETE of the same event would be false."""
    tree = world(Log())
    text = flat(dialog(tree, remove(tree), delete(tree)))
    assert "nobody will be on this event: it is DELETED" in text
    assert "NOT deleted" not in text


def test_r3_f2_a_note_link_does_not_read_as_a_private_participant() -> None:
    """A note's link is not on the event: the removal line says nobody is left."""
    tree = world(Log())
    tree.extra_backlinks["H_E1"] = [("Note", "H_N7")]
    text = flat(dialog(tree, remove(tree)))
    assert "nobody will be on this event" in text
    assert "a record marked private" not in text
