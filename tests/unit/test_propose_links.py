"""G4 PR 1: ``propose_links`` at the MCP layer (Tools, R2, G4-1 and G4-3 at proposal).

⭐ **End to end where it matters**: ``propose_links`` posts to the REAL loopback
host's ``/resolve`` over a fake tree, the server binds each removal and delete,
stores the graph, and the approval half takes the stored graph through the
bound parse, the re-resolve and the real writer.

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
from tests.fixtures.edits import DbState, Log, writer_module  # noqa: E402
from tests.fixtures.host import FakeDbState  # noqa: E402
from tests.fixtures.link_edits import LinkEventRef, LinkPerson, install_link_gramps  # noqa: E402
from tests.unit.test_link_resolution import unbound  # noqa: E402
from tests.unit.test_link_writer import delete, remove, share, world  # noqa: E402
from tests.unit.test_propose_edit import _environment, _stored  # noqa: E402
from tests.unit.test_propose_edit import _propose_live as _propose_edit_live  # noqa: E402

FIELD_EDIT = dict(id="x1", gramps_id="I8001", field="given", was="Quorvane", now="Quorvan")


def _propose_live(tmp_path: Path, database: Any, graph: dict[str, Any]) -> tuple[Any, Path]:
    """``propose_links`` against the REAL host: ``test_propose_edit``'s driver, re-pointed."""
    original = mcp_server.Tools.propose_edit
    mcp_server.Tools.propose_edit = mcp_server.Tools.propose_links  # type: ignore[method-assign]
    try:
        return _propose_edit_live(tmp_path, database, graph)
    finally:
        mcp_server.Tools.propose_edit = original  # type: ignore[method-assign]


# ---------------------------------------------------------------------------
# Tools: each tool refuses the other's fields, by name, storing nothing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("field_name", list(document.LINK_FIELDS))
def test_propose_edit_refuses_each_link_field_naming_propose_links(
    tmp_path: Path, field_name: str
) -> None:
    environ, tree, _ = _environment(tmp_path)
    tools = mcp_server.Tools(environ, session="sess0001")
    edit = {**share(), "field": field_name}
    with pytest.raises(mcp_server.ToolRefusal) as refused:
        tools.propose_edit(dict(edits=[edit]))
    assert "propose_links" in str(refused.value) and repr(field_name) in str(refused.value)
    assert _stored(tree) == []


@pytest.mark.parametrize("field_name", list(document.EDIT_FIELDS))
def test_propose_links_refuses_each_field_edit_naming_propose_edit(
    tmp_path: Path, field_name: str
) -> None:
    environ, tree, _ = _environment(tmp_path)
    tools = mcp_server.Tools(environ, session="sess0001")
    edit = {**FIELD_EDIT, "field": field_name}
    with pytest.raises(mcp_server.ToolRefusal) as refused:
        tools.propose_links(dict(edits=[edit]))
    assert "propose_edit" in str(refused.value) and repr(field_name) in str(refused.value)
    assert _stored(tree) == []


def test_propose_document_still_refuses_link_edits(tmp_path: Path) -> None:
    environ, tree, _ = _environment(tmp_path)
    tools = mcp_server.Tools(environ, session="sess0001")
    with pytest.raises(mcp_server.ToolRefusal):
        tools.propose_document(dict(edits=[share()]))
    assert _stored(tree) == []


# ---------------------------------------------------------------------------
# Proposal time: bound and stored, or refused with nothing stored
# ---------------------------------------------------------------------------


def test_the_d7_shape_is_stored_with_the_servers_bindings(tmp_path: Path) -> None:
    database = world(Log())
    answer, tree = _propose_live(
        tmp_path, database, dict(edits=[unbound(remove(database)), unbound(delete(database))])
    )
    assert isinstance(answer, dict), answer
    (path,) = _stored(tree)
    stored = json.loads(path.read_text(encoding="utf-8"))["graph"]["edits"]
    assert stored[0]["matched"] == accessor._digest(database.people["H_P1"].event_ref_list[1])
    assert stored[1]["matched"] == accessor._digest(database.events["H_E1"])
    assert "x DELETE" in str(answer["preview"])


def test_g4_1_a_referred_to_delete_is_refused_naming_the_public_referrer(tmp_path: Path) -> None:
    database = world(Log())
    answer, tree = _propose_live(tmp_path, database, dict(edits=[unbound(delete(database))]))
    assert isinstance(answer, mcp_server.ToolRefusal), answer
    assert "I8001 (person)" in str(answer)
    assert _stored(tree) == []


