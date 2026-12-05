"""Fake Gramps people, events, event references and families for the G4 link-edit tests.

⭐ **Shaped like Gramps 6.0.8, as the G4 PR 1 probe measured it and as its source
reads** (``gen/lib/person.py``, ``eventbase.py``):

* ``Person`` holds ``event_ref_list`` and the ATTRIBUTES ``birth_ref_index`` and
  ``death_ref_index`` (there is no getter for either); ``get_birth_ref`` answers
  ``None`` unless ``0 <= index < len(list)``; ``set_birth_ref`` finds an equal
  reference or appends one, and ``set_birth_ref(None)`` sets ``-1``;
  ``add_event_ref`` appends unless an equal reference is already there;
* an ``EventType`` compares equal to its integer value, and a CUSTOM type named
  "Birth" has ``xml_str`` "Birth" but is not a birth;
* ``remove_event`` deletes the event and leaves referrers' references dangling;
* ``object_to_dict`` / ``data_to_object`` round-trip an ``Event`` and an
  ``EventRef`` exactly (``state_to_ref``, ``state_to_event`` are the test side).

⛔ **Every MUTATING call is logged**, so G4-6 and the write-path tests can assert
exactly which calls a write makes. Reads are not logged.

⚠️ Every name and ID here is invented. Keyword arguments, never JSON-shaped
literals, because ``pii_guard`` scans committed content.
"""

from __future__ import annotations

import sys
from typing import Any

import pytest

from tests.fixtures.edits import QUIET, FakeName, Log, install_fake_gramps

CUSTOM = 0

EVENT_TYPES = dict(UNKNOWN=-1, CUSTOM=0, MARRIAGE=1, BIRTH=12, DEATH=13, CENSUS=21, RESIDENCE=31)
"""The ``EventType`` attributes these tests use, with Gramps 6.0.8's values."""

EVENT_KEYS = {
    1: "Marriage",
    12: "Birth",
    13: "Death",
    21: "Census",
    31: "Residence",
}

ROLE_TYPES = dict(
    UNKNOWN=-1,
    CUSTOM=0,
    PRIMARY=1,
    CLERGY=2,
    CELEBRANT=3,
    AIDE=4,
    BRIDE=5,
    GROOM=6,
    WITNESS=7,
    FAMILY=8,
    INFORMANT=9,
    GODPARENT=10,
)
"""``EventRoleType``'s attributes, with Gramps 6.0.8's values."""


class FakeEventType:
    def __init__(self, value: Any = None) -> None:
        if isinstance(value, tuple):
            self.value, self.string = value
        else:
            self.value, self.string = (21 if value is None else value), ""

    def is_custom(self) -> bool:
        return self.value == CUSTOM

    def xml_str(self) -> str:
        return self.string if self.is_custom() else EVENT_KEYS.get(self.value, "Unknown")

    def __eq__(self, other: object) -> bool:
        if isinstance(other, int):
            return self.value == other
        if isinstance(other, FakeEventType):
            return (self.value, self.string) == (other.value, other.string)
        return NotImplemented

    def __hash__(self) -> int:
        return hash((self.value, self.string))

    def get_object_state(self) -> dict[str, Any]:
        return {"_class": "EventType", "value": self.value, "string": self.string}

    def __str__(self) -> str:
        return self.xml_str()


for _attribute, _value in EVENT_TYPES.items():
    setattr(FakeEventType, _attribute, _value)

# ⭐ The aliases Gramps 6.0.8's real ``EventType`` carries (measured, G4 PR 1
# /code-review r2): ``_DEFAULT = BIRTH`` and ``_CUSTOM = CUSTOM``. An addition,
# so the fake resolves ``_default`` the way the real class does.
FakeEventType._DEFAULT = EVENT_TYPES["BIRTH"]  # type: ignore[attr-defined]
FakeEventType._CUSTOM = EVENT_TYPES["CUSTOM"]  # type: ignore[attr-defined]


