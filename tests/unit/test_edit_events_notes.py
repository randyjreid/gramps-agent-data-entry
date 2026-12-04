"""C2 PR 2: editing an existing event's date, place and description, and a note (N1).

Criteria carried here, each named in its test: E1 and W (parse), E2 (only the
named field changes), E3 (stale at every point), E4a/E4b (dialog and caller
lines), E5 (exact undo by both journal halves), E8 (tree forms, one edit per
field), E9 (participants and the stored date), E10 (privacy), E12/E13 (prepend),
BR-1 (a place is written by HANDLE), the r3 build note (note whitespace), the
date rule (fails closed), and "no tree value in a stored refusal".

⭐ **The REAL accessor, writer and plugin**, over fakes shaped by the PR 2 probe
on Gramps 6.0.8 (``tests/fixtures/record_edits.py``).

⚠️ Every name and ID is invented; fixtures are keyword arguments.
"""

from __future__ import annotations

import copy
import hashlib
import json
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from gramps_live_api.core import render_guard
from gramps_live_api.host import accessor, backup, document, outcomes
from tests.fixtures.edits import DbState, FakeName, FakePerson, Log, writer_module
from tests.fixtures.host import FakeDbState, running_host
from tests.fixtures.record_edits import (
    FakeEvent,
    FakeEventRef,
    FakeNote,
    FakePlace,
    FakeTag,
    Participant,
    RecordTree,
    install_record_gramps,
    state_of,
    state_to_date,
    state_to_styled,
)
from tests.unit.test_edit_approval import _Dialog, _Host, _journals, _status
from tests.unit.test_edit_resolution import _post_resolve
from tests.unit.test_host_plugin import load_the_plugin

WRITER = writer_module("a_writer_for_event_and_note_edits")

NOTE_TEXT = "Recorded at the invented register, folio 4."


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def date_edit(**fields: Any) -> dict[str, Any]:
    edit: dict[str, Any] = dict(
        id="x5", gramps_id="E7001", field="date", was="1880-00-00", now="12 Mar 1880"
    )
    edit.update(fields)
    return edit


def place_edit(**fields: Any) -> dict[str, Any]:
    edit: dict[str, Any] = dict(id="x6", gramps_id="E7001", field="place", was="P7001", now="P7002")
    edit.update(fields)
    return edit


def description_edit(**fields: Any) -> dict[str, Any]:
    edit: dict[str, Any] = dict(
        id="x7", gramps_id="E7001", field="description", was="", now="occupation: weaver"
    )
    edit.update(fields)
    return edit


def prepend_edit(**fields: Any) -> dict[str, Any]:
    edit: dict[str, Any] = dict(
        id="x8",
        gramps_id="N7001",
        field="prepend",
        was=digest(NOTE_TEXT),
        now="SUPERSEDED: see N7002.",
    )
    edit.update(fields)
    return edit


def event(log: Log | None = None, **fields: Any) -> FakeEvent:
    made: dict[str, Any] = dict(date="1880-00-00", place="H_PL1", description="")
    made.update(fields)
    return FakeEvent("H_E1", "E7001", log=log or Log(), **made)


def places() -> tuple[FakePlace, FakePlace]:
    return FakePlace("H_PL1", "P7001", "Invented Hollow"), FakePlace(
        "H_PL2", "P7002", "Invented Weir"
    )


def note(log: Log | None = None, **fields: Any) -> FakeNote:
    return FakeNote("H_N1", "N7001", fields.pop("text", NOTE_TEXT), log=log or Log(), **fields)


def wren(*refs: FakeEventRef, private: bool = False) -> Participant:
    return Participant("H_P2", "I7002", "Wren", *refs, private=private)


def a_tree(log: Log | None = None, *extra: Any, **event_fields: Any) -> RecordTree:
    log = log or Log()
    return RecordTree(event(log, **event_fields), *places(), note(log), *extra, log=log)


def resolve(tree: RecordTree, *edits: dict[str, Any]) -> document.Resolution:
    accessor.forget()
    accessor.bind(FakeDbState(db=tree))
    try:
        return accessor.resolve_nodes(dict(edits=list(edits)))
    finally:
        accessor.forget()


def refused(body: dict[str, Any]) -> str:
    with pytest.raises(document.GraphInvalid) as caught:
        document.parse(body)
    return str(caught.value)


# ---------------------------------------------------------------------------
# E1 and W: the declaration and the parse rules
# ---------------------------------------------------------------------------


def test_e1_the_new_fields_are_declared_with_their_kinds() -> None:
    assert {f: document.EDIT_FIELDS[f] for f in ("date", "place", "description", "prepend")} == (
        dict(date="event", place="event", description="event", prepend="note")
    )
    targets = document.edit_targets(document.parse(dict(edits=[date_edit(), prepend_edit()])))
    assert [(t.gramps_id, t.kind) for t in targets] == [("E7001", "event"), ("N7001", "note")]


def test_e12_a_prepend_may_hold_line_breaks_between_lines() -> None:
    parsed = document.parse(dict(edits=[prepend_edit(now="SUPERSEDED.\n\nSee N7002.")]))
    assert parsed.edits[0]["now"] == "SUPERSEDED.\n\nSee N7002."


def test_a_prepend_equal_to_its_was_is_still_a_change() -> None:
    """Build note (review r2 finding 5): ``was`` is a digest, so any ``now`` changes."""
    document.parse(dict(edits=[prepend_edit(now=digest(NOTE_TEXT))]))


@pytest.mark.parametrize(
    ("now", "words"),
    [
        ("\nSUPERSEDED.", "line break"),
        ("SUPERSEDED.\n", "line break"),
        ("SUPERSEDED.  See below.", "two spaces"),
        ("SUPERSEDED.\tSee below.", "'\\t'"),
        ("SUPERSEDED. \nSee below.", "space"),
        ("SUPERSEDED.\r\nSee below.", "'\\r'"),
    ],
)
def test_w_each_prepend_whitespace_refusal(now: str, words: str) -> None:
    message = refused(dict(edits=[prepend_edit(now=now)]))
    assert "'x8'" in message and words in message