def test_g4_1_r1_finding_1_at_proposal_is_generic_and_stores_nothing(tmp_path: Path) -> None:
    database = world(Log())
    database.people["H_P1"].event_ref_list.append(LinkEventRef("H_E1", private=True))
    hidden = LinkPerson("H_P3", "I8003", "Hidden", LinkEventRef("H_E1"), private=True)
    database.people["H_P3"] = hidden
    answer, tree = _propose_live(
        tmp_path, database, dict(edits=[unbound(remove(database)), unbound(delete(database))])
    )
    assert isinstance(answer, mcp_server.ToolRefusal), answer
    assert accessor._still_in_use("E8001") in str(answer)
    assert "I8003" not in str(answer) and "Hidden" not in str(answer)
    assert _stored(tree) == []


def test_an_agent_supplied_matched_is_refused(tmp_path: Path) -> None:
    environ, tree, _ = _environment(tmp_path)
    tools = mcp_server.Tools(environ, session="sess0001")
    with pytest.raises(document.GraphInvalid):
        tools.propose_links(dict(edits=[delete(world(Log()))]))
    assert _stored(tree) == []


def test_with_gramps_closed_a_link_edit_is_refused_and_nothing_is_stored(tmp_path: Path) -> None:
    environ, tree, _ = _environment(tmp_path)
    tools = mcp_server.Tools(environ, session="sess0001")
    with pytest.raises(mcp_server.ToolRefusal):
        tools.propose_links(dict(edits=[share()]))
    assert _stored(tree) == []


# ---------------------------------------------------------------------------
# End to end: propose, store, every bound parse and re-resolve, the write
# ---------------------------------------------------------------------------


def test_end_to_end_a_move_and_a_delete(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    database = world(log)
    graph = dict(
        edits=[
            share(),
            unbound(remove(database)),
            unbound(remove(database, id="r2", event="E8003")),
            dict(id="d1", gramps_id="E8003", field="delete_event"),
        ]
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
    writer = writer_module("a_writer_for_links_end_to_end")
    install_link_gramps(monkeypatch, log)
    result = writer.write(DbState(database), parsed.as_dict())
    assert [r.ref for r in database.people["H_P2"].event_ref_list] == ["H_E1"]
    assert [r.ref for r in database.people["H_P1"].event_ref_list] == ["H_E2", "H_E4"]
    assert "H_E3" not in database.events
    assert result["deleted"] == {"events": ["E8003"]}


# ---------------------------------------------------------------------------
# The description (R2) and the surface
# ---------------------------------------------------------------------------


def test_r2_the_description_fits_its_budget_in_ascii_with_no_em_dash() -> None:
    text = mcp_server.PROPOSE_LINKS_DESCRIPTION
    assert len(text) <= mcp_server.DESCRIPTION_BUDGET
    assert text.isascii() and "--" not in text.replace("---", "")
    for field_name in document.LINK_FIELDS:
        assert field_name in text


def test_propose_links_is_in_the_surface() -> None:
    assert "propose_links" in mcp_server.TOOL_NAMES


def test_the_getting_started_prompt_names_propose_links() -> None:
    assert 'propose_links takes "edits"' in mcp_server.GETTING_STARTED


def test_the_status_description_names_deleted() -> None:
    assert "deleted when events were deleted" in mcp_server.DOCUMENT_STATUS_DESCRIPTION
    assert len(mcp_server.DOCUMENT_STATUS_DESCRIPTION) <= mcp_server.DESCRIPTION_BUDGET


@pytest.mark.parametrize("tool", ["propose_edit", "propose_links"])
@pytest.mark.parametrize("field_value", [["date"], {"a": 1}])
def test_r3_f3_a_non_string_field_is_refused_by_parse_not_a_type_error(
    tmp_path: Path, tool: str, field_value: Any
) -> None:
    """``main``'s refusal, restored for both tools: the readable ``GraphInvalid``."""
    environ, tree, _ = _environment(tmp_path)
    tools = mcp_server.Tools(environ, session="sess0001")
    with pytest.raises(document.GraphInvalid) as refused:
        getattr(tools, tool)(dict(edits=[dict(id="e1", gramps_id="I8001", field=field_value)]))
    assert "which is not one an edit can change" in str(refused.value)
    assert _stored(tree) == []