class FakeRoleType:
    def __init__(self, value: Any = None) -> None:
        if isinstance(value, tuple):
            self.value, self.string = value
        else:
            self.value, self.string = (1 if value is None else value), ""

    def get_object_state(self) -> dict[str, Any]:
        return {"_class": "EventRoleType", "value": self.value, "string": self.string}

    def __eq__(self, other: object) -> bool:
        if isinstance(other, FakeRoleType):
            return (self.value, self.string) == (other.value, other.string)
        return NotImplemented

    def __hash__(self) -> int:
        return hash((self.value, self.string))

    def __str__(self) -> str:
        if self.value == CUSTOM:
            return self.string
        named = {value: key for key, value in ROLE_TYPES.items()}.get(self.value, "Unknown")
        return named.capitalize()


for _attribute, _value in ROLE_TYPES.items():
    setattr(FakeRoleType, _attribute, _value)


class LinkEventRef:
    """An ``EventRef``: its own privacy, role, citations and notes."""

    def __init__(
        self,
        ref: str = "",
        role: str = "Primary",
        *,
        private: bool = False,
        citations: tuple[str, ...] = (),
        notes: tuple[str, ...] = (),
        log: Log = QUIET,
    ) -> None:
        self.ref = ref
        self.role = FakeRoleType(ROLE_TYPES.get(role.upper())) if role else FakeRoleType()
        if role and role.upper() not in ROLE_TYPES:
            self.role = FakeRoleType((CUSTOM, role))
        self.private = private
        self.citation_list = list(citations)
        self.note_list = list(notes)
        self._log = log

    def get_role(self) -> FakeRoleType:
        return self.role

    def set_role(self, role: FakeRoleType) -> None:
        self._log("eventref", "set_role", str(role))
        self.role = role

    def get_privacy(self) -> bool:
        return self.private

    def get_citation_list(self) -> list[str]:
        return list(self.citation_list)

    def get_note_list(self) -> list[str]:
        return list(self.note_list)

    def is_equal(self, other: Any) -> bool:
        return state_of(self) == state_of(other)

    def get_object_state(self) -> dict[str, Any]:
        return {
            "_class": "EventRef",
            "private": self.private,
            "citation_list": self.citation_list,
            "note_list": self.note_list,
            "attribute_list": [],
            "ref": self.ref,
            "role": self.role,
        }


def state_to_ref(state: dict[str, Any], log: Log = QUIET) -> LinkEventRef:
    """The test-side ``json_utils.data_to_object`` for an ``EventRef``."""
    ref = LinkEventRef(state["ref"], log=log)
    ref.role = FakeRoleType((state["role"]["value"], state["role"]["string"]))
    ref.private = state["private"]
    ref.citation_list = list(state["citation_list"])
    ref.note_list = list(state["note_list"])
    return ref


