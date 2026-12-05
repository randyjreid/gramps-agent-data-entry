"""G4 PR 1: the link edits' shape in ``document.parse`` (plan G4, OQ-1).

Criteria carried here: R1's ``EDIT_FIELDS`` byte-identity, the sibling table and
``field_kind``, the unbound and bound shapes of ``matched``, every refusal
between link edits, the edges onto a link edit, and the attached-event refusal's
appended sentence.

⚠️ Every name and ID is invented; fixtures are keyword arguments.
"""

from __future__ import annotations

from typing import Any

import pytest

from gramps_live_api.host import document


def share(**fields: Any) -> dict[str, Any]:
    edit: dict[str, Any] = dict(
        id="s1", gramps_id="I8002", field="share_event", event="E8001", role=""
    )
    edit.update(fields)
    return edit


def remove(**fields: Any) -> dict[str, Any]:
    edit: dict[str, Any] = dict(id="r1", gramps_id="I8001", field="remove_event", event="E8001")
    edit.update(fields)
    return edit


def delete(**fields: Any) -> dict[str, Any]:
    edit: dict[str, Any] = dict(id="d1", gramps_id="E8001", field="delete_event")
    edit.update(fields)
    return edit


def refused(body: dict[str, Any], *, bound: bool = False) -> str:
    with pytest.raises(document.GraphInvalid) as caught:
        document.parse(body, bound=bound)
    return str(caught.value)


# ---------------------------------------------------------------------------
# The declaration
# ---------------------------------------------------------------------------


def test_r1_edit_fields_is_unchanged() -> None:
    """⛔ R1: the C2 table is byte-identical; the link fields sit beside it."""
    assert (
        dict(
            given="person",
            surname="person",
            add_alternate_name="person",
            remove_alternate_name="person",
            date="event",
            place="event",
            description="event",
            prepend="note",
        )
        == document.EDIT_FIELDS
    )
    assert not set(document.LINK_FIELDS) & set(document.EDIT_FIELDS)


def test_the_link_fields_are_declared_with_their_kinds() -> None:
    assert (
        dict(
            share_event="person",
            remove_event="person",
            delete_event="event",
            remove_child="family",
            child_relation="family",
        )
        == document.LINK_FIELDS
    )
    assert set(document.LINK_KEYS) == set(document.LINK_FIELDS)


def test_field_kind_reads_both_tables() -> None:
    for table in (document.EDIT_FIELDS, document.LINK_FIELDS):
        for field_name, kind in table.items():
            assert document.field_kind(field_name) == kind
    assert document.field_kind("gender") is None
    assert document.field_kind(5) is None


def test_matched_fields_are_the_bound_ones() -> None:
    assert {
        "remove_alternate_name",
        "remove_event",
        "delete_event",
        "remove_child",
        "child_relation",
        "remove_citation",
        "delete_citation",
        "add_parent",
    } == document.MATCHED_FIELDS


def test_edit_and_link_targets_name_each_record_once() -> None:
    parsed = document.parse(dict(edits=[share(), remove(), delete(id="d2", gramps_id="E8009")]))
    assert [(t.local_id, t.gramps_id, t.kind) for t in document.edit_targets(parsed)] == [
        ("s1", "I8002", "person"),
        ("r1", "I8001", "person"),
        ("d2", "E8009", "event"),
    ]
    assert [(t.local_id, t.gramps_id, t.kind) for t in document.link_targets(parsed)] == [
        ("s1:event", "E8001", "event"),
        ("r1:event", "E8001", "event"),
    ]


# ---------------------------------------------------------------------------
# The edits doctrine, for the link table
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("make", [share, remove, delete])
def test_an_unknown_key_is_refused_by_name(make: Any) -> None:
    edit = make(note="why")
    message = refused(dict(edits=[edit]))
    assert repr(edit["id"]) in message and "'note'" in message


@pytest.mark.parametrize(
    ("make", "key"),
    [(share, "event"), (share, "role"), (remove, "event"), (delete, "gramps_id")],
)
def test_a_missing_key_is_refused_never_read_as_empty(make: Any, key: str) -> None:
    edit = make()
    del edit[key]
    message = refused(dict(edits=[edit]))
    assert repr(edit["id"]) in message and repr(key) in message


