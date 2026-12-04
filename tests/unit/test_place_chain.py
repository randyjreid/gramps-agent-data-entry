"""Plan M8: a place's enclosing chain in ``read_record`` and ``find_place``.

⭐ **Use-derived.** A county created under an existing state place, and a town
under that county, read back as bare names, and ``find_place`` on the state's
text did not return them, so the agent concluded the parent links were missing.
They were not.

Each test names the acceptance criterion it carries (H1 to H9 in the plan).

⚠️ **Everything here is invented**, and the fakes are spelled here rather than
imported from another test module. ``PlaceRef`` has no ``get_privacy``, as in
Gramps 6.0.8; ``FlaggedRef`` is the later Gramps that gives it one. Every fake
place's ``get_type`` raises, so every test below also proves the chain never
reads a place type (H6, #294).
"""

from __future__ import annotations

import importlib.util
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import pytest

from gramps_live_api.host import accessor, reads
from tests.fixtures.host import FakeDbState, ask, running_host

SHIRE = "Invented Shire"
VALE = "Invented Vale"
HAMLET = "Invented Hamlet"
STEAD = "Invented Stead"

# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


@dataclass
class PlaceRef:
    """A Gramps 6.0.8 ``PlaceRef``: a handle and a date, and NO privacy flag."""

    ref: str
    date: str = ""

    def get_date_object(self) -> str:
        return self.date


@dataclass
class FlaggedRef(PlaceRef):
    """A ``PlaceRef`` from a later Gramps that carries its own ``priv``."""

    private: bool = True

    def get_privacy(self) -> bool:
        return self.private


@dataclass
class PlaceName:
    value: str

    def get_value(self) -> str:
        return self.value


@dataclass
class Place:
    handle: str
    gramps_id: str
    name: str
    refs: list[PlaceRef] = field(default_factory=list)
    private: bool = False

    def get_handle(self) -> str:
        return self.handle

    def get_gramps_id(self) -> str:
        return self.gramps_id

    def get_privacy(self) -> bool:
        return self.private

    def get_name(self) -> PlaceName:
        return PlaceName(self.name)

    def get_title(self) -> str:
        return self.name

    def get_placeref_list(self) -> list[PlaceRef]:
        return list(self.refs)

    def get_type(self) -> Any:
        raise AssertionError("the chain read a place type (#294)")


class HandleError(Exception):
    """Gramps' ``gramps.gen.errors.HandleError``, which this test cannot import."""


class Tree:
    """Places only. ``walkable=False`` makes ``iter_places`` raise (H8)."""

    def __init__(self, *places: Place, walkable: bool = True) -> None:
        self.places = list(places)
        self.walkable = walkable
        self.walks = 0

    def iter_places(self) -> Iterator[Place]:
        self.walks += 1
        if not self.walkable:
            raise AssertionError("read_record walked the places")
        yield from self.places

    def get_place_from_handle(self, handle: str) -> Place:
        """⚠️ RAISES for a missing handle, as Gramps 6.0.8's ``_get_from_handle`` does.

        Returning ``None`` here is what let a dangling ref pass ``/code-review``'s
        round 1 while real Gramps failed the read.
        """
        found = next((p for p in self.places if p.handle == handle), None)
        if found is None:
            raise HandleError(f"Handle {handle} not found")
        return found

    def get_place_from_gramps_id(self, gramps_id: str) -> Place | None:
        return next((p for p in self.places if p.gramps_id == gramps_id), None)

    def __getattr__(self, name: str) -> Any:
        if name.startswith("get_") and name.endswith("_from_gramps_id"):
            return lambda _gramps_id: None
        raise AssertionError(f"the accessor asked the tree for {name!r}")


@pytest.fixture
def bind() -> Iterator[Any]:
    def bound(*places: Place, walkable: bool = True) -> Tree:
        tree = Tree(*places, walkable=walkable)
        accessor.bind(FakeDbState(db=tree))
        return tree

    yield bound
    accessor.forget()


