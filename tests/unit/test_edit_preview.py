"""C2 PR 1: what the owner reads, and what the agent is told (E4, E4a, E4b-d, BR-4, E11b).

⛔ **E4's first half is that a graph WITHOUT edits renders byte-identical to
today.** ``GOLDEN`` below was rendered by ``main``'s own ``document.py``
(608c312) over ``CORPUS``, and is compared here against the current renderer:
the dialog, the caller's preview and the summary, for every case. It is pinned
as text because CI's shallow checkout cannot import the base commit.

⚠️ Every name and ID is invented; fixtures are keyword arguments.
"""

from __future__ import annotations

from typing import Any

import pytest

from gramps_live_api.core import render_guard
from gramps_live_api.host import document


def node(local_id: str, **fields: Any) -> dict[str, Any]:
    return dict(id=local_id, **fields)


def _corpus() -> dict[str, tuple[dict[str, Any], document.Resolution | None]]:
    found = document.Resolved
    return {
        "created-household": (
            dict(
                people=[
                    node("p1", given="Quill", surname="Fernwick", gender="female"),
                    node("p2", given="Brannoc", surname="Fernwick", gender="male"),
                ],
                events=[
                    node(
                        "e1",
                        type="Census",
                        date="1901",
                        people=["p1", "p2"],
                        place="pl1",
                        description="occupation: weaver",
                    ),
                    node(
                        "e2",
                        type="Baptism",
                        date="12 Brumaire An VII",
                        people=["p2"],
                        role="Witness",
                    ),
                ],
                places=[node("pl1", title="Invented Hollow", type="village")],
                source=node("s1", title="Invented register", author="Nobody", pubinfo="folio"),
                citations=[node("c1", source="s1", page="7", attach_to=["e1", "p2"])],
                families=[node("f1", parents=["p2", "p1"], children=[])],
                notes=[
                    dict(text="A transcript line.\n\nA second paragraph.", attach_to=["e1"]),
                    dict(text="Typed research note.", type="research", attach_to=["p1"]),
                    dict(text="Attached to nothing."),
                ],
            ),
            document.Resolution(unparseable_dates=("e2",)),
        ),
        "attached-person-dropped-fields": (
            dict(
                people=[node("p1", gramps_id="I7001", given="Quillish", gender="female")],
                source=node("s1", gramps_id="S7001"),
                citations=[node("c1", source="s1", page="9", attach_to=["p1"])],
                events=[node("e1", type="Census", people=["p1"], date="1911")],
            ),
            document.Resolution(
                nodes=(
                    found(
                        "p1",
                        "I7001",
                        "person",
                        True,
                        "Fernwick, Quill  (b. 1880)",
                        prior_events=("Census 1901 at Invented Hollow",),
                    ),
                    found("s1", "S7001", "source", True, "Invented register -- Nobody"),
                ),
            ),
        ),
        "attached-family-children": (
            dict(
                people=[
                    node("p1", gramps_id="I7002"),
                    node("p2", given="Wren", surname="Fernwick"),
                ],
                families=[node("f1", gramps_id="F7001", parents=["p1"], children=["p1", "p2"])],
            ),
            document.Resolution(
                nodes=(
                    found("p1", "I7002", "person", True, "Fernwick, Brannoc"),
                    found(
                        "f1",
                        "F7001",
                        "family",
                        True,
                        "Fernwick, Brannoc + Fernwick, Quill",
                        children=("I7002",),
                    ),
                ),
            ),
        ),
        "attached-event-and-citation": (
            dict(
                events=[node("e1", gramps_id="E7001", date="1900", description="dropped")],
                citations=[node("c1", gramps_id="C7001", page="dropped page", attach_to=["e1"])],
                notes=[dict(text="On the event.", attach_to=["e1"])],
            ),
            document.Resolution(
                nodes=(
                    found("e1", "E7001", "event", True, "Census, 1901, Invented Hollow"),
                    found("c1", "C7001", "citation", True, "Invented register  p.7"),
                ),
            ),
        ),
        "places-inside-places": (
            dict(
                places=[
                    node("pl0", gramps_id="P7001"),
                    node("pl1", title="Invented Vale", type="county", parent="pl0"),
                    node("pl2", title="Invented Hamlet", parent="pl1"),
                ],
                people=[node("p1", given="Quill")],
                events=[node("e1", type="Birth", place="pl2", people=["p1"])],
            ),
            document.Resolution(nodes=(found("pl0", "P7001", "place", True, "Invented Shire"),)),
        ),
        "no-resolution": (
            dict(
                people=[node("p1", gramps_id="I7003"), node("p2", given="Ash")],
                citations=[node("c1", gramps_id="C7002", attach_to=["p2"])],
            ),
            None,
        ),
    }


