"""Caller preview truth (#329, #330) and the duplicate-source warning (#328).

⭐ **The trigger is use-derived.** The session doing the owner's data entry
attached a new citation of a source to a family that already cited that source,
and nothing warned (#328); the caller preview said "adding children" for a family
that was only cited (#329); and it never said where a new citation went (#330).

Each test names the plan's case it carries (P329-*, P330-*, W-*). W1 to W6 are
the #328 bound: an entry exists only for a NEW citation (W1) whose source
resolved public (W2), on a target that resolved public and attach-purpose (W3),
which holds a public citation of that same source (W4); only public citations
are named (W5); at most one entry per (citation, target) (W6).

⚠️ **Fixtures are keyword arguments, never JSON-shaped literals**, for
``pii_guard``'s P2 density property. Every name and ID here is invented.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from gramps_live_api.host import accessor, document
from tests.fixtures.host import FakeDbState, running_host
from tests.unit.test_attach_existing_citation import _post_resolve


def node(local_id: str, **fields: Any) -> dict[str, Any]:
    return dict(id=local_id, **fields)


NEW_SOURCE = node("s", title="Invented Register")


def _caller(graph: dict[str, Any]) -> list[str]:
    return document.caller_preview(document.parse(graph)).splitlines()


# ---------------------------------------------------------------------------
# #329 -- "adding children" only where children are named
# ---------------------------------------------------------------------------

CHILDLESS_LINE = (
    "  1 families already in the tree, no children named, its recorded parents not changed: F0001"
)
ADDING_CHILDREN = (
    "  1 families (adding children to a family already in the tree; "
    "its recorded parents are not changed)"
)


@pytest.mark.parametrize(
    "graph",
    [
        dict(
            source=NEW_SOURCE,
            families=[node("f", gramps_id="F0001")],
            citations=[node("c", source="s", attach_to=["f"])],
        ),
        dict(
            people=[node("p", gramps_id="I0001")],
            families=[node("f", gramps_id="F0001")],
            notes=[dict(text="remark", attach_to=["f"])],
        ),
        dict(
            families=[node("f", gramps_id="F0001")],
            events=[node("e", type="Marriage", family="f")],
        ),
    ],
    ids=["P329-cite", "P329-note", "P329-event"],
)
def test_P329_an_existing_family_naming_no_children_is_not_said_to_gain_any(
    graph: dict[str, Any],
) -> None:
    lines = _caller(graph)

    assert CHILDLESS_LINE in lines, lines
    assert not any("adding children" in line for line in lines), lines


def test_P329_keep_a_family_naming_children_keeps_the_original_sentence() -> None:
    lines = _caller(
        dict(
            people=[node("k", given="Invented")],
            families=[node("f", gramps_id="F0001", children=["k"])],
        )
    )

    assert ADDING_CHILDREN in lines, lines
    assert not any("no children named" in line for line in lines), lines


def test_P329_both_kinds_of_existing_family_in_one_graph_are_each_counted_once() -> None:
    lines = _caller(
        dict(
            source=NEW_SOURCE,
            people=[node("k", given="Invented")],
            families=[node("f", gramps_id="F0001"), node("g", gramps_id="F0002", children=["k"])],
            citations=[node("c", source="s", attach_to=["f"])],
        )
    )

    assert ADDING_CHILDREN in lines, lines
    assert CHILDLESS_LINE in lines, lines


# ---------------------------------------------------------------------------
# #330 -- where each new citation goes
# ---------------------------------------------------------------------------


def test_P330_targets_each_named_once_by_kind_in_first_occurrence_order() -> None:
    lines = _caller(
        dict(
            source=NEW_SOURCE,
            people=[node("p", gramps_id="I0001"), node("q", given="Invented")],
            citations=[node("c", source="s", attach_to=["p", "q", "p"])],
        )
    )

    at = lines.index("  1 citations (created new)")
    assert lines[at + 1] == "      c -> person I0001, person q (new)", lines
    assert sum(line.count("I0001") for line in lines if "->" in line) == 1, lines


def test_P330_targets_one_line_per_new_citation_and_none_for_an_attached_one() -> None:
    lines = _caller(
        dict(
            source=NEW_SOURCE,
            families=[node("f", gramps_id="F0003")],
            places=[node("l", title="Invented Hollow")],
            citations=[
                node("c", source="s", attach_to=["f"]),
                node("d", source="s", attach_to=["l"]),
                node("a", gramps_id="C0009", attach_to=["f"]),
            ],
        )
    )

    at = lines.index("  2 citations (created new)")
    assert lines[at + 1 : at + 3] == [
        "      c -> family F0003",
        "      d -> place l (new)",
    ], lines
    assert not any(line.startswith("      a ->") for line in lines), lines


def test_P330_empty_a_citation_attached_to_nothing_says_so() -> None:
    lines = _caller(dict(source=NEW_SOURCE, citations=[node("c", source="s")]))

    at = lines.index("  1 citations (created new)")
    assert lines[at + 1] == "      c -> attached to nothing", lines


def test_P330_name_an_added_alternate_name_target_is_named_as_one() -> None:
    lines = _caller(
        dict(
            source=NEW_SOURCE,
            citations=[node("c", source="s", attach_to=["x3"])],
            edits=[
                dict(
                    id="x3",
                    gramps_id="I0001",
                    field="add_alternate_name",
                    given="Invented",
                    surname="Testcase",
                    type="Married Name",
                )
            ],
        )
    )

    at = lines.index("  1 citations (created new)")
    assert lines[at + 1] == "      c -> alternate name x3 on I0001", lines


# ---------------------------------------------------------------------------
# #328 -- the accessor finds the duplicate (W1 to W6)
# ---------------------------------------------------------------------------


class _Source:
    def __init__(self, handle: str, gramps_id: str, private: bool = False) -> None:
        self.handle, self.gramps_id, self.private = handle, gramps_id, private

    def get_handle(self) -> str:
        return self.handle

    def get_gramps_id(self) -> str:
        return self.gramps_id

    def get_privacy(self) -> bool:
        return self.private

    def get_title(self) -> str:
        return "Invented Register"


class _Citation(_Source):
    def __init__(self, handle: str, gramps_id: str, source: str, private: bool = False) -> None:
        super().__init__(handle, gramps_id, private)
        self.source = source

    def get_reference_handle(self) -> str:
        return self.source


class _Record(_Source):
    """A person or family holding citations by handle, as Gramps' ``CitationBase``."""

    def __init__(self, handle: str, gramps_id: str, cited: tuple[str, ...] = ()) -> None:
        super().__init__(handle, gramps_id)
        self.cited = list(cited)
        self.unreadable = False

    def get_citation_list(self) -> list[str]:
        if self.unreadable:
            raise RuntimeError("an invented read failure")
        return list(self.cited)