def chain(*names: str, private: tuple[int, ...] = ()) -> list[Place]:
    """Places ``h0`` inside ``h1`` inside ``h2``..., IDs ``P0000``, ``P0001``..."""
    places = []
    for index, name in enumerate(names):
        refs = [PlaceRef(f"h{index + 1}")] if index + 1 < len(names) else []
        places.append(Place(f"h{index}", f"P{index:04d}", name, refs, index in private))
    return places


def row(found: reads.Found, gramps_id: str) -> reads.Match:
    (match,) = [m for m in found.matches if m.gramps_id == gramps_id]
    return match


def ids(found: reads.Found) -> list[str]:
    return [match.gramps_id for match in found.matches]


# ---------------------------------------------------------------------------
# H1: a three-level chain reads the same on both paths
# ---------------------------------------------------------------------------


def test_h1_a_three_level_chain_reads_the_same_in_read_record_and_find_place(bind: Any) -> None:
    bind(*chain(HAMLET, VALE, SHIRE))

    record = accessor.read_record("P0000")
    found = accessor.find_place(HAMLET)

    expected = f"{HAMLET}, {VALE}, {SHIRE}"
    assert record.detail == {"hierarchy": expected, "enclosed_by": "P0001"}
    assert record.display == HAMLET, "the display must not change"
    assert row(found, "P0000").detail == {"hierarchy": expected}
    assert row(found, "P0000").display == HAMLET
    assert accessor.read_record("P0001").detail == {
        "hierarchy": f"{VALE}, {SHIRE}",
        "enclosed_by": "P0002",
    }


def place_route(text: str) -> str:
    return "/find/place?" + urlencode({"q": text})


def record_route(gramps_id: str) -> str:
    return "/find/record?" + urlencode({"gramps_id": gramps_id, "kind": ""})


def test_h1_the_chain_reaches_the_wire_on_both_routes(tmp_path: Path) -> None:
    with running_host(tmp_path, FakeDbState(db=Tree(*chain(HAMLET, VALE, SHIRE)))) as (
        host,
        loop,
    ):
        record = ask(host, loop, route=record_route("P0000"))
        found = ask(host, loop, route=place_route(HAMLET))

    expected = f"{HAMLET}, {VALE}, {SHIRE}"
    assert record.status == 200, record.body
    assert record.body["hierarchy"] == expected
    assert record.body["enclosed_by"] == "P0001"
    assert found.status == 200, found.body
    assert found.body["results"] == [
        {"gramps_id": "P0000", "display": HAMLET, "hierarchy": expected}
    ]


# ---------------------------------------------------------------------------
# H2: a flat place answers exactly as today
# ---------------------------------------------------------------------------


def test_h2_a_flat_place_carries_nothing_new(bind: Any) -> None:
    bind(Place("h0", "P0000", HAMLET))

    assert accessor.read_record("P0000").detail == {}
    assert row(accessor.find_place(HAMLET), "P0000").detail == {}


def test_h2_a_flat_places_wire_bodies_are_todays_exact_shape(tmp_path: Path) -> None:
    with running_host(tmp_path, FakeDbState(db=Tree(Place("h0", "P0000", HAMLET)))) as (
        host,
        loop,
    ):
        record = ask(host, loop, route=record_route("P0000"))
        found = ask(host, loop, route=place_route(HAMLET))

    assert record.body == {
        "ok": True,
        "found": True,
        "kind": "place",
        "gramps_id": "P0000",
        "display": HAMLET,
    }
    assert found.body == {
        "ok": True,
        "results": [{"gramps_id": "P0000", "display": HAMLET}],
        "shown": 1,
        "matched": 1,
        "withheld": 0,
        "capped": False,
    }


# ---------------------------------------------------------------------------
# H3: a private enclosing place ends the chain silently
# ---------------------------------------------------------------------------


def test_h3_a_private_parent_ends_the_chain_with_no_marker(bind: Any) -> None:
    """⛔ Owner's ruling, 4 Dec 2026: a place answer never says a private place is linked."""
    bind(*chain(HAMLET, VALE, SHIRE, private=(1,)))

    assert accessor.read_record("P0000").detail == {}
    assert row(accessor.find_place(HAMLET), "P0000").detail == {}


