"""G4 PR 3: ``propose_citation_edits`` at the MCP layer (Tools, R2, C-6's routing rows).

⭐ **End to end where it matters**: the tool posts to the REAL loopback host's
``/resolve`` over a fake tree, the server binds both fields, stores the graph,
and the approval half takes the stored graph through the bound parse, the
re-resolve and the real writer.

⚠️ Every name and ID is invented; fixtures are keyword arguments.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

if importlib.util.find_spec("mcp") is None:  # pragma: no cover - installed in dev
    pytest.skip(
        "the MCP server is an optional extra and it is not installed, so there is "
        "nothing to cover here. CI's mcp leg installs '.[mcp]'.",
        allow_module_level=True,
    )

from gramps_live_api.core import proposals  # noqa: E402
from gramps_live_api.host import accessor, document  # noqa: E402
from gramps_live_api_mcp import server as mcp_server  # noqa: E402
from tests.fixtures.citation_edits import CitedPerson, citation_world  # noqa: E402
from tests.fixtures.edits import DbState, Log, writer_module  # noqa: E402
from tests.fixtures.host import FakeDbState  # noqa: E402
from tests.fixtures.link_edits import install_link_gramps  # noqa: E402
from tests.unit.test_citation_shape import delcite, uncite  # noqa: E402
from tests.unit.test_link_writer import share  # noqa: E402
from tests.unit.test_propose_edit import _environment, _stored  # noqa: E402
from tests.unit.test_propose_edit import _propose_live as _propose_edit_live  # noqa: E402

FIELD_EDIT = dict(id="x1", gramps_id="I8001", field="given", was="Quorvane", now="Quorvan")


def _propose_live(tmp_path: Path, database: Any, graph: dict[str, Any]) -> tuple[Any, Path]:
    """``propose_citation_edits`` against the REAL host: ``test_propose_edit``'s driver."""
    original = mcp_server.Tools.propose_edit
    mcp_server.Tools.propose_edit = mcp_server.Tools.propose_citation_edits  # type: ignore[method-assign]
    try:
        return _propose_edit_live(tmp_path, database, graph)
    finally:
        mcp_server.Tools.propose_edit = original  # type: ignore[method-assign]


# ---------------------------------------------------------------------------
# Tools: each tool refuses the others' fields, by name, storing nothing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("tool", ["propose_edit", "propose_links"])
@pytest.mark.parametrize("field_name", list(document.CITATION_FIELDS))
def test_the_other_tools_refuse_each_citation_field_naming_this_one(
    tmp_path: Path, tool: str, field_name: str
) -> None:
    environ, tree, _ = _environment(tmp_path)
    tools = mcp_server.Tools(environ, session="sess0001")
    edit = {**uncite(), "field": field_name}
    with pytest.raises(mcp_server.ToolRefusal) as refused:
        getattr(tools, tool)(dict(edits=[edit]))
    message = str(refused.value)
    assert f"{tool} does not take the field {field_name!r}" in message
    assert "use propose_citation_edits for it" in message
    assert _stored(tree) == []


@pytest.mark.parametrize(
    ("field_name", "other"),
    [(name, "propose_edit") for name in document.EDIT_FIELDS]
    + [(name, "propose_links") for name in document.LINK_FIELDS],
)
def test_propose_citation_edits_refuses_every_other_field_naming_its_tool(
    tmp_path: Path, field_name: str, other: str
) -> None:
    environ, tree, _ = _environment(tmp_path)
    tools = mcp_server.Tools(environ, session="sess0001")
    edit = {**FIELD_EDIT, "field": field_name}
    with pytest.raises(mcp_server.ToolRefusal) as refused:
        tools.propose_citation_edits(dict(edits=[edit]))
    assert f"use {other} for it" in str(refused.value)
    assert _stored(tree) == []


def test_c6_an_event_delete_and_a_citation_edit_are_never_one_proposal(tmp_path: Path) -> None:
    """The two unreachable rows of item 5: routing refuses before parse, both ways."""
    environ, tree, _ = _environment(tmp_path)
    tools = mcp_server.Tools(environ, session="sess0001")
    mixed = dict(edits=[uncite(), dict(id="d1", gramps_id="E9001", field="delete_event")])
    with pytest.raises(mcp_server.ToolRefusal, match="use propose_links"):
        tools.propose_citation_edits(mixed)
    with pytest.raises(mcp_server.ToolRefusal, match="use propose_citation_edits"):
        tools.propose_links(mixed)
    with pytest.raises(mcp_server.ToolRefusal, match="use propose_links"):
        tools.propose_citation_edits(dict(edits=[share(), delcite()]))
    assert _stored(tree) == []