@pytest.mark.parametrize("make", [date_edit, place_edit, description_edit])
@pytest.mark.parametrize("now", ["two  spaces", "a\nbreak", " lead", "tab\there"])
def test_w_an_event_field_obeys_rule_w(make: Any, now: str) -> None:
    edit = make(now=now)
    assert edit["id"] in refused(dict(edits=[edit]))


@pytest.mark.parametrize("make", [date_edit, place_edit, description_edit])
def test_e1_an_event_edit_that_changes_nothing_is_refused(make: Any) -> None:
    edit = make()
    message = refused(dict(edits=[make(now=edit["was"] or "x", was=edit["was"] or "x")]))
    assert "would not change" in message


@pytest.mark.parametrize("make", [date_edit, place_edit, description_edit, prepend_edit])
def test_e1_an_empty_now_is_refused(make: Any) -> None:
    message = refused(dict(edits=[make(now="")]))
    assert "'now' must hold the new value" in message


@pytest.mark.parametrize("make", [date_edit, place_edit, description_edit, prepend_edit])
def test_e8_one_edit_per_field_per_record(make: Any) -> None:
    message = refused(dict(edits=[make(), make(id="y1")]))
    assert "One edit per field per record" in message


def test_e8_different_fields_on_one_event_are_allowed() -> None:
    document.parse(dict(edits=[date_edit(), place_edit(), description_edit()]))


@pytest.mark.parametrize("make", [date_edit, prepend_edit])
def test_e1_a_note_or_citation_cannot_attach_to_an_event_or_note_edit(make: Any) -> None:
    edit = make()
    with pytest.raises(document.GraphInvalid):
        document.parse(dict(edits=[edit], notes=[dict(text="n", attach_to=[edit["id"]])]))
    with pytest.raises(document.GraphInvalid):
        document.parse(
            dict(
                edits=[edit],
                source=dict(id="s1", title="Invented register"),
                citations=[dict(id="c1", source="s1", attach_to=[edit["id"]])],
            )
        )


@pytest.mark.parametrize("key", ["was", "now", "gramps_id"])
def test_e1_a_missing_key_is_refused_for_a_prepend(key: str) -> None:
    edit = prepend_edit()
    del edit[key]
    message = refused(dict(edits=[edit]))
    assert "'x8'" in message and repr(key) in message


# ---------------------------------------------------------------------------
# E8: compared in the tree forms read_record shows; the comparators agree
# ---------------------------------------------------------------------------


def _read(tree: RecordTree, gramps_id: str) -> Any:
    accessor.forget()
    accessor.bind(FakeDbState(db=tree))
    try:
        return accessor.read_record(gramps_id)
    finally:
        accessor.forget()


def test_e8_a_was_copied_from_read_record_matches_for_every_field() -> None:
    """The agent copies read_record's date, place_id, description and text_sha256."""
    tree = a_tree(description="occupation: carter")
    shown = _read(tree, "E7001").detail
    text_sha256 = _read(tree, "N7001").detail["text_sha256"]
    resolution = resolve(
        tree,
        date_edit(was=shown["date"]),
        place_edit(was=shown["place_id"]),
        description_edit(was=shown["description"]),
        prepend_edit(was=text_sha256),
    )
    assert resolution.unappliable == (), resolution.unappliable


def test_e8_an_empty_date_and_no_place_are_compared_as_empty() -> None:
    tree = a_tree(date="", place="")
    resolution = resolve(tree, date_edit(was=""), place_edit(was=""))
    assert resolution.unappliable == ()


def test_read_record_gives_a_note_its_text_sha256() -> None:
    record = _read(a_tree(), "N7001")
    assert record.detail == dict(text_sha256=digest(NOTE_TEXT))
    assert record.display == NOTE_TEXT


@pytest.mark.parametrize(
    ("date", "description", "place"),
    [("1880-03-12", "occupation: carter", "H_PL1"), ("", "", "")],
)
def test_the_accessor_and_writer_comparators_agree(date: str, description: str, place: str) -> None:
    tree = a_tree(date=date, description=description, place=place)
    one = tree.get_event_from_gramps_id("E7001")
    assert accessor._event_date(one) == WRITER._date_of(one)
    assert accessor._event_description(one) == WRITER._description_of(one)
    held = accessor._event_detail(tree, one)["place_id"]
    assert held == WRITER._place_id_of(tree, one)[1]
    page = tree.get_note_from_gramps_id("N7001")
    assert accessor._note_digest(page) == WRITER._note_digest(page) == digest(NOTE_TEXT)


# ---------------------------------------------------------------------------
# E3 at proposal: stale, with no value in what is stored (#303 for the agent)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("make", "was", "current"),
    [
        (date_edit, "1881-00-00", "1880-00-00"),
        (place_edit, "P7002", "P7001"),
        (description_edit, "occupation: smith", ""),
    ],
)
def test_e3_a_stale_event_edit_is_unappliable_with_no_value_stored(
    make: Any, was: str, current: str
) -> None:
    edit = make(was=was, now="1890" if make is date_edit else "P7001x")
    if make is description_edit:
        edit["now"] = "occupation: tanner"
    resolution = resolve(a_tree(), edit)
    ((local, problem),) = resolution.unappliable
    assert local == edit["id"] and edit["field"] in problem and "E7001" in problem
    assert was not in problem and (not current or current not in problem)
    ((_, for_agent),) = resolution.unappliable_for_agent
    assert f"the tree holds {current!r}" in for_agent


def test_e3_a_stale_note_names_its_current_digest_never_its_text() -> None:
    resolution = resolve(a_tree(), prepend_edit(was="c" * 64))
    ((_, problem),) = resolution.unappliable
    ((_, for_agent),) = resolution.unappliable_for_agent
    assert "N7001" in problem and "prepend" in problem
    assert NOTE_TEXT not in problem and NOTE_TEXT not in for_agent
    assert digest(NOTE_TEXT) in for_agent and digest(NOTE_TEXT) not in problem