def test_h3_a_public_grandparent_above_a_private_parent_is_not_shown(bind: Any) -> None:
    bind(*chain(HAMLET, VALE, SHIRE, private=(1,)))

    found = accessor.find_place(SHIRE)

    assert ids(found) == ["P0002"], "the hamlet was found through a private parent"
    assert found.matched == 1


def test_h3_a_search_on_the_private_parents_name_matches_nothing(bind: Any) -> None:
    bind(*chain(HAMLET, VALE, SHIRE, private=(1,)))

    found = accessor.find_place(VALE)

    assert found.matches == () and found.matched == 0


def test_h3_a_private_places_own_row_is_dropped_and_not_counted(bind: Any) -> None:
    bind(*chain(HAMLET, VALE, SHIRE, private=(0,)))

    found = accessor.find_place("Invented")

    assert ids(found) == ["P0001", "P0002"]
    assert found.matched == 2


def test_h3_a_chain_cut_at_a_private_grandparent_shows_as_far_as_it_can(bind: Any) -> None:
    bind(*chain(HAMLET, VALE, SHIRE, private=(2,)))

    assert accessor.read_record("P0000").detail == {
        "hierarchy": f"{HAMLET}, {VALE}",
        "enclosed_by": "P0001",
    }
    assert row(accessor.find_place(HAMLET), "P0000").detail == {"hierarchy": f"{HAMLET}, {VALE}"}


# ---------------------------------------------------------------------------
# H3b (R1-1): the reference's own flag is read, on both paths
# ---------------------------------------------------------------------------


def test_h3b_a_private_placeref_ends_the_chain_on_both_paths(bind: Any) -> None:
    hamlet, vale = chain(HAMLET, VALE)
    hamlet.refs = [FlaggedRef("h1")]
    bind(hamlet, vale)

    assert accessor.read_record("P0000").detail == {}
    assert row(accessor.find_place(HAMLET), "P0000").detail == {}
    assert ids(accessor.find_place(VALE)) == ["P0001"]


def test_h3b_a_public_flagged_ref_is_followed(bind: Any) -> None:
    """The non-vacuity partner: the flag is read, not every flagged ref refused."""
    hamlet, vale = chain(HAMLET, VALE)
    hamlet.refs = [FlaggedRef("h1", private=False)]
    bind(hamlet, vale)

    assert accessor.read_record("P0000").detail["hierarchy"] == f"{HAMLET}, {VALE}"


# ---------------------------------------------------------------------------
# H4: bounds
# ---------------------------------------------------------------------------


def test_h4_a_self_loop_stops_and_carries_nothing(bind: Any) -> None:
    bind(Place("h0", "P0000", HAMLET, [PlaceRef("h0")]))

    assert accessor.read_record("P0000").detail == {}
    assert row(accessor.find_place(HAMLET), "P0000").detail == {}


def test_h4_a_two_cycle_stops_at_the_repeat(bind: Any) -> None:
    bind(
        Place("h0", "P0000", HAMLET, [PlaceRef("h1")]),
        Place("h1", "P0001", VALE, [PlaceRef("h0")]),
    )

    assert accessor.read_record("P0000").detail["hierarchy"] == f"{HAMLET}, {VALE}"
    found = accessor.find_place("Invented")
    assert row(found, "P0000").detail == {"hierarchy": f"{HAMLET}, {VALE}"}
    assert row(found, "P0001").detail == {"hierarchy": f"{VALE}, {HAMLET}"}


def test_h4_a_three_cycle_stops_at_the_repeat(bind: Any) -> None:
    bind(
        Place("h0", "P0000", HAMLET, [PlaceRef("h1")]),
        Place("h1", "P0001", VALE, [PlaceRef("h2")]),
        Place("h2", "P0002", SHIRE, [PlaceRef("h0")]),
    )

    expected = f"{HAMLET}, {VALE}, {SHIRE}"
    assert accessor.read_record("P0000").detail["hierarchy"] == expected
    assert row(accessor.find_place(HAMLET), "P0000").detail == {"hierarchy": expected}


