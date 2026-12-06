"""M9 M1: the shape of ``media`` in a graph, refused at ``parse`` (plan M9 section 2).

⭐ Exactly ``MEDIA_KEYS``; ``matched`` refused unbound and required bound; a
non-empty ``attach_to`` of citation, event or person nodes with at least one
citation (OQ-9); 64 hex digits; one entry per path and per digest; ids in the
graph's one namespace. Every other group is untouched: ``GROUPS``, ``NODE_KEYS``
and ``ATTACHABLE`` are pinned here as they are on ``main``.

⚠️ Every name, ID and path is invented.
"""

from __future__ import annotations

from typing import Any

import pytest

from gramps_live_api.host import document

DIGEST = "ab" * 32
OTHER = "cd" * 32
BOUND = "ef" * 32


def entry(**overrides: Any) -> dict[str, Any]:
    one: dict[str, Any] = dict(id="m1", path="Sub/manifest-p1.jpg", sha256=DIGEST, attach_to=["c1"])
    one.update(overrides)
    return {key: value for key, value in one.items() if value is not None}


def graph(*entries: dict[str, Any], **groups: Any) -> dict[str, Any]:
    body: dict[str, Any] = dict(
        citations=[dict(id="c1", gramps_id="C9001")],
        media=list(entries) or [entry()],
    )
    body.update(groups)
    return body


def refused(body: dict[str, Any], *, bound: bool = False) -> str:
    with pytest.raises(document.GraphInvalid) as caught:
        document.parse(body, bound=bound)
    return str(caught.value)


def test_a_media_only_graph_linking_an_existing_citation_parses() -> None:
    """Both widened ``parse`` rules: the citation reaches something, and media writes."""
    parsed = document.parse(graph())
    assert len(parsed.media) == 1 and parsed.media[0]["id"] == "m1"
    assert parsed.as_dict()["media"] == [entry()]


def test_the_groups_are_unchanged() -> None:
    assert list(document.GROUPS) == [
        "people",
        "places",
        "events",
        "source",
        "citations",
        "families",
        "notes",
    ]
    assert document.MEDIA not in document.GROUPS
    assert document.MEDIA not in document.NODE_KEYS
    assert document.MEDIA not in document.ATTACHABLE


def test_media_keys_are_exactly_these() -> None:
    assert {"id", "path", "sha256", "attach_to", "description", "date"} == document.MEDIA_KEYS
    assert document.MEDIA_TARGET_KINDS == ("citation", "event", "person")


@pytest.mark.parametrize("key", ["title", "rect", "events", "gramps_id"])
def test_an_unknown_key_is_refused_by_name(key: str) -> None:
    message = refused(graph(entry(**{key: "x"})))
    assert repr(key) in message and "'media' accepts" in message


@pytest.mark.parametrize("key", ["path", "sha256", "attach_to"])
def test_a_missing_key_is_refused_by_name(key: str) -> None:
    assert repr(key) in refused(graph(entry(**{key: None})))


def test_a_missing_id_is_refused() -> None:
    assert "needs an 'id'" in refused(graph(entry(id=None)))


@pytest.mark.parametrize("value", ["", "   ", 7, None, ["a"]])
def test_a_bad_path_is_refused(value: Any) -> None:
    body = graph(entry())
    body["media"][0]["path"] = value
    assert "path" in refused(body)


@pytest.mark.parametrize("value", ["ab" * 31, "zz" * 32, "ab" * 33, 7, "", DIGEST + " "])
def test_a_bad_sha256_is_refused(value: Any) -> None:
    body = graph(entry())
    body["media"][0]["sha256"] = value
    assert "sha256" in refused(body)


def test_an_upper_case_sha256_is_accepted() -> None:
    assert document.parse(graph(entry(sha256=DIGEST.upper()))).media[0]["sha256"] == DIGEST.upper()


@pytest.mark.parametrize("key", ["description", "date"])
@pytest.mark.parametrize("value", ["", "  ", 7, ["x"]])
def test_an_optional_key_must_be_a_non_empty_string(key: str, value: Any) -> None:
    assert repr(key) in refused(graph(entry(**{key: value})))


@pytest.mark.parametrize("value", [[], "c1", 5, {"c1": 1}])
def test_an_empty_or_non_list_attach_to_is_refused(value: Any) -> None:
    assert "attach_to" in refused(graph(entry(attach_to=value)))


def test_a_target_not_in_the_graph_is_refused() -> None:
    assert "'nowhere'" in refused(graph(entry(attach_to=["c1", "nowhere"])))