class _Tree:
    """``accessor``'s database: records by kind and Gramps ID, citations by handle."""

    def __init__(self, *records: tuple[str, Any], citations: tuple[_Citation, ...] = ()) -> None:
        self.records = {(kind, obj.get_gramps_id()): obj for kind, obj in records}
        self.citations = {c.handle: c for c in citations}

    def _get(self, kind: str, gramps_id: str) -> Any:
        return self.records.get((kind, gramps_id))

    def get_person_from_gramps_id(self, gramps_id: str) -> Any:
        return self._get("person", gramps_id)

    def get_family_from_gramps_id(self, gramps_id: str) -> Any:
        return self._get("family", gramps_id)

    def get_source_from_gramps_id(self, gramps_id: str) -> Any:
        return self._get("source", gramps_id)

    def get_citation_from_handle(self, handle: str) -> Any:
        return self.citations.get(handle)

    def get_source_from_handle(self, handle: str) -> Any:
        return None


S0002 = _Source("H_S2", "S0002")
S0009 = _Source("H_S9", "S0009")
C0004 = _Citation("H_C4", "C0004", "H_S2")
C0005_PRIVATE = _Citation("H_C5", "C0005", "H_S2", private=True)
C0006_OTHER = _Citation("H_C6", "C0006", "H_S9")


def _family(*cited: str) -> _Record:
    return _Record("H_F3", "F0003", cited)


def _resolve(tree: _Tree, graph: dict[str, Any]) -> document.Resolution:
    accessor.bind(FakeDbState(db=tree))
    try:
        return accessor.resolve_nodes(graph)
    finally:
        accessor.forget()