def test_h4_a_twenty_level_chain_shows_the_cap_then_a_marker(bind: Any) -> None:
    names = [f"Invented Level {n}" for n in range(20)]
    bind(*chain(*names))

    expected = ", ".join(names[: reads.PLACE_CHAIN_MAX]) + ", ..."
    assert reads.PLACE_CHAIN_MAX == 12
    assert accessor.read_record("P0000").detail["hierarchy"] == expected
    assert row(accessor.find_place("Invented Level 0"), "P0000").detail == {"hierarchy": expected}


def test_h4_a_chain_of_exactly_the_cap_has_no_marker(bind: Any) -> None:
    names = [f"Invented Level {n}" for n in range(reads.PLACE_CHAIN_MAX)]
    bind(*chain(*names))

    assert accessor.read_record("P0000").detail["hierarchy"] == ", ".join(names)


def test_h4_a_dangling_ref_ends_the_chain(bind: Any) -> None:
    bind(Place("h0", "P0000", HAMLET, [PlaceRef("h-nowhere")]))

    assert accessor.read_record("P0000").detail == {}
    assert row(accessor.find_place(HAMLET), "P0000").detail == {}


def test_h4_a_dangling_ref_partway_up_ends_the_chain_there(bind: Any) -> None:
    """``/code-review`` round 1, finding 1: the fake raises as Gramps does."""
    hamlet, vale = chain(HAMLET, VALE)
    vale.refs = [PlaceRef("h-nowhere")]
    bind(hamlet, vale)

    assert accessor.read_record("P0000").detail == {
        "hierarchy": f"{HAMLET}, {VALE}",
        "enclosed_by": "P0001",
    }
    assert row(accessor.find_place(HAMLET), "P0000").detail == {"hierarchy": f"{HAMLET}, {VALE}"}


def test_h4_a_dangling_ref_answers_200_over_http(tmp_path: Path) -> None:
    tree = Tree(Place("h0", "P0000", HAMLET, [PlaceRef("h-nowhere")]))
    with running_host(tmp_path, FakeDbState(db=tree)) as (host, loop):
        record = ask(host, loop, route=record_route("P0000"))

    assert record.status == 200, record.body
    assert "hierarchy" not in record.body and "enclosed_by" not in record.body


# ---------------------------------------------------------------------------
# H5: the first ref, ignoring its date
# ---------------------------------------------------------------------------


def test_h5_with_two_refs_the_first_is_shown(bind: Any) -> None:
    hamlet, vale, shire = chain(HAMLET, VALE, SHIRE)
    stead = Place("h9", "P0009", STEAD)
    hamlet.refs = [PlaceRef("h1"), PlaceRef("h9")]
    bind(hamlet, vale, shire, stead)

    assert accessor.read_record("P0000").detail["hierarchy"] == f"{HAMLET}, {VALE}, {SHIRE}"
    assert "P0000" not in ids(accessor.find_place(STEAD))


def test_h5_a_dated_first_ref_is_still_the_one_shown(bind: Any) -> None:
    hamlet, vale = chain(HAMLET, VALE)
    stead = Place("h9", "P0009", STEAD)
    hamlet.refs = [PlaceRef("h1", date="1700"), PlaceRef("h9")]
    bind(hamlet, vale, stead)

    assert accessor.read_record("P0000").detail["enclosed_by"] == "P0001"


def test_h5_a_private_first_parent_never_falls_back_to_the_second(bind: Any) -> None:
    hamlet, vale = chain(HAMLET, VALE, private=(1,))
    stead = Place("h9", "P0009", STEAD)
    hamlet.refs = [PlaceRef("h1"), PlaceRef("h9")]
    bind(hamlet, vale, stead)

    assert accessor.read_record("P0000").detail == {}


# ---------------------------------------------------------------------------
# H6 (#294): no place type, no locale, no displayer
# ---------------------------------------------------------------------------


def test_h6_a_get_type_that_raises_breaks_nothing(bind: Any) -> None:
    places = chain(HAMLET, VALE, SHIRE)
    with pytest.raises(AssertionError):
        places[0].get_type()
    bind(*places)

    assert accessor.read_record("P0000").detail["hierarchy"] == f"{HAMLET}, {VALE}, {SHIRE}"
    assert accessor.find_place(SHIRE).matched == 3


# ---------------------------------------------------------------------------
# H7: a parent's name finds the child
# ---------------------------------------------------------------------------