GOLDEN: dict[str, tuple[tuple[str, ...], tuple[str, ...], str]] = {
    "created-household": (
        (
            "THIS IS WHAT WOULD BE WRITTEN TO YOUR TREE",
            ("=============================================================="),
            "",
            "CREATING NEW",
            "",
            "  Source  Invented register",
            "            author: Nobody",
            "            detail: folio",
            "",
            "  Person  Quill Fernwick   [female]",
            ("      + Census, 1901, at Invented Hollow -- occupation: weaver"),
            "          + Citation -> Invented register  p.7",
            "          + Note (transcript):",
            "              A transcript line.",
            "",
            "              A second paragraph.",
            "      + Note (research):",
            "          Typed research note.",
            "",
            "  Person  Brannoc Fernwick   [male]",
            ("      + Census, 1901, at Invented Hollow -- occupation: weaver"),
            ("      + Baptism, as Witness -- date as written: 12 Brumaire An VII"),
            "      + Citation -> Invented register  p.7",
            "",
            "  Place   Invented Hollow  [village]",
            "  Family  Brannoc Fernwick + Quill Fernwick",
            "",
            "ALSO WRITTEN",
            "",
            "  Note      (transcript, attached to nothing):",
            "      Attached to nothing.",
            "",
            ("--------------------------------------------------------------"),
            "",
            ("  The people under CREATING NEW are made fresh. Nothing is matched by name"),
            ("  -- if one of them is already in your tree, you get a second copy."),
            "",
            ("Nothing already in your tree is modified. Existing objects are only"),
            "added to.",
            "",
            "Write it writes all of the above, in ONE transaction.",
            "Cancel writes nothing at all.",
        ),
        (
            "CREATING NEW RECORDS",
            "  person  Quill Fernwick",
            "  person  Brannoc Fernwick",
            "  place   Invented Hollow  [village]",
            "  source  Invented register",
            "",
            (
                "  WARNING: the people above are created fresh. Nothing is ma"
                "tched by name. If any of them is already in the tree, use fi"
                "nd_people to get their Gramps ID and pass it as gramps_id in"
                "stead."
            ),
            "",
            "  2 events (created new)",
            "  1 citations (created new)",
            "      c1 -> event e1 (new), person p2 (new)",
            "  3 notes (always created new)",
            "  1 families (created new)",
        ),
        ("2 people, 2 events, 1 places, 1 families, 1 citations, 3 notes, 1 source"),
    ),
    "attached-person-dropped-fields": (
        (
            "THIS IS WHAT WOULD BE WRITTEN TO YOUR TREE",
            ("=============================================================="),
            "",
            "ATTACHING TO EXISTING",
            "",
            "  I7001  Fernwick, Quill  (b. 1880)",
            "        already has: Census 1901 at Invented Hollow",
            ("      (the document also gave given, gender -- NOT applied; nothing"),
            "      already in your tree is changed)",
            "      + Census, 1911",
            "      + Citation -> S7001  Invented register -- Nobody  p.9",
            "",
            "  S7001  Invented register -- Nobody",
            "",
            ("--------------------------------------------------------------"),
            "",
            ("Nothing already in your tree is modified. Existing objects are only"),
            "added to.",
            "",
            "Write it writes all of the above, in ONE transaction.",
            "Cancel writes nothing at all.",
        ),
        (
            "ATTACHING TO EXISTING RECORDS",
            "  person  I7001",
            "  source  S7001",
            "  (the dialog will show who these are, read from the tree)",
            "",
            "  1 events (created new)",
            "  1 citations (created new)",
            "      c1 -> person I7001",
        ),
        "1 people, 1 events, 1 citations, 1 source",
    ),
    "attached-family-children": (
        (
            "THIS IS WHAT WOULD BE WRITTEN TO YOUR TREE",
            ("=============================================================="),
            "",
            "ATTACHING TO EXISTING",
            "",
            "  I7002  Fernwick, Brannoc",
            "",
            "  F7001  Fernwick, Brannoc + Fernwick, Quill",
            "      + adding as children: Wren Fernwick",
            ("      + already in this family, so not added again: I7002  Fernwick,"),
            "      Brannoc",
            ("      (the document also gave parents -- NOT applied; nothing already in"),
            "      your tree is changed)",
            "",
            "CREATING NEW",
            "",
            "  Person  Wren Fernwick   [unknown]",
            "",
            "",
            ("--------------------------------------------------------------"),
            "",
            ("  The people under CREATING NEW are made fresh. Nothing is matched by name"),
            ("  -- if one of them is already in your tree, you get a second copy."),
            "",
            ("Nothing already in your tree is modified. Existing objects are only"),
            "added to.",
            "",
            "Write it writes all of the above, in ONE transaction.",
            "Cancel writes nothing at all.",
        ),
        (
            "ATTACHING TO EXISTING RECORDS",
            "  person  I7002",
            "  (the dialog will show who these are, read from the tree)",
            "",
            "CREATING NEW RECORDS",
            "  person  Wren Fernwick",
            "",
            (
                "  WARNING: the people above are created fresh. Nothing is ma"
                "tched by name. If any of them is already in the tree, use fi"
                "nd_people to get their Gramps ID and pass it as gramps_id in"
                "stead."
            ),
            "",
            (
                "  1 families (adding children to a family already in the tre"
                "e; its recorded parents are not changed)"
            ),
        ),
        "2 people, 1 families",
    ),
    "attached-event-and-citation": (
        (
            "THIS IS WHAT WOULD BE WRITTEN TO YOUR TREE",
            ("=============================================================="),
            "",
            "ATTACHING TO EXISTING",
            "",
            "  E7001  Census, 1901, Invented Hollow",
            ("      (the document also gave date, description -- NOT applied; nothing"),
            "      already in your tree is changed)",
            "      + Citation -> C7001  Invented register  p.7",
            "      + Note (transcript):",
            "          On the event.",
            "",
            "  C7001  Invented register  p.7",
            ("      (the document also gave page -- NOT applied; nothing already in"),
            "      your tree is changed)",
            "",
            ("--------------------------------------------------------------"),
            "",
            ("Nothing already in your tree is modified. Existing objects are only"),
            "added to.",
            "",
            "Write it writes all of the above, in ONE transaction.",
            "Cancel writes nothing at all.",
        ),
        (
            "ATTACHING TO EXISTING RECORDS",
            "  event   E7001",
            "  citation C7001",
            "  (the dialog will show who these are, read from the tree)",
            "",
            (
                "  1 events (attaching to an event already in the tree; its t"
                "ype, date and place are left exactly as they are)"
            ),
            "  1 notes (always created new)",
        ),
        "0 people, 1 events, 1 citations, 1 notes",
    ),
    "places-inside-places": (
        (
            "THIS IS WHAT WOULD BE WRITTEN TO YOUR TREE",
            ("=============================================================="),
            "",
            "ATTACHING TO EXISTING",
            "",
            "  P7001  Invented Shire",
            "",
            "CREATING NEW",
            "",
            "  Person  Quill   [unknown]",
            "      + Birth, at Invented Hamlet",
            "",
            ("  Place   Invented Vale  [county]  inside P7001  Invented Shire"),
            "  Place   Invented Hamlet  inside Invented Vale",
            "",
            ("--------------------------------------------------------------"),
            "",
            ("  The people under CREATING NEW are made fresh. Nothing is matched by name"),
            ("  -- if one of them is already in your tree, you get a second copy."),
            "",
            ("Nothing already in your tree is modified. Existing objects are only"),
            "added to.",
            "",
            "Write it writes all of the above, in ONE transaction.",
            "Cancel writes nothing at all.",
        ),
        (
            "ATTACHING TO EXISTING RECORDS",
            "  place   P7001",
            "  (the dialog will show who these are, read from the tree)",
            "",
            "CREATING NEW RECORDS",
            "  person  Quill",
            "  place   Invented Vale  [county]  inside P7001",
            "  place   Invented Hamlet  inside Invented Vale",
            "",
            (
                "  WARNING: the people above are created fresh. Nothing is ma"
                "tched by name. If any of them is already in the tree, use fi"
                "nd_people to get their Gramps ID and pass it as gramps_id in"
                "stead."
            ),
            "",
            "  1 events (created new)",
        ),
        "1 people, 1 events, 3 places",
    ),
    "no-resolution": (
        (
            "THIS IS WHAT WOULD BE WRITTEN TO YOUR TREE",
            ("=============================================================="),
            "",
            "CREATING NEW",
            "",
            "  Person  (no name given)   [unknown]",
            "",
            "  Person  Ash   [unknown]",
            "      + Citation -> C7002",
            "",
            "",
            ("--------------------------------------------------------------"),
            "",
            ("  The people under CREATING NEW are made fresh. Nothing is matched by name"),
            ("  -- if one of them is already in your tree, you get a second copy."),
            "",
            ("Nothing already in your tree is modified. Existing objects are only"),
            "added to.",
            "",
            "Write it writes all of the above, in ONE transaction.",
            "Cancel writes nothing at all.",
        ),
        (
            "ATTACHING TO EXISTING RECORDS",
            "  person  I7003",
            "  citation C7002",
            "  (the dialog will show who these are, read from the tree)",
            "",
            "CREATING NEW RECORDS",
            "  person  Ash",
            "",
            (
                "  WARNING: the people above are created fresh. Nothing is ma"
                "tched by name. If any of them is already in the tree, use fi"
                "nd_people to get their Gramps ID and pass it as gramps_id in"
                "stead."
            ),
        ),
        "2 people, 1 citations",
    ),
}


