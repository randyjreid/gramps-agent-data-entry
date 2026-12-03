"""``ancestors``: a person's pedigree as one flat Ahnentafel list (M5), against a fake tree.

⭐ **Use-derived.** *Every ancestor alive in a date range* had no read, so the
answer came from an old export that still showed an adoptive line as biological.

⚠️ **Everything here is invented**: names, IDs and handles. The fakes are the
ones ``test_read_record.py`` uses, imported rather than copied, so a ChildRef's
type is an OBJECT here as it is in Gramps.

Criteria A1 to A6, A-route and build notes R1-3 and R2-1 are named in each test.

**The pedigree helper.** Person n has handle ``hn``, ID ``I{n:04d}``; when their
parents are in the tree, their parent family is ``hfn`` / ``F{n:04d}``, father
``h{2n}`` and mother ``h{2n+1}``, joined by a Birth/Birth ``ChildRef``.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import pytest

from gramps_live_api.host import accessor, httpd, reads
from tests.fixtures.host import FakeDbState, ask, running_host
from tests.unit.test_read_record import (
    FakeEvent,
    FakeFamily,
    FakeName,
    FakePerson,
    FakePlace,
    FakeRef,
    FakeRelation,
    FakeTree,
)


class CountingTree(FakeTree):
    """A ``FakeTree`` that counts ``get_person_from_handle`` per handle (A3)."""

    def __init__(self, *records: Any) -> None:
        super().__init__(*records)
        self.person_fetches: Counter[str] = Counter()

    def get_person_from_handle(self, handle: str) -> Any:
        self.person_fetches[handle] += 1
        return super().get_person_from_handle(handle)


def pedigree(generations: int) -> tuple[dict[int, FakePerson], dict[int, FakeFamily]]:
    """A full pedigree ``generations`` deep above person 1, unadded, so a test can edit it."""
    last = 2 ** (generations + 1) - 1
    people = {
        n: FakePerson(f"h{n}", f"I{n:04d}", primary=FakeName(f"Given{n}", "Quillfeather"))
        for n in range(1, last + 1)
    }
    families = {}
    for n in range(1, last + 1):
        if 2 * n + 1 > last:
            continue
        families[n] = FakeFamily(
            f"hf{n}",
            f"F{n:04d}",
            father=f"h{2 * n}",
            mother=f"h{2 * n + 1}",
            children=[FakeRef(f"h{n}")],
        )
        people[n].parent_families = [f"hf{n}"]
    return people, families


def tree_of(
    people: dict[int, FakePerson], families: dict[int, FakeFamily], *extra: Any
) -> CountingTree:
    return CountingTree(*people.values(), *families.values(), *extra)


def walk(database: FakeTree, gramps_id: str = "I0001", generations: str = "") -> reads.Record:
    accessor.bind(FakeDbState(db=database))
    try:
        return accessor.ancestors(gramps_id, generations)
    finally:
        accessor.forget()


def rows(record: reads.Record) -> reads.Found:
    return dict(record.sections)["ancestors"]


def by_number(record: reads.Record) -> dict[int, reads.Match]:
    return {int(m.detail["number"]): m for m in rows(record).matches}  # type: ignore[arg-type]


PERSON_FIELDS = (
    "birth_date",
    "birth_place",
    "death_date",
    "death_place",
    "parent_family",
    "other_parent_families",
)


# ---------------------------------------------------------------------------
# A1: numbering, and nothing walked through a private person
# ---------------------------------------------------------------------------


def test_a1_three_public_generations_give_rows_1_to_15() -> None:
    record = walk(tree_of(*pedigree(3)))

    assert record.found and record.kind == "person" and record.gramps_id == "I0001"
    assert record.detail == {"generations": 3, "more_generations": False, "cut_short": False}
    shown = by_number(record)
    assert sorted(shown) == list(range(1, 16))
    for n, match in shown.items():
        assert match.gramps_id == f"I{n:04d}"
        assert match.detail["generation"] == n.bit_length() - 1
        assert match.detail["repeat_of"] == 0
        assert match.detail["relation"] == ("" if n == 1 else "Birth")
        assert match.detail["parent_family"] == (f"F{n:04d}" if n < 8 else "")
    assert rows(record).matched == 15 and not rows(record).capped


def test_a1_a_missing_father_leaves_2_4_and_5_empty_and_the_mother_is_still_3() -> None:
    people, families = pedigree(3)
    families[1].father = ""

    shown = by_number(walk(tree_of(people, families)))

    assert sorted(shown) == [1, 3, 6, 7, 12, 13, 14, 15]
    assert shown[3].gramps_id == "I0003"


def test_a1_p_nothing_is_walked_through_a_private_person() -> None:
    people, families = pedigree(3)
    people[2].private = True

    found = rows(walk(tree_of(people, families)))
    shown = {int(m.detail["number"]) for m in found.matches}  # type: ignore[arg-type]

    assert not shown & {2, 4, 5, 8, 9, 10, 11}
    assert found.matched == 15 - 7
    assert "I0004" not in json.dumps([m.gramps_id for m in found.matches])


# ---------------------------------------------------------------------------
# A2: the followed family and its type
# ---------------------------------------------------------------------------


def _adoptive_and_birth(adoptive_link_private: bool = False) -> CountingTree:
    return CountingTree(
        FakePerson("h1", "I0001", parent_families=["hfa", "hfb"]),
        FakePerson("hpa", "I0010"),
        FakePerson("hma", "I0011"),
        FakePerson("hpb", "I0020"),
        FakePerson("hmb", "I0021"),
        FakeFamily(
            "hfa",
            "F0010",
            father="hpa",
            mother="hma",
            children=[
                FakeRef(
                    "h1",
                    private=adoptive_link_private,
                    father_relation="Adopted",
                    mother_relation="Adopted",
                )
            ],
        ),
        FakeFamily("hfb", "F0020", father="hpb", mother="hmb", children=[FakeRef("h1")]),
    )


def test_a2_the_first_listed_family_is_followed_and_the_other_is_listed_with_its_type() -> None:
    shown = by_number(walk(_adoptive_and_birth()))

    assert shown[2].gramps_id == "I0010" and shown[3].gramps_id == "I0011"
    assert shown[2].detail["relation"] == "Adopted"
    assert shown[3].detail["relation"] == "Adopted"
    assert shown[1].detail["parent_family"] == "F0010"
    others = shown[1].detail["other_parent_families"]
    assert isinstance(others, reads.Found)
    assert [m.gramps_id for m in others.matches] == ["F0020"]
    assert others.matches[0].detail == {"father_relation": "Birth", "mother_relation": "Birth"}


def test_a2_a_private_child_link_moves_the_walk_to_the_next_family_and_hides_the_first() -> None:
    record = walk(_adoptive_and_birth(adoptive_link_private=True))
    shown = by_number(record)

    assert shown[2].gramps_id == "I0020" and shown[2].detail["relation"] == "Birth"
    assert shown[1].detail["parent_family"] == "F0020"
    others = shown[1].detail["other_parent_families"]
    assert isinstance(others, reads.Found) and others.matched == 0
    every = json.dumps(httpd._record_wire(record))
    assert "F0010" not in every and "I0010" not in every


def test_a2_p_a_private_other_family_is_absent_and_not_counted() -> None:
    database = _adoptive_and_birth()
    database.by_kind["family"][1].private = True

    others = by_number(walk(database))[1].detail["other_parent_families"]

    assert isinstance(others, reads.Found) and others.matched == 0 and others.matches == ()


def test_a2_p_an_other_family_joined_by_a_private_child_link_is_absent_and_not_counted() -> None:
    database = _adoptive_and_birth()
    database.by_kind["family"][1].children = [FakeRef("h1", private=True)]

    others = by_number(walk(database))[1].detail["other_parent_families"]

    assert isinstance(others, reads.Found) and others.matched == 0


def test_a2_a_family_holding_no_child_link_for_the_person_is_not_followed() -> None:
    database = _adoptive_and_birth()
    database.by_kind["family"][0].children = []

    shown = by_number(walk(database))

    assert shown[1].detail["parent_family"] == "F0020" and shown[2].gramps_id == "I0020"


def test_a_parent_family_listed_twice_is_tried_once() -> None:
    database = _adoptive_and_birth()
    database.by_kind["person"][0].parent_families = ["hfa", "hfa", "hfb"]

    others = by_number(walk(database))[1].detail["other_parent_families"]

    assert isinstance(others, reads.Found)
    assert [m.gramps_id for m in others.matches] == ["F0020"]


# ---------------------------------------------------------------------------
# A3: pedigree collapse, per-appearance relation, and a data loop
# ---------------------------------------------------------------------------


def _collapsed(relation_at_6: str = "Birth") -> CountingTree:
    """Person 4 is also the father of 3, so they are reached as 4 and as 6."""
    people, families = pedigree(3)
    families[3].father = "h4"
    families[3].children = [FakeRef("h3", father_relation=relation_at_6)]
    del people[6]
    del people[12], people[13]
    del families[6]
    return tree_of(people, families)


def test_a3_a_repeated_ancestor_gets_repeat_of_and_is_not_walked_again() -> None:
    database = _collapsed()
    shown = by_number(walk(database))

    assert shown[6].gramps_id == "I0004"
    assert shown[6].detail["repeat_of"] == 4 and shown[4].detail["repeat_of"] == 0
    for key in PERSON_FIELDS:
        assert shown[6].detail[key] == shown[4].detail[key], key
    assert shown[6].display == shown[4].display
    assert 12 not in shown and 13 not in shown
    assert 8 in shown and 9 in shown
    assert database.person_fetches["h4"] == 1
    assert database.person_fetches["h8"] == 1 and database.person_fetches["h9"] == 1


def test_a3_relation_each_appearance_carries_its_own_link_type() -> None:
    """Review round 1, finding 1: an adoptive link must not read as birth."""
    shown = by_number(walk(_collapsed(relation_at_6="Adopted")))

    assert shown[4].detail["relation"] == "Birth"
    assert shown[6].detail["relation"] == "Adopted"


def test_a3_loop_a_person_recorded_as_their_own_grandparent_still_answers() -> None:
    people, families = pedigree(2)
    families[2].father = "h1"
    del people[4]

    record = walk(tree_of(people, families), generations="5")
    shown = by_number(record)

    assert shown[4].gramps_id == "I0001" and shown[4].detail["repeat_of"] == 1
    assert 8 not in shown and 9 not in shown
    assert rows(record).matched == len(shown)


# ---------------------------------------------------------------------------
# A4: bounds
# ---------------------------------------------------------------------------


def test_a4_five_generations_are_63_rows_capped_at_25_lowest_numbers_first() -> None:
    record = walk(tree_of(*pedigree(5)), generations="5")
    found = rows(record)

    assert found.matched == 63 and found.shown == reads.RESULT_CAP and found.capped
    assert [m.detail["number"] for m in found.matches] == list(range(1, 26))
    assert record.detail["generations"] == 5


def test_a4_more_generations_is_true_when_a_public_parent_lies_beyond_the_limit() -> None:
    record = walk(tree_of(*pedigree(3)), generations="2")

    assert sorted(by_number(record)) == list(range(1, 8))
    assert record.detail["more_generations"] is True


def test_a4_more_generations_is_false_when_the_only_parents_beyond_are_private() -> None:
    people, families = pedigree(3)
    for n in range(8, 16):
        people[n].private = True

    record = walk(tree_of(people, families), generations="2")

    assert record.detail["more_generations"] is False


@pytest.mark.parametrize("given", ["0", "6", "-1", "x", "3.0", "٣", " 3", "3\n", "9" * 5000])
def test_a4_an_invalid_generations_is_refused(given: str) -> None:
    with pytest.raises(reads.InvalidParameter) as refused:
        walk(tree_of(*pedigree(1)), generations=given)

    assert str(reads.GENERATIONS_MAX) in str(refused.value)


def test_a4_empty_generations_means_three() -> None:
    record = walk(tree_of(*pedigree(4)))

    assert record.detail["generations"] == reads.GENERATIONS_DEFAULT == 3
    assert max(by_number(record)) == 15 and record.detail["more_generations"] is True


def ancestors_route(gramps_id: str, generations: str = "") -> str:
    return "/find/ancestors?" + urlencode({"gramps_id": gramps_id, "generations": generations})


def test_a4_an_invalid_generations_is_a_400_invalid_parameter_over_http(tmp_path: Path) -> None:
    with running_host(tmp_path, FakeDbState(db=tree_of(*pedigree(1)))) as (host, loop):
        answer = ask(host, loop, route=ancestors_route("I0001", "6"))

    assert answer.status == 400
    assert answer.body["error"] == httpd.INVALID_PARAMETER == "invalid-parameter"


def test_a4_keyed_a_five_generation_walk_uses_keyed_lookups_only() -> None:
    database = tree_of(*pedigree(5))

    record = walk(database, generations="5")

    assert rows(record).matched == 63
    assert database.forbidden == [], f"ancestors reached past keyed lookups: {database.forbidden}"


# ---------------------------------------------------------------------------
# R1-3: the scan budget
# ---------------------------------------------------------------------------


def test_r1_3_more_parent_families_than_the_budget_is_cut_short_and_does_not_raise() -> None:
    subject = FakePerson(
        "h1", "I0001", parent_families=[f"hx{n}" for n in range(reads.ANCESTOR_SCAN_BUDGET + 1)]
    )

    record = walk(CountingTree(subject))

    assert record.found and record.detail["cut_short"] is True
    assert [m.gramps_id for m in rows(record).matches] == ["I0001"]


def test_r1_3_a_family_with_more_children_than_the_budget_is_cut_short() -> None:
    people, families = pedigree(1)
    families[1].children = [FakeRef(f"hz{n}") for n in range(reads.ANCESTOR_SCAN_BUDGET)] + [
        FakeRef("h1")
    ]

    record = walk(tree_of(people, families))

    assert record.detail["cut_short"] is True
    assert by_number(record)[1].detail["parent_family"] == ""


def test_r1_3_an_ordinary_walk_is_not_cut_short() -> None:
    assert walk(tree_of(*pedigree(5)), generations="5").detail["cut_short"] is False


# ---------------------------------------------------------------------------
# A5: dates and places
# ---------------------------------------------------------------------------


def _with_vitals(**changes: Any) -> CountingTree:
    people, families = pedigree(1)
    people[2].birth = FakeRef("hb", role=None, private=changes.get("ref_private", False))
    people[2].death = FakeRef("hd", role=None)
    return tree_of(
        people,
        families,
        FakeEvent(
            "hb",
            "E0001",
            kind="Birth",
            date=changes.get("date", "1820-03-04"),
            place="hpl",
            private=changes.get("event_private", False),
        ),
        FakeEvent("hd", "E0002", kind="Death", date="1890", place="hpl2"),
        FakePlace(
            "hpl", "P0001", name="Invented Hollow", private=changes.get("place_private", False)
        ),
        FakePlace("hpl2", "P0002", name="Mistral Fen"),
    )


def test_a5_dates_and_places_are_reported() -> None:
    row = by_number(walk(_with_vitals()))[2].detail

    assert (row["birth_date"], row["birth_place"]) == ("1820-03-04", "Invented Hollow")
    assert (row["death_date"], row["death_place"]) == ("1890", "Mistral Fen")


@pytest.mark.parametrize(
    "changes, empty",
    [
        ({"ref_private": True}, ("birth_date", "birth_place")),
        ({"event_private": True}, ("birth_date", "birth_place")),
        ({"place_private": True}, ("birth_place",)),
        ({"date": ""}, ("birth_date",)),
    ],
    ids=["private-ref", "private-event", "private-place", "empty-date"],
)
def test_a5_a_private_or_empty_vital_answers_empty_and_the_row_stays(
    changes: dict[str, Any], empty: tuple[str, ...]
) -> None:
    shown = by_number(walk(_with_vitals(**changes)))

    assert shown[2].gramps_id == "I0002"
    for key in empty:
        assert shown[2].detail[key] == "", key
    assert shown[2].detail["death_place"] == "Mistral Fen"
    every = json.dumps(httpd._record_wire(walk(_with_vitals(**changes))))
    if "place_private" in changes:
        assert "Invented Hollow" not in every


# ---------------------------------------------------------------------------
# R2-1: ChildRefType.NONE is spelt "" in an ancestor row
# ---------------------------------------------------------------------------


def test_r2_1_childreftype_none_answers_empty_in_an_ancestor_row() -> None:
    people, families = pedigree(1)
    families[1].children = [
        FakeRef("h1", father_relation=FakeRelation("None", 0), mother_relation="Adopted")
    ]

    shown = by_number(walk(tree_of(people, families)))

    assert shown[2].detail["relation"] == "" and shown[3].detail["relation"] == "Adopted"


# ---------------------------------------------------------------------------
# A-route: the target, and plain JSON
# ---------------------------------------------------------------------------


def test_a_route_a_private_subject_is_a_403_naming_the_id(tmp_path: Path) -> None:
    people, families = pedigree(1)
    people[1].private = True
    with running_host(tmp_path, FakeDbState(db=tree_of(people, families))) as (host, loop):
        answer = ask(host, loop, route=ancestors_route("I0001"))

    assert answer.status == 403
    assert answer.body["error"] == httpd.TARGET_IS_PRIVATE
    assert "I0001" in answer.body["detail"]


def test_a_route_an_absent_id_is_a_200_found_false(tmp_path: Path) -> None:
    with running_host(tmp_path, FakeDbState(db=tree_of(*pedigree(1)))) as (host, loop):
        answer = ask(host, loop, route=ancestors_route("I9999"))

    assert answer.status == 200 and answer.body == {"ok": True, "found": False}


def test_a_route_a_closed_tree_answers_not_found() -> None:
    accessor.forget()

    assert accessor.ancestors("I0001") == reads.Record(found=False)


def test_a_route_an_empty_id_is_refused() -> None:
    with pytest.raises(reads.SearchTermRequired):
        walk(tree_of(*pedigree(1)), gramps_id="  ")


def _every_value_is_plain(value: Any, where: str = "body") -> None:
    assert isinstance(value, str | int | bool | list | dict), f"{where} is {type(value)}"
    if isinstance(value, dict):
        for key, inner in value.items():
            _every_value_is_plain(inner, f"{where}.{key}")
    if isinstance(value, list):
        for index, inner in enumerate(value):
            _every_value_is_plain(inner, f"{where}[{index}]")


def test_a_route_the_answer_is_plain_json(tmp_path: Path) -> None:
    database = _adoptive_and_birth()
    with running_host(tmp_path, FakeDbState(db=database)) as (host, loop):
        answer = ask(host, loop, route=ancestors_route("I0001", "2"))

    assert answer.status == 200, answer.body
    json.loads(json.dumps(answer.body))
    _every_value_is_plain(answer.body)
    assert answer.body["generations"] == 2 and answer.body["cut_short"] is False
    first = answer.body["ancestors"]["results"][0]
    assert first["number"] == 1 and first["relation"] == "" and first["repeat_of"] == 0
    assert first["other_parent_families"]["results"][0]["gramps_id"] == "F0020"
