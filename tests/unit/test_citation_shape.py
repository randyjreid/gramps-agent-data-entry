"""G4 PR 3: the citation fields' declarations and ``parse``'s rules for them.

Criteria carried here: R1's table half (``CITATION_FIELDS`` is a sibling table,
``is_link_field`` reads both, ``field_kind`` reads all three), the edits
doctrine for the two fields, and C-6's parse-time interactions: the refusals
between citation edits and between a citation edit and a ``citations`` node.

⚠️ Every ID is invented; fixtures are keyword arguments.
"""

from __future__ import annotations

from typing import Any

import pytest

from gramps_live_api.host import document

DIGEST = "a" * 64


def uncite(**fields: Any) -> dict[str, Any]:
    """A ``remove_citation`` of C9002 from family F9001, as the AGENT sends it."""
    edit: dict[str, Any] = dict(
        id="u1", gramps_id="C9002", field="remove_citation", **{"from": "F9001"}, from_kind="family"
    )
    edit.update(fields)
    return edit


def delcite(**fields: Any) -> dict[str, Any]:
    """A ``delete_citation`` of C9002, as the AGENT sends it."""
    edit: dict[str, Any] = dict(id="x1", gramps_id="C9002", field="delete_citation")
    edit.update(fields)
    return edit


def parse(*edits: dict[str, Any], bound: bool = False, **groups: Any) -> document.Graph:
    return document.parse(dict(edits=list(edits), **groups), bound=bound)


# ---------------------------------------------------------------------------
# The tables
# ---------------------------------------------------------------------------


def test_the_citation_fields_are_a_sibling_table_with_their_kind() -> None:
    assert dict(remove_citation="citation", delete_citation="citation") == document.CITATION_FIELDS
    assert set(document.CITATION_KEYS) == set(document.CITATION_FIELDS)
    assert set(document.CITATION_LABELS) == set(document.CITATION_FIELDS)
    assert not set(document.CITATION_FIELDS) & set(document.LINK_FIELDS)
    assert not set(document.CITATION_FIELDS) & set(document.EDIT_FIELDS)


def test_the_keys_are_exact() -> None:
    assert document.CITATION_KEYS["remove_citation"] == {
        "id",
        "gramps_id",
        "field",
        "from",
        "from_kind",
    }
    assert document.CITATION_KEYS["delete_citation"] == {"id", "gramps_id", "field"}


def test_from_kinds_are_the_kinds_the_citations_pass_attaches_to() -> None:
    assert document.CITATION_FROM_KINDS == ("person", "event", "family", "place")


def test_is_link_field_reads_both_tables_and_nothing_else() -> None:
    for name in (*document.LINK_FIELDS, *document.CITATION_FIELDS):
        assert document.is_link_field(name)
    for name in (*document.EDIT_FIELDS, "gender", 5, None, ["remove_citation"]):
        assert not document.is_link_field(name)


def test_field_kind_reads_the_third_table() -> None:
    for name, kind in document.CITATION_FIELDS.items():
        assert document.field_kind(name) == kind


def test_both_fields_are_bound() -> None:
    assert set(document.CITATION_FIELDS) <= document.MATCHED_FIELDS


# ---------------------------------------------------------------------------
# The edits doctrine
# ---------------------------------------------------------------------------


def test_both_fields_parse_as_the_agent_sends_them() -> None:
    graph = parse(uncite(), delcite())
    assert [edit["field"] for edit in graph.edits] == ["remove_citation", "delete_citation"]


@pytest.mark.parametrize("make", [uncite, delcite])
def test_an_agent_supplied_matched_is_refused(make: Any) -> None:
    with pytest.raises(document.GraphInvalid, match="'matched'"):
        parse(make(matched=DIGEST))


@pytest.mark.parametrize("make", [uncite, delcite])
def test_the_bound_shape_requires_a_digest(make: Any) -> None:
    parse(make(matched=DIGEST), bound=True)
    with pytest.raises(document.GraphInvalid, match="is missing 'matched'"):
        parse(make(), bound=True)
    with pytest.raises(document.GraphInvalid, match="not a digest"):
        parse(make(matched="x"), bound=True)


def test_an_unknown_key_is_refused_by_name() -> None:
    with pytest.raises(document.GraphInvalid, match="'page'"):
        parse(delcite(page="folio 3"))


@pytest.mark.parametrize("missing", ["from", "from_kind"])
def test_a_missing_key_is_refused(missing: str) -> None:
    edit = uncite()
    del edit[missing]
    with pytest.raises(document.GraphInvalid, match="is missing"):
        parse(edit)


def test_every_value_is_a_string() -> None:
    with pytest.raises(document.GraphInvalid, match="every value in an edit is a string"):
        parse(uncite(**{"from": 9001}))


def test_an_empty_from_is_refused() -> None:
    with pytest.raises(document.GraphInvalid, match="names no record"):
        parse(uncite(**{"from": ""}))


@pytest.mark.parametrize("kind", ["citation", "source", "note", "media", "Person", ""])
def test_a_from_kind_outside_the_four_is_refused_listing_them(kind: str) -> None:
    with pytest.raises(document.GraphInvalid) as refused:
        parse(uncite(from_kind=kind))
    assert "'person', 'event', 'family', 'place'" in str(refused.value)