def test_h7_a_parents_name_finds_its_children_and_matched_counts_them(bind: Any) -> None:
    bind(*chain(HAMLET, VALE, SHIRE), Place("h9", "P0009", STEAD))

    found = accessor.find_place(SHIRE)

    # The shire matches by its own name, so it leads; its children follow,
    # matched by their chain, in walk order (/code-review round 1, finding 2).
    assert ids(found) == ["P0002", "P0000", "P0001"]
    assert found.matched == 3
    assert row(found, "P0001").detail == {"hierarchy": f"{VALE}, {SHIRE}"}
    assert row(found, "P0002").detail == {}


VARIANTS = [f"Invented Moorby {suffix}" for suffix in ("Upper", "Lower", "Old", "New", "Green")]


def _variants_behind_thirty_enclosed_places() -> list[Place]:
    """Thirty places inside the first variant, WALKED FIRST, then the five variants."""
    inside = [
        Place(f"hc{n}", f"P1{n:03d}", f"Invented Croft {n}", [PlaceRef("hv0")]) for n in range(30)
    ]
    variants = [Place(f"hv{n}", f"P0{n:03d}", name) for n, name in enumerate(VARIANTS)]
    return [*inside, *variants]


def test_h7_own_name_matches_are_never_withheld_behind_chain_matches(bind: Any) -> None:
    """``/code-review`` round 1, finding 2: the variants lead, the cap falls on the chain."""
    bind(*_variants_behind_thirty_enclosed_places())

    found = accessor.find_place("Invented Moorby")

    assert ids(found)[:5] == ["P0000", "P0001", "P0002", "P0003", "P0004"]
    assert (found.matched, found.shown, found.withheld) == (35, 25, 10)
    assert found.capped is True


def test_h7_the_own_name_rows_are_exactly_a_name_only_search(bind: Any) -> None:
    """The first rows equal what a name-or-title filter returns, in the same order."""
    places = _variants_behind_thirty_enclosed_places()
    bind(*places)
    by_name = [p.gramps_id for p in places if reads.matches_term("Moorby", p.name, p.name)]

    found = accessor.find_place("Moorby")

    assert ids(found)[: len(by_name)] == by_name
    assert all("hierarchy" in m.detail for m in found.matches[len(by_name) :])


# ---------------------------------------------------------------------------
# H8: read_record walks nothing
# ---------------------------------------------------------------------------


def test_h8_read_record_on_a_chained_place_uses_keyed_lookups_only(bind: Any) -> None:
    tree = bind(*chain(HAMLET, VALE, SHIRE), walkable=False)

    assert accessor.read_record("P0000").detail["enclosed_by"] == "P0001"
    assert tree.walks == 0


# ---------------------------------------------------------------------------
# H9: the descriptions
# ---------------------------------------------------------------------------


def _descriptions() -> tuple[str, str]:
    if importlib.util.find_spec("mcp") is None:  # pragma: no cover - installed in dev
        pytest.skip(
            "the MCP server is an optional extra and it is not installed, so the "
            "descriptions cannot be imported at all -- there is nothing to cover "
            "here. CI's mcp leg installs '.[mcp]'."
        )
    from gramps_live_api_mcp import server

    return server.READ_RECORD_DESCRIPTION, server.FIND_PLACE_DESCRIPTION


def test_h9_both_descriptions_name_hierarchy_and_fit() -> None:
    for text in _descriptions():
        assert "hierarchy" in text
        assert len(text) <= 2048
        assert text.isascii() and "—" not in text


def test_h9_both_descriptions_say_absence_proves_nothing() -> None:
    read_record, find_place = _descriptions()

    assert "enclosed_by" in read_record
    assert "does not prove" in read_record
    assert "may still sit inside" in find_place


def test_h9_the_added_sentences_never_say_private() -> None:
    """⛔ The ruling: a place answer must not say a private place is linked."""
    read_record, find_place = _descriptions()
    added = [
        sentence
        for sentence in read_record.split(". ")
        if "hierarchy" in sentence or "enclosed_by" in sentence
    ]

    assert added, "no sentence about the chain was found"
    for sentence in [*added, find_place]:
        assert "private" not in sentence.lower(), sentence
