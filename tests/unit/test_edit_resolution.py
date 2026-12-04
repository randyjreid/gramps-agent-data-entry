"""C2 PR 1: edits resolved by the accessor, at proposal and at approval (E3, E7, E10, E11).

⭐ **One function at both ends.** ``resolve_nodes`` answers ``/resolve`` (unbound,
the agent's graph) and the approval-side re-resolve (bound, the stored graph), so
what is refused at proposal is refused at approval for the same reason.

⚠️ Every name and ID here is invented; fixtures are keyword arguments.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from gramps_live_api.host import accessor, document, httpd
from tests.fixtures.edits import FakeName, FakePerson, FakeRecord, FakeTree, Log
from tests.fixtures.host import FakeDbState, running_host


class Tree(FakeTree):
    """The edit fake, plus the lookups ``resolve_nodes`` makes for nodes and display."""

    def iter_people(self) -> Iterator[FakePerson]:
        yield from self.people.values()


def who(
    *alternates: FakeName, private: bool = False, primary: FakeName | None = None
) -> FakePerson:
    return FakePerson(
        "H_P1",
        "I7001",
        primary or FakeName("Quill", ("Fernwick",), "Birth Name"),
        alternates,
        private=private,
    )


def resolve(
    tree: Tree, *edits: dict[str, Any], bound: bool = False, **groups: Any
) -> document.Resolution:
    accessor.forget()
    accessor.bind(FakeDbState(db=tree))
    try:
        return accessor.resolve_nodes(dict(edits=list(edits), **groups), bound=bound)
    finally:
        accessor.forget()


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


def remove_edit(**fields: Any) -> dict[str, Any]:
    edit: dict[str, Any] = dict(
        id="x4",
        gramps_id="I7001",
        field="remove_alternate_name",
        given="Quill",
        surname="Oldwick",
        type="Also Known As",
    )
    edit.update(fields)
    return edit


def aka(given: str = "Quill", surname: str = "Oldwick", **more: Any) -> FakeName:
    return FakeName(given, (surname,), "Also Known As", **more)


# ---------------------------------------------------------------------------
# Targets: private and missing refused BY NAME, for free (ruling 1, E10)
# ---------------------------------------------------------------------------


def test_e10_a_private_person_target_is_refused_by_name() -> None:
    resolution = resolve(Tree(who(private=True)), given_edit())
    refusal = resolution.refusal() or ""
    assert "I7001" in refusal and "private" in refusal
    assert resolution.edits == ()


def test_a_missing_target_is_reported_missing_not_stale() -> None:
    resolution = resolve(Tree(), given_edit())
    assert [node.gramps_id for node in resolution.missing] == ["I7001"]
    assert "not in the open tree" in (resolution.refusal() or "")


def test_an_edit_target_is_resolved_for_EDIT_not_attach() -> None:
    resolution = resolve(Tree(who()), given_edit())
    (node,) = resolution.nodes
    assert node.purpose == "edit" and node.found and node.local_id == "x1"


# ---------------------------------------------------------------------------
# E3 at proposal: a stale was names the edit, the field and the tree's value
# ---------------------------------------------------------------------------


def test_e3_a_stale_given_is_unappliable_naming_id_field_and_tree_value() -> None:
    resolution = resolve(Tree(who()), given_edit(was="Quilly", now="Quillon"))
    # ⛔ Value-free where it can be stored or logged (/code-review r1): the
    # refusal the plugin records names the edit and field, never a name.
    ((local, reason),) = resolution.unappliable
    assert local == "x1" and "given" in reason
    refusal = resolution.refusal() or ""
    assert "x1" in refusal and "given" in refusal
    for value in ("Quill", "Quilly", "Quillon"):
        assert value not in reason and value not in refusal
    # ⭐ The AGENT is told the tree's current value, to correct ``was`` (E3).
    ((_local, told),) = resolution.unappliable_for_agent
    assert "'Quill'" in told and "given" in told


def test_a_current_was_gives_the_tree_form_as_before() -> None:
    resolution = resolve(Tree(who()), given_edit(), surname_edit())
    assert [(e.local_id, e.before, e.problem) for e in resolution.edits] == [
        ("x1", "Quill", None),
        ("x2", "Fernwick", None),
    ]
    assert resolution.refusal() is None


def test_a_private_primary_name_refuses_a_given_edit() -> None:
    person = who(primary=FakeName("Quill", ("Fernwick",), private=True))
    resolution = resolve(Tree(person), given_edit())
    ((_local, reason),) = resolution.unappliable
    assert "private" in reason and "Quill" not in reason


def test_a_surname_of_two_components_is_refused() -> None:
    person = who(primary=FakeName("Quill", ("Fern", "Wick")))
    resolution = resolve(Tree(person), surname_edit(was="Fern"))
    ((_local, reason),) = resolution.unappliable
    assert "more than one" in reason


def test_a_surname_on_a_name_with_none_is_compared_against_empty() -> None:
    person = who(primary=FakeName("Quill", ()))
    assert resolve(Tree(person), surname_edit(was="")).refusal() is None


# ---------------------------------------------------------------------------
# Additions
# ---------------------------------------------------------------------------


def test_adding_a_duplicate_of_a_public_alternate_name_is_refused() -> None:
    person = who(FakeName("Quill", ("Marrowby",), "Married Name"))
    ((local, reason),) = resolve(Tree(person), add_edit()).unappliable
    assert local == "x3" and "already there" in reason


def test_adding_a_new_alternate_name_is_appliable() -> None:
    assert resolve(Tree(who(aka())), add_edit()).refusal() is None


# ---------------------------------------------------------------------------
# E11: a removal matches exactly one PUBLIC alternate name, or is refused
# ---------------------------------------------------------------------------


def test_e11_one_match_returns_its_digest_index_parts_and_references() -> None:
    tree = Tree(who(aka("Quilla", "Elm"), aka(suffix="Jr", citations=("H_C1",), notes=("H_N1",))))
    tree.add_citation_record(FakeRecord("H_C1", "C7001"))
    tree.add_note_record(FakeRecord("H_N1", "N7001"))
    (state,) = resolve(tree, remove_edit()).edits
    assert state.problem is None and state.index == 1
    assert state.matched == accessor._name_digest(tree.people["H_P1"].alternate_names[1])
    assert "Quill Oldwick" in state.before and "suffix Jr" in state.before
    assert state.references == ("citation C7001", "note N7001")


def test_e11_no_match_is_refused() -> None:
    (state,) = resolve(Tree(who(aka("Quilla", "Elm"))), remove_edit()).edits
    assert state.problem is not None and "no alternate name" in state.problem


def test_e11_two_matches_are_refused_with_the_count() -> None:
    (state,) = resolve(Tree(who(aka(), aka(suffix="Jr"))), remove_edit()).edits
    assert state.problem is not None and "2" in state.problem and "ambiguous" in state.problem


def test_e11_a_match_on_the_primary_name_only_is_refused() -> None:
    person = who(primary=FakeName("Quill", ("Oldwick",), "Also Known As"))
    (state,) = resolve(Tree(person), remove_edit()).edits
    assert state.problem is not None and "primary" in state.problem


def test_e11_e10_a_private_only_match_reads_as_no_match_at_all() -> None:
    """Owner's ruling (3 Dec 2026): a private alternate name is invisible, as in
    ``read_record``. The answer must be the one an ABSENT name gets, word for word,
    so it cannot reveal that a private name exists."""
    (private_only,) = resolve(Tree(who(aka(private=True))), remove_edit()).edits
    (absent,) = resolve(Tree(who()), remove_edit()).edits
    assert private_only.problem == absent.problem
    assert private_only.problem is not None and "no alternate name" in private_only.problem
    assert "private" not in private_only.problem


def test_e10_a_private_twin_of_an_added_name_is_not_reported_as_a_duplicate() -> None:
    """The same rule for an addition: a private name is never compared or counted."""
    person = who(FakeName("Quill", ("Marrowby",), "Married Name", private=True))
    assert resolve(Tree(person), add_edit()).refusal() is None


class _Untouchable:
    """A PRIVATE name whose parts raise if anything reads them."""

    def get_privacy(self) -> bool:
        return True

    def get_first_name(self) -> str:
        raise AssertionError("a private name's given name was read")

    def get_surname(self) -> str:
        raise AssertionError("a private name's surname was read")

    def get_surname_list(self) -> list[Any]:
        raise AssertionError("a private name's surname list was read")


def test_name_fields_never_reads_a_private_name() -> None:
    """⛔ The owner's condition for the third name reader: its own negative control.

    ``_name_fields`` is the one function added to the privacy-gate test's allowed
    list. It must answer ``None`` for a private name without reading any part.
    """
    assert accessor._name_fields(_Untouchable()) is None


def test_name_fields_control_a_public_name_is_read() -> None:
    """The positive half, so the test above cannot pass on a reader that reads nothing."""
    assert accessor._name_fields(FakeName("Quill", ("Fernwick",))) == (
        "Quill",
        "Fernwick",
        "Fernwick",
    )


def test_resolution_never_reads_a_private_alternate_name() -> None:
    """Through the whole resolution, not only the helper."""
    person = who()
    person.alternate_names = [_Untouchable()]  # type: ignore[list-item]
    (state,) = resolve(Tree(person), remove_edit()).edits
    assert state.problem is not None and "no alternate name" in state.problem


def test_e11_a_private_twin_does_not_make_a_public_match_ambiguous() -> None:
    (state,) = resolve(Tree(who(aka(private=True), aka())), remove_edit()).edits
    assert state.problem is None and state.index == 1


def test_e11b_private_references_render_withheld_never_by_id() -> None:
    tree = Tree(who(aka(citations=("H_C1",), notes=("H_N1",))))
    tree.add_citation_record(FakeRecord("H_C1", "C7999", private=True))
    tree.add_note_record(FakeRecord("H_N1", "N7999", private=True))
    (state,) = resolve(tree, remove_edit()).edits
    assert state.references == (
        "citation " + accessor.WITHHELD_REFERENCE,
        "note " + accessor.WITHHELD_REFERENCE,
    )
    assert "C7999" not in repr(state) and "N7999" not in repr(state)


# ---------------------------------------------------------------------------
# E11a: bound, at approval -- triple AND digest
# ---------------------------------------------------------------------------


def _bound(name: FakeName) -> dict[str, Any]:
    return remove_edit(matched=accessor._name_digest(name))


def test_e11a_bound_matches_by_digest() -> None:
    name = aka()
    (state,) = resolve(Tree(who(name)), _bound(name), bound=True).edits
    assert state.problem is None and state.index == 0


def test_e11a_a_changed_part_outside_the_triple_is_refused_at_re_resolve() -> None:
    name = aka()
    edit = _bound(name)
    name.suffix = "Junior"
    (state,) = resolve(Tree(who(name)), edit, bound=True).edits
    assert state.problem is not None and "changed or is gone" in state.problem


def test_e11a_a_replaced_name_of_the_same_triple_is_refused_at_re_resolve() -> None:
    edit = _bound(aka(citations=("H_C1",)))
    (state,) = resolve(Tree(who(aka())), edit, bound=True).edits
    assert state.problem is not None


def test_e11a_a_second_identical_triple_beside_the_original_selects_the_original() -> None:
    original = aka(citations=("H_C1",))
    edit = _bound(original)
    (state,) = resolve(Tree(who(aka(), original)), edit, bound=True).edits
    assert state.problem is None and state.index == 1


# ---------------------------------------------------------------------------
# E4d: a citation aimed at an added name is never "already cited"
# ---------------------------------------------------------------------------


def test_e4d_a_citation_on_the_person_is_not_already_cited_on_its_new_name() -> None:
    person = who()
    person.citation_list = ["H_C1"]
    tree = Tree(person)
    tree.add_citation_record(FakeRecord("H_C1", "C7001"))
    resolution = resolve(
        tree, add_edit(), citations=[dict(id="c1", gramps_id="C7001", attach_to=["x3"])]
    )
    assert resolution.already_cited == ()
    assert resolution.refusal() is None


def test_e4d_control_the_same_citation_on_the_person_node_IS_already_cited() -> None:
    """The check still works for an attachment target, so the skip above is scoped."""
    person = who()
    person.citation_list = ["H_C1"]
    tree = Tree(person)
    tree.add_citation_record(FakeRecord("H_C1", "C7001"))
    resolution = resolve(
        tree,
        people=[dict(id="p1", gramps_id="I7001")],
        citations=[dict(id="c1", gramps_id="C7001", attach_to=["p1"])],
    )
    assert resolution.already_cited == (("C7001", "I7001"),)


# ---------------------------------------------------------------------------
# /resolve on the wire: unappliable and matched, and nothing private
# ---------------------------------------------------------------------------


def _post_resolve(host: Any, loop: Any, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    request = urllib.request.Request(
        f"http://{httpd.LOOPBACK}:{host.port}{httpd.RESOLVE_ROUTE}",
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={"Authorization": f"Bearer {host.token}", "Content-Type": "application/json"},
    )
    outcome: dict[str, Any] = {}

    def call() -> None:
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                outcome["answer"] = (response.status, json.loads(response.read()))
        except urllib.error.HTTPError as refusal:
            outcome["answer"] = (refusal.code, json.loads(refusal.read()))

    thread = threading.Thread(target=call, name="the-resolve-client")
    thread.start()
    while thread.is_alive():
        loop.drain()
        time.sleep(0.005)
    thread.join(timeout=30)
    assert "answer" in outcome, "the request produced no answer"
    return outcome["answer"]


def test_resolve_answers_unappliable_and_matched_and_no_reference(tmp_path: Path) -> None:
    name = aka(citations=("H_C1",))
    tree = Tree(who(name))
    tree.add_citation_record(FakeRecord("H_C1", "C7999", private=True))
    with running_host(tmp_path, FakeDbState(db=tree)) as (host, loop):
        status, answer = _post_resolve(
            host, loop, dict(edits=[remove_edit(), given_edit(was="Quilly")])
        )
    assert status == 200, answer
    assert answer["matched"] == [dict(id="x4", digest=accessor._name_digest(name))]
    assert [row["id"] for row in answer["unappliable"]] == ["x1"]
    assert "C7999" not in json.dumps(answer) and "H_C1" not in json.dumps(answer)


def test_resolve_refuses_an_agent_supplied_matched(tmp_path: Path) -> None:
    """E11a: unbound parse at /resolve refuses ``matched``."""
    with running_host(tmp_path, FakeDbState(db=Tree(who(aka())))) as (host, loop):
        status, answer = _post_resolve(host, loop, dict(edits=[remove_edit(matched="a" * 64)]))
    assert status == 400 and "'matched'" in answer["detail"]


def test_resolve_without_edits_answers_exactly_as_before(tmp_path: Path) -> None:
    with running_host(tmp_path, FakeDbState(db=Tree(who()))) as (host, loop):
        status, answer = _post_resolve(host, loop, dict(people=[dict(id="p1", gramps_id="I7001")]))
    assert status == 200
    assert set(answer) == {"ok", "nodes", "missing", "already_cited"}


# ---------------------------------------------------------------------------
# E7: an added name is found by find_people
# ---------------------------------------------------------------------------


def test_e7_find_people_finds_a_person_by_an_added_alternate_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.fixtures.edits import DbState, install_fake_gramps, writer_module

    writer = writer_module("a_writer_for_find_people")
    log = Log()
    person = FakePerson("H_P1", "I7001", FakeName("Quill", ("Fernwick",), log=log), log=log)
    tree = Tree(person, log=log)
    install_fake_gramps(monkeypatch, log)
    writer.write(
        DbState(tree), document.parse(dict(edits=[add_edit(surname="Thornbury")])).as_dict()
    )

    accessor.bind(FakeDbState(db=tree))
    try:
        found = accessor.find_people("Thornbury")
    finally:
        accessor.forget()
    assert [match.gramps_id for match in found.matches] == ["I7001"]


# ---------------------------------------------------------------------------
# Codex r1: an alternate name's surname is compared against what name_details
# shows, so a multi-part or prefixed surname copied from read_record matches.
# ---------------------------------------------------------------------------


def _shown(person: FakePerson, index: int) -> str:
    """The surname ``read_record``'s ``name_details`` shows for one alternate name."""
    details = accessor._name_details_of(person)
    return str(details.matches[index + 1].detail["surname"])


