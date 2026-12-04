"""Slice B: a new place is created INSIDE the hierarchy, with a type.

⭐ **The trigger is use-derived.** Entering one household, a new place could only
be a flat title: two births went on the parent place, and a country was created
with no type.

Each test names the acceptance criterion it carries (B1-B6 in the plan). B6 --
the description fits its 2048-character budget -- is carried by
``test_tool_descriptions_fit.py::test_every_tool_description_is_delivered_WHOLE``,
and the places line advertising exactly what the parser accepts by
``test_graph_shape_refusals.py::test_the_ADVERTISED_shape_is_exactly_what_the_parser_accepts``;
neither is repeated here.

⚠️ **Fixtures are keyword arguments, never JSON-shaped literals**, and every
place name here is invented: ``pii_guard`` scans committed content and cannot
tell an invented place from a real one by looking.
"""

from __future__ import annotations

import importlib.util
import sys
from types import ModuleType
from typing import Any

import pytest

from gramps_live_api.core import _place_types
from gramps_live_api.host import accessor, document
from tests.fixtures.host import FakeDbState
from tests.fixtures.host_sources import REPOSITORY_ROOT


def node(local_id: str, **fields: Any) -> dict[str, Any]:
    """A graph node. Spelled here rather than imported from another test module."""
    return dict(id=local_id, **fields)


SHIRE = "Invented Shire"
VALE = "Invented Vale"
HAMLET = "Invented Hamlet"


def _writer(name: str) -> Any:
    """The REAL writer module, loaded from the plugin directory."""
    specification = importlib.util.spec_from_file_location(
        name, REPOSITORY_ROOT / "gramps_plugin" / "gramps_live_api_writer.py"
    )
    assert specification is not None and specification.loader is not None
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


def place_type_class(*, without: tuple[str, ...] = ()) -> type:
    """A stand-in for ``gramps.gen.lib.PlaceType``, built FROM THE TABLE.

    Built from the committed rows rather than written out, so it is not another
    listing of the vocabulary. ``without`` simulates a Gramps that has dropped a
    built-in type.
    """
    attributes: dict[str, Any] = {
        attribute: value
        for attribute, value, _key in _place_types.PLACE_TYPE_ROWS
        if attribute not in without
    }

    def __init__(self: Any, value: int) -> None:
        self.value = value

    attributes["__init__"] = __init__
    return type("PlaceType", (), attributes)


# ---------------------------------------------------------------------------
# A Gramps the writer can run against, recording every place call
# ---------------------------------------------------------------------------


class _Log:
    """Every call the writer makes on a place, a place name or a place reference."""

    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []


def _fake_gramps(
    monkeypatch: pytest.MonkeyPatch, log: _Log, *, hierarchy: bool = True
) -> type[Any]:
    """Just enough of ``gramps`` for ``write``. Returns the fake ``Place`` class.

    ⛔ ``hierarchy=False`` leaves ``PlaceRef`` and ``PlaceType`` OUT of the fake
    library, so a writer that imported them for a graph needing neither would
    fail with an ImportError rather than pass.
    """

    class DbTxn:
        def __init__(self, _title: str, _database: Any) -> None:
            pass

        def __enter__(self) -> DbTxn:
            return self

        def __exit__(self, *_exc: Any) -> bool:
            return False

    class PlaceName:
        def __init__(self) -> None:
            self.value = ""

        def set_value(self, value: str) -> None:
            log.calls.append(("PlaceName.set_value", value))
            self.value = value

        def get_value(self) -> str:
            return self.value

    class PlaceRef:
        def __init__(self) -> None:
            self.ref: str | None = None

        def set_reference_handle(self, handle: str) -> None:
            log.calls.append(("PlaceRef.set_reference_handle", handle))
            self.ref = handle

    class Place:
        def __init__(self) -> None:
            log.calls.append(("Place",))
            self.title = ""
            self.name: Any = None
            self.place_type: Any = None
            self.placerefs: list[Any] = []
            self.gramps_id = ""
            self.handle = ""

        def get_handle(self) -> str:
            return self.handle

        def set_title(self, title: str) -> None:
            log.calls.append(("Place.set_title", title))
            self.title = title

        def set_name(self, name: Any) -> None:
            log.calls.append(("Place.set_name", name.value))
            self.name = name

        def set_type(self, place_type: Any) -> None:
            log.calls.append(("Place.set_type", place_type.value))
            self.place_type = place_type

        def add_placeref(self, placeref: Any) -> None:
            log.calls.append(("Place.add_placeref", placeref.ref))
            self.placerefs.append(placeref)

        # The reads ``accessor.find_place`` makes, so B4 can search what was written.
        def get_name(self) -> Any:
            return self.name

        def get_title(self) -> str:
            return self.title

        def get_privacy(self) -> bool:
            return False

        def get_gramps_id(self) -> str:
            return self.gramps_id

        def get_placeref_list(self) -> list[Any]:
            """The refs the writer added. ``find_place`` reads them since plan M8."""
            return list(self.placerefs)

    gramps = ModuleType("gramps")
    gen = ModuleType("gramps.gen")
    database = ModuleType("gramps.gen.db")
    lib = ModuleType("gramps.gen.lib")
    database.DbTxn = DbTxn  # type: ignore[attr-defined]
    for name in (
        "ChildRef",
        "Citation",
        "Event",
        "EventRef",
        "Family",
        "Name",
        "Note",
        "NoteType",
        "Source",
        "Surname",
    ):
        setattr(lib, name, type(name, (), {}))
    lib.Person = type("Person", (), dict(MALE=1, FEMALE=0, UNKNOWN=2))  # type: ignore[attr-defined]
    lib.Place = Place  # type: ignore[attr-defined]
    lib.PlaceName = PlaceName  # type: ignore[attr-defined]
    if hierarchy:
        lib.PlaceRef = PlaceRef  # type: ignore[attr-defined]
        lib.PlaceType = place_type_class()  # type: ignore[attr-defined]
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
    return Place