CORPUS = _corpus()


@pytest.mark.parametrize("case", sorted(CORPUS))
def test_e4_a_graph_without_edits_renders_byte_identical_to_main(case: str) -> None:
    graph, resolution = CORPUS[case]
    parsed = document.parse(graph)
    dialog, caller, summary = GOLDEN[case]
    assert document.preview(parsed, resolution) == "\n".join(dialog)
    assert document.caller_preview(parsed) == "\n".join(caller)
    assert document.summary(parsed) == summary


def test_e4_the_corpus_and_the_goldens_name_the_same_cases() -> None:
    assert set(CORPUS) == set(GOLDEN)


# ---------------------------------------------------------------------------
# With edits
# ---------------------------------------------------------------------------


def given_edit(**fields: Any) -> dict[str, Any]:
    edit: dict[str, Any] = dict(
        id="x1", gramps_id="I7001", field="given", was="Quill", now="Quillon"
    )
    edit.update(fields)
    return edit


def surname_edit(**fields: Any) -> dict[str, Any]:
    edit: dict[str, Any] = dict(
        id="x2", gramps_id="I7001", field="surname", was="", now="Fernwicke"
    )
    edit.update(fields)
    return edit


def add_edit(**fields: Any) -> dict[str, Any]:
    edit: dict[str, Any] = dict(
        id="x3",
        gramps_id="I7001",
        field="add_alternate_name",
        given="Quill",
        surname="Marrowby",
        type="Married Name",
    )
    edit.update(fields)
    return edit


