"""M7 PR A: the family fields' declarations and ``parse``'s rules for ``add_parent``.

Criteria carried here: R1's table half (``FAMILY_FIELDS`` is a sibling table,
``is_link_field`` reads all three link-machinery tables, ``field_kind`` all
four), the edits doctrine for ``add_parent``, the parse refusals between family
edits, and F-7 at parse (Y4, OQ-9: no ``families`` node beside a family edit).

⚠️ Every ID is invented; fixtures are keyword arguments.
"""

from __future__ import annotations

from typing import Any

import pytest

from gramps_live_api.host import document
from tests.fixtures.family_edits import add_parent

DIGEST = "a" * 64


def parse(*edits: dict[str, Any], bound: bool = False, **groups: Any) -> document.Graph:
    return document.parse(dict(edits=list(edits), **groups), bound=bound)


# ---------------------------------------------------------------------------
# The tables
# ---------------------------------------------------------------------------


def test_the_family_fields_are_a_sibling_table_with_their_kind() -> None:
    assert dict(add_parent="family") == document.FAMILY_FIELDS
    assert set(document.FAMILY_KEYS) == set(document.FAMILY_FIELDS)
    assert set(document.FAMILY_LABELS) == set(document.FAMILY_FIELDS)
    for other in (document.LINK_FIELDS, document.CITATION_FIELDS, document.EDIT_FIELDS):
        assert not set(document.FAMILY_FIELDS) & set(other)


def test_the_keys_are_exact() -> None:
    assert document.FAMILY_KEYS["add_parent"] == {"id", "gramps_id", "field", "person", "side"}


def test_is_link_field_reads_the_family_table_too() -> None:
    for name in (*document.LINK_FIELDS, *document.CITATION_FIELDS, *document.FAMILY_FIELDS):
        assert document.is_link_field(name)
    for name in (*document.EDIT_FIELDS, "merge_family", 5, None, ["add_parent"]):
        assert not document.is_link_field(name)


def test_field_kind_reads_the_fourth_table() -> None:
    for name, kind in document.FAMILY_FIELDS.items():
        assert document.field_kind(name) == kind


def test_add_parent_is_bound() -> None:
    assert set(document.FAMILY_FIELDS) <= document.MATCHED_FIELDS


def test_no_merge_family_anywhere_in_pr_a() -> None:
    """PR B's field is not stubbed, flagged or half-declared here (the brief)."""
    assert "merge_family" not in document.MATCHED_FIELDS
    assert document.field_kind("merge_family") is None


# ---------------------------------------------------------------------------
# The edits doctrine
# ---------------------------------------------------------------------------


def test_add_parent_parses_as_the_agent_sends_it() -> None:
    graph = parse(add_parent(), add_parent(id="a2", gramps_id="F9002", side="father"))
    assert [edit["side"] for edit in graph.edits] == ["mother", "father"]


def test_an_agent_supplied_matched_is_refused() -> None:
    with pytest.raises(document.GraphInvalid, match="'matched'"):
        parse(add_parent(matched=DIGEST))


def test_the_bound_shape_requires_a_digest() -> None:
    parse(add_parent(matched=DIGEST), bound=True)
    with pytest.raises(document.GraphInvalid, match="is missing 'matched'"):
        parse(add_parent(), bound=True)
    with pytest.raises(document.GraphInvalid, match="not a digest"):
        parse(add_parent(matched="x"), bound=True)


def test_an_unknown_key_is_refused_by_name() -> None:
    with pytest.raises(document.GraphInvalid, match="'child'"):
        parse(add_parent(child="I9003"))


@pytest.mark.parametrize("missing", ["person", "side"])
def test_a_missing_key_is_refused(missing: str) -> None:
    edit = add_parent()
    del edit[missing]
    with pytest.raises(document.GraphInvalid, match="is missing"):
        parse(edit)


def test_every_value_is_a_string() -> None:
    with pytest.raises(document.GraphInvalid, match="every value in an edit is a string"):
        parse(add_parent(person=9002))


def test_an_empty_person_is_refused() -> None:
    with pytest.raises(document.GraphInvalid, match="names no person"):
        parse(add_parent(person=""))


