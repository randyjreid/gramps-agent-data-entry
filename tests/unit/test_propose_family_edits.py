"""M7 PR A: ``propose_family_edits`` at the MCP layer (Tools, R2, the routing rows).

⭐ **End to end where it matters**: the tool posts to the REAL loopback host's
``/resolve`` over a fake tree, the server binds ``add_parent``, stores the
graph, and the approval half takes the stored graph through the bound parse,
the re-resolve and the real writer. The stale case is the demo's last step: a
child added by hand between propose and approve, refused, nothing written.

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
from tests.fixtures.family_edits import add_parent, family_world, snapshot  # noqa: E402
from tests.fixtures.host import FakeDbState  # noqa: E402
from tests.fixtures.link_edits import LinkChildRef, LinkTree, install_link_gramps  # noqa: E402
from tests.unit.test_citation_shape import delcite, uncite  # noqa: E402
from tests.unit.test_link_writer import share  # noqa: E402
from tests.unit.test_propose_edit import _environment, _stored  # noqa: E402
from tests.unit.test_propose_edit import _propose_live as _propose_edit_live  # noqa: E402

FIELD_EDIT = dict(id="x1", gramps_id="I8001", field="given", was="Quorvane", now="Quorvan")


def _propose_live(tmp_path: Path, database: Any, graph: dict[str, Any]) -> tuple[Any, Path]:
    """``propose_family_edits`` against the REAL host: ``test_propose_edit``'s driver."""
    original = mcp_server.Tools.propose_edit
    mcp_server.Tools.propose_edit = mcp_server.Tools.propose_family_edits  # type: ignore[method-assign]
    try:
        return _propose_edit_live(tmp_path, database, graph)
    finally:
        mcp_server.Tools.propose_edit = original  # type: ignore[method-assign]


def _approve(database: LinkTree, path: Path, proposal_id: str) -> tuple[Any, document.Resolution]:
    """The approval half, as the plugin runs it: claim, bound parse, re-resolve."""
    record = proposals.claim_document(str(path), str(path) + ".claimed", proposal_id)
    stored = record["graph"]
    parsed = document.parse(stored, bound=True)
    accessor.bind(FakeDbState(db=database))
    try:
        resolution = accessor.resolve_nodes(stored, bound=True)
    finally:
        accessor.forget()
    return parsed, resolution


# ---------------------------------------------------------------------------
# Tools: each tool refuses the others' fields, by name, storing nothing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("tool", ["propose_edit", "propose_links", "propose_citation_edits"])
@pytest.mark.parametrize("field_name", list(document.FAMILY_FIELDS))
def test_the_other_tools_refuse_each_family_field_naming_this_one(
    tmp_path: Path, tool: str, field_name: str
) -> None:
    environ, tree, _ = _environment(tmp_path)
    tools = mcp_server.Tools(environ, session="sess0001")
    with pytest.raises(mcp_server.ToolRefusal) as refused:
        getattr(tools, tool)(dict(edits=[add_parent(field=field_name)]))
    message = str(refused.value)
    assert f"{tool} does not take the field {field_name!r}" in message
    assert "use propose_family_edits for it" in message
    assert _stored(tree) == []


@pytest.mark.parametrize(
    ("edit", "other"),
    [({**FIELD_EDIT, "field": name}, "propose_edit") for name in document.EDIT_FIELDS]
    + [({**FIELD_EDIT, "field": name}, "propose_links") for name in document.LINK_FIELDS]
    + [(uncite(), "propose_citation_edits"), (delcite(), "propose_citation_edits")],
)
def test_propose_family_edits_refuses_every_other_field_naming_its_tool(
    tmp_path: Path, edit: dict[str, Any], other: str
) -> None:
    environ, tree, _ = _environment(tmp_path)
    tools = mcp_server.Tools(environ, session="sess0001")
    with pytest.raises(mcp_server.ToolRefusal) as refused:
        tools.propose_family_edits(dict(edits=[add_parent(), edit]))
    assert f"use {other} for it" in str(refused.value)
    assert _stored(tree) == []


def test_a_share_beside_a_family_edit_is_refused_by_routing(tmp_path: Path) -> None:
    environ, tree, _ = _environment(tmp_path)
    tools = mcp_server.Tools(environ, session="sess0001")
    with pytest.raises(mcp_server.ToolRefusal, match="use propose_links"):
        tools.propose_family_edits(dict(edits=[add_parent(), share()]))
    assert _stored(tree) == []


def test_propose_document_still_refuses_family_edits(tmp_path: Path) -> None:
    environ, tree, _ = _environment(tmp_path)
    tools = mcp_server.Tools(environ, session="sess0001")
    with pytest.raises(mcp_server.ToolRefusal):
        tools.propose_document(dict(edits=[add_parent()]))
    assert _stored(tree) == []


def test_an_agent_supplied_matched_is_refused(tmp_path: Path) -> None:
    environ, tree, _ = _environment(tmp_path)
    tools = mcp_server.Tools(environ, session="sess0001")
    with pytest.raises(document.GraphInvalid):
        tools.propose_family_edits(dict(edits=[add_parent(matched="a" * 64)]))
    assert _stored(tree) == []