@pytest.mark.parametrize(("make", "key"), [(share, "event"), (share, "role"), (remove, "event")])
def test_every_value_is_a_string(make: Any, key: str) -> None:
    edit = make(**{key: 5})
    message = refused(dict(edits=[edit]))
    assert repr(edit["id"]) in message and "string" in message


@pytest.mark.parametrize("make", [share, remove])
def test_an_empty_event_is_refused(make: Any) -> None:
    edit = make(event="")
    assert "names no event" in refused(dict(edits=[edit]))


def test_an_unknown_field_lists_both_tables() -> None:
    message = refused(dict(edits=[share(field="move_event")]))
    for name in list(document.EDIT_FIELDS) + list(document.LINK_FIELDS):
        assert repr(name) in message


@pytest.mark.parametrize("role", ["", "Primary", " Clergy ", "Aunt of the bride", "a  b", "\t"])
def test_rule_w_does_not_apply_to_role(role: str) -> None:
    """Share accepts every string the create path accepts (r1 finding 4)."""
    document.parse(dict(edits=[share(role=role)]))


def test_share_carries_no_matched_in_either_shape() -> None:
    assert "'matched'" in refused(dict(edits=[share(matched="a" * 64)]), bound=True)


@pytest.mark.parametrize("make", [remove, delete])
def test_unbound_parse_refuses_an_agent_supplied_matched(make: Any) -> None:
    message = refused(dict(edits=[make(matched="a" * 64)]))
    assert "'matched'" in message and "server" in message


@pytest.mark.parametrize("make", [remove, delete])
def test_bound_parse_requires_matched(make: Any) -> None:
    assert "'matched'" in refused(dict(edits=[make()]), bound=True)


@pytest.mark.parametrize("make", [remove, delete])
def test_bound_parse_requires_matched_to_be_a_digest(make: Any) -> None:
    message = refused(dict(edits=[make(matched="A" * 64)]), bound=True)
    assert "64 lowercase hex" in message


@pytest.mark.parametrize("make", [remove, delete])
def test_bound_parse_accepts_a_digest(make: Any) -> None:
    document.parse(dict(edits=[make(matched="a" * 64)]), bound=True)


# ---------------------------------------------------------------------------
# Refusals between link edits, each naming the edit ids
# ---------------------------------------------------------------------------


def test_the_same_pair_shared_twice_is_refused() -> None:
    message = refused(dict(edits=[share(), share(id="s2")]))
    assert "'s1'" in message and "'s2'" in message and "both share" in message


def test_the_same_pair_removed_twice_is_refused() -> None:
    message = refused(dict(edits=[remove(), remove(id="r2")]))
    assert "'r1'" in message and "'r2'" in message and "both remove" in message


def test_a_share_and_a_removal_of_one_pair_is_refused() -> None:
    message = refused(dict(edits=[share(gramps_id="I8001"), remove()]))
    assert "'s1'" in message and "'r1'" in message and "share and remove" in message


def test_deleting_an_event_a_share_targets_is_refused() -> None:
    message = refused(dict(edits=[share(), delete()]))
    assert "'s1'" in message and "'d1'" in message


def test_deleting_an_event_a_field_edit_changes_is_refused() -> None:
    edit = dict(id="x1", gramps_id="E8001", field="description", was="", now="mill hand")
    message = refused(dict(edits=[edit, delete()]))
    assert "'x1'" in message and "'d1'" in message


def test_deleting_one_event_twice_is_refused() -> None:
    message = refused(dict(edits=[delete(), delete(id="d2")]))
    assert "'d1'" in message and "'d2'" in message


def test_a_local_id_equal_to_a_synthetic_event_id_is_refused() -> None:
    body = dict(
        people=[dict(id="s1:event", gramps_id="I8009")],
        citations=[dict(id="c1", gramps_id="C8001", attach_to=["s1:event"])],
        edits=[share()],
    )
    assert "'s1:event'" in refused(body) and "Rename that id" in refused(body)


def test_the_d7_shape_parses() -> None:
    """Remove from a person, then delete, in one graph."""
    document.parse(dict(edits=[remove(), delete()]))


def test_the_t1_shape_parses() -> None:
    """A move: share to one person, remove from another."""
    document.parse(dict(edits=[share(), remove()]))