def _trigger(attach_to: tuple[str, ...] = ("f",), **citation: Any) -> dict[str, Any]:
    """A new citation of S0002 on F0003: the reported shape."""
    return dict(
        source=node("s", gramps_id="S0002"),
        families=[node("f", gramps_id="F0003")],
        citations=[node("c", attach_to=list(attach_to), **citation)],
    )


def _tree(family: _Record) -> _Tree:
    return _Tree(
        ("family", family),
        ("source", S0002),
        citations=(C0004, C0005_PRIVATE, C0006_OTHER),
    )


ENTRY = document.SourceAlreadyCited(
    citation="c",
    source="S0002",
    kind="family",
    target="F0003",
    target_local="f",
    through=("C0004",),
)


def test_W_pos_a_new_citation_on_a_record_already_citing_its_source_is_found() -> None:
    resolution = _resolve(_tree(_family("H_C4")), _trigger(source="s"))

    assert resolution.already_sourced == (ENTRY,)


def test_W_repeat_a_target_named_twice_gives_exactly_one_entry() -> None:
    resolution = _resolve(_tree(_family("H_C4")), _trigger(("f", "f"), source="s"))

    assert resolution.already_sourced == (ENTRY,)


def test_W_repeat_a_citation_listed_twice_on_the_record_is_named_once() -> None:
    resolution = _resolve(_tree(_family("H_C4", "H_C4")), _trigger(source="s"))

    assert resolution.already_sourced == (ENTRY,)


def test_W_two_citations_two_new_citations_on_one_target_give_one_entry_each() -> None:
    graph = _trigger(source="s")
    graph["citations"].append(node("d", source="s", attach_to=["f"]))

    resolution = _resolve(_tree(_family("H_C4")), graph)

    assert [entry.citation for entry in resolution.already_sourced] == ["c", "d"]


def test_W_private_a_private_match_is_neither_named_nor_counted() -> None:
    resolution = _resolve(_tree(_family("H_C5")), _trigger(source="s"))

    assert resolution.already_sourced == ()
    assert "C0005" not in repr(resolution), resolution


def test_W_mixed_only_the_public_citation_is_named() -> None:
    resolution = _resolve(_tree(_family("H_C5", "H_C4")), _trigger(source="s"))

    assert resolution.already_sourced == (ENTRY,)
    assert "C0005" not in repr(resolution), resolution


def test_W_other_source_a_citation_of_another_source_does_not_match() -> None:
    resolution = _resolve(_tree(_family("H_C6")), _trigger(source="s"))

    assert resolution.already_sourced == ()


def test_W_fallback_a_citation_with_no_source_uses_the_graphs_source() -> None:
    resolution = _resolve(_tree(_family("H_C4")), _trigger())

    assert resolution.already_sourced == (ENTRY,)


def test_W_new_source_a_source_the_graph_creates_never_matches() -> None:
    graph = dict(
        source=NEW_SOURCE,
        families=[node("f", gramps_id="F0003")],
        citations=[node("c", source="s", attach_to=["f"])],
    )

    assert _resolve(_tree(_family("H_C4")), graph).already_sourced == ()


def test_W_new_target_a_target_the_graph_creates_never_matches() -> None:
    graph = dict(
        source=node("s", gramps_id="S0002"),
        people=[node("q", given="Invented")],
        citations=[node("c", source="s", attach_to=["q"])],
    )

    assert _resolve(_tree(_family("H_C4")), graph).already_sourced == ()


def test_W_unreadable_a_citation_list_that_cannot_be_read_gives_no_entry() -> None:
    family = _family("H_C4")
    family.unreadable = True

    assert _resolve(_tree(family), _trigger(source="s")).already_sourced == ()


def test_W_refusal_it_is_a_warning_never_a_refusal() -> None:
    resolution = document.Resolution(
        nodes=(
            document.Resolved("s", "S0002", "source", found=True),
            document.Resolved("f", "F0003", "family", found=True),
        ),
        already_sourced=(ENTRY,),
    )

    assert resolution.refusal() is None