def remove_edit(**fields: Any) -> dict[str, Any]:
    edit: dict[str, Any] = dict(
        id="x4",
        gramps_id="I7001",
        field="remove_alternate_name",
        given="Quill",
        surname="Oldwick",
        type="Also Known As",
        matched="a" * 64,
    )
    edit.update(fields)
    return edit


def date_edit(**fields: Any) -> dict[str, Any]:
    """C2 PR 2: an event's date."""
    edit: dict[str, Any] = dict(
        id="x5", gramps_id="E7001", field="date", was="1880", now="12 Mar 1880"
    )
    edit.update(fields)
    return edit


def place_edit(**fields: Any) -> dict[str, Any]:
    """C2 PR 2: an event's place, by place Gramps ID."""
    edit: dict[str, Any] = dict(id="x6", gramps_id="E7001", field="place", was="", now="P7001")
    edit.update(fields)
    return edit


def description_edit(**fields: Any) -> dict[str, Any]:
    """C2 PR 2: an event's description."""
    edit: dict[str, Any] = dict(
        id="x7", gramps_id="E7001", field="description", was="", now="occupation: weaver"
    )
    edit.update(fields)
    return edit


def prepend_edit(**fields: Any) -> dict[str, Any]:
    """C2 PR 2: text put at the top of a note (N1)."""
    edit: dict[str, Any] = dict(
        id="x8", gramps_id="N7001", field="prepend", was="b" * 64, now="SUPERSEDED: see below."
    )
    edit.update(fields)
    return edit


