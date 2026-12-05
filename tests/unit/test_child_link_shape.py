"""G4 PR 2 (M6): ``remove_child`` and ``child_relation`` in ``document.parse``.

Criteria carried here: the edits doctrine for both fields (exact keys, presence,
every value a string), ``child_relation``'s side and its ``was``/``now`` against
the frozen table (``""`` for None, Custom excluded), the unbound and bound shapes
of ``matched`` for each, and every refusal between child edits.

⚠️ Every name and ID is invented; fixtures are keyword arguments.
"""

from __future__ import annotations

from typing import Any

import pytest

from gramps_live_api.host import document

DIGEST = "e" * 64


def unchild(**fields: Any) -> dict[str, Any]:
    edit: dict[str, Any] = dict(id="c1", gramps_id="F8001", field="remove_child", child="I8002")
    edit.update(fields)
    return edit


def relate(**fields: Any) -> dict[str, Any]:
    edit: dict[str, Any] = dict(
        id="k1",
        gramps_id="F8001",
        field="child_relation",
        child="I8002",
        side="father",
        was="Birth",
        now="Adopted",
    )
    edit.update(fields)
    return edit


def refused(body: dict[str, Any], *, bound: bool = False) -> str:
    with pytest.raises(document.GraphInvalid) as caught:
        document.parse(body, bound=bound)
    return str(caught.value)


MAKERS = [unchild, relate]


# ---------------------------------------------------------------------------
# The edits doctrine
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("make", MAKERS)
def test_both_parse_as_the_agent_sends_them(make: Any) -> None:
    document.parse(dict(edits=[make()]))


@pytest.mark.parametrize("make", MAKERS)
def test_an_unknown_key_is_refused_by_name(make: Any) -> None:
    message = refused(dict(edits=[make(note="why")]))
    assert "'note'" in message


@pytest.mark.parametrize(
    ("make", "key"),
    [(unchild, "child"), (relate, "child"), (relate, "side"), (relate, "was"), (relate, "now")],
)
def test_a_missing_key_is_refused_never_read_as_empty(make: Any, key: str) -> None:
    edit = make()
    del edit[key]
    assert repr(key) in refused(dict(edits=[edit]))


@pytest.mark.parametrize(
    ("make", "key"),
    [(unchild, "child"), (relate, "child"), (relate, "side"), (relate, "was"), (relate, "now")],
)
def test_every_value_is_a_string(make: Any, key: str) -> None:
    assert "string" in refused(dict(edits=[make(**{key: 5})]))


@pytest.mark.parametrize("make", MAKERS)
def test_an_empty_child_is_refused(make: Any) -> None:
    assert "names no child" in refused(dict(edits=[make(child="")]))


# ---------------------------------------------------------------------------
# child_relation: side, was, now (G4-8; the owner's ruling, item 2)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("side", ["", "Father", "parent", "both"])
def test_a_side_is_father_or_mother(side: str) -> None:
    assert "neither 'father' nor 'mother'" in refused(dict(edits=[relate(side=side)]))


@pytest.mark.parametrize("now", ["Custom", "custom", "None", "birth", "Guardian", " Birth"])
def test_an_unknown_now_is_refused_listing_the_set(now: str) -> None:
    message = refused(dict(edits=[relate(now=now)]))
    assert "'now'" in message
    for key in document.CHILD_RELATION_KEYS:
        assert repr(key) in message


def test_a_was_that_could_never_match_is_refused() -> None:
    assert "'was'" in refused(dict(edits=[relate(was="Custom")]))


def test_now_may_be_empty_to_set_none() -> None:
    document.parse(dict(edits=[relate(now="")]))


def test_was_may_be_empty_for_none() -> None:
    document.parse(dict(edits=[relate(was="", now="Birth")]))


def test_a_change_to_the_same_type_is_refused() -> None:
    assert "would not change" in refused(dict(edits=[relate(now="Birth")]))


def test_the_keys_are_the_frozen_table_with_none_as_empty_and_no_custom() -> None:
    from gramps_live_api.core import _child_ref_types

    custom = dict(_child_ref_types.CHILD_REF_ALIASES)["_CUSTOM"]
    expected = {
        ("" if attribute == "NONE" else name): value
        for attribute, value, name in _child_ref_types.CHILD_REF_TYPES
        if value != custom
    }
    assert expected == document.CHILD_RELATION_KEYS
    assert "" in document.CHILD_RELATION_KEYS
    assert custom not in document.CHILD_RELATION_KEYS.values()


@pytest.mark.parametrize("value", list(document.CHILD_RELATION_KEYS.values()))
def test_a_custom_flag_wins_over_any_value(value: int) -> None:
    """Custom is checked FIRST (the owner's ruling): never a key, whatever its value."""
    assert document.child_relation_key(value, True) is None
    assert document.child_relation_key(value, False) is not None