def test_W_text_the_warning_is_the_plans_one_ascii_sentence() -> None:
    text = document.source_already_cited_warning(ENTRY)

    assert text == (
        "family F0003 already cites source S0002 through C0004. Citation c adds "
        "another citation of that source to it. If it records the same thing, drop "
        "'f' from c's attach_to; list_citations shows what F0003 already cites. "
        "A different page or image can be a real second citation."
    )
    assert text.isascii()


def test_W_text_the_drop_advice_names_the_local_id_attach_to_holds() -> None:
    """PR #340 review: ``attach_to`` holds LOCAL ids, so that is what to drop."""
    graph = _trigger(source="s")
    (entry,) = _resolve(_tree(_family("H_C4")), graph).already_sourced

    text = document.source_already_cited_warning(entry)

    assert entry.target_local == "f"
    assert entry.target_local in graph["citations"][0]["attach_to"]
    assert "drop 'f' from c's attach_to" in text, text
    assert "drop F0003" not in text and "drop 'F0003'" not in text, text
    # The Gramps ID still names the record and the list_citations advice.
    assert text.startswith("family F0003 already cites"), text
    assert "list_citations shows what F0003 already cites" in text, text


# ---------------------------------------------------------------------------
# #328 -- where it shows: the dialog, /resolve, the propose answer
# ---------------------------------------------------------------------------


def _dialog(entries: tuple[document.SourceAlreadyCited, ...]) -> list[str]:
    graph = document.parse(_trigger(source="s"))
    resolution = document.Resolution(
        nodes=(
            document.Resolved("s", "S0002", "source", found=True, display="Invented Register"),
            document.Resolved("f", "F0003", "family", found=True, display="Invented household"),
        ),
        already_sourced=entries,
    )
    return document.preview(graph, resolution).splitlines()


FACT = "        already cites S0002 through: C0004"


def test_W_render_dialog_the_fact_is_stated_under_the_record_and_nowhere_else() -> None:
    shown = _dialog((ENTRY,))
    without = _dialog(())

    header = shown.index("  F0003  Invented household")
    # The next line that is not indented under this record ends its block.
    following = next(
        (i for i in range(header + 1, len(shown)) if not shown[i].startswith("    ")),
        len(shown),
    )
    assert shown.count(FACT) == 1, shown
    assert header < shown.index(FACT) < following, shown
    # ⭐ With no entries the dialog is exactly what it was: the fact is the only
    # line this adds.
    assert [line for line in shown if line != FACT] == without
    assert FACT not in without


def test_W_render_dialog_two_citations_of_one_source_state_the_fact_once() -> None:
    second = document.SourceAlreadyCited(
        citation="d",
        source="S0002",
        kind="family",
        target="F0003",
        target_local="f",
        through=("C0004",),
    )

    assert _dialog((ENTRY, second)).count(FACT) == 1


WIRE_ENTRY = dict(
    citation="c",
    source="S0002",
    kind="family",
    target="F0003",
    target_local="f",
    through=["C0004"],
)


@pytest.mark.parametrize("entries", [(ENTRY,), ()], ids=["W-wire-present", "W-wire-absent"])
def test_W_wire_resolve_sends_already_sourced_only_when_there_is_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entries: tuple
) -> None:
    stub = document.Resolution(
        nodes=(
            document.Resolved("s", "S0002", "source", found=True),
            document.Resolved("f", "F0003", "family", found=True),
        ),
        already_sourced=entries,
    )
    with running_host(tmp_path, FakeDbState(db=object())) as (host, loop):
        monkeypatch.setattr(accessor, "resolve_nodes", lambda graph: stub)
        status, answer = _post_resolve(host, loop, _trigger(source="s"))

    assert status == 200, answer
    if entries:
        assert answer["already_sourced"] == [WIRE_ENTRY], answer
    else:
        assert "already_sourced" not in answer, answer
        assert set(answer) == {"ok", "nodes", "missing", "already_cited"}, answer


def test_W_wire_a_private_match_reaches_no_wire(tmp_path: Path) -> None:
    """End to end over the real accessor: a private citation is not on the wire."""
    with running_host(tmp_path, FakeDbState(db=_tree(_family("H_C5", "H_C4")))) as (host, loop):
        status, answer = _post_resolve(host, loop, _trigger(source="s"))

    assert status == 200, answer
    assert answer["already_sourced"] == [WIRE_ENTRY], answer
    assert "C0005" not in json.dumps(answer) and "H_C" not in json.dumps(answer)