def test_an_unknown_field_lists_the_citation_fields_and_their_tool() -> None:
    with pytest.raises(document.GraphInvalid) as refused:
        parse(uncite(field="merge_citation"))
    message = str(refused.value)
    assert "through propose_citation_edits: 'remove_citation', 'delete_citation'" in message


# ---------------------------------------------------------------------------
# C-6: refusals between edits and nodes, each naming them
# ---------------------------------------------------------------------------


def test_the_same_removal_twice_is_refused_naming_both() -> None:
    with pytest.raises(document.GraphInvalid) as refused:
        parse(uncite(), uncite(id="u2"))
    assert "'u1' and 'u2' both remove C9002 from F9001" in str(refused.value)


def test_one_citation_removed_from_three_records_then_deleted_parses() -> None:
    parse(
        uncite(),
        uncite(id="u2", **{"from": "I9001"}, from_kind="person"),
        uncite(id="u3", **{"from": "E9001"}, from_kind="event"),
        delcite(),
    )


def test_the_same_id_under_two_kinds_is_two_records() -> None:
    parse(uncite(), uncite(id="u2", from_kind="event"))


def test_several_pairs_merged_in_one_graph_parse() -> None:
    parse(
        uncite(),
        delcite(),
        uncite(id="u2", gramps_id="C9004", **{"from": "I9001"}, from_kind="person"),
        delcite(id="x2", gramps_id="C9004"),
    )


def test_the_same_delete_twice_is_refused_naming_both() -> None:
    with pytest.raises(document.GraphInvalid) as refused:
        parse(delcite(), delcite(id="x2"))
    assert "'x1' and 'x2' both delete C9002" in str(refused.value)


def test_a_removal_from_an_event_this_graph_deletes_is_refused() -> None:
    """Unreachable through the tools (routing); the parse line stays behind it."""
    with pytest.raises(document.GraphInvalid) as refused:
        parse(
            uncite(**{"from": "E9001"}, from_kind="event"),
            dict(id="d1", gramps_id="E9001", field="delete_event"),
        )
    assert "'u1' removes C9002 from E9001, which the edit 'd1' deletes" in str(refused.value)


def test_a_local_id_equal_to_the_synthetic_from_is_refused() -> None:
    with pytest.raises(document.GraphInvalid, match="'u1:from' is used in this graph"):
        parse(uncite(), people=[dict(id="u1:from", gramps_id="I9001")])


@pytest.mark.parametrize("named", ["C9002", 9002])
def test_a_citations_node_naming_a_deleted_citation_is_refused(named: Any) -> None:
    delete = delcite(gramps_id="9002") if named == 9002 else delcite()
    with pytest.raises(document.GraphInvalid) as refused:
        parse(
            delete,
            families=[dict(id="f", gramps_id="F9001")],
            citations=[dict(id="c", gramps_id=named, attach_to=["f"])],
        )
    assert "citation 'c' names" in str(refused.value) and "'x1' deletes" in str(refused.value)


@pytest.mark.parametrize(
    ("group", "kind", "record"),
    [
        ("families", "family", "F9001"),
        ("people", "person", "I9001"),
        ("events", "event", "E9001"),
        ("places", "place", "P9001"),
    ],
)
def test_attaching_and_removing_one_citation_on_one_record_is_refused(
    group: str, kind: str, record: str
) -> None:
    with pytest.raises(document.GraphInvalid) as refused:
        parse(
            uncite(**{"from": record}, from_kind=kind),
            **{group: [dict(id="r", gramps_id=record)]},
            citations=[dict(id="c", gramps_id="C9002", attach_to=["r"])],
        )
    assert f"attaches C9002 to {record}, which the edit 'u1' removes it from" in str(refused.value)


def test_the_merge_parses_attach_the_kept_one_remove_and_delete_the_duplicate() -> None:
    graph = parse(
        uncite(),
        delcite(),
        families=[dict(id="f", gramps_id="F9001")],
        citations=[dict(id="c", gramps_id="C9001", attach_to=["f"])],
    )
    assert len(graph.edits) == 2 and graph.citations[0]["gramps_id"] == "C9001"


def test_attaching_the_kept_one_to_another_record_is_not_a_contradiction() -> None:
    parse(
        uncite(),
        people=[dict(id="p", gramps_id="I9001")],
        citations=[dict(id="c", gramps_id="C9002", attach_to=["p"])],
    )


@pytest.mark.parametrize("make", [uncite, delcite])
@pytest.mark.parametrize("group", ["citations", "notes"])
def test_an_attach_to_naming_a_citation_edit_is_refused(make: Any, group: str) -> None:
    """The existing edit-target rule covers these edit ids too (plan item 4)."""
    node: dict[str, Any] = dict(attach_to=[make()["id"]])
    if group == "citations":
        node.update(id="c", gramps_id="C9001")
    else:
        node.update(text="Invented note.")
    with pytest.raises(document.GraphInvalid, match="which is an edit to an existing record"):
        parse(make(), **{group: [node]})


def test_link_targets_name_the_from_record_by_its_kind() -> None:
    graph = parse(uncite(), delcite())
    assert document.link_targets(graph) == (document.Requested("u1:from", "F9001", "family"),)
    assert document.edit_targets(graph) == (
        document.Requested("u1", "C9002", "citation"),
        document.Requested("x1", "C9002", "citation"),
    )
