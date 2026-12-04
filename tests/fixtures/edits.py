"""Fake Gramps objects for the C2 edit tests: names, people, and a tree that records.

⭐ **Shaped like Gramps 6.0.8, as the PR 1 probe measured it**: a ``Name`` holds
citations and notes, ``get_primary_name`` and ``get_alternate_names`` hand back
the live objects, and ``get_object_state`` is the JSON object form the digest and
the restore payloads are taken from. ``state_to_name`` is the test-side
``json_utils.data_to_object``.

⛔ **Every MUTATING call on a record or one of its names is logged**, so E2 can
assert the exact set of calls an edit makes. Reads are not logged.

⚠️ Every name and ID here is invented. Keyword arguments, never JSON-shaped
literals, because ``pii_guard`` scans committed content.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from types import ModuleType
from typing import Any

import pytest

from gramps_live_api.core import _name_types

TYPE_VALUES = {key: value for _attribute, value, key in _name_types.NAME_TYPE_ROWS}
TYPE_KEYS = {value: key for key, value in TYPE_VALUES.items()}
CUSTOM = 0


class Log:
    """Every mutating call, as ``(owner label, method, argument)``."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any]] = []

    def __call__(self, owner: str, method: str, argument: Any = None) -> None:
        self.calls.append((owner, method, argument))


QUIET = Log()


class FakeNameType:
    """``gramps.gen.lib.NameType``, built from the frozen table's rows."""

    def __init__(self, value: Any = None) -> None:
        if isinstance(value, tuple):
            self.value, self.string = value
        else:
            self.value, self.string = (TYPE_VALUES["Birth Name"] if value is None else value), ""

    def is_custom(self) -> bool:
        return self.value == CUSTOM

    def xml_str(self) -> str:
        return self.string if self.is_custom() else TYPE_KEYS.get(self.value, "Unknown")

    def get_object_state(self) -> dict[str, Any]:
        return {"_class": "NameType", "value": self.value, "string": self.string}

    def __str__(self) -> str:
        """Gramps prints the LOCALISED label; in an English locale that is the key."""
        return self.xml_str()


for _attribute, _value, _key in _name_types.NAME_TYPE_ROWS:
    setattr(FakeNameType, _attribute, _value)


class FakeSurname:
    def __init__(self, surname: str = "", *, prefix: str = "", log: Log = QUIET) -> None:
        self.surname = surname
        self.prefix = prefix
        self.connector = ""
        self.primary = True
        self._log = log

    def get_surname(self) -> str:
        return self.surname

    def set_surname(self, value: str) -> None:
        self._log("surname", "set_surname", value)
        self.surname = value

    def get_prefix(self) -> str:
        return self.prefix

    def get_connector(self) -> str:
        return self.connector

    def get_object_state(self) -> dict[str, Any]:
        return {
            "_class": "Surname",
            "surname": self.surname,
            "prefix": self.prefix,
            "primary": self.primary,
            "connector": self.connector,
        }


class FakeName:
    def __init__(
        self,
        given: str = "",
        surnames: tuple[str, ...] = (),
        kind: str = "Birth Name",
        *,
        suffix: str = "",
        private: bool = False,
        citations: tuple[str, ...] = (),
        notes: tuple[str, ...] = (),
        custom: str = "",
        log: Log = QUIET,
        label: str = "name",
    ) -> None:
        self.first_name = given
        self.surname_list = [FakeSurname(each, log=log) for each in surnames]
        self.type = FakeNameType((CUSTOM, custom)) if custom else FakeNameType(TYPE_VALUES[kind])
        self.suffix = suffix
        self.private = private
        self.citation_list = list(citations)
        self.note_list = list(notes)
        self.call = ""
        self._log = log
        self._label = label

    # reads
    def get_first_name(self) -> str:
        return self.first_name

    def get_surname(self) -> str:
        return self.surname_list[0].surname if self.surname_list else ""

    def get_surname_list(self) -> list[FakeSurname]:
        return self.surname_list

    def get_type(self) -> FakeNameType:
        return self.type

    def get_privacy(self) -> bool:
        return self.private

    def get_citation_list(self) -> list[str]:
        return list(self.citation_list)

    def get_note_list(self) -> list[str]:
        return list(self.note_list)

    def get_suffix(self) -> str:
        return self.suffix

    def get_title(self) -> str:
        return ""

    def get_call_name(self) -> str:
        return self.call

    # writes
    def set_first_name(self, value: str) -> None:
        self._log(self._label, "set_first_name", value)
        self.first_name = value

    def add_surname(self, surname: FakeSurname) -> None:
        self._log(self._label, "add_surname", surname.surname)
        self.surname_list.append(surname)

    def set_surname_list(self, surnames: list[FakeSurname]) -> None:
        self._log(self._label, "set_surname_list", [s.surname for s in surnames])
        self.surname_list = list(surnames)

    def set_type(self, kind: FakeNameType) -> None:
        self._log(self._label, "set_type", kind.value)
        self.type = kind

    def add_citation(self, handle: str) -> bool:
        if handle in self.citation_list:
            return False
        self._log(self._label, "add_citation", handle)
        self.citation_list.append(handle)
        return True

    def get_object_state(self) -> dict[str, Any]:
        return {
            "_class": "Name",
            "private": self.private,
            "surname_list": self.surname_list,
            "citation_list": self.citation_list,
            "note_list": self.note_list,
            "date": None,
            "first_name": self.first_name,
            "suffix": self.suffix,
            "title": "",
            "type": self.type,
            "group_as": "",
            "sort_as": 0,
            "display_as": 0,
            "call": self.call,
            "nick": "",
            "famnick": "",
        }


