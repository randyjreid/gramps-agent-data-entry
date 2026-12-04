"""C2 PR 1: the writer's edit pass, over fake Gramps objects (E2, E3, E5, E6, E11a).

⛔ **E2 is the property that matters most**: an edit changes ONLY the field it
names. The fakes log every mutating call on the record and its names, and each
test asserts the exact set, plus one ``commit_person`` per record.

⭐ **E5's undo lives HERE and in ``docs/restoring.md``, never in shipped code**
(no trigger for an undo tool). ``undo`` below applies the journal's ``restore``
payloads in reverse apply order, and removes the ``created`` records, the two
halves the plan names.
"""

from __future__ import annotations

import copy
from typing import Any

import pytest

from gramps_live_api.host import accessor, document
from tests.fixtures.edits import (
    DbState,
    FakeName,
    FakeNameType,
    FakePerson,
    FakeRecord,
    FakeSurname,
    FakeTree,
    Log,
    install_fake_gramps,
    state_of_person,
    state_to_name,
    writer_module,
)

WRITER = writer_module("a_writer_for_edits")


def person(
    log: Log, *alternates: FakeName, surnames: tuple[str, ...] = ("Fernwick",)
) -> FakePerson:
    return FakePerson(
        "H_P1",
        "I7001",
        FakeName("Quill", surnames, "Birth Name", log=log, label="primary"),
        alternates,
        log=log,
    )


def alternate(
    log: Log, given: str, surname: str, kind: str = "Also Known As", **more: Any
) -> FakeName:
    return FakeName(given, (surname,), kind, log=log, label=f"alternate {given}", **more)


def given_edit(**fields: Any) -> dict[str, Any]:
    edit: dict[str, Any] = dict(
        id="x1", gramps_id="I7001", field="given", was="Quill", now="Quillon"
    )
    edit.update(fields)
    return edit