def test_propose_document_still_refuses_citation_edits(tmp_path: Path) -> None:
    environ, tree, _ = _environment(tmp_path)
    tools = mcp_server.Tools(environ, session="sess0001")
    with pytest.raises(mcp_server.ToolRefusal):
        tools.propose_document(dict(edits=[delcite()]))
    assert _stored(tree) == []


def test_an_agent_supplied_matched_is_refused(tmp_path: Path) -> None:
    environ, tree, _ = _environment(tmp_path)
    tools = mcp_server.Tools(environ, session="sess0001")
    with pytest.raises(document.GraphInvalid):
        tools.propose_citation_edits(dict(edits=[delcite(matched="a" * 64)]))
    assert _stored(tree) == []


def test_with_gramps_closed_a_citation_edit_is_refused_and_nothing_is_stored(
    tmp_path: Path,
) -> None:
    environ, tree, _ = _environment(tmp_path)
    tools = mcp_server.Tools(environ, session="sess0001")
    with pytest.raises(mcp_server.ToolRefusal):
        tools.propose_citation_edits(dict(edits=[delcite()]))
    assert _stored(tree) == []


# ---------------------------------------------------------------------------
# Proposal time: bound and stored, or refused with nothing stored
# ---------------------------------------------------------------------------


def test_the_merge_is_stored_with_the_servers_bindings(tmp_path: Path) -> None:
    database = citation_world(Log())
    database.people["H_P1"].citation_list[:] = []
    graph = dict(
        families=[dict(id="f", gramps_id="F9001")],
        citations=[dict(id="c", gramps_id="C9001", attach_to=["f"])],
        edits=[uncite(), delcite()],
    )
    answer, tree = _propose_live(tmp_path, database, graph)
    assert isinstance(answer, dict), answer
    (path,) = _stored(tree)
    stored = json.loads(path.read_text(encoding="utf-8"))["graph"]["edits"]
    digest = accessor._digest(database.citations["H_C2"])
    assert [edit["matched"] for edit in stored] == [digest, digest]
    assert "x DELETE this citation" in str(answer["preview"])


def test_c2_a_cited_delete_is_refused_naming_the_public_holder(tmp_path: Path) -> None:
    database = citation_world(Log())
    answer, tree = _propose_live(tmp_path, database, dict(edits=[uncite(), delcite()]))
    assert isinstance(answer, mcp_server.ToolRefusal), answer
    assert "still cited by I9001 (person)" in str(answer)
    assert _stored(tree) == []


def test_c2_a_private_holder_at_proposal_is_generic_and_stores_nothing(tmp_path: Path) -> None:
    database = citation_world(Log())
    database.people["H_P1"].citation_list[:] = []
    database.people["H_P9"] = CitedPerson("H_P9", "I9099", "Hidden", "H_C2", private=True)
    answer, tree = _propose_live(tmp_path, database, dict(edits=[uncite(), delcite()]))
    assert isinstance(answer, mcp_server.ToolRefusal), answer
    assert accessor._citation_still_in_use("C9002") in str(answer)
    assert "I9099" not in str(answer) and "Hidden" not in str(answer)
    assert _stored(tree) == []


# ---------------------------------------------------------------------------
# End to end: propose, store, bound parse, re-resolve, the write
# ---------------------------------------------------------------------------


def test_end_to_end_the_merge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """⛔ NC6's test: a writer whose person-edit filter lets a citation edit through fails."""
    log = Log()
    database = citation_world(log)
    database.people["H_P1"].citation_list[:] = []
    graph = dict(
        families=[dict(id="f", gramps_id="F9001")],
        citations=[dict(id="c", gramps_id="C9001", attach_to=["f"])],
        edits=[uncite(), delcite()],
    )
    answer, tree = _propose_live(tmp_path, database, graph)
    assert isinstance(answer, dict), answer
    (path,) = _stored(tree)
    record = proposals.claim_document(str(path), str(path) + ".claimed", answer["proposal_id"])
    stored = record["graph"]
    parsed = document.parse(stored, bound=True)
    accessor.bind(FakeDbState(db=database))
    try:
        resolution = accessor.resolve_nodes(stored, bound=True)
    finally:
        accessor.forget()
    assert resolution.refusal() is None
    writer = writer_module("a_writer_for_citations_end_to_end")
    install_link_gramps(monkeypatch, log)
    result = writer.write(DbState(database), parsed.as_dict())
    assert database.families["H_F1"].citation_list == ["H_C1"]
    assert "H_C2" not in database.citations
    assert result["deleted"] == {"citations": ["C9002"]}
    assert result["edited"] == {"families": ["F9001"]}