# ---------------------------------------------------------------------------
# E10: private records refused by name; a private participant never named
# ---------------------------------------------------------------------------


def test_e10_a_private_event_target_is_refused_by_name() -> None:
    tree = RecordTree(FakeEvent("H_E1", "E7001", private=True), *places())
    refusal = resolve(tree, description_edit()).refusal() or ""
    assert "E7001 (event)" in refusal and "private" in refusal


def test_e10_a_private_note_target_is_refused_by_name() -> None:
    tree = RecordTree(note(private=True))
    refusal = resolve(tree, prepend_edit()).refusal() or ""
    assert "N7001 (note)" in refusal and "private" in refusal


def _hidden_current_place(log: Log | None = None) -> RecordTree:
    log = log or Log()
    return RecordTree(
        event(log), FakePlace("H_PL1", "P7001", "Hidden", private=True), places()[1], log=log
    )


def _reveals_nothing(text: str) -> None:
    """⛔ Owner's ruling, 4 Dec 2026: no privacy wording and no place ID or name."""
    lowered = text.lower()
    for word in ("private", "privacy", "withheld", "hidden", "linked", "p7001", "h_pl1"):
        assert word not in lowered, f"{word!r} in {text!r}"


@pytest.mark.parametrize("was", ["", "P7001"], ids=["was as read_record shows", "was guessed"])
def test_ruling_a_private_current_place_is_refused_generically(was: str) -> None:
    """Never applied; the refusal says neither that the place is private nor which it is."""
    resolution = resolve(_hidden_current_place(), place_edit(was=was))
    ((local, problem),) = resolution.unappliable
    ((_, for_agent),) = resolution.unappliable_for_agent
    assert local == "x6" and problem == document.place_not_editable("E7001")
    for text in (problem, for_agent, resolution.refusal() or ""):
        _reveals_nothing(text)


@pytest.mark.parametrize("was", ["", "P7001"], ids=["was as read_record shows", "was guessed"])
def test_ruling_the_writers_twin_matches_and_refuses_before_dbtxn(
    monkeypatch: pytest.MonkeyPatch, was: str
) -> None:
    """Never applied over a private current place, even with a ``was`` that names it."""
    assert WRITER._place_not_editable("E7001") == document.place_not_editable("E7001")
    log = Log()
    with pytest.raises(WRITER.StaleEdit) as caught:
        write(monkeypatch, log, _hidden_current_place(log), dict(edits=[place_edit(was=was)]))
    assert log.calls == []
    assert document.place_not_editable("E7001") in str(caught.value)
    _reveals_nothing(str(caught.value))


def test_ruling_the_generic_refusal_on_the_resolve_wire(tmp_path: Path) -> None:
    with running_host(tmp_path, FakeDbState(db=_hidden_current_place())) as (host, loop):
        status, answer = _post_resolve(host, loop, dict(edits=[place_edit(was="")]))
    assert status == 200, answer
    ((row),) = answer["unappliable"]
    assert row["id"] == "x6"
    _reveals_nothing(json.dumps(answer))


def test_e10_a_private_new_place_is_refused_by_name() -> None:
    tree = RecordTree(event(), places()[0], FakePlace("H_PL2", "P7002", "Hidden", private=True))
    ((_, problem),) = resolve(tree, place_edit()).unappliable
    assert "P7002" in problem and "private" in problem and "Hidden" not in problem


def test_a_new_place_not_in_the_tree_is_refused() -> None:
    ((_, problem),) = resolve(a_tree(), place_edit(now="P7999")).unappliable
    assert "P7999" in problem and "not in the open tree" in problem


def test_e9_every_public_participant_is_named_with_role() -> None:
    tree = a_tree(Log(), wren(FakeEventRef("H_E1", "Witness")))
    (state,) = resolve(tree, description_edit()).edits
    assert state.participants == ("I7002  Fernwick, Wren (Witness)",)
    assert state.hidden_participants is False


@pytest.mark.parametrize(
    "hidden",
    [
        wren(FakeEventRef("H_E1"), private=True),
        wren(FakeEventRef("H_E1", private=True)),
    ],
    ids=["a private person", "a private reference"],
)
def test_e10_a_private_participant_is_flagged_never_named(hidden: Participant) -> None:
    (state,) = resolve(a_tree(Log(), hidden), description_edit()).edits
    assert state.participants == () and state.hidden_participants is True


def test_e10_the_hidden_participant_never_reaches_the_resolve_wire(tmp_path: Path) -> None:
    tree = a_tree(Log(), wren(FakeEventRef("H_E1"), private=True))
    with running_host(tmp_path, FakeDbState(db=tree)) as (host, loop):
        status, answer = _post_resolve(
            host, loop, dict(edits=[description_edit(), date_edit(was="1999-00-00")])
        )
    assert status == 200, answer
    wire = json.dumps(answer)
    assert "I7002" not in wire and "Wren" not in wire and "hidden" not in wire
    assert "participant" not in wire
    assert [row["id"] for row in answer["unappliable"]] == ["x5"]


# ---------------------------------------------------------------------------
# E4a, E9 and the r3 build note: what the owner reads
# ---------------------------------------------------------------------------


def render(*edits: dict[str, Any], states: tuple[document.EditState, ...] = ()) -> str:
    parsed = document.parse(dict(edits=list(edits)), bound=True)
    nodes = tuple(
        document.Resolved(
            e["id"],
            e["gramps_id"],
            document.EDIT_FIELDS[e["field"]],
            True,
            "Census 1880 at Invented Hollow" if e["gramps_id"] == "E7001" else NOTE_TEXT,
            purpose="edit",
        )
        for e in edits
    )
    return document.preview(parsed, document.Resolution(nodes=nodes, edits=states))


def state(edit: dict[str, Any], **fields: Any) -> document.EditState:
    return document.EditState(edit["id"], edit["gramps_id"], edit["field"], **fields)