class _PlaceTree:
    """The writer's database: places only, with one place already in the tree."""

    def __init__(self, log: _Log, existing: Any = None) -> None:
        self.log = log
        self.existing = existing
        self.places: dict[str, Any] = {}

    def get_place_from_gramps_id(self, gramps_id: str) -> Any:
        if self.existing is not None and gramps_id == self.existing.gramps_id:
            return self.existing
        return None

    def add_place(self, place: Any, _trans: Any) -> str:
        handle = f"H_PL{len(self.places)}"
        place.gramps_id = f"P9{len(self.places):03d}"
        self.places[handle] = place
        self.log.calls.append(("add_place", place.title))
        return handle

    def get_place_from_handle(self, handle: str) -> Any:
        return self.places.get(handle) or self.existing

    def iter_places(self) -> Any:
        yield from self.places.values()


class _DbState:
    def __init__(self, db: Any) -> None:
        self.db = db


def _write(
    monkeypatch: pytest.MonkeyPatch, graph: dict[str, Any], *, hierarchy: bool = True
) -> tuple[dict[str, Any], _PlaceTree, _Log]:
    log = _Log()
    place_class = _fake_gramps(monkeypatch, log, hierarchy=hierarchy)
    existing = None
    if hierarchy:
        existing = place_class()
        existing.gramps_id = "P0123"
        existing.handle = "H_EXISTING"
        existing.title = "an existing place"
        log.calls.clear()
    tree = _PlaceTree(log, existing)
    writer = _writer("a_writer_for_places")
    result = writer.write(_DbState(tree), document.parse(graph).as_dict())
    return result, tree, log


# ---------------------------------------------------------------------------
# B1 -- one PlaceRef to the parent, the requested type, the parent first
# ---------------------------------------------------------------------------