# ---------------------------------------------------------------------------
# The description (R2) and the surface
# ---------------------------------------------------------------------------


def test_r2_the_description_fits_its_budget_in_ascii_with_no_em_dash() -> None:
    text = mcp_server.PROPOSE_CITATION_EDITS_DESCRIPTION
    assert len(text) <= mcp_server.DESCRIPTION_BUDGET
    assert text.isascii() and "--" not in text.replace("---", "")
    assert "—" not in text
    for field_name in document.CITATION_FIELDS:
        assert field_name in text


def test_the_description_says_when_a_delete_refusal_is_generic() -> None:
    """/code-review r1 (fix round 3, option D): not only "a record you cannot see"."""
    text = " ".join(mcp_server.PROPOSE_CITATION_EDITS_DESCRIPTION.split())
    assert (
        "a delete refused because of anything but a visible person, event, family or "
        "place says only that it is still in use."
    ) in text
    assert "a record you cannot see" not in text
    assert len(mcp_server.PROPOSE_CITATION_EDITS_DESCRIPTION) <= mcp_server.DESCRIPTION_BUDGET


def test_the_description_names_each_from_kind() -> None:
    text = mcp_server.PROPOSE_CITATION_EDITS_DESCRIPTION
    assert "(person, event, family or place)" in text
    assert ", ".join(document.CITATION_FROM_KINDS[:-1]) in text.replace(" or ", ", ")


def test_propose_citation_edits_is_in_the_surface() -> None:
    assert "propose_citation_edits" in mcp_server.TOOL_NAMES
    assert len(mcp_server.TOOL_NAMES) == 24


def test_the_getting_started_prompt_names_propose_citation_edits() -> None:
    assert 'propose_citation_edits takes "edits"' in mcp_server.GETTING_STARTED


def test_the_status_description_names_deleted_citations() -> None:
    text = mcp_server.DOCUMENT_STATUS_DESCRIPTION
    assert "deleted when events were deleted (citations too)" in text
    assert len(text) <= mcp_server.DESCRIPTION_BUDGET


def test_r3_f3_a_non_string_field_is_refused_by_parse_not_a_type_error(tmp_path: Path) -> None:
    environ, tree, _ = _environment(tmp_path)
    tools = mcp_server.Tools(environ, session="sess0001")
    with pytest.raises(document.GraphInvalid, match="which is not one an edit can change"):
        tools.propose_citation_edits(dict(edits=[dict(id="e1", gramps_id="C9001", field=["x"])]))
    assert _stored(tree) == []


# ---------------------------------------------------------------------------
# Codex r1 finding 1: the propose-time #328 warning is net of the removals
# ---------------------------------------------------------------------------


def _replacement(edits: list[dict[str, Any]]) -> dict[str, Any]:
    return dict(
        source=dict(id="s", gramps_id="S9001"),
        families=[dict(id="f", gramps_id="F9001")],
        citations=[dict(id="cnew", page="folio 3", attach_to=["f"])],
        edits=edits,
    )


def test_f1_a_replacement_for_a_removed_duplicate_is_not_warned_about(tmp_path: Path) -> None:
    database = citation_world(Log())
    database.people["H_P1"].citation_list[:] = []
    answer, tree = _propose_live(tmp_path, database, _replacement([uncite(), delcite()]))
    assert isinstance(answer, dict), answer
    assert "warnings" not in answer
    assert len(_stored(tree)) == 1


def test_f1_control_without_the_removal_the_warning_is_returned(tmp_path: Path) -> None:
    database = citation_world(Log())
    database.people["H_P1"].citation_list[:] = []
    answer, _ = _propose_live(tmp_path, database, _replacement([]))
    assert isinstance(answer, dict), answer
    (warning,) = answer["warnings"]
    assert "family F9001 already cites source S9001 through C9002" in warning
