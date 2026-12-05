"""G4 PR 2 (M6): the dialog and the caller's preview for ``remove_child`` and ``child_relation``.

⭐ **The dialog renders from the REAL accessor's resolution**, over the fakes in
``tests/fixtures/link_edits.py``, so every line asserted here is what the owner
would read. ⛔ A private ``ChildRef`` -- its relations, its citations -- never
appears; a private citation on the bound link is the withheld marker.

⚠️ Every name and ID is invented; fixtures are keyword arguments.
"""

from __future__ import annotations

from gramps_live_api.host import accessor, document
from tests.fixtures.edits import Log
from tests.fixtures.link_edits import LinkChildRef, LinkRecord
from tests.unit.test_child_link_writer import child_ref, kin, relate, unchild
from tests.unit.test_link_preview import dialog, flat


def test_a_removal_names_the_child_its_relations_and_both_records_staying() -> None:
    text = flat(dialog(kin(Log()), unchild(kin(Log()))))
    assert "- child: I8002 Larkwell, Ashwen (father: Birth, mother: Birth)" in text
    assert "and F8001 is removed from I8002's parent families" in text
    assert "the person and the family both stay in the tree" in text
    assert "the link's own citation C8001 go with it" in text


def test_a_removal_withholds_a_private_citation_on_the_link() -> None:
    tree = kin(Log())
    tree.others["H_C2"] = LinkRecord("H_C2", "C8002", private=True)
    child_ref(tree, "F8001", 1).citation_list.append("H_C2")
    text = flat(dialog(tree, unchild(tree)))
    assert "C8002" not in text
    assert "citations C8001, " + accessor.WITHHELD_REFERENCE in text


def test_a_relation_change_shows_the_trees_before_and_the_new_type() -> None:
    tree = kin(Log())
    text = flat(dialog(tree, relate(tree)))
    assert "child I8002 Larkwell, Ashwen: father relation: Birth -> Adopted" in text


def test_none_is_shown_as_none_both_ways() -> None:
    tree = kin(Log())
    to_none = flat(dialog(tree, relate(tree, side="mother", now="")))
    assert "mother relation: Birth -> None" in to_none
    from_none = flat(
        dialog(tree, relate(tree, gramps_id="F8002", side="mother", was="", now="Foster"))
    )
    assert "mother relation: None -> Foster" in from_none


def test_both_sides_on_one_link_render_two_lines_under_one_family() -> None:
    tree = kin(Log())
    text = flat(dialog(tree, relate(tree), relate(tree, id="k2", side="mother", now="Foster")))
    assert "father relation: Birth -> Adopted" in text
    assert "mother relation: Birth -> Foster" in text
    assert text.count("F8001") == 1


def test_a_private_link_beside_the_bound_one_never_appears() -> None:
    """r1 finding 2: a private ChildRef's relation and citations are never read into the dialog."""
    tree = kin(Log())
    hidden = LinkChildRef("H_P3", "custom:Wardship", "Foster", private=True, citations=("H_C9",))
    tree.families["H_F1"].child_ref_list.append(hidden)
    tree.others["H_C9"] = LinkRecord("H_C9", "C8009")
    for edits in ([unchild(tree)], [relate(tree)]):
        text = dialog(tree, *edits)
        assert "Wardship" not in text and "C8009" not in text


def test_a_child_link_graph_keeps_the_edited_footer() -> None:
    tree = kin(Log())
    text = flat(dialog(tree, unchild(tree)))
    assert flat(document.EDITED_FOOTER) in text
    assert "DELETE" not in text


def test_the_caller_preview_names_both_child_edits_from_the_graph() -> None:
    tree = kin(Log())
    graph = document.parse(
        dict(
            edits=[
                unchild(tree, matched="0" * 64),
                relate(tree, child="I8004", was="Stepchild", matched="0" * 64),
            ]
        ),
        bound=True,
    )
    text = flat(document.caller_preview(graph))
    assert (
        "- child I8002 (this family's link to the child is removed; both stay in the tree)" in text
    )
    assert "child I8004: father relation: Stepchild -> Adopted" in text