EXAMPLE_EDIT = dict(
    given=given_edit,
    surname=surname_edit,
    add_alternate_name=add_edit,
    remove_alternate_name=remove_edit,
    date=date_edit,
    place=place_edit,
    description=description_edit,
    prepend=prepend_edit,
)
"""One example edit per declared field. ⛔ A field declared without an example
fails ``test_e4a_every_declared_field_renders_a_line``, so a field added later
cannot ship without its dialog line."""


def resolution_for(*edits: dict[str, Any], **states: document.EditState) -> document.Resolution:
    nodes = tuple(
        document.Resolved(
            e["id"], e["gramps_id"], "person", True, "Fernwick, Quill  (b. 1880)", purpose="edit"
        )
        for e in edits
    )
    return document.Resolution(nodes=nodes, edits=tuple(states.values()))


def state(edit: dict[str, Any], **fields: Any) -> document.EditState:
    return document.EditState(edit["id"], edit["gramps_id"], edit["field"], **fields)


def render(
    *edits: dict[str, Any], states: tuple[document.EditState, ...] = (), **groups: Any
) -> str:
    parsed = document.parse(dict(edits=list(edits), **groups), bound=True)
    resolution = resolution_for(*edits, **{s.local_id: s for s in states})
    return document.preview(parsed, resolution)


@pytest.mark.parametrize("field_name", list(document.EDIT_FIELDS))
def test_e4a_every_declared_field_renders_a_line(field_name: str) -> None:
    """⛔ Iterates the declaration, so a new field without a dialog line fails here."""
    assert field_name in EXAMPLE_EDIT, f"no example edit for the declared field {field_name!r}"
    edit = EXAMPLE_EDIT[field_name]()
    text = render(edit, states=(state(edit, before="Quill Oldwick"),))
    lines = text.splitlines()
    if field_name in document.SCALAR_EDIT_FIELDS:
        label = document.EDIT_LABELS[field_name]
        assert any(line.strip().startswith(f"{label}: ") and " -> " in line for line in lines), text
    elif field_name == document.ADD_NAME:
        assert any(line.strip().startswith("+ alternate name (") for line in lines), text
    else:
        assert any(line.strip().startswith("- alternate name (") for line in lines), text


def test_e4_the_before_value_is_the_TREES_never_the_graphs_was() -> None:
    edit = given_edit(was="Quillagent", now="Quillon")
    text = render(edit, states=(state(edit, before="Quilltree"),))
    assert "given name: Quilltree -> Quillon" in text
    assert "Quillagent" not in text