def test_e4a_an_event_description_renders_before_and_after() -> None:
    edit = description_edit()
    text = render(edit, states=(state(edit, before=""),))
    assert "description: (empty) -> occupation: weaver" in text


def test_e9_a_date_renders_the_writers_stored_form() -> None:
    edit = date_edit()
    text = render(edit, states=(state(edit, before="1880-00-00", stored="1880-03-12"),))
    assert "date: 1880-00-00 -> 12 Mar 1880 (stored as 1880-03-12)" in text


def test_a_place_renders_both_places_from_the_tree() -> None:
    edit = place_edit()
    shown = state(edit, before="P7001  Invented Hollow", after="P7002  Invented Weir")
    text = render(edit, states=(shown,))
    assert "place: P7001  Invented Hollow -> P7002  Invented Weir" in text


def test_e9_the_participants_render_once_before_the_fields() -> None:
    first, second = date_edit(), description_edit()
    shared = dict(participants=("I7002  Fernwick, Wren (Witness)",), hidden_participants=True)
    text = render(
        first,
        second,
        states=(
            state(first, before="1880-00-00", stored="1880-03-12", **shared),
            state(second, before="", **shared),
        ),
    )
    lines = [line.strip() for line in text.splitlines()]
    assert lines.count("on this event: I7002  Fernwick, Wren (Witness)") == 1
    assert "also on this event: a record marked private, not named here" in lines
    assert lines.index("on this event: I7002  Fernwick, Wren (Witness)") < next(
        index for index, line in enumerate(lines) if line.startswith("date: ")
    )


def test_e9_an_event_with_nobody_on_it_says_so() -> None:
    edit = description_edit()
    text = render(edit, states=(state(edit, before=""),))
    assert "on this event: no one" in text
    assert "marked private" not in text


def _kept_block(text: str) -> list[str]:
    lines = text.splitlines()
    start = lines.index("      the existing text, kept below it unchanged:") + 1
    out = []
    for line in lines[start:]:
        if not (line.startswith("          ") or line == ""):
            break
        out.append(line)
    while out and out[-1] == "":
        out.pop()
    return out


def test_build_note_repeated_spaces_and_blank_lines_render_uncollapsed() -> None:
    existing = "Two  spaces here.\n   Indented line.\n\nAfter a blank line."
    edit = prepend_edit()
    text = render(edit, states=(state(edit, before=existing),))
    kept = [line[len("          ") :] if line else "" for line in _kept_block(text)]
    assert "\n".join(kept) == existing
    assert document.SPACING_NOTICE.split(";")[0] not in " ".join(text.split())


def test_build_note_a_tab_is_shown_as_a_space_and_the_dialog_says_so() -> None:
    edit = prepend_edit()
    text = render(edit, states=(state(edit, before="Col one\tcol two"),))
    assert "          Col one col two" in text.splitlines()
    assert document.SPACING_NOTICE.split(";")[0] in " ".join(text.split())


def test_build_note_a_long_line_is_cut_without_losing_a_character() -> None:
    existing = ("word  " * 30).strip() + " " + "x" * 120
    edit = prepend_edit()
    text = render(edit, states=(state(edit, before=existing),))
    kept = _kept_block(text)
    assert all(len(line) <= document.WRAP_AT for line in kept)
    assert "".join(line[len("          ") :] for line in kept) == existing


def test_e12_the_dialog_shows_the_new_text_then_the_existing_text() -> None:
    edit = prepend_edit(now="SUPERSEDED.\nSee N7002.")
    lines = render(edit, states=(state(edit, before=NOTE_TEXT),)).splitlines()
    at = lines.index("      adding at the top:")
    assert lines[at + 1 : at + 3] == ["          SUPERSEDED.", "          See N7002."]
    assert lines[at + 3] == "      the existing text, kept below it unchanged:"
    assert lines[at + 4] == "          " + NOTE_TEXT


def test_e12_the_render_guard_refuses_a_control_character_in_the_existing_text() -> None:
    edit = prepend_edit()
    with pytest.raises(render_guard.UnrenderableTextError):
        render(edit, states=(state(edit, before="bell" + chr(7)),))


def test_e4b_a_date_in_the_callers_preview_is_provisional() -> None:
    text = document.caller_preview(document.parse(dict(edits=[date_edit()])))
    assert "requested" in text and "NOT the stored form" in text
    assert "  event   E7001  date: 1880-00-00 -> requested" in text


def test_the_callers_preview_names_each_kind_and_the_prepended_text() -> None:
    text = document.caller_preview(
        document.parse(dict(edits=[description_edit(), prepend_edit(now="A.\nB.")]))
    )
    assert "  event   E7001  description: (empty) -> occupation: weaver" in text
    assert "  note    N7001  note text: adding at the top" in text
    assert "      A.\n      B." in text


# ---------------------------------------------------------------------------
# The writer: E2, BR-1, the date rule, E3, E5
# ---------------------------------------------------------------------------


def write(monkeypatch: pytest.MonkeyPatch, log: Log, tree: RecordTree, body: dict[str, Any]) -> Any:
    install_record_gramps(monkeypatch, log)
    graph = document.parse(body, bound=True).as_dict()
    return WRITER.write(DbState(tree), graph)


@pytest.mark.parametrize(
    ("edit", "expected"),
    [
        (date_edit(), [("event", "set_date_object", "1880-03-12")]),
        (place_edit(), [("event", "set_place_handle", "H_PL2")]),
        (description_edit(), [("event", "set_description", "occupation: weaver")]),
    ],
    ids=["date", "place", "description"],
)
def test_e2_an_event_edit_changes_only_its_field(
    monkeypatch: pytest.MonkeyPatch, edit: dict[str, Any], expected: list[Any]
) -> None:
    log = Log()
    tree = a_tree(log)
    result = write(monkeypatch, log, tree, dict(edits=[edit]))
    assert log.calls == [*expected, ("tree", "commit_event", "E7001")]
    assert result["edited"] == {"events": ["E7001"]}