class LinkPerson:
    """A ``Person`` with Gramps 6.0.8's event-reference and slot behaviour."""

    def __init__(
        self,
        handle: str,
        gramps_id: str,
        given: str,
        *refs: LinkEventRef,
        birth: int = -1,
        death: int = -1,
        private: bool = False,
        parent_families: tuple[str, ...] = (),
        log: Log = QUIET,
    ) -> None:
        self.handle = handle
        self.gramps_id = gramps_id
        self.primary_name = FakeName(given, ("Larkwell",))
        self.event_ref_list = list(refs)
        self.birth_ref_index = birth
        self.death_ref_index = death
        self.private = private
        self.parent_family_list = list(parent_families)
        self._log = log

    # reads
    def get_handle(self) -> str:
        return self.handle

    def get_gramps_id(self) -> str:
        return self.gramps_id

    def get_privacy(self) -> bool:
        return self.private

    def get_primary_name(self) -> FakeName:
        return self.primary_name

    def get_alternate_names(self) -> list[Any]:
        return []

    def get_citation_list(self) -> list[str]:
        return []

    def get_event_ref_list(self) -> list[LinkEventRef]:
        # ⭐ The live list, as Gramps hands it back.
        return self.event_ref_list

    def get_parent_family_handle_list(self) -> list[str]:
        # ⭐ The live list, as Gramps hands it back (G4 PR 2).
        return self.parent_family_list

    def set_parent_family_handle_list(self, handles: list[str]) -> None:
        self._log("person", "set_parent_family_handle_list", list(handles))
        self.parent_family_list = handles

    def get_birth_ref(self) -> LinkEventRef | None:
        if 0 <= self.birth_ref_index < len(self.event_ref_list):
            return self.event_ref_list[self.birth_ref_index]
        return None

    def get_death_ref(self) -> LinkEventRef | None:
        if 0 <= self.death_ref_index < len(self.event_ref_list):
            return self.event_ref_list[self.death_ref_index]
        return None

    # writes, each Gramps 6.0.8's own logic
    def set_event_ref_list(self, refs: list[LinkEventRef]) -> None:
        self._log("person", "set_event_ref_list", [r.ref for r in refs])
        self.event_ref_list = refs

    def add_event_ref(self, ref: LinkEventRef) -> None:
        self._log("person", "add_event_ref", ref.ref)
        if not any(ref.is_equal(held) for held in self.event_ref_list):
            self.event_ref_list.append(ref)

    def _set_slot(self, slot: str, ref: LinkEventRef | None) -> None:
        self._log("person", f"set_{slot}_ref", None if ref is None else ref.ref)
        if ref is None:
            setattr(self, f"{slot}_ref_index", -1)
            return
        for index, held in enumerate(self.event_ref_list):
            if ref.is_equal(held):
                setattr(self, f"{slot}_ref_index", index)
                return
        self.event_ref_list.append(ref)
        setattr(self, f"{slot}_ref_index", len(self.event_ref_list) - 1)

    def set_birth_ref(self, ref: LinkEventRef | None) -> None:
        self._set_slot("birth", ref)

    def set_death_ref(self, ref: LinkEventRef | None) -> None:
        self._set_slot("death", ref)

    def get_object_state(self) -> dict[str, Any]:
        return {
            "_class": "Person",
            "handle": self.handle,
            "gramps_id": self.gramps_id,
            "private": self.private,
            "primary_name": self.primary_name,
            "event_ref_list": self.event_ref_list,
            "birth_ref_index": self.birth_ref_index,
            "death_ref_index": self.death_ref_index,
            "parent_family_list": self.parent_family_list,
        }


class FakeDate:
    def is_empty(self) -> bool:
        return True

    def get_object_state(self) -> dict[str, Any]:
        return {"_class": "Date", "text": ""}


class LinkEvent:
    """An ``Event``: a type, its own citations, notes and place."""

    def __init__(
        self,
        handle: str = "",
        gramps_id: str = "",
        *,
        kind: Any = "Census",
        description: str = "",
        place: str = "",
        citations: tuple[str, ...] = (),
        notes: tuple[str, ...] = (),
        private: bool = False,
        log: Log = QUIET,
    ) -> None:
        self.handle = handle
        self.gramps_id = gramps_id
        self.type = kind if isinstance(kind, FakeEventType) else event_type(kind)
        self.description = description
        self.place = place
        self.citation_list = list(citations)
        self.note_list = list(notes)
        self.private = private
        self.date = FakeDate()
        self._log = log

    def get_handle(self) -> str:
        return self.handle

    def get_gramps_id(self) -> str:
        return self.gramps_id

    def get_privacy(self) -> bool:
        return self.private

    def get_type(self) -> FakeEventType:
        return self.type

    def set_type(self, kind: FakeEventType) -> None:
        self.type = kind

    def get_date_object(self) -> FakeDate:
        return self.date

    def set_date_object(self, date: Any) -> None:
        self.date = date

    def get_description(self) -> str:
        return self.description

    def set_description(self, text: str) -> None:
        self.description = text

    def get_place_handle(self) -> str:
        return self.place

    def set_place_handle(self, handle: str) -> None:
        self.place = handle

    def get_citation_list(self) -> list[str]:
        return list(self.citation_list)

    def get_note_list(self) -> list[str]:
        return list(self.note_list)

    def get_object_state(self) -> dict[str, Any]:
        return {
            "_class": "Event",
            "handle": self.handle,
            "gramps_id": self.gramps_id,
            "type": self.type,
            "description": self.description,
            "place": self.place,
            "citation_list": self.citation_list,
            "note_list": self.note_list,
            "private": self.private,
        }