def test_r1_a_multi_part_surname_copied_from_read_record_matches_for_removal() -> None:
    name = FakeName("Tamsin", ("van", "Dorn"), "Also Known As")
    person = who(name)
    shown = _shown(person, 0)
    assert shown == "van Dorn"
    (state,) = resolve(
        Tree(person), remove_edit(given="Tamsin", surname=shown, type="Also Known As")
    ).edits
    assert state.problem is None and state.index == 0
    assert state.matched == accessor._name_digest(name)


def test_r1_adding_the_same_multi_part_name_is_refused_as_a_duplicate() -> None:
    person = who(FakeName("Tamsin", ("van", "Dorn"), "Also Known As"))
    ((local, reason),) = resolve(
        Tree(person), add_edit(given="Tamsin", surname="van Dorn", type="Also Known As")
    ).unappliable
    assert local == "x3" and "already there" in reason


def test_r1_a_prefixed_single_surname_matches_by_its_shown_value() -> None:
    name = FakeName("Tamsin", ("Dorn",), "Also Known As")
    name.surname_list[0].prefix = "van"
    person = who(name)
    assert _shown(person, 0) == "Dorn"
    (state,) = resolve(
        Tree(person), remove_edit(given="Tamsin", surname="Dorn", type="Also Known As")
    ).edits
    assert state.problem is None and state.index == 0


