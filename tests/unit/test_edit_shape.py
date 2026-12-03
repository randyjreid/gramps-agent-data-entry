"""C2 PR 1: the ``edits`` shape, refused at the door (E1, W, E4d, E11a, E11b).

Every parse rule in the plan's "Parse rules" list has a refusal test here, and
each refusal names the edit it is about.

⚠️ **Fixtures are keyword arguments, never JSON-shaped literals**, and every
name and ID here is invented: ``pii_guard`` scans committed content.
"""

from __future__ import annotations

from typing import Any

import pytest

from gramps_live_api.core import _name_types
from gramps_live_api.host import document

DIGEST = "a" * 64


def given(local: str = "x1", gramps_id: str = "I7001", **fields: Any) -> dict[str, Any]:
    base: dict[str, Any] = dict(
        id=local, gramps_id=gramps_id, field="given", was="Quill", now="Quillon"
    )
    base.update(fields)
    return base


def surname(local: str = "x2", gramps_id: str = "I7001", **fields: Any) -> dict[str, Any]:
    base: dict[str, Any] = dict(
        id=local, gramps_id=gramps_id, field="surname", was="Fernwick", now="Fernwicke"
    )
    base.update(fields)
    return base


def add_name(local: str = "x3", gramps_id: str = "I7001", **fields: Any) -> dict[str, Any]:
    base: dict[str, Any] = dict(
        id=local,
        gramps_id=gramps_id,
        field="add_alternate_name",
        given="Quill",
        surname="Marrowby",
        type="Married Name",
    )
    base.update(fields)
    return base


def remove_name(local: str = "x4", gramps_id: str = "I7001", **fields: Any) -> dict[str, Any]:
    base: dict[str, Any] = dict(
        id=local,
        gramps_id=gramps_id,
        field="remove_alternate_name",
        given="Quill",
        surname="Oldwick",
        type="Also Known As",
    )
    base.update(fields)
    return base


def refused(body: dict[str, Any], *, bound: bool = False, writes: bool = True) -> str:
    with pytest.raises(document.GraphInvalid) as refusal:
        document.parse(body, bound=bound, writes=writes)
    return str(refusal.value)


# ---------------------------------------------------------------------------
# The shape is accepted
# ---------------------------------------------------------------------------


def test_an_edit_only_graph_parses_and_is_a_committed_change() -> None:
    parsed = document.parse(dict(edits=[given(), surname(), add_name()]))
    assert [edit["id"] for edit in parsed.edits] == ["x1", "x2", "x3"]
    assert parsed.as_dict()["edits"] == [given(), surname(), add_name()]


def test_edit_targets_name_each_edits_record_by_kind() -> None:
    parsed = document.parse(dict(edits=[given(), add_name(gramps_id="I7002")]))
    assert document.edit_targets(parsed) == (
        document.Requested("x1", "I7001", "person"),
        document.Requested("x3", "I7002", "person"),
    )


def test_a_graph_without_edits_has_none() -> None:
    parsed = document.parse(dict(people=[dict(id="p1", given="Quill")]))
    assert parsed.edits == () and document.edit_targets(parsed) == ()


def test_name_types_is_the_frozen_table_itself() -> None:
    """E6: identity, not equality."""
    assert document.NAME_TYPES is _name_types.ACCEPTED_NAME_TYPES


# ---------------------------------------------------------------------------
# E1: each parse rule refuses, naming its edit id
# ---------------------------------------------------------------------------


def test_an_unknown_field_is_refused_listing_the_declared_fields() -> None:
    message = refused(dict(edits=[given(field="gender")]))
    assert "'x1'" in message and "'gender'" in message
    for declared in document.EDIT_FIELDS:
        assert repr(declared) in message


def test_an_edit_with_no_field_is_refused() -> None:
    edit = given()
    del edit["field"]
    message = refused(dict(edits=[edit]))
    assert "'x1'" in message and "'field'" in message


def test_an_unknown_key_is_refused_by_name() -> None:
    message = refused(dict(edits=[given(note="why")]))
    assert "'x1'" in message and "'note'" in message


@pytest.mark.parametrize("key", ["was", "now", "gramps_id"])
def test_a_missing_key_is_refused_never_read_as_empty(key: str) -> None:
    edit = given()
    del edit[key]
    message = refused(dict(edits=[edit]))
    assert "'x1'" in message and repr(key) in message


def test_was_empty_is_a_value_not_an_absence() -> None:
    parsed = document.parse(dict(edits=[surname(was="")]))
    assert parsed.edits[0]["was"] == ""