def event_type(kind: str) -> FakeEventType:
    """``"Birth"`` to the built-in type; ``"custom:Birth"`` to a CUSTOM type of that text."""
    if kind.startswith("custom:"):
        return FakeEventType((CUSTOM, kind[len("custom:") :]))
    return FakeEventType(EVENT_TYPES[kind.upper()])


def state_to_event(state: dict[str, Any]) -> LinkEvent:
    """The test-side ``json_utils.data_to_object`` for an ``Event``."""
    event = LinkEvent(state["handle"], state["gramps_id"])
    event.type = FakeEventType((state["type"]["value"], state["type"]["string"]))
    event.description = state["description"]
    event.place = state["place"]
    event.citation_list = list(state["citation_list"])
    event.note_list = list(state["note_list"])
    event.private = state["private"]
    return event


CHILD_REF_TYPES = dict(
    NONE=0, BIRTH=1, ADOPTED=2, STEPCHILD=3, SPONSORED=4, FOSTER=5, UNKNOWN=6, CUSTOM=7
)
"""``ChildRefType``'s attributes, with Gramps 6.0.8's values (G4 PR 2 probe)."""

CHILD_KEYS = {0: "None", 1: "Birth", 2: "Adopted", 3: "Stepchild", 4: "Sponsored", 5: "Foster"}
CHILD_KEYS[6] = "Unknown"


class FakeChildRefType:
    """A ``ChildRefType`` shaped as the G4 PR 2 probe measured Gramps 6.0.8's.

    ``xml_str`` is the CUSTOM text for a custom type (so a custom "Adopted" reads
    "Adopted"), the untranslated name for a mapped value, and "Unknown" for any
    other value. ``_CUSTOM = 7`` and ``_DEFAULT = 1`` (Birth), as measured.
    """

    _CUSTOM = 7
    _DEFAULT = 1

    def __init__(self, value: Any = None) -> None:
        if isinstance(value, tuple):
            self.value, self.string = value
        else:
            self.value, self.string = (self._DEFAULT if value is None else value), ""

    def is_custom(self) -> bool:
        return self.value == self._CUSTOM

    def xml_str(self) -> str:
        return self.string if self.is_custom() else CHILD_KEYS.get(self.value, "Unknown")

    def __eq__(self, other: object) -> bool:
        if isinstance(other, int):
            return self.value == other
        if isinstance(other, FakeChildRefType):
            return (self.value, self.string) == (other.value, other.string)
        return NotImplemented

    def __hash__(self) -> int:
        return hash((self.value, self.string))

    def get_object_state(self) -> dict[str, Any]:
        return {"_class": "ChildRefType", "value": self.value, "string": self.string}

    def __str__(self) -> str:
        return self.xml_str()


for _attribute, _value in CHILD_REF_TYPES.items():
    setattr(FakeChildRefType, _attribute, _value)


def child_type(relation: Any) -> FakeChildRefType:
    """``"Adopted"`` to the built-in type; ``""`` or ``"None"`` to NONE; ``"custom:X"``."""
    if isinstance(relation, FakeChildRefType):
        return FakeChildRefType((relation.value, relation.string))
    if isinstance(relation, int):
        return FakeChildRefType(relation)
    if relation.startswith("custom:"):
        return FakeChildRefType((CHILD_REF_TYPES["CUSTOM"], relation[len("custom:") :]))
    return FakeChildRefType(CHILD_REF_TYPES[(relation or "None").upper()])


class LinkChildRef:
    """A ``ChildRef``: the child's handle, both relations, its own privacy, citations, notes."""

    def __init__(
        self,
        ref: str = "",
        father: Any = "Birth",
        mother: Any = "Birth",
        *,
        private: bool = False,
        citations: tuple[str, ...] = (),
        notes: tuple[str, ...] = (),
        log: Log = QUIET,
    ) -> None:
        self.ref = ref
        self.frel = child_type(father)
        self.mrel = child_type(mother)
        self.private = private
        self.citation_list = list(citations)
        self.note_list = list(notes)
        self._log = log

    def get_father_relation(self) -> FakeChildRefType:
        return self.frel

    def get_mother_relation(self) -> FakeChildRefType:
        return self.mrel

    def set_father_relation(self, relation: FakeChildRefType) -> None:
        # ⭐ Gramps' ``frel.set(rel)``: the value is COPIED (measured, PR 2 probe).
        self._log("childref", "set_father_relation", relation.value)
        self.frel = child_type(relation)

    def set_mother_relation(self, relation: FakeChildRefType) -> None:
        self._log("childref", "set_mother_relation", relation.value)
        self.mrel = child_type(relation)

    def get_privacy(self) -> bool:
        return self.private

    def get_citation_list(self) -> list[str]:
        return list(self.citation_list)

    def get_note_list(self) -> list[str]:
        return list(self.note_list)

    def get_object_state(self) -> dict[str, Any]:
        return {
            "_class": "ChildRef",
            "private": self.private,
            "citation_list": self.citation_list,
            "note_list": self.note_list,
            "ref": self.ref,
            "frel": self.frel,
            "mrel": self.mrel,
        }