@pytest.mark.parametrize("value", [-1, 7, 8, 99, True, "1", None])
def test_a_value_the_table_does_not_name_has_no_key(value: Any) -> None:
    assert document.child_relation_key(value, False) is None


# ---------------------------------------------------------------------------
# matched: refused unbound, required bound
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("make", MAKERS)
def test_unbound_matched_is_refused(make: Any) -> None:
    assert "set by the server" in refused(dict(edits=[make(matched=DIGEST)]))


@pytest.mark.parametrize("make", MAKERS)
def test_bound_without_matched_is_refused(make: Any) -> None:
    assert "'matched'" in refused(dict(edits=[make()]), bound=True)


@pytest.mark.parametrize("make", MAKERS)
def test_bound_with_a_bad_digest_is_refused(make: Any) -> None:
    assert "not a digest" in refused(dict(edits=[make(matched="E" * 64)]), bound=True)


@pytest.mark.parametrize("make", MAKERS)
def test_bound_with_matched_parses(make: Any) -> None:
    document.parse(dict(edits=[make(matched=DIGEST)]), bound=True)


# ---------------------------------------------------------------------------
# Refusals between child edits, each naming the edit ids
# ---------------------------------------------------------------------------


def test_the_same_child_removed_twice_is_refused() -> None:
    message = refused(dict(edits=[unchild(), unchild(id="c2")]))
    assert "'c1'" in message and "'c2'" in message and "both remove" in message


@pytest.mark.parametrize("order", ["relation first", "removal first"])
def test_a_removal_and_a_relation_on_one_link_are_refused(order: str) -> None:
    edits = [relate(), unchild()] if order == "relation first" else [unchild(), relate()]
    message = refused(dict(edits=edits))
    assert "'c1'" in message and "'k1'" in message and "Leave one of them out" in message


def test_two_relations_on_one_side_are_refused() -> None:
    message = refused(dict(edits=[relate(), relate(id="k2", now="Foster")]))
    assert "'k1'" in message and "'k2'" in message and "One edit per side" in message


def test_a_father_and_a_mother_edit_on_one_link_are_allowed() -> None:
    document.parse(dict(edits=[relate(), relate(id="k2", side="mother", now="Foster")]))


def test_the_same_child_in_two_families_is_allowed() -> None:
    document.parse(dict(edits=[unchild(), unchild(id="c2", gramps_id="F8002")]))


def test_a_local_id_colliding_with_the_synthetic_child_id_is_refused() -> None:
    body = dict(people=[dict(id="c1:child", given="Ashwen")], edits=[unchild()])
    assert "'c1:child'" in refused(body)


def test_link_targets_name_the_child_as_a_person() -> None:
    parsed = document.parse(dict(edits=[unchild(), relate(child="I8003")]))
    assert [(t.local_id, t.gramps_id, t.kind) for t in document.edit_targets(parsed)] == [
        ("c1", "F8001", "family"),
        ("k1", "F8001", "family"),
    ]
    assert [(t.local_id, t.gramps_id, t.kind) for t in document.link_targets(parsed)] == [
        ("c1:child", "I8002", "person"),
        ("k1:child", "I8003", "person"),
    ]


def test_a_child_edit_cannot_be_cited() -> None:
    body = dict(
        source=dict(id="s", title="An invented register"),
        citations=[dict(id="ci", source="s", attach_to=["c1"])],
        edits=[unchild()],
    )
    assert "c1" in refused(body)


# ---------------------------------------------------------------------------
# /code-review r1 finding B: a families node listing a child this graph removes
# ---------------------------------------------------------------------------


def listing(family: Any = "F8001", person: Any = "I8002", **edit: Any) -> dict[str, Any]:
    """A graph whose families node names ``family`` and lists ``person``, plus one edit."""
    return dict(
        people=[dict(id="p", gramps_id=person)],
        families=[dict(id="f", gramps_id=family, children=["p"])],
        edits=[(relate if edit.pop("relation", False) else unchild)(**edit)],
    )


@pytest.mark.parametrize(("family", "named"), [("F8001", "F8001"), (8001, "8001")])
def test_a_families_node_listing_a_removed_child_is_refused(family: Any, named: str) -> None:
    """The writer's key, ``str(gramps_id)`` when truthy: a numeric node ID is its string."""
    message = refused(listing(family, gramps_id=named))
    assert "'f'" in message and "'c1'" in message and "removes from it" in message


def test_a_families_node_listing_another_child_is_allowed() -> None:
    document.parse(listing(person="I8003"))


def test_a_families_node_naming_another_family_is_allowed() -> None:
    document.parse(listing(family="F8002"))


def test_a_child_relation_beside_a_node_listing_that_child_is_accepted() -> None:
    """The child stays a child: nothing the dialog says is false (the check's docstring)."""
    document.parse(listing(relation=True))