@pytest.mark.parametrize("side", ["Mother", "parent", "both", ""])
def test_a_side_that_is_not_father_or_mother_is_refused(side: str) -> None:
    with pytest.raises(document.GraphInvalid, match="neither 'father' nor 'mother'"):
        parse(add_parent(side=side))


def test_the_unknown_field_message_names_the_family_tool() -> None:
    with pytest.raises(document.GraphInvalid) as refused:
        parse(add_parent(field="merge_family"))
    assert "through propose_family_edits: 'add_parent'" in str(refused.value)


def test_the_person_is_a_link_target_under_a_synthetic_id() -> None:
    graph = parse(add_parent())
    assert [(t.local_id, t.gramps_id, t.kind) for t in document.link_targets(graph)] == [
        ("a1:person", "I9002", "person")
    ]
    assert [(t.local_id, t.gramps_id, t.kind) for t in document.edit_targets(graph)] == [
        ("a1", "F9001", "family")
    ]


# ---------------------------------------------------------------------------
# The refusals between family edits
# ---------------------------------------------------------------------------


def test_a_local_id_equal_to_the_synthetic_person_id_is_refused() -> None:
    with pytest.raises(document.GraphInvalid, match="'a1:person' is used in this graph"):
        parse(add_parent(), people=[dict(id="a1:person", gramps_id="I9004")])


@pytest.mark.parametrize("side", ["mother", "father"])
def test_two_family_edits_on_one_family_are_refused(side: str) -> None:
    with pytest.raises(document.GraphInvalid, match="One family edit per family") as refused:
        parse(add_parent(), add_parent(id="a2", person="I9004", side=side))
    assert "'a1' and 'a2'" in str(refused.value)


def test_one_person_added_to_two_families_is_accepted() -> None:
    parse(add_parent(), add_parent(id="a2", gramps_id="F9003"))


# ---------------------------------------------------------------------------
# F-7 at parse (Y4, OQ-9): no families node beside a family edit
# ---------------------------------------------------------------------------

_WITH_A_FAMILIES_NODE: dict[str, dict[str, Any]] = dict(
    existing=dict(families=[dict(id="f1", gramps_id="F9001")]),
    existing_with_a_new_child=dict(
        people=[dict(id="p1", given="Wenna", surname="Larkwell")],
        families=[dict(id="f1", gramps_id="F9001", children=["p1"])],
    ),
    new=dict(
        people=[dict(id="p1", gramps_id="I9004")],
        families=[dict(id="f1", parents=["p1"])],
    ),
    family_event=dict(
        families=[dict(id="f1", gramps_id="F9002")],
        events=[dict(id="e1", type="Marriage", family="f1")],
    ),
)
"""The graphs F-7 names: an existing families node, one adding a new child, a new
families node, and a family event (which needs a families node to land on)."""


@pytest.mark.parametrize("case", sorted(_WITH_A_FAMILIES_NODE))
@pytest.mark.parametrize("field_name", list(document.FAMILY_FIELDS))
def test_f7_a_family_edit_with_a_families_node_is_refused(case: str, field_name: str) -> None:
    with pytest.raises(document.GraphInvalid) as refused:
        parse(add_parent(field=field_name), **_WITH_A_FAMILIES_NODE[case])
    assert str(refused.value) == document.family_edit_with_families_node("a1", "f1") + "."


def test_f7_the_same_graphs_parse_without_the_family_edit() -> None:
    """The control: each graph is otherwise valid, so the refusal is Y4's.

    Parsed as a READ, because the existing-node graph alone writes nothing and
    the committed-change rule would refuse it for that instead.
    """
    for groups in _WITH_A_FAMILIES_NODE.values():
        document.parse(dict(groups), writes=False)


def test_f7_a_family_edit_with_people_and_events_nodes_is_accepted() -> None:
    parse(
        add_parent(),
        people=[dict(id="p1", gramps_id="I9004")],
        events=[dict(id="e1", gramps_id="E9001")],
        citations=[dict(id="c1", gramps_id="C9001", attach_to=["p1"])],
    )