# ---------------------------------------------------------------------------
# Edges onto a link edit, and the attached-event refusal
# ---------------------------------------------------------------------------


def test_a_citation_naming_a_link_edit_is_refused() -> None:
    body = dict(
        source=dict(id="src", title="Invented register"),
        citations=[dict(id="c1", source="src", attach_to=["s1"])],
        edits=[share()],
    )
    message = refused(body)
    assert "'s1'" in message and "edit" in message


def test_a_note_naming_a_link_edit_is_refused() -> None:
    body = dict(notes=[dict(text="An invented note.", attach_to=["r1"])], edits=[remove()])
    assert "'r1'" in refused(body)


def test_the_attached_event_refusal_points_to_propose_links() -> None:
    body = dict(
        people=[dict(id="p1", gramps_id="I8001")],
        events=[dict(id="e1", gramps_id="E8001", people=["p1"])],
    )
    message = refused(body)
    assert "keeps the participants it has" in message
    assert "use propose_links" in message


def test_a_link_edit_alone_is_a_committed_change() -> None:
    document.parse(dict(edits=[delete()]))


# ---------------------------------------------------------------------------
# Codex r1: a node naming an event this graph deletes (the one channel, probed)
# ---------------------------------------------------------------------------

_SOURCE = dict(id="src", title="Invented register")
_NODE = dict(id="e1", gramps_id="E8001")

_DELETED_EVENT_NODES: dict[str, dict[str, Any]] = dict(
    attached_citation=dict(
        events=[_NODE], citations=[dict(id="c1", gramps_id="C8001", attach_to=["e1"])]
    ),
    created_citation=dict(
        source=_SOURCE, events=[_NODE], citations=[dict(id="c1", source="src", attach_to=["e1"])]
    ),
    note=dict(events=[_NODE], notes=[dict(text="An invented note.", attach_to=["e1"])]),
    bare_node=dict(events=[_NODE]),
)


@pytest.mark.parametrize("shape", sorted(_DELETED_EVENT_NODES))
def test_an_event_node_naming_a_deleted_event_is_refused(shape: str) -> None:
    body = dict(_DELETED_EVENT_NODES[shape], edits=[delete()])
    message = refused(body)
    assert "'e1'" in message and "'d1'" in message and "E8001" in message
    assert "deletes" in message


def test_an_event_node_naming_a_different_event_is_not_refused_by_the_delete() -> None:
    body = dict(
        events=[dict(id="e1", gramps_id="E8009")],
        citations=[dict(id="c1", gramps_id="C8001", attach_to=["e1"])],
        edits=[remove(), delete()],
    )
    document.parse(body)


# ---------------------------------------------------------------------------
# Codex r2: the guard compares the WRITER's key, ``str(gramps_id)`` when truthy
# ---------------------------------------------------------------------------


def test_codex_r2_a_numeric_node_id_naming_a_deleted_event_is_refused() -> None:
    """The reviewer's case: an int 8001 on the node, the string "8001" deleted."""
    body = dict(
        events=[dict(id="e1", gramps_id=8001)],
        notes=[dict(text="An invented note.", attach_to=["e1"])],
        edits=[delete(gramps_id="8001")],
    )
    message = refused(body)
    assert "'e1'" in message and "'d1'" in message and "8001" in message


@pytest.mark.parametrize(
    ("node_id", "deleted_id"), [(8001, "8001"), (8001.0, "8001.0"), (True, "True")]
)
def test_codex_r2_each_probed_value_the_writer_would_look_up_is_refused(
    node_id: Any, deleted_id: str
) -> None:
    body = dict(events=[dict(id="e1", gramps_id=node_id)], edits=[delete(gramps_id=deleted_id)])
    assert "'d1'" in refused(body)


@pytest.mark.parametrize(("node_id", "deleted_id"), [(False, "False"), (0, "0"), (None, "None")])
def test_codex_r2_a_falsy_node_id_is_created_so_it_is_not_refused(
    node_id: Any, deleted_id: str
) -> None:
    """The writer CREATES a node whose ``gramps_id`` is falsy: nothing attaches to the delete."""
    body = dict(
        events=[dict(id="e1", gramps_id=node_id, type="Census")],
        edits=[delete(gramps_id=deleted_id)],
    )
    document.parse(body)