def state_to_child_ref(state: dict[str, Any], log: Log = QUIET) -> LinkChildRef:
    """The test-side ``json_utils.data_to_object`` for a ``ChildRef``."""
    ref = LinkChildRef(state["ref"], log=log)
    ref.frel = FakeChildRefType((state["frel"]["value"], state["frel"]["string"]))
    ref.mrel = FakeChildRefType((state["mrel"]["value"], state["mrel"]["string"]))
    ref.private = state["private"]
    ref.citation_list = list(state["citation_list"])
    ref.note_list = list(state["note_list"])
    return ref


class LinkFamily:
    def __init__(
        self,
        handle: str,
        gramps_id: str,
        *refs: LinkEventRef,
        private: bool = False,
        children: tuple[LinkChildRef, ...] = (),
        log: Log = QUIET,
    ) -> None:
        self.handle = handle
        self.gramps_id = gramps_id
        self.event_ref_list = list(refs)
        self.private = private
        self.child_ref_list = list(children)
        self._log = log

    def get_handle(self) -> str:
        return self.handle

    def get_gramps_id(self) -> str:
        return self.gramps_id

    def get_privacy(self) -> bool:
        return self.private

    def get_event_ref_list(self) -> list[LinkEventRef]:
        return self.event_ref_list

    def get_father_handle(self) -> str:
        return ""

    def get_mother_handle(self) -> str:
        return ""

    def get_child_ref_list(self) -> list[LinkChildRef]:
        # ⭐ The live list, as Gramps hands it back (G4 PR 2).
        return self.child_ref_list

    def set_child_ref_list(self, refs: list[LinkChildRef]) -> None:
        self._log("family", "set_child_ref_list", [r.ref for r in refs])
        self.child_ref_list = refs

    def get_object_state(self) -> dict[str, Any]:
        return {
            "_class": "Family",
            "handle": self.handle,
            "gramps_id": self.gramps_id,
            "private": self.private,
            "event_ref_list": self.event_ref_list,
            "child_ref_list": self.child_ref_list,
        }


class LinkRecord:
    """A citation, note or place the event points at."""

    def __init__(self, handle: str, gramps_id: str, *, private: bool = False) -> None:
        self.handle = handle
        self.gramps_id = gramps_id
        self.private = private

    def get_handle(self) -> str:
        return self.handle

    def get_gramps_id(self) -> str:
        return self.gramps_id

    def get_privacy(self) -> bool:
        return self.private