def _propose_with(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: dict[str, Any]
) -> tuple[Any, dict[str, Any]]:
    # ⛔ ``_tools`` carries the ``find_spec("mcp")`` skip guard; nothing here
    # imports the MCP package before it has run.
    from tests.unit.test_attach_existing_citation import _tools

    tools, _documents = _tools(tmp_path, monkeypatch, [])
    monkeypatch.setattr(tools, "_post", lambda path, payload: answer)
    return tools, tools.propose_document(_trigger(source="s"))


def test_W_propose_the_warning_is_beside_the_preview_never_inside_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    answer = dict(ok=True, missing=[], already_cited=[], already_sourced=[WIRE_ENTRY])

    tools, reply = _propose_with(tmp_path, monkeypatch, answer)

    assert reply["warnings"] == [document.source_already_cited_warning(ENTRY)], reply
    assert "already cites" not in reply["preview"], reply
    (entry,) = tools.pending_documents()["pending"]
    assert entry["preview"] == reply["preview"]
    assert "warnings" not in entry


def test_W_propose_absent_no_warnings_key_without_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _tools, reply = _propose_with(
        tmp_path, monkeypatch, dict(ok=True, missing=[], already_cited=[])
    )

    assert "warnings" not in reply, reply
    assert set(reply) == {"proposal_id", "summary", "preview"}, reply


def test_W_propose_an_entry_without_its_local_id_gives_no_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """⛔ Without ``target_local`` the drop advice cannot be given truthfully."""
    partial = {key: value for key, value in WIRE_ENTRY.items() if key != "target_local"}
    answer = dict(ok=True, missing=[], already_cited=[], already_sourced=[partial])

    _tools, reply = _propose_with(tmp_path, monkeypatch, answer)

    assert "warnings" not in reply, reply


# ---------------------------------------------------------------------------
# #328 -- each target walked once per call (/code-review r1)
# ---------------------------------------------------------------------------


class _CountingRecord(_Record):
    """``_Record``, counting how often its citation list is read."""

    def __init__(self, handle: str, gramps_id: str, cited: tuple[str, ...] = ()) -> None:
        super().__init__(handle, gramps_id, cited)
        self.list_reads = 0

    def get_citation_list(self) -> list[str]:
        self.list_reads += 1
        return super().get_citation_list()


class _CountingTree(_Tree):
    """``_Tree``, counting citation fetches by handle."""

    def __init__(self, *records: tuple[str, Any], citations: tuple[_Citation, ...] = ()) -> None:
        super().__init__(*records, citations=citations)
        self.citation_fetches = 0

    def get_citation_from_handle(self, handle: str) -> Any:
        self.citation_fetches += 1
        return super().get_citation_from_handle(handle)


def _two_new_citations() -> dict[str, Any]:
    graph = _trigger(source="s")
    graph["citations"].append(node("d", source="s", attach_to=["f"]))
    return graph


def test_W_cache_two_new_citations_on_one_target_read_its_list_once() -> None:
    family = _CountingRecord("H_F3", "F0003", ("H_C4", "H_C5", "H_C6"))
    tree = _CountingTree(
        ("family", family),
        ("source", S0002),
        citations=(C0004, C0005_PRIVATE, C0006_OTHER),
    )

    resolution = _resolve(tree, _two_new_citations())

    assert family.list_reads == 1
    assert tree.citation_fetches == 3
    assert [(e.citation, e.through) for e in resolution.already_sourced] == [
        ("c", ("C0004",)),
        ("d", ("C0004",)),
    ]


def test_W_cache_an_unreadable_target_is_tried_once() -> None:
    family = _CountingRecord("H_F3", "F0003", ("H_C4",))
    family.unreadable = True
    tree = _CountingTree(("family", family), ("source", S0002), citations=(C0004,))

    resolution = _resolve(tree, _two_new_citations())

    assert family.list_reads == 1
    assert resolution.already_sourced == ()