@pytest.mark.parametrize("value", [None, 3, ["Quillon"], {"a": 1}])
def test_every_value_must_be_a_string(value: Any) -> None:
    message = refused(dict(edits=[given(now=value)]))
    assert "'x1'" in message and "'now'" in message and "string" in message


def test_an_edit_needs_an_id() -> None:
    edit = given()
    del edit["id"]
    assert "edits[0]" in refused(dict(edits=[edit]))


def test_an_edit_id_shares_the_graphs_one_namespace() -> None:
    message = refused(dict(people=[dict(id="x1", given="Quill")], edits=[given()]))
    assert "'x1'" in message and "more than once" in message


def test_an_empty_gramps_id_is_refused() -> None:
    assert "'x1'" in refused(dict(edits=[given(gramps_id="")]))


def test_now_equal_to_was_is_refused() -> None:
    message = refused(dict(edits=[given(now="Quill")]))
    assert "'x1'" in message and "would not change" in message


def test_an_empty_now_is_refused_clearing_has_no_trigger() -> None:
    message = refused(dict(edits=[given(now="")]))
    assert "'x1'" in message and "nothing" in message


def test_a_name_with_neither_part_is_refused() -> None:
    message = refused(dict(edits=[add_name(given="", surname="")]))
    assert "'x3'" in message and "neither" in message


def test_an_unknown_name_type_is_refused_listing_the_set() -> None:
    """E6."""
    message = refused(dict(edits=[add_name(type="Pen Name")]))
    assert "'x3'" in message and "'Pen Name'" in message
    for accepted in document.NAME_TYPES:
        assert accepted in message


def test_a_localised_or_lowercase_name_type_is_refused() -> None:
    assert "'x3'" in refused(dict(edits=[add_name(type="married name")]))


def test_two_edits_of_one_scalar_field_on_one_record_are_refused() -> None:
    message = refused(dict(edits=[given(), given(local="x9", now="Quillan")]))
    assert "'x1'" in message and "'x9'" in message and "I7001" in message


def test_one_field_on_two_records_is_fine() -> None:
    document.parse(dict(edits=[given(), given(local="x9", gramps_id="I7002")]))


def test_two_identical_added_names_on_one_person_are_refused() -> None:
    message = refused(dict(edits=[add_name(), add_name(local="x9")]))
    assert "'x3'" in message and "'x9'" in message


def test_two_identical_removals_on_one_person_are_refused() -> None:
    message = refused(dict(edits=[remove_name(), remove_name(local="x9")]))
    assert "'x4'" in message and "'x9'" in message


def test_adding_and_removing_one_name_on_one_person_is_refused() -> None:
    message = refused(
        dict(edits=[add_name(), remove_name(surname="Marrowby", type="Married Name")])
    )
    assert "'x3'" in message and "'x4'" in message and "changes nothing" in message


# ---------------------------------------------------------------------------
# W: render == write, each whitespace refusal
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        " Quillon",
        "Quillon ",
        "Quill  on",
        "Quill\ton",
        "Quill\non",
        "Quill\ron",
        "Quill\x0bon",
        "Quill\x0con",
    ],
    ids=["leading", "trailing", "double", "tab", "newline", "cr", "vt", "ff"],
)
def test_w_a_written_now_with_collapsible_whitespace_is_refused(value: str) -> None:
    message = refused(dict(edits=[given(now=value)]))
    assert "'x1'" in message and "differently" in message


@pytest.mark.parametrize("part", ["given", "surname"])
def test_w_an_added_names_parts_obey_the_rule(part: str) -> None:
    message = refused(dict(edits=[add_name(**{part: "Mar  rowby"})]))
    assert "'x3'" in message and repr(part) in message


def test_w_a_single_inner_space_is_fine() -> None:
    document.parse(dict(edits=[given(now="Quill Ann"), add_name(given="Quill Ann")]))


def test_w_a_removal_names_the_tree_value_and_is_not_held_to_the_rule() -> None:
    """A removal's parts are compared, never written."""
    document.parse(dict(edits=[remove_name(given="Quill  Ann")]))


# ---------------------------------------------------------------------------
# E11a / E11b: the two shapes
# ---------------------------------------------------------------------------


def test_unbound_parse_refuses_an_agent_supplied_matched() -> None:
    message = refused(dict(edits=[remove_name(matched=DIGEST)]))
    assert "'x4'" in message and "'matched'" in message and "server" in message