def test_r1_adding_a_prefixed_surname_as_one_word_is_refused_as_a_duplicate() -> None:
    """The broader duplicate check: the as-written form counts too."""
    name = FakeName("Tamsin", ("Dorn",), "Also Known As")
    name.surname_list[0].prefix = "van"
    ((_local, reason),) = resolve(
        Tree(who(name)), add_edit(given="Tamsin", surname="van Dorn", type="Also Known As")
    ).unappliable
    assert "already there" in reason


def test_r1_removal_does_not_match_by_the_second_spelling() -> None:
    """Removal stays exact to the shown value: ``van Dorn`` is not ``Dorn``."""
    name = FakeName("Tamsin", ("Dorn",), "Also Known As")
    name.surname_list[0].prefix = "van"
    (state,) = resolve(
        Tree(who(name)), remove_edit(given="Tamsin", surname="van Dorn", type="Also Known As")
    ).edits
    assert state.problem is not None and "no alternate name" in state.problem


# ---------------------------------------------------------------------------
# Issue #303: an EMPTY current value is still named to the agent
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("primary", "edit"),
    [
        (FakeName("", ("Fernwick",)), given_edit(was="Quill", now="Quillon")),
        (FakeName("Quill", ()), surname_edit(was="Fernwick", now="Fernwicke")),
    ],
    ids=["given", "surname"],
)
def test_303_an_empty_tree_value_is_named_to_the_agent_and_stored_without_it(
    primary: FakeName, edit: dict[str, Any]
) -> None:
    resolution = resolve(Tree(who(primary=primary)), edit)
    ((_local, told),) = resolution.unappliable_for_agent
    assert "the tree holds ''" in told
    ((_local, stored),) = resolution.unappliable
    refusal = resolution.refusal() or ""
    assert "the tree holds" not in stored and "the tree holds" not in refusal
    assert edit["field"] in refusal