class LinkTree:
    """People, events, families and their references, keyed; every mutation logged."""

    def __init__(
        self,
        *records: Any,
        log: Log = QUIET,
        backlinks_fail: bool = False,
        extra_backlinks: dict[str, list[tuple[str, str]]] | None = None,
    ) -> None:
        self.people = {r.handle: r for r in records if isinstance(r, LinkPerson)}
        self.events = {r.handle: r for r in records if isinstance(r, LinkEvent)}
        self.families = {r.handle: r for r in records if isinstance(r, LinkFamily)}
        self.others = {r.handle: r for r in records if isinstance(r, LinkRecord)}
        self.log = log
        self.backlinks_fail = backlinks_fail
        self.extra_backlinks = dict(extra_backlinks or {})
        """Backlinks of another class, by event handle: a Note whose text links to the
        event is one (G4 PR 1 probe on Gramps 6.0.8, /code-review r1)."""

    def get_person_from_gramps_id(self, gramps_id: str) -> Any:
        return next((p for p in self.people.values() if p.gramps_id == gramps_id), None)

    def get_person_from_handle(self, handle: str) -> Any:
        return self.people.get(handle)

    def get_event_from_gramps_id(self, gramps_id: str) -> Any:
        return next((e for e in self.events.values() if e.gramps_id == gramps_id), None)

    def get_event_from_handle(self, handle: str) -> Any:
        return self.events.get(handle)

    def get_family_from_handle(self, handle: str) -> Any:
        return self.families.get(handle)

    def get_family_from_gramps_id(self, gramps_id: str) -> Any:
        return next((f for f in self.families.values() if f.gramps_id == gramps_id), None)

    def get_citation_from_handle(self, handle: str) -> Any:
        return self.others.get(handle)

    def get_note_from_handle(self, handle: str) -> Any:
        return self.others.get(handle)

    def get_place_from_handle(self, handle: str) -> Any:
        return self.others.get(handle)

    def find_backlink_handles(self, handle: str) -> list[tuple[str, str]]:
        if self.backlinks_fail:
            raise RuntimeError("the reference table could not be read")
        found = [
            ("Person", person.handle)
            for person in self.people.values()
            if any(ref.ref == handle for ref in person.event_ref_list)
        ]
        found += [
            ("Family", family.handle)
            for family in self.families.values()
            if any(ref.ref == handle for ref in family.event_ref_list)
        ]
        return found + list(self.extra_backlinks.get(handle, []))

    def commit_person(self, person: LinkPerson, _trans: Any) -> None:
        self.log("tree", "commit_person", person.gramps_id)

    def commit_family(self, family: LinkFamily, _trans: Any) -> None:
        self.log("tree", "commit_family", family.gramps_id)

    def commit_event(self, event: LinkEvent, _trans: Any) -> None:
        self.log("tree", "commit_event", event.gramps_id)

    def remove_event(self, handle: str, _trans: Any) -> None:
        self.log("tree", "remove_event", self.events[handle].gramps_id)
        del self.events[handle]

    def add_event(self, event: LinkEvent, _trans: Any, set_gid: bool = True) -> str:
        """Gramps' ``_add_base``: a set handle is kept; ``set_gid=False`` keeps the ID."""
        self.log("tree", "add_event", event.gramps_id or "(new)")
        if not event.handle:
            event.handle = f"H_EN{len(self.events) + 900}"
        if set_gid or not event.gramps_id:
            event.gramps_id = f"E{len(self.events) + 900:04d}"
        self.events[event.handle] = event
        return event.handle


def install_link_gramps(monkeypatch: pytest.MonkeyPatch, log: Log) -> None:
    """``install_fake_gramps``, plus ``EventRef``, ``EventType``, ``EventRoleType``, ``Event``."""
    install_fake_gramps(monkeypatch, log)
    lib = sys.modules["gramps.gen.lib"]

    def make_ref() -> LinkEventRef:
        return LinkEventRef(log=log)

    def make_event() -> LinkEvent:
        return LinkEvent(log=log)

    lib.EventRef = make_ref  # type: ignore[attr-defined]
    lib.Event = make_event  # type: ignore[attr-defined]
    lib.EventType = FakeEventType  # type: ignore[attr-defined]
    lib.EventRoleType = FakeRoleType  # type: ignore[attr-defined]
    lib.ChildRefType = FakeChildRefType  # type: ignore[attr-defined]

    db = sys.modules["gramps.gen.db"]
    original = db.DbTxn  # type: ignore[attr-defined]

    class DbTxn(original):  # type: ignore[misc, valid-type]
        def __len__(self) -> int:
            return sum(1 for call in log.calls if call[1].startswith(("commit_", "remove_")))

    db.DbTxn = DbTxn  # type: ignore[attr-defined]


def state_of(obj: Any) -> Any:
    """A whole record in the JSON object form, for before/after comparisons."""
    if obj is None or isinstance(obj, (bool, float, int, str)):
        return obj
    if isinstance(obj, (list, tuple)):
        return [state_of(item) for item in obj]
    return {key: state_of(value) for key, value in obj.get_object_state().items()}
