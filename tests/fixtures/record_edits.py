"""Fake Gramps events, places and notes for the C2 PR 2 edit tests.

⭐ **Shaped like Gramps 6.0.8, as the PR 2 probe measured it**:

* the date parser returns a TEXT-ONLY ``Date`` holding text it cannot read,
  never nothing, and ``str()`` of a stored date is the displayer's form;
* an event always holds a ``Date``, empty when it has none;
* ``StyledText.__add__`` shifts the RIGHT operand's tags, IN PLACE;
* ``Note.get()`` is the plain text.

⛔ **Every MUTATING call on an event or note is logged**, so E2 can assert the
exact set of calls an edit makes. Reads are not logged.

⚠️ Every name and ID here is invented. Keyword arguments, never JSON-shaped
literals, because ``pii_guard`` scans committed content.
"""

from __future__ import annotations

import sys
from types import ModuleType
from typing import Any

import pytest

from tests.fixtures.edits import (
    QUIET,
    FakeName,
    FakePerson,
    FakeTree,
    Log,
    install_fake_gramps,
)

PARSED = dict(
    [
        ("1880", "1880-00-00"),
        ("Mar 1880", "1880-03-00"),
        ("12 Mar 1880", "1880-03-12"),
        ("1880-03-12", "1880-03-12"),
        ("abt 1880", "abt 1880-00-00"),
    ]
)
"""What the fake parser reads, and the stored form it gives: the probe's measured
pairs, under the ISO displayer the probe's throwaway home used."""


class FakeDate:
    MOD_NONE = 0
    MOD_TEXTONLY = 6

    def __init__(self, shown: str = "", *, modifier: int = 0) -> None:
        self.shown = shown
        self.modifier = modifier

    def is_empty(self) -> bool:
        return not self.shown

    def get_modifier(self) -> int:
        return self.modifier

    def get_year(self) -> int:
        return int(self.shown[:4]) if self.shown[:4].isdigit() else 0

    def get_object_state(self) -> dict[str, Any]:
        return {"_class": "Date", "text": self.shown, "modifier": self.modifier}

    def __str__(self) -> str:
        return self.shown if self.shown else "0000-00-00"


def state_to_date(state: dict[str, Any]) -> FakeDate:
    """The test-side ``json_utils.data_to_object`` for a ``Date``."""
    return FakeDate(state["text"], modifier=state["modifier"])


def fake_parse(text: str) -> FakeDate:
    """Gramps' parser as measured: a known date, or a TEXT-ONLY date holding the text."""
    if text in PARSED:
        return FakeDate(PARSED[text])
    return FakeDate(text, modifier=FakeDate.MOD_TEXTONLY)


class FakeTag:
    def __init__(self, name: int, ranges: list[tuple[int, int]]) -> None:
        self.name = name
        self.ranges = list(ranges)

    def get_object_state(self) -> dict[str, Any]:
        return {"_class": "StyledTextTag", "name": self.name, "value": None, "ranges": self.ranges}


class FakeStyledText:
    def __init__(self, text: str = "", tags: list[FakeTag] | None = None) -> None:
        self.string = text
        self.tags = list(tags or [])

    def __add__(self, other: FakeStyledText) -> FakeStyledText:
        # ⚠️ Gramps 6.0.8 shifts the right operand's tag objects IN PLACE (probe).
        for tag in other.tags:
            tag.ranges = [(a + len(self.string), b + len(self.string)) for a, b in tag.ranges]
        return FakeStyledText(self.string + other.string, self.tags + other.tags)

    def get_tags(self) -> list[FakeTag]:
        return self.tags

    def get_object_state(self) -> dict[str, Any]:
        return {"_class": "StyledText", "string": self.string, "tags": self.tags}

    def __str__(self) -> str:
        return self.string


def state_to_styled(state: dict[str, Any]) -> FakeStyledText:
    return FakeStyledText(
        state["string"],
        [FakeTag(tag["name"], [tuple(r) for r in tag["ranges"]]) for tag in state["tags"]],
    )


class FakeNoteType:
    def __init__(self, value: int = 1) -> None:
        self.value = value

    def get_object_state(self) -> dict[str, Any]:
        return {"_class": "NoteType", "value": self.value, "string": ""}


class FakeNote:
    def __init__(
        self,
        handle: str,
        gramps_id: str,
        text: str = "An invented note.",
        *,
        tags: list[FakeTag] | None = None,
        private: bool = False,
        log: Log = QUIET,
    ) -> None:
        self.handle = handle
        self.gramps_id = gramps_id
        self.styled = FakeStyledText(text, tags)
        self.type = FakeNoteType()
        self.private = private
        self._log = log

    def get_handle(self) -> str:
        return self.handle

    def get_gramps_id(self) -> str:
        return self.gramps_id

    def get_privacy(self) -> bool:
        return self.private

    def get(self) -> str:
        return self.styled.string

    def get_styledtext(self) -> FakeStyledText:
        return self.styled

    def set_styledtext(self, styled: FakeStyledText) -> None:
        self._log("note", "set_styledtext", styled.string)
        self.styled = styled

    def get_type(self) -> FakeNoteType:
        return self.type

    def get_object_state(self) -> dict[str, Any]:
        return {
            "_class": "Note",
            "handle": self.handle,
            "gramps_id": self.gramps_id,
            "text": self.styled,
            "type": self.type,
            "private": self.private,
        }


class FakePlaceName:
    def __init__(self, value: str) -> None:
        self.value = value

    def get_value(self) -> str:
        return self.value