def test_e4_an_empty_before_renders_as_empty() -> None:
    edit = surname_edit()
    text = render(edit, states=(state(edit, before=""),))
    assert "surname: (empty) -> Fernwicke" in text


def test_e4_the_section_is_first_and_headed_by_the_record_from_the_tree() -> None:
    edit = given_edit()
    text = render(edit, states=(state(edit, before="Quill"),))
    lines = text.splitlines()
    assert lines[3] == document.EDITING_HEADING
    assert "  I7001  Fernwick, Quill  (b. 1880)" in lines


def test_e4_a_graph_with_edits_drops_both_false_sentences() -> None:
    edit = given_edit()
    text = render(
        edit,
        states=(state(edit, before="Quill"),),
        people=[node("p1", gramps_id="I7002", given="Dropped")],
        source=node("s1", title="Invented register"),
        citations=[node("c1", source="s1", attach_to=["p1"])],
    )
    assert "Nothing already in your tree is modified." not in text
    assert "nothing already in your tree is changed" not in text
    assert document.EDITED_FOOTER.split(";")[0] in text.replace("\n", " ")


def test_br4_the_dropped_field_sentence_in_a_MIXED_write_says_what_is_true() -> None:
    """BR-4: a proposal that edits, creates and attaches at once."""
    edit = given_edit()
    parsed = document.parse(
        dict(
            edits=[edit],
            people=[node("p1", gramps_id="I7002", given="Dropped"), node("p2", given="Wren")],
            source=node("s1", title="Invented register"),
            citations=[node("c1", source="s1", attach_to=["p1", "p2"])],
        ),
        bound=True,
    )
    resolution = document.Resolution(
        nodes=(
            document.Resolved("x1", "I7001", "person", True, "Fernwick, Quill", purpose="edit"),
            document.Resolved("p1", "I7002", "person", True, "Fernwick, Brannoc"),
        ),
        edits=(state(edit, before="Quill"),),
    )
    text = " ".join(line.strip() for line in document.preview(parsed, resolution).splitlines())
    assert "(the document also gave given -- NOT applied;" in text
    assert "only the fields named under EDITING EXISTING change" in text
    assert "the creations and attachments shown here still go ahead" in text
    assert "only the changes under EDITING EXISTING are made" not in text
    assert "CREATING NEW" in text and "ATTACHING TO EXISTING" in text


def test_br4_control_without_edits_the_sentence_is_the_old_one() -> None:
    graph, resolution = CORPUS["attached-person-dropped-fields"]
    text = " ".join(
        line.strip() for line in document.preview(document.parse(graph), resolution).splitlines()
    )
    assert "NOT applied; nothing already in your tree is changed)" in text


def test_an_edit_target_is_not_listed_as_attaching() -> None:
    edit = given_edit()
    text = render(edit, states=(state(edit, before="Quill"),))
    assert "ATTACHING TO EXISTING" not in text


def test_e4d_a_citation_on_an_added_name_renders_under_it_and_once() -> None:
    edit = add_edit()
    text = render(
        edit,
        states=(state(edit),),
        source=node("s1", title="Invented register"),
        citations=[node("c1", source="s1", page="4", attach_to=["x3"])],
    )
    lines = text.splitlines()
    plus = lines.index("      + alternate name (Married Name): Quill Marrowby")
    assert lines[plus + 1].strip() == "+ Citation -> Invented register  p.4"
    assert "ALSO WRITTEN" not in text
    assert text.count("Citation ->") == 1


def test_e11b_a_removal_names_its_references_and_withholds_private_ones() -> None:
    edit = remove_edit()
    text = render(
        edit,
        states=(
            state(
                edit,
                before="Quill Oldwick (suffix Jr)",
                references=(
                    "citation C7001",
                    "citation (withheld: marked private)",
                    "note (withheld: marked private)",
                ),
            ),
        ),
    )
    flat = " ".join(line.strip() for line in text.splitlines())
    assert "- alternate name (Also Known As): Quill Oldwick (suffix Jr)" in flat
    assert (
        "its citations C7001, (withheld: marked private); note (withheld: marked private) "
        "stay in the tree; this name no longer refers to them"
    ) in flat


