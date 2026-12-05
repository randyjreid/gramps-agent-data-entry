"""G4 PR 3: the dialog and the caller's preview for citation edits (C-5).

⭐ **The dialog renders from the REAL accessor's resolution**, over the fakes in
``tests/fixtures/citation_edits.py``, so every line asserted here is what the
owner would read. ⛔ A private record is never named; the withheld marker is
asserted instead.

⚠️ Every name and ID is invented; fixtures are keyword arguments.
"""

from __future__ import annotations

from typing import Any

import pytest

from gramps_live_api.host import accessor, document
from tests.fixtures.citation_edits import CitationTree, TreeSource, citation_world
from tests.unit.test_citation_resolution import bound, resolve
from tests.unit.test_citation_shape import delcite, uncite


def dialog(tree: CitationTree, *edits: dict[str, Any], **groups: Any) -> str:
    """The dialog for a STORED graph: bound, as the plugin renders it."""
    stored = [bound(tree, edit) for edit in edits]
    resolution = resolve(tree, *stored, bound=True, **groups)
    assert resolution.refusal() is None, resolution.refusal()
    graph = dict(edits=stored, **groups)
    return document.preview(document.parse(graph, bound=True), resolution)


def flat(text: str) -> str:
    return " ".join(text.split())


def unused(tree: CitationTree) -> CitationTree:
    """C9002 cited by F9001 only, in its own list."""
    tree.people["H_P1"].citation_list[:] = []
    return tree


# ---------------------------------------------------------------------------
# The E4a twin: every declared citation field renders a line
# ---------------------------------------------------------------------------

_LINE_OF = {
    "remove_citation": "- no longer cited directly by: family F9001",
    "delete_citation": "x DELETE this citation from the tree",
}


@pytest.mark.parametrize("field_name", list(document.CITATION_FIELDS))
def test_every_declared_citation_field_renders_a_line(field_name: str) -> None:
    """⛔ A field added to ``CITATION_FIELDS`` later cannot ship without a dialog line."""
    assert field_name in _LINE_OF, f"no expected line for {field_name}: add one here"
    tree = unused(citation_world())
    edits = {
        "remove_citation": [uncite()],
        "delete_citation": [uncite(), delcite()],
    }[field_name]
    assert _LINE_OF[field_name] in dialog(tree, *edits)


# ---------------------------------------------------------------------------
# The lines
# ---------------------------------------------------------------------------


def test_the_heading_is_the_citation_as_the_tree_holds_it() -> None:
    text = dialog(unused(citation_world()), uncite())
    assert "  C9002  Larkspur parish register  p.folio 3" in text.splitlines()


def test_a_removal_alone_says_the_citation_stays() -> None:
    text = flat(dialog(unused(citation_world()), uncite()))
    assert "- no longer cited directly by: family F9001" in text
    assert "the citation stays in the tree; if nothing else cites it, find_orphans shows it" in text
    assert "DELETED" not in text


def test_a_removal_with_the_delete_says_deleted_not_stays() -> None:
    text = flat(dialog(unused(citation_world()), uncite(), delcite()))
    assert "it is DELETED, as shown under it in this section" in text
    assert "the citation stays in the tree" not in text


def test_the_holder_is_named_as_the_tree_shows_it() -> None:
    tree = citation_world()
    tree.places["H_PL1"].citation_list[:] = ["H_C3"]
    text = flat(dialog(tree, uncite(gramps_id="C9003", **{"from": "P9001"}, from_kind="place")))
    assert "- no longer cited directly by: place P9001 Ashenmoor" in text


def test_a_delete_after_removals_says_so_and_lists_what_stays() -> None:
    text = flat(dialog(unused(citation_world()), uncite(), delcite()))
    assert "nothing else cites it once the removals in this proposal are made" in text
    assert "its source S9001; note N9001; media O9001 stay in the tree" in text
    assert "find_orphans shows its source and notes if they are left unreferenced" in text


def test_a_delete_of_an_unused_citation_says_nothing_else_cites_it() -> None:
    tree = unused(citation_world())
    tree.families["H_F1"].citation_list[:] = []
    text = flat(dialog(tree, delcite()))
    assert "x DELETE this citation from the tree nothing else cites it its" in text
    assert "once the removals" not in text


def test_a_delete_withholds_a_private_source_and_note() -> None:
    tree = unused(citation_world())
    tree.others["H_S1"] = TreeSource("H_S1", "S9001", "Hidden register", private=True)
    tree.others["H_N1"].private = True
    text = flat(dialog(tree, uncite(), delcite()))
    withheld = accessor.WITHHELD_REFERENCE
    assert f"its source {withheld}; note {withheld}; media O9001 stay in the tree" in text
    assert "S9001" not in text and "N9001" not in text and "Hidden register" not in text


def test_the_footer_widens_events_to_events_and_citations() -> None:
    text = flat(dialog(unused(citation_world()), uncite(), delcite()))
    assert flat(document.EDITED_AND_DELETED_CITATIONS_FOOTER) in text
    assert flat(document.EDITED_AND_DELETED_FOOTER) not in text


def test_the_footer_after_a_removal_alone_is_the_edited_footer() -> None:
    text = flat(dialog(unused(citation_world()), uncite()))
    assert flat(document.EDITED_FOOTER) in text


def test_the_footers_differ_only_by_the_widened_words() -> None:
    assert (
        document.EDITED_AND_DELETED_CITATIONS_FOOTER.replace("events and citations", "events")
        == document.EDITED_AND_DELETED_FOOTER
    )


def test_the_merge_shows_the_kept_citation_under_attaching() -> None:
    tree = unused(citation_world())
    text = dialog(
        tree,
        uncite(),
        delcite(),
        families=[dict(id="f", gramps_id="F9001")],
        citations=[dict(id="c", gramps_id="C9001", attach_to=["f"])],
    )
    editing, attaching = text.split("ATTACHING TO EXISTING")
    assert "C9002" in editing and "x DELETE this citation" in editing
    assert "F9001" in attaching and "C9001" in attaching
    assert "C9001" not in editing


# ---------------------------------------------------------------------------
# The caller's preview: from the graph alone
# ---------------------------------------------------------------------------


def test_the_caller_preview_names_ids_and_looks_nothing_up() -> None:
    text = document.caller_preview(document.parse(dict(edits=[uncite(), delcite()])))
    assert (
        "  citation C9002  - cited by family F9001 (that record's own reference to this "
        "citation is removed)"
    ) in text
    assert (
        "  citation C9002  x DELETE this citation from the tree (refused if anything still "
        "cites it)"
    ) in text
    assert "Larkspur" not in text


# ---------------------------------------------------------------------------
# Codex r1 finding 1: the dialog's #328 fact is net of this proposal's removals
# ---------------------------------------------------------------------------


def _attaching(text: str) -> str:
    return text.split("ATTACHING TO EXISTING")[1]


def test_f1_the_fact_is_absent_when_the_duplicate_is_removed_from_the_record() -> None:
    from tests.unit.test_citation_resolution import REPLACEMENT

    text = dialog(unused(citation_world()), uncite(), delcite(), **REPLACEMENT)
    assert "already cites S9001" not in _attaching(text)


def test_f1_the_fact_names_only_the_citation_the_record_keeps() -> None:
    from tests.unit.test_citation_resolution import REPLACEMENT

    tree = unused(citation_world())
    tree.families["H_F1"].citation_list.append("H_C1")
    text = flat(_attaching(dialog(tree, uncite(), delcite(), **REPLACEMENT)))
    assert "already cites S9001 through: C9001" in text and "C9002" not in text