def test_f7_a_families_node_is_refused_at_the_tool_and_nothing_is_stored(tmp_path: Path) -> None:
    environ, tree, _ = _environment(tmp_path)
    tools = mcp_server.Tools(environ, session="sess0001")
    with pytest.raises(document.GraphInvalid, match="cannot share a proposal with a families"):
        tools.propose_family_edits(
            dict(edits=[add_parent()], families=[dict(id="f1", gramps_id="F9001")])
        )
    assert _stored(tree) == []


# ---------------------------------------------------------------------------
# Proposal time: bound and stored, or refused with nothing stored
# ---------------------------------------------------------------------------


def test_add_parent_is_stored_with_the_servers_binding(tmp_path: Path) -> None:
    database = family_world(Log())
    answer, tree = _propose_live(tmp_path, database, dict(edits=[add_parent()]))
    assert isinstance(answer, dict), answer
    (path,) = _stored(tree)
    (stored,) = json.loads(path.read_text(encoding="utf-8"))["graph"]["edits"]
    assert stored["matched"] == accessor._digest(database.families["H_F1"])
    assert "+ mother: person I9002" in str(answer["preview"])


def test_a_filled_side_is_refused_at_proposal_and_nothing_is_stored(tmp_path: Path) -> None:
    database = family_world(Log())
    database.families["H_F1"].mother_handle = "H_P4"
    answer, tree = _propose_live(tmp_path, database, dict(edits=[add_parent()]))
    assert isinstance(answer, mcp_server.ToolRefusal), answer
    assert "its mother side is not empty, it holds I9004" in str(answer)
    assert _stored(tree) == []


# ---------------------------------------------------------------------------
# End to end: propose, store, bound parse, re-resolve, the write
# ---------------------------------------------------------------------------


def test_end_to_end_m6_step_1(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """⛔ NC6's PR A test: a writer whose machinery sites drop FAMILY_FIELDS fails here."""
    log = Log()
    database = family_world(log)
    answer, tree = _propose_live(tmp_path, database, dict(edits=[add_parent()]))
    assert isinstance(answer, dict), answer
    (path,) = _stored(tree)
    parsed, resolution = _approve(database, path, str(answer["proposal_id"]))
    assert resolution.refusal() is None
    writer = writer_module("a_writer_for_families_end_to_end")
    install_link_gramps(monkeypatch, log)
    result = writer.write(DbState(database), parsed.as_dict())
    assert database.families["H_F1"].mother_handle == "H_P2"
    assert database.people["H_P2"].family_list == ["H_F2", "H_F1"]
    assert result["edited"] == {"people": ["I9002"], "families": ["F9001"]}


def test_end_to_end_a_child_added_by_hand_after_proposing_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The demo's stale step: refused at the re-resolve AND by the writer; nothing written."""
    log = Log()
    database = family_world(log)
    answer, tree = _propose_live(tmp_path, database, dict(edits=[add_parent()]))
    assert isinstance(answer, dict), answer
    database.families["H_F1"].child_ref_list.append(LinkChildRef("H_P4"))
    before = snapshot(database)
    (path,) = _stored(tree)
    parsed, resolution = _approve(database, path, str(answer["proposal_id"]))
    refusal = str(resolution.refusal())
    assert "the family this proposal matched has changed" in refusal
    assert "I9004" not in refusal
    writer = writer_module("a_writer_for_families_stale")
    install_link_gramps(monkeypatch, log)
    with pytest.raises(writer.StaleEdit):
        writer.write(DbState(database), parsed.as_dict())
    assert snapshot(database) == before


# ---------------------------------------------------------------------------
# The description (R2) and the surface
# ---------------------------------------------------------------------------


def test_r2_the_description_fits_its_budget_in_ascii_with_no_em_dash() -> None:
    text = mcp_server.PROPOSE_FAMILY_EDITS_DESCRIPTION
    assert len(text) <= mcp_server.DESCRIPTION_BUDGET
    assert text.isascii() and "--" not in text.replace("---", "")
    assert "—" not in text
    for field_name in document.FAMILY_FIELDS:
        assert field_name in text


def test_the_description_leaves_out_pr_bs_merge() -> None:
    text = mcp_server.PROPOSE_FAMILY_EDITS_DESCRIPTION
    assert "merge" not in text.lower() and "duplicate" not in text.lower()


def test_the_description_says_what_the_dialog_and_the_writer_do() -> None:
    text = " ".join(mcp_server.PROPOSE_FAMILY_EDITS_DESCRIPTION.split())
    assert "Gender is not checked; the owner sees it." in text
    assert "The family is added at the end of the person's own family list." in text
    assert "change one with child_relation through propose_links" in text
    assert 'A graph with these edits may hold no "families" node.' in text


def test_propose_family_edits_is_in_the_surface() -> None:
    assert "propose_family_edits" in mcp_server.TOOL_NAMES


def test_the_getting_started_prompt_names_propose_family_edits() -> None:
    assert 'propose_family_edits takes "edits"' in mcp_server.GETTING_STARTED