def test_e11b_end_to_end_no_private_id_reaches_the_dialog_or_the_journal(tmp_path: Any) -> None:
    """The accessor's withheld marker, through the renderer, into ``approved_preview``."""
    from gramps_live_api.host import accessor
    from tests.fixtures.edits import FakeName, FakePerson, FakeRecord, FakeTree
    from tests.fixtures.host import FakeDbState

    name = FakeName("Quill", ("Oldwick",), "Also Known As", citations=("H_C1",), notes=("H_N1",))
    tree = FakeTree(FakePerson("H_P1", "I7001", FakeName("Quill", ("Fernwick",)), (name,)))
    tree.add_citation_record(FakeRecord("H_C1", "C7999", private=True))
    tree.add_note_record(FakeRecord("H_N1", "N7999", private=True))
    graph = dict(edits=[remove_edit(matched=accessor._name_digest(name))])
    accessor.bind(FakeDbState(db=tree))
    try:
        resolution = accessor.resolve_nodes(graph, bound=True)
    finally:
        accessor.forget()
    parsed = document.parse(graph, bound=True)
    dialog = document.preview(parsed, resolution)
    journal = document.journal_record(
        parsed, {}, {}, tree_dir=str(tmp_path), written_utc="", approved_preview=dialog
    )
    for private_id in ("C7999", "N7999", "H_C1", "H_N1"):
        assert private_id not in dialog
        assert private_id not in journal["approved_preview"]
    assert "(withheld: marked private)" in dialog


def test_render_guard_covers_a_new_line() -> None:
    """A control character W does not refuse still never reaches the dialog."""
    edit = given_edit(now="Quill\x07on")
    with pytest.raises(render_guard.UnrenderableTextError):
        render(edit, states=(state(edit, before="Quill"),))


# ---------------------------------------------------------------------------
# The caller's preview and the summary
# ---------------------------------------------------------------------------


def test_the_caller_preview_lists_each_edit_from_the_graph_alone() -> None:
    parsed = document.parse(
        dict(edits=[given_edit(), add_edit(), remove_edit(matched="a" * 64)]), bound=True
    )
    text = document.caller_preview(parsed)
    assert text.splitlines()[:4] == [
        "EDITING EXISTING RECORDS",
        "  person  I7001  given name: Quill -> Quillon",
        "  person  I7001  + alternate name (Married Name): Quill Marrowby",
        "  person  I7001  - alternate name (Also Known As): Quill Oldwick",
    ]
    assert "Fernwick" not in text


def test_the_summary_counts_edits() -> None:
    parsed = document.parse(dict(edits=[given_edit(), add_edit()]))
    assert document.summary(parsed) == "0 people, 2 edits"


# ---------------------------------------------------------------------------
# The journal (E5's shape)
# ---------------------------------------------------------------------------


def test_e5_the_journal_carries_edited_existing_and_edits_only_when_given(tmp_path: Any) -> None:
    parsed = document.parse(dict(edits=[given_edit()]))
    plain = document.journal_record(
        parsed, {}, {}, tree_dir=str(tmp_path), written_utc="", approved_preview=""
    )
    assert "edited_existing" not in plain and "edits" not in plain
    entry = dict(
        id="x1",
        gramps_id="I7001",
        field="given",
        before="Quill",
        after="Quillon",
        restore=dict(before="Quill"),
    )
    edited = document.journal_record(
        parsed,
        {},
        {},
        tree_dir=str(tmp_path),
        written_utc="",
        approved_preview="",
        edited={"people": ["I7001"]},
        edits=[entry],
    )
    assert edited["edited_existing"] == {"people": ["I7001"]}
    assert edited["edits"] == [entry]


def test_summarise_edited() -> None:
    assert document.summarise_edited({"people": ["I7001", "I7002"]}) == "edited 2 people"
    assert document.summarise_edited({}) == ""
