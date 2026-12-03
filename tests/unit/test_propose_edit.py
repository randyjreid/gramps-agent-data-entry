"""C2 PR 1: ``propose_edit`` and ``propose_document`` at the MCP layer.

Criteria carried here: E3, E4c, E4d, E11a, E11b and R2.

⭐ **End to end where it matters.** The edit-only tests drive the REAL loopback
host over a fake tree: ``propose_edit`` posts to ``/resolve``, the real
``resolve_nodes`` answers, the server binds each removal and stores the graph.
The approval half then takes that stored graph through every bound parse and
re-resolve and the real writer, over fakes.

⚠️ Every name and ID is invented; fixtures are keyword arguments.
"""

from __future__ import annotations

import importlib.util
import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest

if importlib.util.find_spec("mcp") is None:  # pragma: no cover - installed in dev
    pytest.skip(
        "the MCP server is an optional extra and it is not installed, so there is "
        "nothing to cover here. CI's mcp leg installs '.[mcp]'.",
        allow_module_level=True,
    )

from gramps_live_api import config  # noqa: E402
from gramps_live_api.core import proposals  # noqa: E402
from gramps_live_api.host import accessor, document, paths  # noqa: E402
from gramps_live_api_mcp import server as mcp_server  # noqa: E402
from tests.fixtures.edits import (  # noqa: E402
    DbState,
    FakeName,
    FakePerson,
    FakeTree,
    Log,
    install_fake_gramps,
    writer_module,
)
from tests.fixtures.host import FakeDbState, running_host  # noqa: E402
from tests.fixtures.trees import blessed  # noqa: E402
from tests.unit.test_cli import equipped  # noqa: E402


class Tree(FakeTree):
    def iter_people(self) -> Any:
        yield from self.people.values()


def aka(given: str = "Quill", surname: str = "Oldwick", **more: Any) -> FakeName:
    return FakeName(given, (surname,), "Also Known As", **more)


def person(*alternates: FakeName, log: Log | None = None) -> FakePerson:
    return FakePerson(
        "H_P1",
        "I7001",
        FakeName("Quill", ("Fernwick",), "Birth Name", **({"log": log} if log else {})),
        alternates,
        **({"log": log} if log else {}),
    )


def given_edit(**fields: Any) -> dict[str, Any]:
    edit: dict[str, Any] = dict(
        id="x1", gramps_id="I7001", field="given", was="Quill", now="Quillon"
    )
    edit.update(fields)
    return edit


def remove_edit(**fields: Any) -> dict[str, Any]:
    edit: dict[str, Any] = dict(
        id="x4",
        gramps_id="I7001",
        field="remove_alternate_name",
        given="Quill",
        surname="Oldwick",
        type="Also Known As",
    )
    edit.update(fields)
    return edit


def _environment(tmp_path: Path) -> tuple[dict[str, str], Path, Path]:
    copy = blessed(tmp_path / "tree")
    environ = dict(equipped(tmp_path, **{config.ENV_COPY: copy.tree_dir}))
    environ["XDG_CONFIG_HOME"] = str(tmp_path / "xdg")
    environ["HOME"] = str(tmp_path / "home")
    state = paths.state_directory(environ)
    state.mkdir(parents=True, exist_ok=True)
    return environ, Path(copy.tree_dir), state


def _stored(tree: Path) -> list[Path]:
    directory = Path(proposals.store_directory(str(tree))) / "documents"
    return sorted(directory.glob("*.json")) if directory.is_dir() else []


def _propose_live(tmp_path: Path, database: Any, graph: dict[str, Any]) -> tuple[Any, Path]:
    """``propose_edit`` against the REAL host, from a worker while the loop drains."""
    environ, tree, state = _environment(tmp_path)
    outcome: dict[str, Any] = {}
    with running_host(tmp_path / "host", FakeDbState(db=database)) as (host, loop):
        (state / "port").write_text(str(host.port), encoding="utf-8")
        (state / "token").write_text(host.token, encoding="utf-8")
        tools = mcp_server.Tools(environ, session="sess0001")

        def call() -> None:
            try:
                outcome["answer"] = tools.propose_edit(graph)
            except Exception as failure:  # noqa: BLE001 - reported to the test below
                outcome["error"] = failure

        thread = threading.Thread(target=call, name="the-propose-client")
        thread.start()
        while thread.is_alive():
            loop.drain()
            time.sleep(0.005)
        thread.join(timeout=30)
    if "error" in outcome:
        return outcome["error"], tree
    return outcome["answer"], tree


# ---------------------------------------------------------------------------
# E4c: propose_document refuses edits by name and stores nothing
# ---------------------------------------------------------------------------


def test_e4c_propose_document_refuses_edits_naming_propose_edit(tmp_path: Path) -> None:
    environ, tree, _ = _environment(tmp_path)
    tools = mcp_server.Tools(environ, session="sess0001")
    with pytest.raises(mcp_server.ToolRefusal) as refused:
        tools.propose_document(dict(edits=[given_edit()]))
    assert "propose_edit" in str(refused.value)
    assert _stored(tree) == []


def test_e4c_the_propose_document_description_is_byte_identical() -> None:
    """Left at 2035 characters: its unknown-key sentence stays true."""
    assert len(mcp_server.PROPOSE_DOCUMENT_DESCRIPTION) == 2035


# ---------------------------------------------------------------------------
# E11b / E3: edit-only proposals resolve, and a stale one stores nothing
# ---------------------------------------------------------------------------