def test_b1_a_new_place_gets_ONE_placeref_to_its_parent_and_its_type(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """⛔ C5: the parent is CREATED FIRST even when the graph lists the child first."""
    result, tree, log = _write(
        monkeypatch,
        dict(
            places=[
                node("pl1", title=VALE, type="county", parent="pl0"),
                node("pl0", title=SHIRE, type="state"),
            ]
        ),
    )

    added = [call[1] for call in log.calls if call[0] == "add_place"]
    assert added == [SHIRE, VALE], f"the parent was not created before its child: {added}"
    by_title = {place.title: (handle, place) for handle, place in tree.places.items()}
    parent_handle, parent = by_title[SHIRE]
    _, child = by_title[VALE]
    assert [ref.ref for ref in child.placerefs] == [parent_handle], child.placerefs
    assert parent.placerefs == [], parent.placerefs
    assert child.place_type.value == place_type_class().COUNTY
    assert parent.place_type.value == place_type_class().STATE
    assert result["created"]["places"] == ["P9000", "P9001"], result


def test_b1_an_EXISTING_parent_is_referenced_and_never_modified(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The motivating shape: a new county inside a place already in the tree."""
    result, tree, log = _write(
        monkeypatch,
        dict(
            places=[
                node("pl0", gramps_id="P0123"),
                node("pl1", title=VALE, type="county", parent="pl0"),
            ]
        ),
    )

    (child,) = tree.places.values()
    assert [ref.ref for ref in child.placerefs] == ["H_EXISTING"], child.placerefs
    assert result["attached"]["places"] == ["P0123"], result
    assert result["created"]["places"] == [child.gramps_id], result
    assert tree.existing.placerefs == [] and tree.existing.place_type is None
    assert [call for call in log.calls if call[0] == "add_place"] == [("add_place", VALE)]


def test_b1_a_place_with_NEITHER_key_produces_todays_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """⛔ Byte-for-byte as before: no type, no reference, and Gramps' ``PlaceType``
    and ``PlaceRef`` are not even imported (the fake library withholds them)."""
    _, _, log = _write(monkeypatch, dict(places=[node("pl0", title=SHIRE)]), hierarchy=False)

    assert log.calls == [
        ("Place",),
        ("Place.set_title", SHIRE),
        ("PlaceName.set_value", SHIRE),
        ("Place.set_name", SHIRE),
        ("add_place", SHIRE),
    ], log.calls


def test_b1_the_writers_REVISIT_guard_refuses_a_loop_parse_never_saw(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """⛔ The writer's own line: it is reachable with a graph the package did not
    validate, so a loop is a ValueError and not a recursion error."""
    log = _Log()
    _fake_gramps(monkeypatch, log)
    writer = _writer("a_writer_for_a_place_loop")
    looped = dict(
        places=[node("pl0", title=SHIRE, parent="pl1"), node("pl1", title=VALE, parent="pl0")]
    )

    with pytest.raises(ValueError) as refused:
        writer.write(_DbState(_PlaceTree(log)), looped)

    assert "loop" in str(refused.value)
    assert not any(call[0] == "add_place" for call in log.calls), log.calls


# ---------------------------------------------------------------------------
# B2 -- every parent refusal fires
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("places", "people", "expected"),
    [
        ([node("pl1", title=VALE, parent="pl9")], [], "not in this graph"),
        ([node("pl1", title=VALE, parent="p1")], [node("p1", given="Anon")], "not a place"),
        ([node("pl1", title=VALE, parent="pl1")], [], "its own 'parent'"),
        ([node("pl1", title=VALE, parent=["pl0"]), node("pl0", title=SHIRE)], [], "not in this"),
        (
            [node("pl0", title=SHIRE, parent="pl1"), node("pl1", title=VALE, parent="pl0")],
            [],
            "loop",
        ),
        (
            [
                node("pl0", title=SHIRE, parent="pl2"),
                node("pl1", title=VALE, parent="pl0"),
                node("pl2", title=HAMLET, parent="pl1"),
            ],
            [],
            "loop",
        ),
        (
            [node("pl0", gramps_id="P0123", parent="pl1"), node("pl1", title=VALE)],
            [],
            "keeps where it sits",
        ),
    ],
    ids=[
        "not-in-graph",
        "not-a-place",
        "itself",
        "not-one-id",
        "two-cycle",
        "three-cycle",
        "on-an-attached-place",
    ],
)
def test_b2_every_parent_refusal_fires(
    places: list[dict[str, Any]], people: list[dict[str, Any]], expected: str
) -> None:
    with pytest.raises(document.GraphInvalid) as refused:
        document.parse(dict(places=places, people=people))

    assert expected in str(refused.value), refused.value


@pytest.mark.parametrize(
    "parent",
    [None, "", "   ", 0, False, [], ["pl0"], {}],
    ids=["null", "empty", "blank", "zero", "false", "empty-list", "list", "object"],
)
def test_b2_a_parent_that_is_not_ONE_non_blank_id_is_refused_before_anything_else(
    parent: Any,
) -> None:
    """⛔ The shape is refused before ``check``, which lets ``None`` through."""
    with pytest.raises(document.GraphInvalid) as refused:
        document.parse(
            dict(places=[node("pl1", title=VALE, parent=parent), node("pl0", title=SHIRE)])
        )

    assert "'pl1'" in str(refused.value), refused.value
    assert "ONE local id" in str(refused.value), refused.value


def test_b2_a_null_parent_never_reaches_either_preview() -> None:
    """⛔ The review finding: ``parent: null`` parsed and rendered "inside None",
    then the writer refused the approved document inside the transaction."""
    with pytest.raises(document.GraphInvalid) as refused:
        document.parse(
            dict(people=[node("p1", given="Anon")], places=[node("pl1", title=VALE, parent=None)])
        )

    assert "None" in str(refused.value), refused.value


def test_b2_a_chain_of_new_places_and_an_attached_parent_are_ACCEPTED() -> None:
    """The non-vacuity partner: the refusals above are not refusing every parent."""
    parsed = document.parse(
        dict(
            places=[
                node("pl0", gramps_id="P0123"),
                node("pl1", title=SHIRE, type="state", parent="pl0"),
                node("pl2", title=VALE, parent="pl1"),
            ]
        )
    )

    assert [place.get("parent") for place in parsed.places] == [None, "pl0", "pl1"]


class _ResolvingPlaces:
    """``accessor``'s database: one place, public or private."""

    def __init__(self, private: bool) -> None:
        self.private = private

    def get_place_from_gramps_id(self, gramps_id: str) -> Any:
        if gramps_id != "P0123":
            return None
        private = self.private

        class Existing:
            def get_privacy(self) -> bool:
                return private

            def get_handle(self) -> str:
                return "H_EXISTING"

            def get_gramps_id(self) -> str:
                return "P0123"

            def get_name(self) -> Any:
                return type("N", (), {"get_value": lambda _self: "an existing place"})()

            def get_title(self) -> str:
                return "an existing place"

        return Existing()


@pytest.mark.parametrize(
    ("gramps_id", "private", "expected"),
    [("P0404", False, "not in the open tree"), ("P0123", True, "marked private")],
    ids=["missing", "private"],
)
def test_b2_a_MISSING_or_PRIVATE_attached_parent_is_refused_through_Resolution(
    gramps_id: str, private: bool, expected: str
) -> None:
    graph = dict(places=[node("pl0", gramps_id=gramps_id), node("pl1", title=VALE, parent="pl0")])
    accessor.bind(FakeDbState(db=_ResolvingPlaces(private)))
    try:
        resolution = accessor.resolve_nodes(graph)
    finally:
        accessor.forget()

    refusal = resolution.refusal() or ""
    assert expected in refusal and "P0" in refusal, refusal


# ---------------------------------------------------------------------------
# B3 -- the type vocabulary
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "wanted", ["gossip", "Country", "custom", "unknown", "_DEFAULT", [], 0, None, True]
)
def test_b3_a_type_that_is_not_an_accepted_NAME_is_refused(wanted: Any) -> None:
    """⛔ Absence is the only "none": ``[]`` and ``0`` are a chosen value."""
    with pytest.raises(document.GraphInvalid) as refused:
        document.parse(dict(places=[node("pl1", title=VALE, type=wanted)]))

    assert "pl1" in str(refused.value), refused.value


def test_b3_the_refusal_LISTS_the_vocabulary() -> None:
    with pytest.raises(document.GraphInvalid) as refused:
        document.parse(dict(places=[node("pl1", title=VALE, type="gossip")]))

    for accepted in _place_types.ACCEPTED_PLACE_TYPES:
        assert accepted in str(refused.value), (accepted, refused.value)


def test_b3_the_accepted_set_is_the_table_less_CUSTOM_and_UNKNOWN() -> None:
    rows = {attribute.lower() for attribute, _value, _key in _place_types.PLACE_TYPE_ROWS}
    assert document.PLACE_TYPES is _place_types.ACCEPTED_PLACE_TYPES
    assert rows - document.PLACE_TYPES == {"custom", "unknown"}
    for accepted in sorted(document.PLACE_TYPES):
        document.parse(dict(places=[node("pl1", title=VALE, type=accepted)]))


def test_b3_an_ABSENT_type_writes_none(monkeypatch: pytest.MonkeyPatch) -> None:
    _, tree, log = _write(
        monkeypatch, dict(places=[node("pl0", title=SHIRE), node("pl1", title=VALE, parent="pl0")])
    )

    assert not any(call[0] == "Place.set_type" for call in log.calls), log.calls
    assert all(place.place_type is None for place in tree.places.values())


def test_b3_the_writers_inlined_names_are_the_committed_ACCEPTED_SET() -> None:
    """⛔ The writer may not import the package; this binds its copy to the table."""
    writer = _writer("a_writer_for_place_types")

    assert set(writer.ACCEPTED_PLACE_TYPES) == set(_place_types.ACCEPTED_PLACE_TYPES)
    assert len(writer.ACCEPTED_PLACE_TYPES) == len(set(writer.ACCEPTED_PLACE_TYPES))


def test_b3_the_writer_refuses_by_MEMBERSHIP_and_resolves_by_ATTRIBUTE_NAME() -> None:
    writer = _writer("a_writer_resolving_place_types")
    stub = place_type_class()

    for reachable in ("_DATAMAP", "_DEFAULT", "custom", "unknown", "gossip", [], 0, None):
        with pytest.raises(ValueError):
            writer._place_type_name({"id": "pl1", "type": reachable})
    by_attribute = {attribute: value for attribute, value, _k in _place_types.PLACE_TYPE_ROWS}
    for accepted in sorted(_place_types.ACCEPTED_PLACE_TYPES):
        resolved = writer._resolved_place_type({"id": "pl1", "type": accepted}, stub)
        assert resolved.value == by_attribute[accepted.upper()], accepted


def test_b3_a_DRIFTED_vocabulary_refuses_the_whole_document_before_writing() -> None:
    writer = _writer("a_writer_with_drifted_place_types")
    graph = dict(places=[node("pl1", title=VALE, type="county")])
    dropped = sorted(_place_types.ACCEPTED_PLACE_TYPES)[0].upper()

    with pytest.raises(ValueError) as refused:
        writer._place_types_or_refuse(graph, place_type_class(without=(dropped,)))

    assert dropped.lower() in str(refused.value)
    assert "nothing has been written" in str(refused.value).lower()
    writer._place_types_or_refuse(graph, place_type_class())
    # A document typing no place is not refused for a type it never uses.
    writer._place_types_or_refuse(
        dict(places=[node("pl1", title=VALE)]), place_type_class(without=(dropped,))
    )


# ---------------------------------------------------------------------------
# B4 -- the written place has B0's shape, and find_place finds it
# ---------------------------------------------------------------------------


def test_b4_the_written_place_has_the_B0_shape_and_find_place_finds_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """⛔ B0's default: title = name = the given title, plus a type and ONE PlaceRef.

    B0 read the configured copy read-only and found every place flat, with
    ``name.value`` equal to ``title`` on all but 7 of 2,256 -- the shape assumed.
    ``find_place`` displays ``name.value``, so a place written this way is found
    by its title. The real-Gramps half is ``tests/integration/test_round_trip.py``.
    """
    _, tree, _ = _write(
        monkeypatch,
        dict(
            places=[
                node("pl0", gramps_id="P0123"),
                node("pl1", title=VALE, type="county", parent="pl0"),
            ]
        ),
    )
    (written,) = tree.places.values()
    assert written.title == VALE and written.name.value == VALE
    assert written.place_type.value == place_type_class().COUNTY
    assert len(written.placerefs) == 1

    accessor.bind(FakeDbState(db=tree))
    try:
        found = accessor.find_place("Invented Vale")
    finally:
        accessor.forget()

    assert [(match.gramps_id, match.display) for match in found.matches] == [
        (written.gramps_id, VALE)
    ], found


# ---------------------------------------------------------------------------
# B5 -- both previews name the type and the enclosing place
# ---------------------------------------------------------------------------

HIERARCHY = dict(
    places=[
        node("pl0", gramps_id="P0123"),
        node("pl1", title=VALE, type="county", parent="pl0"),
        node("pl2", title=HAMLET, parent="pl1"),
    ]
)


def test_b5_the_APPROVAL_preview_names_the_type_and_the_tree_display_of_the_parent() -> None:
    resolution = document.Resolution(
        nodes=(document.Resolved("pl0", "P0123", "place", found=True, display="Invented Region"),)
    )

    shown = document.preview(document.parse(HIERARCHY), resolution)

    assert f"Place   {VALE}  [county]  inside P0123  Invented Region" in shown, shown
    # A new parent is named by the title the graph gives it; no type, no bracket.
    assert f"Place   {HAMLET}  inside {VALE}" in shown, shown


def test_b5_the_CALLER_preview_names_the_parent_by_gramps_id_never_a_looked_up_name() -> None:
    shown = document.caller_preview(document.parse(HIERARCHY))

    assert f"place   {VALE}  [county]  inside P0123" in shown, shown
    assert f"place   {HAMLET}  inside {VALE}" in shown, shown


def test_b5_a_place_with_NEITHER_key_renders_as_it_always_did() -> None:
    graph = document.parse(dict(places=[node("pl1", title=VALE)]))

    assert f"  Place   {VALE}\n" in document.preview(graph) + "\n"
    assert f"  place   {VALE}\n" in document.caller_preview(graph) + "\n"


def test_b5_an_attached_place_with_a_type_has_it_DROPPED_and_shown_as_dropped() -> None:
    parsed = document.parse(
        dict(
            places=[node("pl0", gramps_id="P0123", type="country")],
            people=[node("p1", given="Anon")],
        )
    )
    resolution = document.Resolution(
        nodes=(document.Resolved("pl0", "P0123", "place", found=True, display="somewhere"),)
    )

    assert document.dropped_fields(parsed.places[0]) == ("type",)
    shown = document.preview(parsed, resolution)
    assert "the document also gave type -- NOT applied" in " ".join(shown.split()), shown