def state_to_name(state: dict[str, Any], log: Log = QUIET) -> FakeName:
    """The test-side ``json_utils.data_to_object`` for a ``Name``."""
    name = FakeName(log=log)
    name.private = state["private"]
    name.surname_list = []
    for surname in state["surname_list"]:
        each = FakeSurname(surname["surname"], prefix=surname["prefix"], log=log)
        each.primary = surname["primary"]
        each.connector = surname["connector"]
        name.surname_list.append(each)
    name.citation_list = list(state["citation_list"])
    name.note_list = list(state["note_list"])
    name.first_name = state["first_name"]
    name.suffix = state["suffix"]
    name.type = FakeNameType((state["type"]["value"], state["type"]["string"]))
    name.call = state["call"]
    return name


class FakePerson:
    def __init__(
        self,
        handle: str,
        gramps_id: str,
        primary: FakeName,
        alternates: tuple[FakeName, ...] = (),
        *,
        private: bool = False,
        citations: tuple[str, ...] = (),
        log: Log = QUIET,
    ) -> None:
        self.handle = handle
        self.gramps_id = gramps_id
        self.primary_name = primary
        self.alternate_names = list(alternates)
        self.private = private
        self.citation_list = list(citations)
        self._log = log

    def get_handle(self) -> str:
        return self.handle

    def get_gramps_id(self) -> str:
        return self.gramps_id

    def get_privacy(self) -> bool:
        return self.private

    def get_primary_name(self) -> FakeName:
        return self.primary_name

    def get_alternate_names(self) -> list[FakeName]:
        # ⭐ The live list, as Gramps 6.0.8 hands it back (probe).
        return self.alternate_names

    def set_alternate_names(self, names: list[FakeName]) -> None:
        self._log("person", "set_alternate_names", [n.first_name for n in names])
        self.alternate_names = list(names)

    def get_citation_list(self) -> list[str]:
        return list(self.citation_list)

    def add_citation(self, handle: str) -> bool:
        if handle in self.citation_list:
            return False
        self._log("person", "add_citation", handle)
        self.citation_list.append(handle)
        return True

    def get_birth_ref(self) -> None:
        return None

    def get_event_ref_list(self) -> list[Any]:
        return []

    def get_object_state(self) -> dict[str, Any]:
        return {
            "_class": "Person",
            "handle": self.handle,
            "gramps_id": self.gramps_id,
            "private": self.private,
            "primary_name": self.primary_name,
            "alternate_names": self.alternate_names,
            "citation_list": self.citation_list,
        }


class FakeRecord:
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


class FakeSource(FakeRecord):
    """What the writer creates for a new source."""

    def __init__(self) -> None:
        super().__init__("", "")
        self.title = ""

    def set_title(self, title: str) -> None:
        self.title = title

    def set_author(self, _author: str) -> None:
        pass

    def set_publication_info(self, _info: str) -> None:
        pass


class FakeCitation(FakeRecord):
    """What the writer creates for a new citation."""

    def __init__(self) -> None:
        super().__init__("", "")
        self.source = ""
        self.page = ""

    def set_reference_handle(self, handle: str) -> None:
        self.source = handle

    def set_page(self, page: str) -> None:
        self.page = page