def test_bound_parse_requires_matched_on_a_removal() -> None:
    message = refused(dict(edits=[remove_name()]), bound=True)
    assert "'x4'" in message and "'matched'" in message


def test_bound_parse_accepts_a_removal_carrying_matched() -> None:
    parsed = document.parse(dict(edits=[remove_name(matched=DIGEST)]), bound=True)
    assert parsed.edits[0]["matched"] == DIGEST


@pytest.mark.parametrize("matched", ["A" * 64, "a" * 63, "g" * 64, ""])
def test_bound_parse_refuses_a_matched_that_is_not_a_digest(matched: str) -> None:
    assert "'x4'" in refused(dict(edits=[remove_name(matched=matched)]), bound=True)


def test_matched_is_refused_on_an_addition_in_either_shape() -> None:
    assert "'matched'" in refused(dict(edits=[add_name(matched=DIGEST)]), bound=True)
    assert "'matched'" in refused(dict(edits=[add_name(matched=DIGEST)]))


def test_a_graph_without_removals_parses_alike_in_both_shapes() -> None:
    body = dict(edits=[given(), add_name()])
    assert document.parse(body).edits == document.parse(body, bound=True).edits


# ---------------------------------------------------------------------------
# Edges onto edits (E4d)
# ---------------------------------------------------------------------------


def _source() -> dict[str, Any]:
    return dict(id="s1", title="Invented register")


def test_a_citation_may_attach_to_an_added_name() -> None:
    parsed = document.parse(
        dict(source=_source(), citations=[dict(id="c1", attach_to=["x3"])], edits=[add_name()])
    )
    assert parsed.citations[0]["attach_to"] == ["x3"]


@pytest.mark.parametrize(
    "edit", [given(), surname(), remove_name()], ids=["given", "surname", "remove"]
)
def test_a_citation_on_any_other_edit_is_refused(edit: dict[str, Any]) -> None:
    message = refused(
        dict(source=_source(), citations=[dict(id="c1", attach_to=[edit["id"]])], edits=[edit])
    )
    assert repr(edit["id"]) in message and "add_alternate_name" in message


def test_a_note_on_an_added_name_is_refused() -> None:
    message = refused(dict(notes=[dict(text="why", attach_to=["x3"])], edits=[add_name()]))
    assert "'x3'" in message and "note" in message


def test_a_note_on_a_scalar_edit_is_refused() -> None:
    assert "'x1'" in refused(dict(notes=[dict(text="why", attach_to=["x1"])], edits=[given()]))


def test_an_event_naming_an_edit_as_a_participant_is_refused() -> None:
    message = refused(
        dict(events=[dict(id="e1", type="Census", people=["x3"])], edits=[add_name()])
    )
    assert "'x3'" in message


def test_one_citation_naming_two_added_names_of_one_person_is_refused() -> None:
    """E4d: the writer collapses by handle, so the dialog would show two edges for one."""
    message = refused(
        dict(
            source=_source(),
            citations=[dict(id="c1", attach_to=["x3", "x9"])],
            edits=[add_name(), add_name(local="x9", type="Also Known As")],
        )
    )
    assert "'x3'" in message and "'x9'" in message and "I7001" in message


def test_one_citation_naming_an_added_name_and_that_persons_node_is_refused() -> None:
    """E4d, the case the finding did not name but which has the same cause."""
    message = refused(
        dict(
            people=[dict(id="p1", gramps_id="I7001")],
            source=_source(),
            citations=[dict(id="c1", attach_to=["p1", "x3"])],
            edits=[add_name()],
        )
    )
    assert "'p1'" in message and "'x3'" in message and "Keep one target" in message


def test_an_added_name_listed_twice_in_one_attach_to_is_one_target() -> None:
    document.parse(
        dict(
            source=_source(), citations=[dict(id="c1", attach_to=["x3", "x3"])], edits=[add_name()]
        )
    )


def test_added_names_of_two_different_people_in_one_attach_to_are_fine() -> None:
    document.parse(
        dict(
            source=_source(),
            citations=[dict(id="c1", attach_to=["x3", "x9"])],
            edits=[add_name(), add_name(local="x9", gramps_id="I7002")],
        )
    )


# ---------------------------------------------------------------------------
# Ordering: specific before general
# ---------------------------------------------------------------------------


def test_a_structural_refusal_is_reported_before_an_edit_refusal() -> None:
    message = refused(dict(peple=[], edits=[given(now="Quill")]))
    assert "'peple'" in message


def test_edits_is_not_listed_as_an_unknown_top_level_key() -> None:
    document.parse(dict(edits=[given()]))