class FakePlace:
    def __init__(self, handle: str, gramps_id: str, name: str, *, private: bool = False) -> None:
        self.handle = handle
        self.gramps_id = gramps_id
        self.name = name
        self.private = private

    def get_handle(self) -> str:
        return self.handle

    def get_gramps_id(self) -> str:
        return self.gramps_id

    def get_privacy(self) -> bool:
        return self.private

    def get_name(self) -> FakePlaceName:
        return FakePlaceName(self.name)

    def get_title(self) -> str:
        return self.name


class FakeEvent:
    def __init__(
        self,
        handle: str,
        gramps_id: str,
        *,
        kind: str = "Census",
        date: str = "",
        place: str = "",
        description: str = "",
        private: bool = False,
        log: Log = QUIET,
    ) -> None:
        self.handle = handle
        self.gramps_id = gramps_id
        self.kind = kind
        self.date = FakeDate(date)
        self.place = place
        self.description = description
        self.private = private
        self._log = log

    def get_handle(self) -> str:
        return self.handle

    def get_gramps_id(self) -> str:
        return self.gramps_id

    def get_privacy(self) -> bool:
        return self.private

    def get_type(self) -> str:
        return self.kind

    def get_date_object(self) -> FakeDate:
        return self.date

    def set_date_object(self, date: FakeDate) -> None:
        self._log("event", "set_date_object", str(date))
        self.date = date

    def get_place_handle(self) -> str:
        return self.place

    def set_place_handle(self, handle: str) -> None:
        self._log("event", "set_place_handle", handle)
        self.place = handle

    def get_description(self) -> str:
        return self.description

    def set_description(self, text: str) -> None:
        self._log("event", "set_description", text)
        self.description = text

    def get_citation_list(self) -> list[str]:
        return []

    def get_object_state(self) -> dict[str, Any]:
        return {
            "_class": "Event",
            "handle": self.handle,
            "gramps_id": self.gramps_id,
            "type": self.kind,
            "date": self.date,
            "place": self.place,
            "description": self.description,
            "private": self.private,
        }


class FakeEventRef:
    def __init__(self, ref: str, role: str = "Primary", *, private: bool = False) -> None:
        self.ref = ref
        self.role = role
        self.private = private

    def get_role(self) -> str:
        return self.role

    def get_privacy(self) -> bool:
        return self.private


class Participant(FakePerson):
    """A person on events, through ``EventRef`` objects."""

    def __init__(
        self,
        handle: str,
        gramps_id: str,
        given: str,
        *refs: FakeEventRef,
        private: bool = False,
    ) -> None:
        super().__init__(handle, gramps_id, FakeName(given, ("Fernwick",)), private=private)
        self.refs = list(refs)

    def get_event_ref_list(self) -> list[Any]:
        return list(self.refs)


class RecordTree(FakeTree):
    """People, events, places and notes, keyed; every commit logged."""

    def __init__(
        self,
        *records: Any,
        log: Log = QUIET,
    ) -> None:
        super().__init__(*[r for r in records if isinstance(r, FakePerson)], log=log)
        self.events = {r.handle: r for r in records if isinstance(r, FakeEvent)}
        self.places = {r.handle: r for r in records if isinstance(r, FakePlace)}
        self.notes = {r.handle: r for r in records if isinstance(r, FakeNote)}  # type: ignore[misc]

    def iter_people(self) -> Any:
        yield from self.people.values()

    def get_event_from_gramps_id(self, gramps_id: str) -> Any:
        return next((e for e in self.events.values() if e.gramps_id == gramps_id), None)

    def get_event_from_handle(self, handle: str) -> Any:
        return self.events.get(handle)

    def get_place_from_gramps_id(self, gramps_id: str) -> Any:
        return next((p for p in self.places.values() if p.gramps_id == gramps_id), None)

    def get_place_from_handle(self, handle: str) -> Any:
        return self.places.get(handle)

    def get_note_from_gramps_id(self, gramps_id: str) -> Any:
        return next((n for n in self.notes.values() if n.gramps_id == gramps_id), None)

    def get_family_from_handle(self, handle: str) -> Any:
        return None

    def find_backlink_handles(self, handle: str) -> list[tuple[str, str]]:
        return [
            ("Person", person.handle)
            for person in self.people.values()
            if any(ref.ref == handle for ref in person.get_event_ref_list())
        ]

    def commit_event(self, event: FakeEvent, _trans: Any) -> None:
        self.log("tree", "commit_event", event.gramps_id)

    def commit_note(self, note: FakeNote, _trans: Any) -> None:
        self.log("tree", "commit_note", note.gramps_id)


def install_record_gramps(monkeypatch: pytest.MonkeyPatch, log: Log) -> None:
    """``install_fake_gramps``, plus ``StyledText`` and the date parser."""
    install_fake_gramps(monkeypatch, log)
    lib = sys.modules["gramps.gen.lib"]
    lib.StyledText = FakeStyledText  # type: ignore[attr-defined]
    handler = ModuleType("gramps.gen.datehandler")
    handler.parser = type("Parser", (), {"parse": staticmethod(fake_parse)})()  # type: ignore[attr-defined]
    sys.modules["gramps.gen"].datehandler = handler  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "gramps.gen.datehandler", handler)

    db = sys.modules["gramps.gen.db"]
    original = db.DbTxn  # type: ignore[attr-defined]

    class DbTxn(original):  # type: ignore[misc, valid-type]
        def __len__(self) -> int:
            return sum(1 for call in log.calls if call[1].startswith("commit_"))

    db.DbTxn = DbTxn  # type: ignore[attr-defined]


def state_of(obj: Any) -> Any:
    """A whole record in the JSON object form, for before/after comparisons."""
    if obj is None or isinstance(obj, (bool, float, int, str)):
        return obj
    if isinstance(obj, (list, tuple)):
        return [state_of(item) for item in obj]
    return {key: state_of(value) for key, value in obj.get_object_state().items()}