def test_e3_e11b_an_edit_only_stale_proposal_is_refused_and_nothing_is_stored(
    tmp_path: Path,
) -> None:
    answer, tree = _propose_live(tmp_path, Tree(person()), dict(edits=[given_edit(was="Quilly")]))
    assert isinstance(answer, mcp_server.ToolRefusal), answer
    assert "x1" in str(answer) and "given" in str(answer) and "'Quill'" in str(answer)
    assert _stored(tree) == []


def test_e11b_an_edit_only_removal_is_stored_with_the_servers_matched(tmp_path: Path) -> None:
    name = aka()
    answer, tree = _propose_live(
        tmp_path, Tree(person(aka("Quilla", "Elm"), name)), dict(edits=[remove_edit()])
    )
    assert isinstance(answer, dict), answer
    (path,) = _stored(tree)
    stored = json.loads(path.read_text(encoding="utf-8"))["graph"]
    assert stored["edits"][0]["matched"] == accessor._name_digest(name)
    assert "EDITING EXISTING RECORDS" in str(answer["preview"])


def test_e11a_an_agent_supplied_matched_is_refused_before_anything(tmp_path: Path) -> None:
    environ, tree, _ = _environment(tmp_path)
    tools = mcp_server.Tools(environ, session="sess0001")
    with pytest.raises(document.GraphInvalid) as refused:
        tools.propose_edit(dict(edits=[remove_edit(matched="a" * 64)]))
    assert "'matched'" in str(refused.value)
    assert _stored(tree) == []


def test_e11b_with_gramps_closed_an_edit_is_refused_and_nothing_is_stored(tmp_path: Path) -> None:
    environ, tree, _ = _environment(tmp_path)
    tools = mcp_server.Tools(environ, session="sess0001")
    with pytest.raises(mcp_server.ToolRefusal):
        tools.propose_edit(dict(edits=[given_edit()]))
    assert _stored(tree) == []


def test_e11_a_private_only_removal_is_refused_as_no_match(tmp_path: Path) -> None:
    answer, tree = _propose_live(
        tmp_path, Tree(person(aka(private=True))), dict(edits=[remove_edit()])
    )
    assert isinstance(answer, mcp_server.ToolRefusal), answer
    assert "no alternate name" in str(answer) and "private" not in str(answer)
    assert _stored(tree) == []


# ---------------------------------------------------------------------------
# E11b end to end: proposal, store, every bound parse and re-resolve, the write
# ---------------------------------------------------------------------------


def test_e11b_end_to_end_a_removal_removes_exactly_the_matched_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = Log()
    first, middle, last = aka("Quilla", "Elm"), aka(suffix="Jr"), aka("Quillet", "Ash")
    for name in (first, middle, last):
        name._log = log
    database = Tree(person(first, middle, last, log=log), log=log)
    answer, tree = _propose_live(tmp_path, database, dict(edits=[remove_edit()]))
    assert isinstance(answer, dict), answer

    (path,) = _stored(tree)
    record = proposals.claim_document(str(path), str(path) + ".claimed", answer["proposal_id"])
    graph = record["graph"]
    parsed = document.parse(graph, bound=True)  # /document and the plugin's parse
    accessor.bind(FakeDbState(db=database))
    try:
        resolution = accessor.resolve_nodes(graph, bound=True)  # service and plugin
    finally:
        accessor.forget()
    assert resolution.refusal() is None
    writer = writer_module("a_writer_end_to_end")
    befores = writer.edit_befores(DbState(database), graph)
    assert befores[0]["before"]["index"] == 1
    install_fake_gramps(monkeypatch, log)
    result = writer.write(DbState(database), parsed.as_dict())
    names = database.get_person_from_gramps_id("I7001").alternate_names
    assert names == [first, last]
    assert result["edited"] == {"people": ["I7001"]}


# ---------------------------------------------------------------------------
# The description (E4d, R2), the registration and pending_documents
# ---------------------------------------------------------------------------


def test_e4d_the_description_says_which_fields_carry_was() -> None:
    text = mcp_server.PROPOSE_EDIT_DESCRIPTION
    assert "every edit carries" not in text.lower()
    assert 'Only given and surname carry "was"' in text
    for field_name in document.EDIT_FIELDS:
        assert field_name in text
    for kind in document.NAME_TYPES:
        assert kind in text


def test_r2_the_description_fits_its_budget() -> None:
    assert len(mcp_server.PROPOSE_EDIT_DESCRIPTION) <= mcp_server.DESCRIPTION_BUDGET


def test_propose_edit_is_in_the_surface() -> None:
    assert "propose_edit" in mcp_server.TOOL_NAMES


def test_the_getting_started_prompt_names_edits_for_propose_edit() -> None:
    assert 'propose_edit also takes "edits"' in mcp_server.GETTING_STARTED


def test_pending_documents_reads_a_stored_removal(tmp_path: Path) -> None:
    name = aka()
    answer, tree = _propose_live(tmp_path, Tree(person(name)), dict(edits=[remove_edit()]))
    assert isinstance(answer, dict), answer
    environ, _, _ = _environment(tmp_path / "again")
    environ[config.ENV_COPY] = str(tree)
    pending = mcp_server.Tools(environ, session="sess0001").pending_documents()["pending"]
    assert [entry["preview"] is not None for entry in pending] == [True]
