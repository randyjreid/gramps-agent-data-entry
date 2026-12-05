"""G4 PR 2 (M6): ``remove_child`` and ``child_relation`` at the MCP layer (Tools, Status).

⭐ **End to end where it matters**: ``propose_links`` posts to the REAL loopback
host's ``/resolve`` over a fake tree, the server binds each child edit, and stores
the graph. ``propose_edit``'s refusal of both fields is the parametrized test in
``test_propose_links.py``, which iterates ``LINK_FIELDS``.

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

from gramps_live_api.host import accessor  # noqa: E402
from gramps_live_api_mcp import server as mcp_server  # noqa: E402
from tests.fixtures.edits import Log  # noqa: E402
from tests.fixtures.link_edits import FakeChildRefType, LinkChildRef  # noqa: E402
from tests.unit.test_child_link_writer import child_ref, kin, relate, unchild  # noqa: E402
from tests.unit.test_document_status import ID, Host, _ended, _journal, _store, _tools  # noqa: E402
from tests.unit.test_link_resolution import unbound  # noqa: E402
from tests.unit.test_propose_edit import _stored  # noqa: E402
from tests.unit.test_propose_links import _propose_live  # noqa: E402


def test_both_child_fields_are_stored_with_the_servers_bindings(tmp_path: Path) -> None:
    database = kin(Log())
    graph = dict(
        edits=[
            unbound(unchild(database)),
            unbound(relate(database, child="I8004", was="Stepchild")),
        ]
    )
    answer, tree = _propose_live(tmp_path, database, graph)
    assert isinstance(answer, dict), answer
    (path,) = _stored(tree)
    stored = json.loads(path.read_text(encoding="utf-8"))["graph"]["edits"]
    assert stored[0]["matched"] == accessor._digest(child_ref(database, "F8001", 1))
    assert stored[1]["matched"] == accessor._digest(child_ref(database, "F8001", 2))
    assert "- child I8002" in str(answer["preview"])


@pytest.mark.parametrize("make", ["unchild", "relate"])
def test_a_private_only_link_is_refused_generically_and_stores_nothing(
    tmp_path: Path, make: str
) -> None:
    database = kin(Log())
    edit = unbound(unchild(database) if make == "unchild" else relate(database))
    hidden = child_ref(database, "F8001", 1)
    hidden.private = True
    hidden.frel = FakeChildRefType((FakeChildRefType.CUSTOM, "Wardship"))
    answer, tree = _propose_live(tmp_path, database, dict(edits=[edit]))
    assert isinstance(answer, mcp_server.ToolRefusal), answer
    assert "matches no child link for I8002" in str(answer)
    assert "Wardship" not in str(answer)
    assert _stored(tree) == []


def test_an_ambiguous_link_is_refused_and_stores_nothing(tmp_path: Path) -> None:
    database = kin(Log())
    edit = unbound(relate(database))
    database.families["H_F1"].child_ref_list.append(LinkChildRef("H_P2"))
    answer, tree = _propose_live(tmp_path, database, dict(edits=[edit]))
    assert isinstance(answer, mcp_server.ToolRefusal), answer
    assert "matches 2 child links" in str(answer)
    assert _stored(tree) == []


def test_an_agent_supplied_matched_is_refused_for_child_edits(tmp_path: Path) -> None:
    from tests.unit.test_propose_edit import _environment

    environ, tree, _ = _environment(tmp_path)
    tools = mcp_server.Tools(environ, session="sess0001")
    for edit in (unchild(kin(Log())), relate(kin(Log()))):
        with pytest.raises(mcp_server.document.GraphInvalid):
            tools.propose_links(dict(edits=[edit]))
    assert _stored(tree) == []


# ---------------------------------------------------------------------------
# Status: ``edited["families"]`` through the same /visible gate as every edited id
# ---------------------------------------------------------------------------


def test_edited_families_pass_the_privacy_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # ⛔ ``_tools`` swaps the GLOBAL ``urlopen`` for the stand-in host, and only
    # ``test_document_status.py``'s own autouse fixture puts it back. Borrowed
    # here, it leaked into every later test (16 HTTP failures in the full run),
    # so ``monkeypatch`` owns it first and restores it at teardown.
    monkeypatch.setattr(mcp_server.urllib.request, "urlopen", mcp_server.urllib.request.urlopen)
    asked: list[Any] = []

    def visible(body: dict[str, Any]) -> dict[str, Any]:
        asked.append(body)
        # F8002 has since been marked private, so the host leaves it out.
        return {"ok": True, "ids": {"family": ["F8001"], "person": ["I8002"]}}

    host = Host(**{"/document/progress": {"ok": True, "progress": None}, "/visible": visible})
    tools, tree, state = _tools(tmp_path, host)
    _store(tree, ".claimed.json")
    _journal(
        tree,
        created={},
        attached_to_existing={},
        edited_existing={"people": ["I8002"], "families": ["F8001", "F8002"]},
        commits=2,
    )
    _ended(
        state,
        state="written",
        journal=f"20261204T000000Z-abcd1234-{ID}-document",
        journal_completed=True,
        tree=str(tree),
    )
    answer = tools.document_status(ID)
    assert answer["state"] == "written"
    assert answer["edited"] == {"people": ["I8002"], "families": ["F8001"]}
    assert "F8002" not in json.dumps(answer) and "deleted" not in answer
    assert asked and "family" in json.dumps(asked[0])