def surname_edit(**fields: Any) -> dict[str, Any]:
    edit: dict[str, Any] = dict(
        id="x2", gramps_id="I7001", field="surname", was="Fernwick", now="Fernwicke"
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


def remove_edit(name: FakeName, **fields: Any) -> dict[str, Any]:
    """A removal bound to ``name``, the way the server binds it at proposal."""
    edit: dict[str, Any] = dict(
        id="x4",
        gramps_id="I7001",
        field="remove_alternate_name",
        given=name.first_name,
        surname=name.surname_list[0].surname if name.surname_list else "",
        type=name.type.xml_str(),
        matched=accessor._name_digest(name),
    )
    edit.update(fields)
    return edit


def write(
    monkeypatch: pytest.MonkeyPatch, log: Log, tree: FakeTree, graph: dict[str, Any]
) -> dict[str, Any]:
    install_fake_gramps(monkeypatch, log)
    stored = document.parse(graph, bound=True).as_dict()
    log.calls.clear()
    return dict(WRITER.write(DbState(tree), stored))


def mutations(log: Log) -> set[tuple[str, str, Any]]:
    """Every mutating call, hashable, with list arguments frozen."""
    return {
        (owner, method, tuple(argument) if isinstance(argument, list) else argument)
        for owner, method, argument in log.calls
        if method != "enter"
    }


# ---------------------------------------------------------------------------
# The test-side undo: both halves of the journal (E5, review r3 finding 3)
# ---------------------------------------------------------------------------


def undo(tree: FakeTree, result: dict[str, Any]) -> None:
    """Apply ``restore`` in REVERSE apply order, then remove the ``created`` records."""
    for entry in reversed(result.get("edits") or []):
        who = tree.get_person_from_gramps_id(entry["gramps_id"])
        restore = entry["restore"]
        primary = who.get_primary_name()
        if entry["field"] == "given":
            primary.first_name = restore["before"]
        elif entry["field"] == "surname":
            if restore["surname_created"]:
                primary.surname_list = []
            else:
                primary.surname_list[0].surname = restore["before"]
        elif entry["field"] == "add_alternate_name":
            held = who.alternate_names[restore["index"]]
            assert accessor._state_of(held) == restore["name"], (
                "the tree has moved on since the write: the name at the recorded position "
                "is not the one that was added, so undo stops here"
            )
            del who.alternate_names[restore["index"]]
        elif entry["field"] == "remove_alternate_name":
            who.alternate_names.insert(restore["index"], state_to_name(restore["name"]))
    for citation in result["created"].get("citations") or []:
        tree.delete_citation(citation)
    for source in result["created"].get("sources") or []:
        tree.delete_source(source)


# ---------------------------------------------------------------------------
# E2: exactly the named field, per field
# ---------------------------------------------------------------------------


def test_e2_given_changes_only_the_given_name(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree = FakeTree(person(log), log=log)
    write(monkeypatch, log, tree, dict(edits=[given_edit()]))
    assert mutations(log) == {
        ("primary", "set_first_name", "Quillon"),
        ("tree", "commit_person", "I7001"),
    }


def test_e2_surname_changes_only_the_single_surname(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree = FakeTree(person(log), log=log)
    write(monkeypatch, log, tree, dict(edits=[surname_edit()]))
    assert mutations(log) == {
        ("surname", "set_surname", "Fernwicke"),
        ("tree", "commit_person", "I7001"),
    }


def test_e2_a_surname_on_a_name_with_none_adds_one(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree = FakeTree(person(log, surnames=()), log=log)
    write(monkeypatch, log, tree, dict(edits=[surname_edit(was="")]))
    assert mutations(log) == {
        ("surname", "set_surname", "Fernwicke"),
        ("primary", "add_surname", "Fernwicke"),
        ("tree", "commit_person", "I7001"),
    }


def test_e2_an_added_name_sets_only_the_alternate_list(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree = FakeTree(person(log, alternate(log, "Quill", "Oldwick")), log=log)
    write(monkeypatch, log, tree, dict(edits=[add_edit()]))
    assert mutations(log) == {
        ("added name", "set_first_name", "Quill"),
        ("surname", "set_surname", "Marrowby"),
        ("added name", "add_surname", "Marrowby"),
        ("added name", "set_type", FakeNameType.MARRIED),
        ("person", "set_alternate_names", ("Quill", "Quill")),
        ("tree", "commit_person", "I7001"),
    }


def test_e2_a_removal_sets_only_the_alternate_list(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    gone = alternate(log, "Quill", "Oldwick")
    tree = FakeTree(person(log, alternate(log, "Quilla", "Elm"), gone), log=log)
    write(monkeypatch, log, tree, dict(edits=[remove_edit(gone)]))
    assert mutations(log) == {
        ("person", "set_alternate_names", ("Quilla",)),
        ("tree", "commit_person", "I7001"),
    }


def test_e2_every_edit_on_one_person_is_committed_once(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    gone = alternate(log, "Quill", "Oldwick")
    tree = FakeTree(person(log, gone), log=log)
    write(
        monkeypatch,
        log,
        tree,
        dict(edits=[given_edit(), surname_edit(), add_edit(), remove_edit(gone)]),
    )
    assert [call for call in log.calls if call[1] == "commit_person"] == [
        ("tree", "commit_person", "I7001")
    ]


# ---------------------------------------------------------------------------
# Result and journal shape
# ---------------------------------------------------------------------------


def test_the_result_lists_edits_in_apply_order(monkeypatch: pytest.MonkeyPatch) -> None:
    """Removals (descending index), additions (graph order), given, surname."""
    log = Log()
    first, second = alternate(log, "Quilla", "Elm"), alternate(log, "Quill", "Oldwick")
    tree = FakeTree(person(log, first, second), log=log)
    result = write(
        monkeypatch,
        log,
        tree,
        dict(
            edits=[
                surname_edit(),
                given_edit(),
                add_edit(),
                remove_edit(first, id="x5"),
                remove_edit(second),
            ]
        ),
    )
    assert [(e["id"], e["field"]) for e in result["edits"]] == [
        ("x4", "remove_alternate_name"),
        ("x5", "remove_alternate_name"),
        ("x3", "add_alternate_name"),
        ("x1", "given"),
        ("x2", "surname"),
    ]
    assert [e["restore"]["index"] for e in result["edits"][:3]] == [1, 0, 0]
    assert result["edited"] == {"people": ["I7001"]}


def test_a_graph_without_edits_returns_exactly_the_old_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = FakeTree(person(log), log=log)
    install_fake_gramps(monkeypatch, log)
    result = WRITER.write(DbState(tree), dict(people=[dict(id="p1", gramps_id="I7001")]))
    assert set(result) == {"created", "attached", "commits"}


# ---------------------------------------------------------------------------
# E3: a stale edit raises BEFORE the transaction
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "graph_of",
    [
        lambda gone: dict(edits=[given_edit(was="Quilly", now="Quillon")]),
        lambda gone: dict(edits=[surname_edit(was="Fernwyck")]),
        lambda gone: dict(edits=[remove_edit(gone, matched="b" * 64)]),
    ],
    ids=["given", "surname", "removal-digest"],
)
def test_e3_write_refuses_a_stale_edit_before_dbtxn(
    monkeypatch: pytest.MonkeyPatch, graph_of: Any
) -> None:
    log = Log()
    gone = alternate(log, "Quill", "Oldwick")
    tree = FakeTree(person(log, gone), log=log)
    with pytest.raises(WRITER.StaleEdit):
        write(monkeypatch, log, tree, graph_of(gone))
    assert log.calls == [], f"a stale edit reached the tree: {log.calls}"


def test_e3_edit_befores_names_the_edit_field_and_tree_value() -> None:
    log = Log()
    tree = FakeTree(person(log), log=log)
    with pytest.raises(WRITER.StaleEdit) as stale:
        WRITER.edit_befores(DbState(tree), dict(edits=[given_edit(was="Quilly")]))
    # ⛔ Names the edit and field, never a value: this text reaches the ended
    # record and host.log (/code-review r1).
    for value in ("Quill", "Quilly", "Quillon"):
        assert value not in str(stale.value)
    assert (
        "'x1'" in str(stale.value) and "given" in str(stale.value) and "I7001" in str(stale.value)
    )


def test_edit_befores_records_each_before_value() -> None:
    log = Log()
    gone = alternate(log, "Quill", "Oldwick")
    tree = FakeTree(person(log, alternate(log, "Quilla", "Elm"), gone), log=log)
    befores = WRITER.edit_befores(
        DbState(tree), dict(edits=[given_edit(), add_edit(), remove_edit(gone)])
    )
    assert befores[0] == dict(id="x1", gramps_id="I7001", field="given", before="Quill")
    assert befores[1]["before"] == ""
    assert befores[2]["before"]["index"] == 1
    assert befores[2]["before"]["name"] == accessor._state_of(gone)
    assert log.calls == []


# ---------------------------------------------------------------------------
# E11a: the removal is bound to the exact Name the proposal saw
# ---------------------------------------------------------------------------


def test_e11a_a_changed_suffix_refuses_the_removal(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    gone = alternate(log, "Quill", "Oldwick")
    edit = remove_edit(gone)
    gone.suffix = "Junior"
    tree = FakeTree(person(log, gone), log=log)
    with pytest.raises(WRITER.StaleEdit):
        WRITER.edit_befores(DbState(tree), dict(edits=[edit]))
    with pytest.raises(WRITER.StaleEdit):
        write(monkeypatch, log, tree, dict(edits=[edit]))
    assert log.calls == []


def test_e11a_a_replaced_name_with_the_same_triple_refuses(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    original = alternate(log, "Quill", "Oldwick", citations=("H_C1",))
    edit = remove_edit(original)
    replacement = alternate(log, "Quill", "Oldwick")
    tree = FakeTree(person(log, replacement), log=log)
    with pytest.raises(WRITER.StaleEdit):
        write(monkeypatch, log, tree, dict(edits=[edit]))
    assert log.calls == []


def test_e11a_an_identical_triple_added_beside_the_original_removes_the_original(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    original = alternate(log, "Quill", "Oldwick", citations=("H_C1",))
    edit = remove_edit(original)
    twin = alternate(log, "Quill", "Oldwick")
    tree = FakeTree(person(log, original, twin), log=log)
    write(monkeypatch, log, tree, dict(edits=[edit]))
    (left,) = tree.get_person_from_gramps_id("I7001").alternate_names
    assert left is twin


# ---------------------------------------------------------------------------
# E5: a round trip per field, over the whole record
# ---------------------------------------------------------------------------


def round_trip(
    monkeypatch: pytest.MonkeyPatch, tree: FakeTree, log: Log, graph: dict[str, Any]
) -> None:
    who = tree.get_person_from_gramps_id("I7001")
    before = copy.deepcopy(state_of_person(who))
    result = write(monkeypatch, log, tree, graph)
    assert state_of_person(who) != before, (
        "the write changed nothing, so the round trip proves nothing"
    )
    undo(tree, result)
    assert state_of_person(who) == before


def test_e5_given_round_trips(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    round_trip(monkeypatch, FakeTree(person(log), log=log), log, dict(edits=[given_edit()]))


def test_e5_surname_round_trips(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    round_trip(monkeypatch, FakeTree(person(log), log=log), log, dict(edits=[surname_edit()]))


def test_e5_a_created_surname_round_trips(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree = FakeTree(person(log, surnames=()), log=log)
    round_trip(monkeypatch, tree, log, dict(edits=[surname_edit(was="")]))


def test_e5_an_added_name_round_trips(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree = FakeTree(person(log, alternate(log, "Quilla", "Elm")), log=log)
    round_trip(monkeypatch, tree, log, dict(edits=[add_edit()]))


def test_e5_removing_the_MIDDLE_of_three_restores_the_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    first = alternate(log, "Quilla", "Elm")
    middle = alternate(log, "Quill", "Oldwick", "Married Name", suffix="Jr", citations=("H_C1",))
    last = alternate(log, "Quillet", "Ash")
    tree = FakeTree(person(log, first, middle, last), log=log)
    round_trip(monkeypatch, tree, log, dict(edits=[remove_edit(middle)]))
    names = [n.first_name for n in tree.get_person_from_gramps_id("I7001").alternate_names]
    assert names == ["Quilla", "Quill", "Quillet"]


def test_e5_every_field_at_once_round_trips(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    first = alternate(log, "Quilla", "Elm")
    middle = alternate(log, "Quill", "Oldwick")
    last = alternate(log, "Quillet", "Ash")
    tree = FakeTree(person(log, first, middle, last), log=log)
    round_trip(
        monkeypatch,
        tree,
        log,
        dict(
            edits=[
                given_edit(),
                surname_edit(),
                add_edit(),
                remove_edit(middle),
                remove_edit(last, id="x5"),
            ]
        ),
    )


def test_e5_an_added_name_cited_by_a_created_citation_undoes_by_both_halves(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The mixed case (r3 build note): the edits half AND the created half."""
    log = Log()
    tree = FakeTree(person(log), log=log)
    who = tree.get_person_from_gramps_id("I7001")
    before = copy.deepcopy(state_of_person(who))
    result = write(
        monkeypatch,
        log,
        tree,
        dict(
            source=dict(id="s1", title="Invented register"),
            citations=[dict(id="c1", source="s1", page="folio 4", attach_to=["x3"])],
            edits=[add_edit()],
        ),
    )
    added = who.alternate_names[0]
    assert added.citation_list == list(tree.citations), "the citation did not land on the name"
    assert who.citation_list == [], "the citation landed on the person instead of the name"
    undo(tree, result)
    assert state_of_person(who) == before
    assert tree.citations == {} and tree.sources == {}


# ---------------------------------------------------------------------------
# E4d: an existing citation already on the person can cite the new name
# ---------------------------------------------------------------------------


def test_e4d_an_existing_citation_already_on_the_person_lands_on_the_new_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = FakeTree(person(log), log=log)
    tree.add_citation_record(FakeRecord("H_C1", "C7001"))
    who = tree.get_person_from_gramps_id("I7001")
    who.citation_list = ["H_C1"]
    write(
        monkeypatch,
        log,
        tree,
        dict(citations=[dict(id="c1", gramps_id="C7001", attach_to=["x3"])], edits=[add_edit()]),
    )
    assert who.alternate_names[0].citation_list == ["H_C1"]
    assert who.citation_list == ["H_C1"]


# ---------------------------------------------------------------------------
# E6: the writer's copy of the name types, and drift refused before the transaction
# ---------------------------------------------------------------------------


def test_e6_the_writers_name_types_are_the_frozen_tables() -> None:
    assert {key for key, _attribute in WRITER.ACCEPTED_NAME_TYPES} == set(document.NAME_TYPES)


def test_e6_a_gramps_that_dropped_a_name_type_is_refused_before_the_transaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = FakeTree(person(log), log=log)
    install_fake_gramps(monkeypatch, log)
    monkeypatch.delattr(FakeNameType, "MARRIED")
    with pytest.raises(ValueError, match="Married Name"):
        WRITER.write(DbState(tree), document.parse(dict(edits=[add_edit()])).as_dict())
    assert log.calls == []


def test_e6_a_name_type_whose_value_now_means_another_key_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree = FakeTree(person(log), log=log)
    install_fake_gramps(monkeypatch, log)
    monkeypatch.setattr(FakeNameType, "MARRIED", FakeNameType.AKA)
    with pytest.raises(ValueError, match="Married Name"):
        WRITER.write(DbState(tree), document.parse(dict(edits=[add_edit()])).as_dict())


# ---------------------------------------------------------------------------
# The comparators: the accessor's and the writer's agree (OQ-12)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        FakeName("Quill", ("Fernwick",), "Birth Name"),
        FakeName("", (), "Also Known As"),
        FakeName("Quill", ("Fern", "Wick"), "Married Name"),
        FakeName("Quill", ("Fernwick",), custom="Married Name"),
        FakeName("Quill", ("Fernwick",), "Married Name", suffix="Jr", citations=("H_C1",)),
    ],
    ids=["plain", "empty", "two-surnames", "custom-type", "cited"],
)
def test_the_accessor_and_writer_comparators_agree(name: FakeName) -> None:
    """OQ-12: two copies, one answer. The accessor's are behind ``_name_fields``."""
    fields = accessor._name_fields(name)
    assert fields is not None
    assert WRITER._given_of(name) == fields[0]
    assert WRITER._surname_of(name) == fields[1]
    assert WRITER._type_key_of(name) == accessor._type_key_of(name)
    assert WRITER._state_of(name) == accessor._state_of(name)
    assert WRITER._name_digest(name) == accessor._name_digest(name)


def test_a_custom_type_spelled_like_a_key_is_not_that_key() -> None:
    assert accessor._type_key_of(FakeName("Quill", ("Fern",), custom="Married Name")) == ""


def test_the_digest_sees_a_part_outside_the_triple() -> None:
    plain = FakeName("Quill", ("Fernwick",), "Married Name")
    suffixed = FakeName("Quill", ("Fernwick",), "Married Name", suffix="Jr")
    assert accessor._name_digest(plain) != accessor._name_digest(suffixed)


def test_the_writers_edit_fields_are_the_packages() -> None:
    assert tuple(WRITER.EDIT_FIELDS) == tuple(document.EDIT_FIELDS)


def test_surname_fixture_is_primary_by_default() -> None:
    """Gramps' own ``Surname()`` defaults ``primary`` to True (probe); the fake agrees."""
    assert FakeSurname().primary is True


# ---------------------------------------------------------------------------
# Codex r1: multi-part alternate surnames in the writer, and the digest binding
# ---------------------------------------------------------------------------


def _multi_part(log: Log) -> FakeName:
    return FakeName("Tamsin", ("van", "Dorn"), "Also Known As", log=log, label="alternate Tamsin")


def test_r1_a_multi_part_removal_removes_exactly_that_name(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    keep, gone = alternate(log, "Quilla", "Elm"), _multi_part(log)
    tree = FakeTree(person(log, keep, gone), log=log)
    edit = remove_edit(gone, surname=WRITER._shown_surname_of(gone))
    assert edit["surname"] == "van Dorn"
    befores = WRITER.edit_befores(DbState(tree), dict(edits=[edit]))
    assert befores[0]["before"]["index"] == 1
    write(monkeypatch, log, tree, dict(edits=[edit]))
    assert tree.get_person_from_gramps_id("I7001").alternate_names == [keep]


def test_r1_the_digest_still_binds_a_multi_part_name(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    gone = _multi_part(log)
    edit = remove_edit(gone, surname=WRITER._shown_surname_of(gone))
    # A part OUTSIDE the triple, so only the digest can catch it.
    gone.suffix = "Jr"
    assert WRITER._triple(gone) == WRITER._wanted(edit)
    tree = FakeTree(person(log, gone), log=log)
    with pytest.raises(WRITER.StaleEdit):
        WRITER.edit_befores(DbState(tree), dict(edits=[edit]))
    with pytest.raises(WRITER.StaleEdit):
        write(monkeypatch, log, tree, dict(edits=[edit]))
    assert log.calls == []


def _prefixed() -> FakeName:
    name = FakeName("Tamsin", ("Dorn",), "Also Known As")
    name.surname_list[0].prefix = "van"
    return name


@pytest.mark.parametrize(
    "name",
    [
        FakeName("Tamsin", ("van", "Dorn"), "Also Known As"),
        _prefixed(),
        FakeName("Tamsin", (), "Also Known As"),
        FakeName("Tamsin", ("Dorn",), "Also Known As"),
    ],
    ids=["multi-part", "prefixed", "no-surname", "single"],
)
def test_r1_the_shown_surname_agrees_between_accessor_and_writer(name: FakeName) -> None:
    fields = accessor._name_fields(name)
    assert fields is not None
    assert WRITER._shown_surname_of(name) == accessor._shown_surname(fields)


def test_r1_the_edit_pass_refusal_carries_no_value() -> None:
    """The write's own line, reached only if the tree moves inside the transaction."""
    log = Log()
    tree = FakeTree(person(log), log=log)
    with pytest.raises(WRITER.StaleEdit) as stale:
        WRITER._apply_edits(tree, None, [given_edit(was="Quilly")], {}, {}, None, None, None)
    assert "'x1'" in str(stale.value) and "given" in str(stale.value)
    for value in ("Quill", "Quilly", "Quillon"):
        assert value not in str(stale.value)