@pytest.mark.parametrize(
    ("groups", "target", "kind"),
    [
        (dict(places=[dict(id="pl1", gramps_id="P9001")]), "pl1", "place"),
        (dict(families=[dict(id="f1", gramps_id="F9001")]), "f1", "family"),
        (dict(source=dict(id="s1", gramps_id="S9001")), "s1", "source"),
    ],
)
def test_a_wrong_kind_target_is_refused(groups: dict[str, Any], target: str, kind: str) -> None:
    message = refused(graph(entry(attach_to=["c1", target]), **groups))
    assert f"which is a {kind}" in message


def test_a_media_entry_cannot_target_another_media_entry() -> None:
    message = refused(
        graph(entry(), entry(id="m2", sha256=OTHER, path="b.pdf", attach_to=["c1", "m1"]))
    )
    assert "which is a media" in message


def test_no_citation_target_is_refused() -> None:
    body = graph(entry(attach_to=["e1"]), events=[dict(id="e1", gramps_id="E9001")])
    assert "names no citation" in refused(body)


def test_event_and_person_targets_beside_a_citation_parse() -> None:
    body = graph(
        entry(attach_to=["c1", "e1", "p1"]),
        events=[dict(id="e1", gramps_id="E9001")],
        people=[dict(id="p1", gramps_id="I9001")],
    )
    assert document.parse(body).media[0]["attach_to"] == ["c1", "e1", "p1"]


@pytest.mark.parametrize(
    "path",
    ["Sub/manifest-p1.jpg"],
)
def test_two_entries_with_one_path_are_refused(path: str) -> None:
    """The same text twice. Case and separator variants are refused at resolution:
    ``test_media_resolution.py::test_nt_spelling_variants_are_refused_at_the_proposal_and_re_resolve``
    (M9 fix round 1)."""
    message = refused(graph(entry(), entry(id="m2", path=path, sha256=OTHER)))
    assert "'m1' and 'm2' name one path" in message


@pytest.mark.parametrize(
    ("first", "second"),
    [("A.jpg", "a.jpg"), ("Sub\\a.jpg", "Sub/a.jpg"), ("Sub/a.jpg", "./Sub//a.jpg")],
)
def test_posix_names_differing_in_case_or_holding_a_backslash_parse(
    first: str, second: str
) -> None:
    """M9 fix round 1 (Codex r1 [P2]): ``parse`` does not know the host's flavour,
    and under posix these are two files, so it does not call them one path."""
    parsed = document.parse(graph(entry(path=first), entry(id="m2", path=second, sha256=OTHER)))
    assert [one["path"] for one in parsed.media] == [first, second]
    assert document.media_lexical_key(first) != document.media_lexical_key(second)


def test_two_entries_with_one_sha256_are_refused_in_any_case() -> None:
    message = refused(graph(entry(), entry(id="m2", path="b.pdf", sha256=DIGEST.upper())))
    assert "'m1' and 'm2' give one sha256" in message


def test_a_media_id_shares_the_graphs_namespace() -> None:
    assert "used more than once" in refused(graph(entry(id="c1")))
    assert "used more than once" in refused(graph(entry(), entry(path="b.pdf", sha256=OTHER)))


def test_a_note_cannot_attach_to_a_media_entry() -> None:
    body = graph(notes=[dict(text="Invented note.", attach_to=["m1"])])
    assert "which is a media entry" in refused(body)


def test_a_citation_cannot_attach_to_a_media_entry() -> None:
    body = graph(citations=[dict(id="c1", gramps_id="C9001", attach_to=["m1"])])
    assert "which is a media" in refused(body)


def test_edits_and_media_together_are_refused() -> None:
    body = graph(edits=[dict(id="x1", gramps_id="I9001", field="given", was="A", now="B")])
    assert "both 'edits' and 'media'" in refused(body)


# -- binding (Y1) -------------------------------------------------------------


def test_matched_in_the_agents_graph_is_refused() -> None:
    assert "only the server sets" in refused(graph(entry(matched=BOUND)))


def test_a_bound_graph_requires_matched_on_every_entry() -> None:
    assert "no server binding" in refused(graph(entry()), bound=True)
    assert "no server binding" in refused(graph(entry(matched="AB" * 32)), bound=True)
    parsed = document.parse(graph(entry(matched=BOUND)), bound=True)
    assert parsed.media[0]["matched"] == BOUND


def test_a_graph_without_media_parses_the_same_bound_and_unbound() -> None:
    body = dict(people=[dict(id="p1", given="Invented")])
    assert document.parse(body).as_dict() == document.parse(body, bound=True).as_dict()
    assert document.parse(body).media == ()


# -- the reads: /resolve parses writes=False ----------------------------------


def test_a_read_parse_still_checks_media_shape() -> None:
    with pytest.raises(document.GraphInvalid):
        document.parse(graph(entry(sha256="no")), writes=False)


def test_requested_does_not_include_media_entries() -> None:
    requested = document.requested(document.parse(graph()))
    assert [r.local_id for r in requested] == ["c1"]
