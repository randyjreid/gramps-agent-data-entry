"""``read_record``: one record by its Gramps ID, against a fake tree.

⭐ **Use-derived.** A guessed source ID could not be checked, because every read
needed a text term; and removing duplicate events needed each event's citations
and who else is on it, which took one call per event and could not be had at all
for the participants.

⚠️ **Everything here is invented**: the names, the places, the sources and the
IDs. The fakes return OBJECTS from ``get_type``, ``get_role`` and
``get_date_object``, the way Gramps does, so a value that reaches the wire
without being converted to text fails ``json.dumps`` here (G2-9).

Criteria G2-1 to G2-9 and build notes R3-1 and R3-2 are named in each test, and
so are the family-read criteria F1 to F4 and build note R2-1 (M4).
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import pytest

from gramps_live_api.host import accessor, httpd, reads
from tests.fixtures.host import FakeDbState, ask, running_host

# ---------------------------------------------------------------------------
# Fakes. Each getter the accessor calls, and nothing else.
# ---------------------------------------------------------------------------


class FakeType:
    """An ``EventType`` / ``NameType`` / ``EventRoleType``: an object that prints."""

    def __init__(self, text: str) -> None:
        self.text = text

    def __str__(self) -> str:
        return self.text


class FakeDate:
    """A Gramps ``Date``: an object, empty or not."""

    def __init__(self, text: str = "") -> None:
        self.text = text

    def is_empty(self) -> bool:
        return not self.text

    def get_year(self) -> int:
        return int(self.text[:4]) if self.text[:4].isdigit() else 0

    def __str__(self) -> str:
        return self.text


@dataclass
class FakeName:
    first: str
    surname: str
    kind: str = "Birth Name"
    private: bool = False

    def get_privacy(self) -> bool:
        return self.private

    def get_first_name(self) -> str:
        return self.first

    def get_surname(self) -> str:
        return self.surname

    def get_surname_list(self) -> list[Any]:
        return []

    def get_type(self) -> FakeType:
        return FakeType(self.kind)


class FakeRelation(FakeType):
    """A ``ChildRefType``: an object that prints, carrying its integer ``value``.

    Gramps' ``NONE`` is value 0 and prints as the (translated) word "None".
    """

    def __init__(self, text: str, value: int) -> None:
        super().__init__(text)
        self.value = value


@dataclass
class FakeRef:
    """An ``EventRef`` or ``ChildRef``: a handle, a role, and its own ``priv``.

    As a ``ChildRef`` it also carries ``frel`` and ``mrel``; a plain string is
    handed back as a ``FakeType`` object, the way Gramps hands back a
    ``ChildRefType``.
    """

    ref: str
    role: str | None = "Primary"
    private: bool = False
    father_relation: str | FakeType | None = "Birth"
    mother_relation: str | FakeType | None = "Birth"

    def get_privacy(self) -> bool:
        return self.private

    def get_role(self) -> FakeType | None:
        return None if self.role is None else FakeType(self.role)

    def get_father_relation(self) -> FakeType | None:
        return _as_type(self.father_relation)

    def get_mother_relation(self) -> FakeType | None:
        return _as_type(self.mother_relation)


def _as_type(value: str | FakeType | None) -> FakeType | None:
    return FakeType(value) if isinstance(value, str) else value


@dataclass
class FakeRecord:
    handle: str
    gramps_id: str
    private: bool = False

    def get_handle(self) -> str:
        return self.handle

    def get_gramps_id(self) -> str:
        return self.gramps_id

    def get_privacy(self) -> bool:
        return self.private


@dataclass
class FakePerson(FakeRecord):
    primary: FakeName = field(default_factory=lambda: FakeName("Tamsin", "Ashenmoor"))
    alternates: list[FakeName] = field(default_factory=list)
    events: list[FakeRef] = field(default_factory=list)
    families: list[str] = field(default_factory=list)
    parent_families: list[str] = field(default_factory=list)
    birth: FakeRef | None = None
    death: FakeRef | None = None

    def get_primary_name(self) -> FakeName:
        return self.primary

    def get_alternate_names(self) -> list[FakeName]:
        return list(self.alternates)

    def get_birth_ref(self) -> FakeRef | None:
        return self.birth

    def get_death_ref(self) -> FakeRef | None:
        return self.death

    def get_event_ref_list(self) -> list[FakeRef]:
        return list(self.events)

    def get_family_handle_list(self) -> list[str]:
        return list(self.families)

    def get_parent_family_handle_list(self) -> list[str]:
        return list(self.parent_families)


@dataclass
class FakeFamily(FakeRecord):
    father: str = ""
    mother: str = ""
    children: list[FakeRef] = field(default_factory=list)
    events: list[FakeRef] = field(default_factory=list)

    def get_father_handle(self) -> str:
        return self.father

    def get_mother_handle(self) -> str:
        return self.mother

    def get_child_ref_list(self) -> list[FakeRef]:
        return list(self.children)

    def get_event_ref_list(self) -> list[FakeRef]:
        return list(self.events)


@dataclass
class FakeEvent(FakeRecord):
    kind: str = "Residence"
    date: str = ""
    description: str = ""
    place: str = ""
    citations: list[str] = field(default_factory=list)

    def get_type(self) -> FakeType:
        return FakeType(self.kind)

    def get_date_object(self) -> FakeDate:
        return FakeDate(self.date)

    def get_description(self) -> str:
        return self.description

    def get_place_handle(self) -> str:
        return self.place

    def get_citation_list(self) -> list[str]:
        return list(self.citations)


@dataclass
class FakePlaceName:
    value: str

    def get_value(self) -> str:
        return self.value


@dataclass
class FakePlace(FakeRecord):
    name: str = "Invented Hollow"

    def get_name(self) -> FakePlaceName:
        return FakePlaceName(self.name)

    def get_title(self) -> str:
        return self.name

    def get_placeref_list(self) -> list[Any]:
        """A flat place: nothing encloses it (plan M8 reads the chain)."""
        return []


@dataclass
class FakeSource(FakeRecord):
    title: str = "Invented Register"
    author: str = ""

    def get_title(self) -> str:
        return self.title

    def get_author(self) -> str:
        return self.author


@dataclass
class FakeCitation(FakeRecord):
    page: str = "p. 7"
    source: str = ""

    def get_page(self) -> str:
        return self.page

    def get_reference_handle(self) -> str:
        return self.source

    def get_date_object(self) -> FakeDate:
        return FakeDate("")

    def get_media_list(self) -> list[Any]:
        """M9: a Gramps ``Citation`` always has a media list; this one is empty."""
        return []


@dataclass
class FakeNote(FakeRecord):
    text: str = "An invented note."

    def get(self) -> str:
        return self.text


KINDS = ("person", "family", "event", "place", "source", "citation", "note")


class FakeTree:
    """Keyed lookups and backlinks only.

    ⛔ **G2-5 lives in ``__getattr__``**: anything the accessor asks for that is
    not a keyed lookup -- an ``iter_*`` walk, a commit, an add -- raises, and is
    recorded so a test can say which one.
    """

    def __init__(self, *records: FakeRecord, extra_backlinks: dict[str, list] | None = None):
        self.by_kind: dict[str, list[FakeRecord]] = {kind: [] for kind in KINDS}
        for record in records:
            self.add(record)
        self.extra_backlinks = extra_backlinks or {}
        self.forbidden: list[str] = []

    def add(self, record: FakeRecord) -> None:
        kind = {
            FakePerson: "person",
            FakeFamily: "family",
            FakeEvent: "event",
            FakePlace: "place",
            FakeSource: "source",
            FakeCitation: "citation",
            FakeNote: "note",
        }[type(record)]
        self.by_kind[kind].append(record)

    def _by_id(self, kind: str, gramps_id: str) -> Any:
        return next((r for r in self.by_kind[kind] if r.gramps_id == gramps_id), None)

    def _by_handle(self, kind: str, handle: str) -> Any:
        return next((r for r in self.by_kind[kind] if r.handle == handle), None)

    def get_person_from_gramps_id(self, gramps_id: str) -> Any:
        return self._by_id("person", gramps_id)

    def get_family_from_gramps_id(self, gramps_id: str) -> Any:
        return self._by_id("family", gramps_id)

    def get_event_from_gramps_id(self, gramps_id: str) -> Any:
        return self._by_id("event", gramps_id)

    def get_place_from_gramps_id(self, gramps_id: str) -> Any:
        return self._by_id("place", gramps_id)

    def get_source_from_gramps_id(self, gramps_id: str) -> Any:
        return self._by_id("source", gramps_id)

    def get_citation_from_gramps_id(self, gramps_id: str) -> Any:
        return self._by_id("citation", gramps_id)

    def get_note_from_gramps_id(self, gramps_id: str) -> Any:
        return self._by_id("note", gramps_id)

    def get_media_from_gramps_id(self, gramps_id: str) -> Any:
        """M9: a keyed lookup, as in Gramps. This tree holds no media."""
        return None

    def get_person_from_handle(self, handle: str) -> Any:
        return self._by_handle("person", handle)

    def get_family_from_handle(self, handle: str) -> Any:
        return self._by_handle("family", handle)

    def get_event_from_handle(self, handle: str) -> Any:
        return self._by_handle("event", handle)

    def get_place_from_handle(self, handle: str) -> Any:
        return self._by_handle("place", handle)

    def get_source_from_handle(self, handle: str) -> Any:
        return self._by_handle("source", handle)

    def get_citation_from_handle(self, handle: str) -> Any:
        return self._by_handle("citation", handle)

    def find_backlink_handles(self, handle: str) -> Iterator[tuple[str, str]]:
        """``(class name, handle)`` pairs, like Gramps -- private referrers INCLUDED.

        The backlink table knows nothing of privacy, so neither does this.
        """
        for person in self.by_kind["person"]:
            if any(ref.ref == handle for ref in person.events):
                yield ("Person", person.handle)
        for family in self.by_kind["family"]:
            if any(ref.ref == handle for ref in family.events):
                yield ("Family", family.handle)
        yield from self.extra_backlinks.get(handle, [])

    def __getattr__(self, name: str) -> Any:
        self.__dict__.setdefault("forbidden", []).append(name)
        raise AssertionError(f"read_record asked the tree for {name!r}, which is not a lookup")


@pytest.fixture
def tree() -> Iterator[FakeTree]:
    database = FakeTree()
    accessor.bind(FakeDbState(db=database))
    yield database
    accessor.forget()


def section(record: reads.Record, name: str) -> reads.Found:
    return dict(record.sections)[name]


def ids(found: Any) -> list[str]:
    return [match.gramps_id for match in found.matches]


def one_of_each(private: bool = False) -> list[FakeRecord]:
    return [
        FakePerson("hp", "I0100", private=private),
        FakeFamily("hf", "F0100", private=private),
        FakeEvent("he", "E0100", private=private),
        FakePlace("hpl", "P0100", private=private),
        FakeSource("hs", "S0100", private=private),
        FakeCitation("hc", "C0100", private=private),
        FakeNote("hn", "N0100", private=private),
    ]


ID_OF = dict(
    zip(KINDS, ("I0100", "F0100", "E0100", "P0100", "S0100", "C0100", "N0100"), strict=True)
)


# ---------------------------------------------------------------------------
# G2-1: a private record is refused by name, for every kind, with or without kind
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("given", [True, False], ids=["kind-given", "kind-empty"])
@pytest.mark.parametrize("kind", KINDS)
def test_g2_1_a_private_record_is_refused_by_name(tree: FakeTree, kind: str, given: bool) -> None:
    for record in one_of_each(private=True):
        tree.add(record)

    with pytest.raises(reads.TargetIsPrivate) as refused:
        accessor.read_record(ID_OF[kind], kind if given else "")

    assert ID_OF[kind] in str(refused.value)


def test_g2_1_a_private_record_is_a_403_over_http(tmp_path: Path) -> None:
    database = FakeTree(FakeSource("hs", "S0100", private=True))
    with running_host(tmp_path, FakeDbState(db=database)) as (host, loop):
        answer = ask(host, loop, route=record_route("S0100"))

    assert answer.status == 403
    assert answer.body["error"] == httpd.TARGET_IS_PRIVATE


@pytest.mark.parametrize("kind", KINDS)
def test_g2_1_a_public_record_of_every_kind_is_found(tree: FakeTree, kind: str) -> None:
    for record in one_of_each():
        tree.add(record)

    record = accessor.read_record(ID_OF[kind])

    assert record.found and record.kind == kind and record.gramps_id == ID_OF[kind]


# ---------------------------------------------------------------------------
# G2-2: private items inside a public record are left out and not counted
# ---------------------------------------------------------------------------


def test_g2_2_a_private_alternate_name_is_dropped_and_not_counted(tree: FakeTree) -> None:
    tree.add(
        FakePerson(
            "hp",
            "I0001",
            alternates=[
                FakeName("Tamsin", "Ashenmore", kind="Also Known As"),
                FakeName("Tamsin", "Hiddenvale", private=True),
            ],
        )
    )

    names = section(accessor.read_record("I0001"), "names")

    shown = [match.display for match in names.matches]
    assert shown == ["Ashenmoor, Tamsin", "Ashenmore, Tamsin"]
    assert names.matched == 2
    assert names.matches[0].detail == {"type": "Birth Name", "primary": True}
    assert names.matches[1].detail == {"type": "Also Known As", "primary": False}


def test_g2_2_a_private_primary_name_is_withheld_in_display_and_no_alternate_promoted(
    tree: FakeTree,
) -> None:
    tree.add(
        FakePerson(
            "hp",
            "I0001",
            primary=FakeName("Tamsin", "Hiddenvale", private=True),
            alternates=[FakeName("Tamsin", "Ashenmore")],
        )
    )

    record = accessor.read_record("I0001")

    assert record.display == accessor.WITHHELD
    names = section(record, "names")
    assert [m.display for m in names.matches] == ["Ashenmore, Tamsin"]
    assert names.matches[0].detail["primary"] is False


def _person_with(*events: FakeRef) -> FakePerson:
    return FakePerson("hp", "I0001", events=list(events))


def test_g2_2_a_private_event_ref_on_the_person_is_dropped(tree: FakeTree) -> None:
    tree.add(_person_with(FakeRef("he1"), FakeRef("he2", private=True)))
    tree.add(FakeEvent("he1", "E0001"))
    tree.add(FakeEvent("he2", "E0002"))

    events = section(accessor.read_record("I0001"), "events")

    assert ids(events) == ["E0001"] and events.matched == 1


def test_g2_2_a_private_event_is_dropped(tree: FakeTree) -> None:
    tree.add(_person_with(FakeRef("he1"), FakeRef("he2")))
    tree.add(FakeEvent("he1", "E0001"))
    tree.add(FakeEvent("he2", "E0002", private=True))

    events = section(accessor.read_record("I0001"), "events")

    assert ids(events) == ["E0001"] and events.matched == 1


def test_g2_2_a_private_place_is_empty_in_display_and_place_id(tree: FakeTree) -> None:
    tree.add(_person_with(FakeRef("he1")))
    tree.add(FakeEvent("he1", "E0001", date="1901", place="hpl"))
    tree.add(FakePlace("hpl", "P0001", name="Secretmere", private=True))

    person = accessor.read_record("I0001")
    event = accessor.read_record("E0001")

    assert "Secretmere" not in section(person, "events").matches[0].display
    assert "Secretmere" not in event.display
    assert event.detail["place_id"] == ""


def test_g2_2_a_private_citation_is_dropped(tree: FakeTree) -> None:
    tree.add(FakeEvent("he1", "E0001", citations=["hc1", "hc2"]))
    tree.add(FakeCitation("hc1", "C0001"))
    tree.add(FakeCitation("hc2", "C0002", private=True))

    citations = section(accessor.read_record("E0001"), "citations")

    assert ids(citations) == ["C0001"] and citations.matched == 1


def test_g2_2_a_private_source_behind_a_public_citation_gives_no_title(tree: FakeTree) -> None:
    tree.add(FakeEvent("he1", "E0001", citations=["hc1"]))
    tree.add(FakeCitation("hc1", "C0001", page="p. 9", source="hs"))
    tree.add(FakeSource("hs", "S0001", title="Sealed Ledger", private=True))

    citations = section(accessor.read_record("E0001"), "citations")

    assert ids(citations) == ["C0001"]
    assert "Sealed Ledger" not in citations.matches[0].display


def test_g2_2_a_private_participant_is_dropped(tree: FakeTree) -> None:
    tree.add(FakeEvent("he1", "E0001"))
    tree.add(FakePerson("hp1", "I0001", events=[FakeRef("he1")]))
    tree.add(FakePerson("hp2", "I0002", events=[FakeRef("he1")], private=True))

    participants = section(accessor.read_record("E0001"), "participants")

    assert ids(participants) == ["I0001"] and participants.matched == 1


def test_g2_2_a_public_participant_joined_by_a_private_event_ref_is_dropped(
    tree: FakeTree,
) -> None:
    tree.add(FakeEvent("he1", "E0001"))
    tree.add(FakePerson("hp1", "I0001", events=[FakeRef("he1")]))
    tree.add(FakePerson("hp2", "I0002", events=[FakeRef("he1", private=True)]))

    participants = section(accessor.read_record("E0001"), "participants")

    assert ids(participants) == ["I0001"] and participants.matched == 1


def test_g2_2_a_private_family_as_a_participant_is_dropped(tree: FakeTree) -> None:
    tree.add(FakeEvent("he1", "E0001", kind="Marriage"))
    tree.add(FakeFamily("hf1", "F0001", events=[FakeRef("he1", role="Family")]))
    tree.add(FakeFamily("hf2", "F0002", events=[FakeRef("he1")], private=True))

    participants = section(accessor.read_record("E0001"), "participants")

    assert ids(participants) == ["F0001"]
    assert participants.matches[0].detail == {"kind": "family", "role": "Family"}


def test_g2_2_a_private_family_in_families_is_dropped(tree: FakeTree) -> None:
    tree.add(FakePerson("hp", "I0001", families=["hf1", "hf2"]))
    tree.add(FakeFamily("hf1", "F0001", father="hp"))
    tree.add(FakeFamily("hf2", "F0002", father="hp", private=True))

    families = section(accessor.read_record("I0001"), "families")

    assert ids(families) == ["F0001"] and families.matched == 1


def test_g2_2_a_private_child_link_to_a_family_is_dropped(tree: FakeTree) -> None:
    tree.add(FakePerson("hp", "I0001", parent_families=["hf1", "hf2"]))
    tree.add(FakeFamily("hf1", "F0001", children=[FakeRef("hp")]))
    tree.add(FakeFamily("hf2", "F0002", children=[FakeRef("hp", private=True)]))

    families = section(accessor.read_record("I0001"), "families")

    assert ids(families) == ["F0001"] and families.matched == 1


def test_a_backlink_from_anything_but_a_person_or_family_is_not_a_participant(
    tree: FakeTree,
) -> None:
    tree.add(FakeEvent("he1", "E0001"))
    tree.add(FakePerson("hp1", "I0001", events=[FakeRef("he1", role="Witness")]))
    tree.extra_backlinks["he1"] = [("Citation", "hc1"), ("Note", "hn1")]

    participants = section(accessor.read_record("E0001"), "participants")

    assert ids(participants) == ["I0001"]
    assert participants.matches[0].detail == {"kind": "person", "role": "Witness"}


def test_a_person_pointing_at_one_event_twice_has_one_row_with_the_first_public_role(
    tree: FakeTree,
) -> None:
    tree.add(
        FakePerson(
            "hp",
            "I0001",
            events=[
                FakeRef("he1", role="Informant", private=True),
                FakeRef("he1", role="Primary"),
                FakeRef("he1", role="Witness"),
            ],
        )
    )
    tree.add(FakeEvent("he1", "E0001"))

    events = section(accessor.read_record("I0001"), "events")
    participants = section(accessor.read_record("E0001"), "participants")

    assert ids(events) == ["E0001"] and events.matches[0].detail["role"] == "Primary"
    assert ids(participants) == ["I0001"] and participants.matches[0].detail["role"] == "Primary"


# ---------------------------------------------------------------------------
# G2-3: a missing ID is not the same as a private one
# ---------------------------------------------------------------------------


def test_g2_3_an_absent_id_is_not_found(tree: FakeTree) -> None:
    for record in one_of_each():
        tree.add(record)

    assert accessor.read_record("Z9999") == reads.Record(found=False)


def test_g2_3_a_kind_naming_the_wrong_table_is_not_found(tree: FakeTree) -> None:
    tree.add(FakeSource("hs", "S0100"))

    assert accessor.read_record("S0100", "person").found is False
    assert accessor.read_record("S0100", "source").found is True


def test_g2_3_an_absent_id_is_a_200_found_false_unlike_a_private_one(tmp_path: Path) -> None:
    database = FakeTree(FakeSource("hs", "S0100", private=True))
    with running_host(tmp_path, FakeDbState(db=database)) as (host, loop):
        absent = ask(host, loop, route=record_route("S0101"))
        private = ask(host, loop, route=record_route("S0100"))

    assert absent.status == 200
    assert absent.body == {"ok": True, "found": False}
    assert private.status == 403


def test_an_unknown_kind_is_refused_rather_than_widened(tree: FakeTree) -> None:
    tree.add(FakeSource("hs", "S0100"))

    with pytest.raises(reads.UnknownKind) as refused:
        accessor.read_record("S0100", "sauce")

    assert not isinstance(refused.value, reads.AmbiguousId)


def test_an_empty_id_is_refused(tree: FakeTree) -> None:
    with pytest.raises(reads.SearchTermRequired):
        accessor.read_record("  ")


# ---------------------------------------------------------------------------
# G2-4 and R3-2: every list is capped at 25 and says so
# ---------------------------------------------------------------------------


def _assert_capped(found: Any, total: int) -> None:
    assert len(found.matches) == reads.RESULT_CAP
    assert found.matched == total
    assert found.capped is True
    assert found.withheld == total - reads.RESULT_CAP


def test_g2_4_a_person_with_30_events_shows_25(tree: FakeTree) -> None:
    tree.add(_person_with(*(FakeRef(f"he{n}") for n in range(30))))
    for n in range(30):
        tree.add(FakeEvent(f"he{n}", f"E{n:04d}"))

    _assert_capped(section(accessor.read_record("I0001"), "events"), 30)


def test_g2_4_an_event_with_30_citations_is_capped_inside_the_person_answer(
    tree: FakeTree,
) -> None:
    tree.add(_person_with(FakeRef("he1")))
    tree.add(FakeEvent("he1", "E0001", citations=[f"hc{n}" for n in range(30)]))
    for n in range(30):
        tree.add(FakeCitation(f"hc{n}", f"C{n:04d}"))

    row = section(accessor.read_record("I0001"), "events").matches[0]

    _assert_capped(row.detail["citations"], 30)


def test_r3_2_names_are_capped(tree: FakeTree) -> None:
    tree.add(
        FakePerson("hp", "I0001", alternates=[FakeName("Tamsin", f"Alt{n}") for n in range(25)])
    )

    _assert_capped(section(accessor.read_record("I0001"), "names"), 26)


def test_r3_2_families_are_capped(tree: FakeTree) -> None:
    tree.add(FakePerson("hp", "I0001", families=[f"hf{n}" for n in range(26)]))
    for n in range(26):
        tree.add(FakeFamily(f"hf{n}", f"F{n:04d}", father="hp"))

    _assert_capped(section(accessor.read_record("I0001"), "families"), 26)


def test_r3_2_participants_are_capped(tree: FakeTree) -> None:
    tree.add(FakeEvent("he1", "E0001"))
    for n in range(26):
        tree.add(FakePerson(f"hp{n}", f"I{n:04d}", events=[FakeRef("he1")]))

    _assert_capped(section(accessor.read_record("E0001"), "participants"), 26)


# ---------------------------------------------------------------------------
# G2-5: writes nothing, walks nothing
# ---------------------------------------------------------------------------


def _a_whole_little_tree() -> FakeTree:
    return FakeTree(
        FakePerson(
            "hp1",
            "I0001",
            alternates=[FakeName("Tamsin", "Ashenmore", kind="Also Known As")],
            events=[FakeRef("he1", role="Primary")],
            families=["hf1"],
        ),
        FakePerson("hp2", "I0002", events=[FakeRef("he1", role="Witness")]),
        FakeFamily("hf1", "F0001", father="hp1", mother="hp2"),
        FakeEvent(
            "he1",
            "E0001",
            kind="Residence",
            date="1901-04-02",
            description="Lodger",
            place="hpl",
            citations=["hc1"],
        ),
        FakePlace("hpl", "P0001", name="Invented Hollow"),
        FakeSource("hs", "S0001", title="Invented Register"),
        FakeCitation("hc1", "C0001", page="p. 7", source="hs"),
    )


def test_g2_5_a_person_and_an_event_are_read_with_keyed_lookups_only() -> None:
    database = _a_whole_little_tree()
    accessor.bind(FakeDbState(db=database))
    try:
        person = accessor.read_record("I0001")
        event = accessor.read_record("E0001")
    finally:
        accessor.forget()

    assert person.found and event.found
    assert database.forbidden == [], (
        f"read_record reached past keyed lookups and backlinks: {database.forbidden}"
    )


# ---------------------------------------------------------------------------
# G2-7: an ID held by two kinds is refused with a pointer
# ---------------------------------------------------------------------------


def test_g2_7_an_id_held_by_two_kinds_is_refused_naming_both(tree: FakeTree) -> None:
    tree.add(FakeSource("hs", "X0001"))
    tree.add(FakeNote("hn", "X0001"))

    with pytest.raises(reads.AmbiguousId) as refused:
        accessor.read_record("X0001")

    assert "source" in str(refused.value) and "note" in str(refused.value)
    assert "kind" in str(refused.value)
    assert accessor.read_record("X0001", "note").kind == "note"


def test_g2_7_ambiguity_is_a_400_unknown_kind_over_http(tmp_path: Path) -> None:
    database = FakeTree(FakeSource("hs", "X0001"), FakeNote("hn", "X0001"))
    with running_host(tmp_path, FakeDbState(db=database)) as (host, loop):
        answer = ask(host, loop, route=record_route("X0001"))

    assert answer.status == 400
    assert answer.body["error"] == httpd.UNKNOWN_KIND


# ---------------------------------------------------------------------------
# G2-9: the answer is valid JSON, through the real route
# ---------------------------------------------------------------------------


def record_route(gramps_id: str, kind: str = "") -> str:
    return "/find/record?" + urlencode({"gramps_id": gramps_id, "kind": kind})


def _every_value_is_plain(value: Any, where: str = "body") -> None:
    assert isinstance(value, str | int | bool | list | dict), f"{where} is {type(value)}"
    if isinstance(value, dict):
        for key, inner in value.items():
            _every_value_is_plain(inner, f"{where}.{key}")
    if isinstance(value, list):
        for index, inner in enumerate(value):
            _every_value_is_plain(inner, f"{where}[{index}]")


def test_g2_9_a_found_person_and_event_answer_plain_json(tmp_path: Path) -> None:
    database = _a_whole_little_tree()
    with running_host(tmp_path, FakeDbState(db=database)) as (host, loop):
        person = ask(host, loop, route=record_route("I0001"))
        event = ask(host, loop, route=record_route("E0001"))

    for answer in (person, event):
        assert answer.status == 200, answer.body
        json.loads(json.dumps(answer.body))
        _every_value_is_plain(answer.body)

    assert person.body["kind"] == "person"
    assert [row["display"] for row in person.body["names"]["results"]] == [
        "Ashenmoor, Tamsin",
        "Ashenmore, Tamsin",
    ]
    assert person.body["names"]["results"][1]["type"] == "Also Known As"
    row = person.body["events"]["results"][0]
    assert row["gramps_id"] == "E0001" and row["role"] == "Primary"
    assert [c["gramps_id"] for c in row["citations"]["results"]] == ["C0001"]
    assert {p["gramps_id"]: p["role"] for p in row["participants"]["results"]} == {
        "I0001": "Primary",
        "I0002": "Witness",
    }
    assert [f["gramps_id"] for f in person.body["families"]["results"]] == ["F0001"]

    assert event.body["kind"] == "event"
    assert event.body["type"] == "Residence"
    assert event.body["date"] == "1901-04-02"
    assert event.body["description"] == "Lodger"
    assert event.body["place_id"] == "P0001"
    assert "Invented Hollow" in event.body["display"]
    assert event.body["citations"]["matched"] == 1
    assert event.body["participants"]["capped"] is False


def test_g2_9_an_event_with_no_date_and_no_place_answers_empty_strings(tmp_path: Path) -> None:
    database = FakeTree(FakeEvent("he1", "E0001", kind="Occupation"))
    with running_host(tmp_path, FakeDbState(db=database)) as (host, loop):
        answer = ask(host, loop, route=record_route("E0001", "event"))

    assert answer.status == 200, answer.body
    assert answer.body["date"] == "" and answer.body["place_id"] == ""
    _every_value_is_plain(answer.body)


def test_g2_9_a_role_of_none_answers_an_empty_string(tree: FakeTree) -> None:
    tree.add(FakeEvent("he1", "E0001"))
    tree.add(FakePerson("hp1", "I0001", events=[FakeRef("he1", role=None)]))

    participants = section(accessor.read_record("E0001"), "participants")

    assert participants.matches[0].detail["role"] == ""


def test_g2_9_a_note_and_a_citation_are_found_with_their_display(tree: FakeTree) -> None:
    tree.add(FakeNote("hn", "N0001", text="  An   invented\n note.  "))

    record = accessor.read_record("N0001")

    assert record.kind == "note" and record.display == "An invented note."
    assert record.sections == ()


def test_a_closed_tree_answers_not_found() -> None:
    accessor.forget()

    assert accessor.read_record("I0001") == reads.Record(found=False)


# ---------------------------------------------------------------------------
# M4, F1 to F4 and build note R2-1: a family read lists its members
# ---------------------------------------------------------------------------


def _family_of(*children: FakeRef, father: str = "hpa", mother: str = "hma") -> FakeTree:
    return FakeTree(
        FakePerson("hpa", "I0201", primary=FakeName("Corwin", "Ashenmoor")),
        FakePerson("hma", "I0202", primary=FakeName("Isolde", "Brackwater")),
        FakePerson("hc1", "I0203", primary=FakeName("Wren", "Ashenmoor")),
        FakePerson("hc2", "I0204", primary=FakeName("Fenn", "Ashenmoor")),
        FakeFamily("hf", "F0201", father=father, mother=mother, children=list(children)),
    )


def _read_family(database: FakeTree) -> reads.Record:
    accessor.bind(FakeDbState(db=database))
    try:
        return accessor.read_record("F0201")
    finally:
        accessor.forget()


def test_f1_a_family_lists_its_parents_and_children_with_each_link_type() -> None:
    record = _read_family(
        _family_of(
            FakeRef("hc1", father_relation="Birth", mother_relation="Birth"),
            FakeRef("hc2", father_relation="Birth", mother_relation="Adopted"),
        )
    )

    assert record.kind == "family"
    parents = section(record, "parents")
    assert ids(parents) == ["I0201", "I0202"]
    assert [m.detail["role"] for m in parents.matches] == ["father", "mother"]
    children = section(record, "children")
    assert ids(children) == ["I0203", "I0204"]
    assert children.matches[0].detail == {"father_relation": "Birth", "mother_relation": "Birth"}
    assert children.matches[1].detail == {
        "father_relation": "Birth",
        "mother_relation": "Adopted",
    }


def test_f1_the_same_person_in_both_slots_gives_two_rows() -> None:
    parents = section(_read_family(_family_of(father="hpa", mother="hpa")), "parents")

    assert ids(parents) == ["I0201", "I0201"]
    assert [m.detail["role"] for m in parents.matches] == ["father", "mother"]


def test_f1_a_missing_parent_has_no_row() -> None:
    parents = section(_read_family(_family_of(father="")), "parents")

    assert ids(parents) == ["I0202"] and parents.matched == 1


def test_f2_a_private_father_is_left_out_and_not_counted() -> None:
    database = _family_of(FakeRef("hc1"))
    database.by_kind["person"][0].private = True

    parents = section(_read_family(database), "parents")

    assert ids(parents) == ["I0202"] and parents.matched == 1


def test_f2_a_private_child_is_left_out_and_not_counted() -> None:
    database = _family_of(FakeRef("hc1"), FakeRef("hc2"))
    database.by_kind["person"][3].private = True

    children = section(_read_family(database), "children")

    assert ids(children) == ["I0203"] and children.matched == 1


def test_f2_a_public_child_joined_by_a_private_child_ref_is_left_out_and_not_counted() -> None:
    children = section(
        _read_family(_family_of(FakeRef("hc1"), FakeRef("hc2", private=True))), "children"
    )

    assert ids(children) == ["I0203"] and children.matched == 1


def test_f3_family_children_are_capped() -> None:
    database = _family_of(*(FakeRef(f"hk{n}") for n in range(26)))
    for n in range(26):
        database.add(FakePerson(f"hk{n}", f"I{300 + n:04d}"))

    _assert_capped(section(_read_family(database), "children"), 26)


def family_route(gramps_id: str) -> str:
    return "/find/record?" + urlencode({"gramps_id": gramps_id, "kind": "family"})


def test_f4_a_family_answers_plain_json_over_the_route(tmp_path: Path) -> None:
    database = _family_of(
        FakeRef("hc1", father_relation="Birth", mother_relation="Adopted"),
        FakeRef("hc2", father_relation=None, mother_relation=None),
    )
    with running_host(tmp_path, FakeDbState(db=database)) as (host, loop):
        answer = ask(host, loop, route=family_route("F0201"))

    assert answer.status == 200, answer.body
    json.loads(json.dumps(answer.body))
    _every_value_is_plain(answer.body)
    assert [p["role"] for p in answer.body["parents"]["results"]] == ["father", "mother"]
    rows = answer.body["children"]["results"]
    assert (rows[0]["father_relation"], rows[0]["mother_relation"]) == ("Birth", "Adopted")
    assert (rows[1]["father_relation"], rows[1]["mother_relation"]) == ("", "")


def test_r2_1_childreftype_none_answers_empty_in_the_family_read() -> None:
    record = _read_family(
        _family_of(
            FakeRef(
                "hc1",
                father_relation=FakeRelation("None", 0),
                mother_relation=FakeRelation("Birth", 1),
            ),
        )
    )

    detail = section(record, "children").matches[0].detail
    assert detail == {"father_relation": "", "mother_relation": "Birth"}


def test_r2_1_a_custom_type_spelt_none_is_kept_because_its_value_is_not_none() -> None:
    record = _read_family(_family_of(FakeRef("hc1", father_relation=FakeRelation("None", 7))))

    assert section(record, "children").matches[0].detail["father_relation"] == "None"


# ---------------------------------------------------------------------------
# BR-2 (plan C2, OQ-8): name_details, the exact forms an edit compares against,
# in a SEPARATE list so every existing answer is unchanged.
# ---------------------------------------------------------------------------


def _edit_shaped_person(*, private_alternate: bool = False) -> FakePerson:
    from tests.fixtures.edits import FakeName as EditName

    return FakePerson(
        "hp",
        "I0001",
        primary=EditName("Tamsin", ("Ashenmoor",), "Birth Name"),  # type: ignore[arg-type]
        alternates=[
            EditName("Tamsin", ("Hollowell",), "Married Name"),  # type: ignore[list-item]
            EditName("Tam", ("Hidden",), "Also Known As", private=private_alternate),  # type: ignore[list-item]
            EditName("Tamsin", ("van", "Dorn"), "Also Known As"),  # type: ignore[list-item]
        ],
    )


def test_br2_name_details_give_each_public_names_exact_parts(tree: FakeTree) -> None:
    tree.add(_edit_shaped_person())

    details = section(accessor.read_record("I0001"), "name_details")

    assert [match.detail for match in details.matches] == [
        dict(
            given="Tamsin",
            surname="Ashenmoor",
            single_surname=True,
            type_key="Birth Name",
            primary=True,
        ),
        dict(
            given="Tamsin",
            surname="Hollowell",
            single_surname=True,
            type_key="Married Name",
            primary=False,
        ),
        dict(
            given="Tam",
            surname="Hidden",
            single_surname=True,
            type_key="Also Known As",
            primary=False,
        ),
        dict(
            given="Tamsin",
            surname="van Dorn",
            single_surname=False,
            type_key="Also Known As",
            primary=False,
        ),
    ]


def test_br2_a_private_name_is_left_out_of_name_details_and_not_counted(tree: FakeTree) -> None:
    tree.add(_edit_shaped_person(private_alternate=True))

    details = section(accessor.read_record("I0001"), "name_details")

    assert [match.detail["given"] for match in details.matches] == ["Tamsin", "Tamsin", "Tamsin"]
    assert details.matched == 3


def test_br2_the_existing_names_rows_are_unchanged_beside_it(tree: FakeTree) -> None:
    tree.add(
        FakePerson(
            "hp",
            "I0001",
            alternates=[FakeName("Tamsin", "Ashenmore", kind="Also Known As")],
        )
    )

    record = accessor.read_record("I0001")

    names = section(record, "names")
    assert [match.detail for match in names.matches] == [
        {"type": "Birth Name", "primary": True},
        {"type": "Also Known As", "primary": False},
    ]
    assert [name for name, _found in record.sections] == [
        "names",
        "events",
        "families",
        "name_details",
    ]


def test_br2_name_details_reach_the_wire(tmp_path: Path) -> None:
    database = FakeTree(_edit_shaped_person())
    with running_host(tmp_path, FakeDbState(db=database)) as (host, loop):
        answer = ask(host, loop, route=record_route("I0001"))

    assert answer.status == 200
    rows = answer.body["name_details"]["results"]
    assert rows[1]["given"] == "Tamsin" and rows[1]["type_key"] == "Married Name"
    assert answer.body["names"]["results"][0]["type"] == "Birth Name"