class FakeTree:
    """People, sources, citations and notes, keyed; every commit logged."""

    def __init__(self, *people: FakePerson, log: Log = QUIET) -> None:
        self.people = {person.handle: person for person in people}
        self.citations: dict[str, FakeRecord] = {}
        self.sources: dict[str, FakeRecord] = {}
        self.notes: dict[str, FakeRecord] = {}
        self.log = log

    def add_source(self, source: FakeSource, _trans: Any) -> str:
        source.handle = f"H_S{len(self.sources) + 900}"
        source.gramps_id = f"S{len(self.sources) + 900:04d}"
        self.sources[source.handle] = source
        return source.handle

    def add_citation(self, citation: FakeCitation, _trans: Any) -> str:
        citation.handle = f"H_C{len(self.citations) + 900}"
        citation.gramps_id = f"C{len(self.citations) + 900:04d}"
        self.citations[citation.handle] = citation
        return citation.handle

    def get_source_from_handle(self, handle: str) -> Any:
        return self.sources.get(handle)

    def delete_citation(self, gramps_id: str) -> None:
        """Gramps' delete: the record goes, and so does every reference to it."""
        handle = next(h for h, c in self.citations.items() if c.gramps_id == gramps_id)
        del self.citations[handle]
        for person in self.people.values():
            person.citation_list = [h for h in person.citation_list if h != handle]
            for name in [person.primary_name, *person.alternate_names]:
                name.citation_list = [h for h in name.citation_list if h != handle]

    def delete_source(self, gramps_id: str) -> None:
        handle = next(h for h, s in self.sources.items() if s.gramps_id == gramps_id)
        del self.sources[handle]

    def add_citation_record(self, record: FakeRecord) -> None:
        self.citations[record.handle] = record

    def add_note_record(self, record: FakeRecord) -> None:
        self.notes[record.handle] = record

    def get_person_from_gramps_id(self, gramps_id: str) -> Any:
        return next((p for p in self.people.values() if p.gramps_id == gramps_id), None)

    def get_person_from_handle(self, handle: str) -> Any:
        return self.people.get(handle)

    def get_citation_from_handle(self, handle: str) -> Any:
        return self.citations.get(handle)

    def get_note_from_handle(self, handle: str) -> Any:
        return self.notes.get(handle)

    def get_citation_from_gramps_id(self, gramps_id: str) -> Any:
        return next((c for c in self.citations.values() if c.gramps_id == gramps_id), None)

    def get_event_from_handle(self, handle: str) -> Any:
        return None

    def commit_person(self, person: FakePerson, _trans: Any) -> None:
        self.log("tree", "commit_person", person.gramps_id)


def state_of_person(person: FakePerson) -> Any:
    """The whole record, in the JSON object form, for before/after comparisons."""

    def walk(obj: Any) -> Any:
        if obj is None or isinstance(obj, (bool, float, int, str)):
            return obj
        if isinstance(obj, (list, tuple)):
            return [walk(item) for item in obj]
        return {key: walk(value) for key, value in obj.get_object_state().items()}

    return walk(person)


def install_fake_gramps(monkeypatch: pytest.MonkeyPatch, log: Log) -> None:
    """Just enough of ``gramps`` for ``write`` to run an edit-only graph.

    ``Name`` and ``Surname`` construct the fakes above, logging into ``log``.
    """

    class DbTxn:
        def __init__(self, _title: str, _database: Any) -> None:
            self.commits = 0

        def __enter__(self) -> DbTxn:
            return self

        def __exit__(self, *_exc: Any) -> bool:
            return False

        def __len__(self) -> int:
            return sum(1 for call in log.calls if call[1] == "commit_person")

    def make_name() -> FakeName:
        return FakeName(log=log, label="added name")

    def make_surname() -> FakeSurname:
        return FakeSurname(log=log)

    gramps = ModuleType("gramps")
    gen = ModuleType("gramps.gen")
    database = ModuleType("gramps.gen.db")
    lib = ModuleType("gramps.gen.lib")
    database.DbTxn = DbTxn  # type: ignore[attr-defined]
    for name in (
        "ChildRef",
        "Event",
        "EventRef",
        "Family",
        "Note",
        "NoteType",
        "Place",
        "PlaceName",
    ):
        setattr(lib, name, type(name, (), {}))
    lib.Citation = FakeCitation  # type: ignore[attr-defined]
    lib.Source = FakeSource  # type: ignore[attr-defined]
    lib.Person = type("Person", (), dict(MALE=1, FEMALE=0, UNKNOWN=2))  # type: ignore[attr-defined]
    lib.Name = make_name  # type: ignore[attr-defined]
    lib.Surname = make_surname  # type: ignore[attr-defined]
    lib.NameType = FakeNameType  # type: ignore[attr-defined]
    gramps.gen = gen  # type: ignore[attr-defined]
    gen.db = database  # type: ignore[attr-defined]
    gen.lib = lib  # type: ignore[attr-defined]
    for name, module in (
        ("gramps", gramps),
        ("gramps.gen", gen),
        ("gramps.gen.db", database),
        ("gramps.gen.lib", lib),
    ):
        monkeypatch.setitem(sys.modules, name, module)


class DbState:
    def __init__(self, db: Any) -> None:
        self.db = db


def writer_module(name: str) -> Any:
    """The REAL writer module, loaded from the plugin directory under ``name``."""
    import importlib.util

    from tests.fixtures.host_sources import REPOSITORY_ROOT

    specification = importlib.util.spec_from_file_location(
        name, REPOSITORY_ROOT / "gramps_plugin" / "gramps_live_api_writer.py"
    )
    assert specification is not None and specification.loader is not None
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


def iter_calls(log: Log, method: str) -> Iterator[tuple[str, str, Any]]:
    return (call for call in log.calls if call[1] == method)