def test_e2_e12_a_prepend_sets_only_the_text_and_commits_the_note(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = a_tree(log)
    result = write(monkeypatch, log, tree, dict(edits=[prepend_edit()]))
    composed = "SUPERSEDED: see N7002." + "\n\n" + NOTE_TEXT
    assert log.calls == [("note", "set_styledtext", composed), ("tree", "commit_note", "N7001")]
    assert tree.get_note_from_gramps_id("N7001").get() == composed
    assert result["edited"] == {"notes": ["N7001"]}
    assert result["edits"][0]["after"] == digest(composed)


def test_e12_existing_tags_are_shifted_by_the_new_text(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree = RecordTree(FakeNote("H_N1", "N7001", NOTE_TEXT, tags=[FakeTag(0, [(0, 8)])], log=log))
    write(monkeypatch, log, tree, dict(edits=[prepend_edit(now="TOP")]))
    (tag,) = tree.get_note_from_gramps_id("N7001").get_styledtext().get_tags()
    assert tag.ranges == [(5, 13)]


def test_e2_three_fields_on_one_event_are_committed_once(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree = a_tree(log)
    result = write(
        monkeypatch, log, tree, dict(edits=[description_edit(), place_edit(), date_edit()])
    )
    assert [call[1] for call in log.calls] == [
        "set_date_object",
        "set_place_handle",
        "set_description",
        "commit_event",
    ]
    assert [entry["field"] for entry in result["edits"]] == ["date", "place", "description"]


def test_br1_the_written_place_resolves_to_the_intended_place(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = a_tree(log, place="")
    write(monkeypatch, log, tree, dict(edits=[place_edit(was="")]))
    written = tree.get_event_from_gramps_id("E7001").get_place_handle()
    assert written != "P7002", "a Gramps ID was written where a handle belongs"
    assert tree.get_place_from_handle(written).get_gramps_id() == "P7002"


@pytest.mark.parametrize(
    "second",
    [None, FakePlace("H_PL2", "P7002", "Hidden", private=True)],
    ids=["missing", "private"],
)
def test_br1_a_destination_that_does_not_resolve_is_refused_before_the_transaction(
    monkeypatch: pytest.MonkeyPatch, second: FakePlace | None
) -> None:
    log = Log()
    records: list[Any] = [event(log), places()[0], note(log)]
    if second is not None:
        records.append(second)
    tree = RecordTree(*records, log=log)
    with pytest.raises(WRITER.StaleEdit) as caught:
        write(monkeypatch, log, tree, dict(edits=[place_edit()]))
    assert log.calls == []
    assert "Hidden" not in str(caught.value)


def test_the_date_rule_an_unreadable_date_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Measured: Gramps' parser returns a TEXT-ONLY date, not nothing. An edit refuses it."""
    install_record_gramps(monkeypatch, Log())
    assert WRITER._gramps_date("the spring after the flood") is not None
    assert WRITER.edit_date("the spring after the flood") is None
    log = Log()
    tree = a_tree(log)
    with pytest.raises(WRITER.StaleEdit) as caught:
        write(monkeypatch, log, tree, dict(edits=[date_edit(now="the spring after the flood")]))
    assert log.calls == [] and "flood" not in str(caught.value)
    assert tree.get_event_from_gramps_id("E7001").get_description() == ""


def test_the_date_rule_a_stored_form_equal_to_the_current_refuses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = a_tree(log, date="1880-03-12")
    with pytest.raises(WRITER.StaleEdit) as caught:
        write(monkeypatch, log, tree, dict(edits=[date_edit(was="1880-03-12")]))
    assert "would not change" in str(caught.value) and log.calls == []


@pytest.mark.parametrize(
    "edit",
    [
        date_edit(was="1881-00-00"),
        place_edit(was="P7002", now="P7001"),
        description_edit(was="occupation: smith"),
        prepend_edit(was="c" * 64),
    ],
    ids=["date", "place", "description", "prepend"],
)
def test_e3_write_refuses_a_stale_edit_before_dbtxn(
    monkeypatch: pytest.MonkeyPatch, edit: dict[str, Any]
) -> None:
    log = Log()
    with pytest.raises(WRITER.StaleEdit) as caught:
        write(monkeypatch, log, a_tree(log), dict(edits=[edit]))
    assert log.calls == []
    for value in ("1881", "smith", NOTE_TEXT, "1880-00-00"):
        assert value not in str(caught.value)


def undo(tree: RecordTree, result: dict[str, Any]) -> None:
    """Both journal halves: ``restore`` in REVERSE apply order, then the ``created`` records."""
    for entry in reversed(result.get("edits") or []):
        restore = entry["restore"]
        if entry["field"] == "prepend":
            page = tree.get_note_from_gramps_id(entry["gramps_id"])
            assert state_of(page.get_type()) == restore["type"], "the note's type changed"
            page.styled = state_to_styled(restore["styledtext"])
            continue
        one = tree.get_event_from_gramps_id(entry["gramps_id"])
        if entry["field"] == "date":
            one.date = state_to_date(restore["date"])
        elif entry["field"] == "place":
            one.place = restore["handle"]
        else:
            one.description = restore["before"]
    for gramps_id in (result.get("created") or {}).get("citations", []):
        tree.delete_citation(gramps_id)
    for gramps_id in (result.get("created") or {}).get("sources", []):
        tree.delete_source(gramps_id)


@pytest.mark.parametrize(
    ("event_fields", "edit"),
    [
        (dict(date="1880-00-00"), date_edit()),
        (dict(date=""), date_edit(was="")),
        (dict(place="H_PL1"), place_edit()),
        (dict(place=""), place_edit(was="")),
        (dict(description=""), description_edit()),
        (dict(description="occupation: carter"), description_edit(was="occupation: carter")),
    ],
    ids=["date", "empty date", "place", "removed place", "description", "replaced description"],
)
def test_e5_undo_restores_the_event_exactly(
    monkeypatch: pytest.MonkeyPatch, event_fields: dict[str, Any], edit: dict[str, Any]
) -> None:
    log = Log()
    tree = a_tree(log, **event_fields)
    before = state_of(tree.get_event_from_gramps_id("E7001"))
    result = write(monkeypatch, log, tree, dict(edits=[edit]))
    assert state_of(tree.get_event_from_gramps_id("E7001")) != before
    undo(tree, json.loads(json.dumps(result)))
    assert state_of(tree.get_event_from_gramps_id("E7001")) == before


def test_e5_undo_of_three_fields_in_reverse_order(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree = a_tree(log)
    before = state_of(tree.get_event_from_gramps_id("E7001"))
    result = write(
        monkeypatch, log, tree, dict(edits=[date_edit(), place_edit(), description_edit()])
    )
    undo(tree, json.loads(json.dumps(result)))
    assert state_of(tree.get_event_from_gramps_id("E7001")) == before


def test_e5_undo_restores_the_note_and_its_tags_exactly(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree = RecordTree(FakeNote("H_N1", "N7001", NOTE_TEXT, tags=[FakeTag(0, [(0, 8)])], log=log))
    before = state_of(tree.get_note_from_gramps_id("N7001"))
    result = write(monkeypatch, log, tree, dict(edits=[prepend_edit()]))
    undo(tree, json.loads(json.dumps(result)))
    assert state_of(tree.get_note_from_gramps_id("N7001")) == before


def test_e5_mixed_undo_by_both_halves_restores_the_full_prior_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Build note (review r3 finding 3): an edit plus a record created in the same write."""
    log = Log()
    someone = FakePerson("H_P1", "I7001", FakeName("Quill", ("Fernwick",)), log=log)
    tree = a_tree(log, someone)
    before = (
        state_of(tree.get_event_from_gramps_id("E7001")),
        state_of(someone),
        dict(tree.citations),
        dict(tree.sources),
    )
    result = write(
        monkeypatch,
        log,
        tree,
        dict(
            edits=[date_edit()],
            people=[dict(id="p1", gramps_id="I7001")],
            source=dict(id="s1", title="Invented register"),
            citations=[dict(id="c1", source="s1", page="folio 4", attach_to=["p1"])],
        ),
    )
    assert result["created"]["citations"] and someone.citation_list
    undo(tree, json.loads(json.dumps(result)))
    after = (
        state_of(tree.get_event_from_gramps_id("E7001")),
        state_of(someone),
        dict(tree.citations),
        dict(tree.sources),
    )
    assert after == before


# ---------------------------------------------------------------------------
# Through the plugin: the date rule, stale after the dialog, journals, status
# ---------------------------------------------------------------------------


def _setup(
    plugin: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tree_dir: Path,
    database: RecordTree,
    dialog: _Dialog,
    log: Log,
) -> tuple[list[str], list[str]]:
    discarded: list[str] = []
    backups: list[str] = []
    monkeypatch.setitem(sys.modules, "gramps_live_api_writer", dialog)
    install_record_gramps(monkeypatch, log)
    taken = backup.Outcome(
        ok=True, path=str(tree_dir.parent / "b.sqlite"), message="ok", taken_utc="t", seconds=0.1
    )

    def take(tree: str, note: Any) -> backup.Outcome:
        backups.append(tree)
        return taken

    monkeypatch.setattr(plugin, "_take_backup", take)
    monkeypatch.setattr(plugin, "_discard_quietly", lambda t, note: discarded.append(t.path))
    monkeypatch.setattr(plugin, "_prune_quietly", lambda t, note: None)
    accessor.bind(FakeDbState(db=database))
    outcomes.begin("0123456789abcdef")
    return discarded, backups


ID = "0123456789abcdef"


@pytest.fixture
def plugin() -> ModuleType:
    return load_the_plugin()


@pytest.fixture
def tree_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """The tree directory the journals land in: ``test_edit_approval``'s fixture, again."""
    for name in ("APPDATA", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(name, str(tmp_path / "state-home"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    outcomes.PROGRESS.clear()
    directory = tmp_path / "tree"
    directory.mkdir()
    monkeypatch.setattr(accessor, "blessing", lambda: document.Blessing(True, str(directory)))
    monkeypatch.setattr(accessor, "tree_totals", lambda: {"people": 1})
    yield directory
    outcomes.PROGRESS.clear()
    accessor.forget()


@pytest.mark.parametrize(
    ("now", "reason"),
    [("the spring after the flood", "date-unreadable"), ("1880", "date-unchanged")],
)
def test_the_date_rule_at_approval_refuses_before_the_backup(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree_dir: Path, now: str, reason: str
) -> None:
    log = Log()
    database = a_tree(log)
    dialog = _Dialog()
    _, backups = _setup(plugin, monkeypatch, tree_dir, database, dialog, log)
    host = _Host()
    monkeypatch.setitem(plugin._RUNNING, "host", host)

    plugin._present(DbState(database), None, dict(edits=[date_edit(now=now)]), proposal_id=ID)

    read = _status(tree_dir)
    assert read["state"] == "refused" and read["reason"] == reason
    assert reason in (outcomes.DATE_UNREADABLE, outcomes.DATE_UNCHANGED)
    assert dialog.confirmed == [] and backups == [] and dialog.wrote == [] and log.calls == []
    for value in (now, "1880-00-00"):
        assert value not in read["detail"]
        assert not [line for line in host.lines if value in line], host.lines


def test_e9_the_dialog_shows_the_stored_date_and_the_write_is_journalled(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree_dir: Path
) -> None:
    log = Log()
    database = a_tree(log, wren(FakeEventRef("H_E1", "Witness")))
    dialog = _Dialog()
    _setup(plugin, monkeypatch, tree_dir, database, dialog, log)

    plugin._present(
        DbState(database), None, dict(edits=[date_edit(), prepend_edit()]), proposal_id=ID
    )

    (shown,) = dialog.confirmed
    assert "date: 1880-00-00 -> 12 Mar 1880 (stored as 1880-03-12)" in shown
    assert "on this event: I7002  Fernwick, Wren (Witness)" in shown
    (journal,) = _journals(tree_dir)
    assert journal["edited_existing"] == {"events": ["E7001"], "notes": ["N7001"]}
    assert [entry["field"] for entry in journal["edits"]] == ["date", "prepend"]
    read = _status(tree_dir)
    assert read["state"] == "written"
    assert read["edited"] == {"events": ["E7001"], "notes": ["N7001"]}


def test_e5_the_intent_journal_carries_event_and_note_restore_payloads(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree_dir: Path
) -> None:
    log = Log()
    database = a_tree(log)
    dialog = _Dialog()
    _setup(plugin, monkeypatch, tree_dir, database, dialog, log)
    seen: list[dict[str, Any]] = []

    def crash(dbstate: Any, graph: Any) -> Any:
        seen.extend(_journals(tree_dir))
        raise RuntimeError("the write fell over")

    dialog.write = crash
    plugin._present(
        DbState(database), None, dict(edits=[place_edit(), prepend_edit()]), proposal_id=ID
    )

    (intent,) = seen
    place, prepend = intent["edits"]
    assert place["before"] == "P7001" and place["restore"] == dict(
        handle="H_PL1", gramps_id="P7001"
    )
    assert prepend["restore"]["styledtext"]["string"] == NOTE_TEXT


@pytest.mark.parametrize(
    ("edit", "hand_edit", "values"),
    [
        (
            description_edit(),
            lambda db: setattr(db.get_event_from_gramps_id("E7001"), "description", "carter"),
            ("carter", "weaver"),
        ),
        (
            prepend_edit(),
            lambda db: setattr(db.get_note_from_gramps_id("N7001").styled, "string", "Changed."),
            (NOTE_TEXT, "Changed.", "SUPERSEDED"),
        ),
    ],
    ids=["event", "note"],
)
def test_e3_a_change_during_the_dialog_is_stale_with_no_value_stored_or_logged(
    plugin: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tree_dir: Path,
    edit: dict[str, Any],
    hand_edit: Any,
    values: tuple[str, ...],
) -> None:
    log = Log()
    database = a_tree(log)
    dialog = _Dialog(during_dialog=lambda: hand_edit(database))
    discarded, _ = _setup(plugin, monkeypatch, tree_dir, database, dialog, log)
    host = _Host()
    monkeypatch.setitem(plugin._RUNNING, "host", host)

    plugin._present(DbState(database), None, dict(edits=[copy.deepcopy(edit)]), proposal_id=ID)

    read = _status(tree_dir)
    assert read["state"] == "refused" and read["reason"] == outcomes.STALE
    assert edit["id"] in read["detail"] and edit["gramps_id"] in read["detail"]
    assert dialog.wrote == [] and discarded and _journals(tree_dir) == []
    for value in values:
        assert value not in read["detail"]
        assert not [line for line in host.lines if value in line], host.lines


@pytest.mark.parametrize(
    "edit",
    [description_edit(was="occupation: smith"), prepend_edit(was="c" * 64)],
    ids=["event", "note"],
)
def test_a_re_resolve_refusal_keeps_tree_values_out_of_the_record_and_log(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree_dir: Path, edit: dict[str, Any]
) -> None:
    log = Log()
    database = a_tree(log, description="occupation: carter")
    _setup(plugin, monkeypatch, tree_dir, database, _Dialog(), log)
    host = _Host()
    monkeypatch.setitem(plugin._RUNNING, "host", host)

    plugin._present(DbState(database), None, dict(edits=[edit]), proposal_id=ID)

    read = _status(tree_dir)
    assert read["reason"] == outcomes.TARGET_REFUSED and edit["id"] in read["detail"]
    assert host.lines
    for value in ("carter", "smith", NOTE_TEXT, digest(NOTE_TEXT)):
        assert value not in read["detail"]
        assert not [line for line in host.lines if value in line], host.lines


def test_ruling_a_private_current_place_reveals_nothing_in_the_record_or_log(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree_dir: Path
) -> None:
    """Owner's ruling, 4 Dec 2026: the stored record and host.log are generic too."""
    log = Log()
    database = _hidden_current_place(log)
    dialog = _Dialog()
    _, backups = _setup(plugin, monkeypatch, tree_dir, database, dialog, log)
    host = _Host()
    monkeypatch.setitem(plugin._RUNNING, "host", host)

    plugin._present(DbState(database), None, dict(edits=[place_edit(was="")]), proposal_id=ID)

    read = _status(tree_dir)
    assert read["state"] == "refused" and read["reason"] == outcomes.TARGET_REFUSED
    assert document.place_not_editable("E7001") in read["detail"]
    assert dialog.confirmed == [] and backups == [] and log.calls == []
    _reveals_nothing(read["detail"])
    assert host.lines
    for line in host.lines:
        _reveals_nothing(line)
    for _title, body in dialog.told:
        _reveals_nothing(body)


# ---------------------------------------------------------------------------
# /code-review r1: edits are grouped by (kind, Gramps ID), never by the ID alone.
# Gramps IDs are unique only WITHIN a kind, so a person, an event and a note can
# share one.
# ---------------------------------------------------------------------------

SHARED = "X0001"

DISPLAYS = dict(
    person="Fernwick, Quill", event="Census 1880 at Invented Hollow", note="An invented note."
)


def _given_on_shared() -> dict[str, Any]:
    return dict(id="x1", gramps_id=SHARED, field="given", was="Quill", now="Quillon")


def _render_shared(*edits: dict[str, Any], states: tuple[document.EditState, ...]) -> str:
    parsed = document.parse(dict(edits=list(edits)), bound=True)
    nodes = tuple(
        document.Resolved(
            e["id"],
            e["gramps_id"],
            document.EDIT_FIELDS[e["field"]],
            True,
            DISPLAYS[document.EDIT_FIELDS[e["field"]]],
            purpose="edit",
        )
        for e in edits
    )
    return document.preview(parsed, document.Resolution(nodes=nodes, edits=states))


def _block(text: str, heading: str) -> list[str]:
    """The lines under one EDITING EXISTING heading, up to the blank line ending it."""
    lines = text.splitlines()
    start = lines.index(heading) + 1
    end = lines.index("", start)
    return [line.strip() for line in lines[start:end]]


def test_r1_a_person_and_an_event_sharing_an_id_get_a_heading_each() -> None:
    """The finding: ``given`` on person X and ``date`` on event X, one graph."""
    given = _given_on_shared()
    date = date_edit(gramps_id=SHARED)
    description = description_edit(gramps_id=SHARED)
    shared = dict(participants=("I7002  Fernwick, Wren (Witness)",))
    text = _render_shared(
        date,
        given,
        description,
        states=(
            state(date, before="1880-00-00", stored="1880-03-12", **shared),
            state(given, before="Quill"),
            state(description, before="", **shared),
        ),
    )
    person_heading = f"  person  {SHARED}  {DISPLAYS['person']}"
    event_heading = f"  event   {SHARED}  {DISPLAYS['event']}"
    assert text.count(f"{SHARED}  ") == 2, text
    person, events = _block(text, person_heading), _block(text, event_heading)
    assert person == ["given name: Quill -> Quillon"]
    assert events[0] == "on this event: I7002  Fernwick, Wren (Witness)"
    assert "date: 1880-00-00 -> 12 Mar 1880 (stored as 1880-03-12)" in events
    assert "description: (empty) -> occupation: weaver" in events
    assert not [line for line in events if line.startswith("given name")]


def test_r1_a_person_and_a_note_sharing_an_id_get_a_heading_each() -> None:
    given = _given_on_shared()
    prepend = prepend_edit(gramps_id=SHARED)
    text = _render_shared(
        given, prepend, states=(state(given, before="Quill"), state(prepend, before=NOTE_TEXT))
    )
    person = _block(text, f"  person  {SHARED}  {DISPLAYS['person']}")
    note_lines = _block(text, f"  note    {SHARED}  {DISPLAYS['note']}")
    assert person == ["given name: Quill -> Quillon"]
    assert "adding at the top:" in note_lines and NOTE_TEXT in note_lines
    assert not [line for line in person if "adding at the top" in line]


def test_r1_without_a_shared_id_no_heading_names_its_kind() -> None:
    """Every heading without a collision is exactly what it was."""
    given = dict(id="x1", gramps_id="I7001", field="given", was="Quill", now="Quillon")
    date = date_edit()
    text = render(given, date, states=(state(given, before="Quill"), state(date, before="1880")))
    lines = text.splitlines()
    assert "  E7001  Census 1880 at Invented Hollow" in lines
    assert not [line for line in lines if line.startswith(("  person  ", "  event   "))]


def _shared_tree(log: Log) -> RecordTree:
    return RecordTree(
        FakePerson(
            "H_P1", SHARED, FakeName("Quill", ("Fernwick",), log=log, label="primary"), log=log
        ),
        FakeEvent("H_E1", SHARED, date="1880-00-00", description="", log=log),
        FakeNote("H_N1", SHARED, NOTE_TEXT, log=log),
        log=log,
    )


def test_r1_resolution_reads_each_edit_from_its_own_records_kind() -> None:
    states = resolve(
        _shared_tree(Log()),
        _given_on_shared(),
        date_edit(gramps_id=SHARED),
        prepend_edit(gramps_id=SHARED),
    ).edit_states()
    assert states["x1"].problem is None and states["x1"].before == "Quill"
    assert states["x5"].problem is None and states["x5"].before == "1880-00-00"
    assert states["x8"].problem is None and states["x8"].before == NOTE_TEXT


def test_r1_the_writer_changes_each_record_of_a_shared_id_once_and_undo_restores_all(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = _shared_tree(log)
    person = tree.get_person_from_gramps_id(SHARED)
    one = tree.get_event_from_gramps_id(SHARED)
    page = tree.get_note_from_gramps_id(SHARED)
    before = (state_of(person), state_of(one), state_of(page))
    edits = [_given_on_shared(), description_edit(gramps_id=SHARED), prepend_edit(gramps_id=SHARED)]
    result = write(monkeypatch, log, tree, dict(edits=edits))
    assert log.calls == [
        ("primary", "set_first_name", "Quillon"),
        ("tree", "commit_person", SHARED),
        ("event", "set_description", "occupation: weaver"),
        ("tree", "commit_event", SHARED),
        ("note", "set_styledtext", "SUPERSEDED: see N7002." + "\n\n" + NOTE_TEXT),
        ("tree", "commit_note", SHARED),
    ]
    assert result["edited"] == dict(people=[SHARED], events=[SHARED], notes=[SHARED])
    journal = json.loads(json.dumps(result))
    assert [entry["field"] for entry in journal["edits"]] == ["given", "description", "prepend"]
    # Undo by the journal, in reverse apply order; the field says which record.
    for entry in reversed(journal["edits"]):
        if entry["field"] == "given":
            person.primary_name.first_name = entry["restore"]["before"]
        elif entry["field"] == "description":
            one.description = entry["restore"]["before"]
        else:
            page.styled = state_to_styled(entry["restore"]["styledtext"])
    assert (state_of(person), state_of(one), state_of(page)) == before


def test_r1_the_callers_preview_names_each_record_of_a_shared_id() -> None:
    text = document.caller_preview(
        document.parse(
            dict(
                edits=[
                    _given_on_shared(),
                    description_edit(gramps_id=SHARED),
                    prepend_edit(gramps_id=SHARED),
                ]
            )
        )
    )
    assert f"  person  {SHARED}  given name: Quill -> Quillon" in text
    assert f"  event   {SHARED}  description: (empty) -> occupation: weaver" in text
    assert f"  note    {SHARED}  note text: adding at the top" in text
