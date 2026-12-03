"""M3: ``withdraw_document`` and ``pending_documents`` at the MCP layer.

The lock itself, and the race between approval and withdrawal (W5), are on the
core leg in ``tests/unit/test_withdraw_claim.py``; the rule's ordering over
every journal, ended record and live entry is in ``tests/unit/test_outcomes.py``.
What is asserted here is the WIRING: approval refuses a withdrawn proposal
without reaching the host (W1), status reads it (W2), anything not pending is
refused by its state and the store left alone (W3), a bad id is refused before
any path is built (W4), and the pending list is what ``propose_document``
returned, minus what was claimed or withdrawn (W6).
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

# ⛔ ``find_spec``, not ``pytest.importorskip``: see ``test_document_status``.
if importlib.util.find_spec("mcp") is None:  # pragma: no cover - installed in dev
    pytest.skip(
        "the MCP server is an optional extra and it is not installed, so there is "
        "nothing to cover here -- gramps_live_api_mcp.server cannot be imported at "
        "all. CI's mcp leg installs '.[mcp]' and asserts these tests actually ran.",
        allow_module_level=True,
    )

from gramps_live_api.core import proposals  # noqa: E402
from gramps_live_api.host import document, outcomes  # noqa: E402
from gramps_live_api_mcp import server as mcp_server  # noqa: E402
from tests.unit.test_document_status import Host, _tools  # noqa: E402

ID = "0123456789abcdef"
NO_ENTRY = {"/document/progress": {"ok": True, "progress": None}}


@pytest.fixture(autouse=True)
def _restore_urlopen() -> Any:
    original = mcp_server.urllib.request.urlopen
    yield
    mcp_server.urllib.request.urlopen = original


def _documents(tree: Path) -> Path:
    directory = Path(proposals.store_directory(str(tree))) / "documents"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _store(tree: Path, suffix: str, proposal_id: str = ID) -> None:
    record = dict(id=proposal_id, graph=dict(people=[]))
    (_documents(tree) / f"{proposal_id}{suffix}").write_text(json.dumps(record), encoding="utf-8")


def _snapshot(root: Path) -> dict[str, bytes]:
    return {
        str(each.relative_to(root)): each.read_bytes() for each in root.rglob("*") if each.is_file()
    }


def _graph(given: str, surname: str) -> dict[str, Any]:
    """An invented one-person document. Keyword arguments, not a JSON literal:
    ``pii_guard`` scores JSON-shaped identity pairs (see ``test_document_preview``)."""
    return dict(
        people=[dict(id="p1", given=given, surname=surname, gender="U")],
        source=dict(id="s1", title="Invented register of Quillmarsh"),
        citations=[dict(id="c1", source="s1", page="folio 7", attach_to=["p1"])],
    )


# ---------------------------------------------------------------------------
# withdraw_document: the ordinary path
# ---------------------------------------------------------------------------


def test_withdraw_a_pending_proposal(tmp_path: Path) -> None:
    tools, tree, _ = _tools(tmp_path, Host(**NO_ENTRY))
    _store(tree, ".json")

    assert tools.withdraw_document(ID) == {
        "proposal_id": ID,
        "state": "withdrawn",
        "already_withdrawn": False,
    }
    claimed = _documents(tree) / f"{ID}.claimed.json"
    assert proposals.withdrawn(str(claimed))
    assert not (_documents(tree) / f"{ID}.json").exists()


def test_withdrawing_twice_answers_already_withdrawn(tmp_path: Path) -> None:
    tools, tree, _ = _tools(tmp_path, Host(**NO_ENTRY))
    _store(tree, ".json")
    tools.withdraw_document(ID)
    before = _snapshot(tree)

    assert tools.withdraw_document(ID) == {
        "proposal_id": ID,
        "state": "withdrawn",
        "already_withdrawn": True,
    }
    assert _snapshot(tree) == before


@pytest.mark.parametrize("host", [None, Host()], ids=["no-host", "pre-G1-host-404"])
def test_withdraw_works_with_no_host(tmp_path: Path, host: Any) -> None:
    """Gramps closed, or a host that does not know the progress route."""
    tools, tree, _ = _tools(tmp_path, host)
    _store(tree, ".json")
    assert tools.withdraw_document(ID)["already_withdrawn"] is False
    assert tools.document_status(ID)["state"] == "withdrawn"


def test_withdrawing_something_never_proposed_is_not_found(tmp_path: Path) -> None:
    tools, tree, _ = _tools(tmp_path, None)
    with pytest.raises(proposals.ProposalNotFound):
        tools.withdraw_document(ID)
    assert not any(_documents(tree).iterdir())


# ---------------------------------------------------------------------------
# W1 -- approval of a withdrawn proposal is refused and the host never hears of it
# ---------------------------------------------------------------------------


def test_W1_approve_after_withdraw_is_refused_and_the_host_gets_no_call(tmp_path: Path) -> None:
    host = Host(**NO_ENTRY, **{"/document": {"ok": True, "shown": True}})
    tools, tree, _ = _tools(tmp_path, host)
    _store(tree, ".json")
    tools.withdraw_document(ID)
    host.calls.clear()
    before = _snapshot(tree)

    with pytest.raises(proposals.ProposalWithdrawn) as refusal:
        tools.approve_document(ID)

    assert "was withdrawn and cannot be approved" in str(refusal.value)
    assert host.calls == [], "a withdrawn proposal reached the host"
    assert _snapshot(tree) == before


def test_W1_approve_is_refused_even_with_the_original_put_back(tmp_path: Path) -> None:
    """The refusal comes from the lock itself, not from the original being gone."""
    host = Host(**NO_ENTRY, **{"/document": {"ok": True, "shown": True}})
    tools, tree, _ = _tools(tmp_path, host)
    _store(tree, ".json")
    tools.withdraw_document(ID)
    _store(tree, ".json")
    host.calls.clear()

    with pytest.raises(proposals.ProposalWithdrawn):
        tools.approve_document(ID)
    assert host.calls == []


# ---------------------------------------------------------------------------
# W2 -- document_status reads withdrawn
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("host", [None, Host(**NO_ENTRY)], ids=["no-host", "host-no-entry"])
def test_W2_status_reads_withdrawn(tmp_path: Path, host: Any) -> None:
    tools, tree, _ = _tools(tmp_path, host)
    _store(tree, ".json")
    tools.withdraw_document(ID)

    assert tools.document_status(ID) == {
        "proposal_id": ID,
        "state": "withdrawn",
        "created": None,
        "attached": None,
    }


# ---------------------------------------------------------------------------
# W3 -- anything not pending is refused by its state, and the store is untouched
# ---------------------------------------------------------------------------


def _journal(tree: Path, **fields: Any) -> None:
    directory = tree / document.UNDO_DIRECTORY
    directory.mkdir(parents=True, exist_ok=True)
    fields.setdefault("proposal_id", ID)
    fields.setdefault("tree", str(tree))
    (directory / f"20261202T000000Z-abcd1234-{ID}-document.json").write_text(
        json.dumps(fields), encoding="utf-8"
    )


def _ended(state_dir: Path, state: str, reason: str | None = None) -> None:
    assert outcomes.record_ended(str(state_dir / outcomes.DIRECTORY), ID, state, reason)


NOT_PENDING = {
    # name: (files in the store, live progress, journal fields, ended state, expected state)
    "claimed-nothing-recorded": ([".claimed.json"], None, None, None, "unknown"),
    "claimed-dispatched": ([".claimed.json"], "dispatched", None, None, "dispatched"),
    "claimed-shown": ([".claimed.json"], "shown", None, None, "shown"),
    "claim-beside-pending": ([".json", ".claimed.json"], None, None, None, "unknown"),
    "pending-but-intent": ([".json"], None, {"write_confirmed": False}, None, "unknown"),
    "pending-but-written": (
        [".json"],
        None,
        {"created": {"people": ["I9001"]}, "commits": 3},
        None,
        "written",
    ),
    "pending-but-refused": ([".json"], None, None, ("refused", "in-flight"), "refused"),
    "pending-but-cancelled": ([".json"], None, None, ("cancelled", None), "cancelled"),
    "pending-but-failed": ([".json"], None, None, ("failed", "error"), "failed"),
    "pending-but-shown": ([".json"], "shown", None, None, "shown"),
}


@pytest.mark.parametrize("case", sorted(NOT_PENDING))
def test_W3_withdraw_is_refused_in_every_state_but_pending(tmp_path: Path, case: str) -> None:
    files, live, journal, ended, expected = NOT_PENDING[case]
    routes: dict[str, Any] = {"/document/progress": {"ok": True, "progress": live}}
    routes["/visible"] = {"ok": True, "ids": {}}
    tools, tree, state_dir = _tools(tmp_path, Host(**routes))
    for suffix in files:
        _store(tree, suffix)
    if journal is not None:
        _journal(tree, **journal)
    if ended is not None:
        _ended(state_dir, *ended)
    before = _snapshot(tmp_path)

    assert tools.document_status(ID)["state"] == expected
    with pytest.raises(mcp_server.ToolRefusal) as refusal:
        tools.withdraw_document(ID)

    assert f"is {expected}, not pending" in str(refusal.value)
    assert _snapshot(tmp_path) == before, "a refused withdrawal changed something on disk"
    assert tools.document_status(ID)["state"] == expected


# ---------------------------------------------------------------------------
# W4 -- a bad id is refused before any path is built
# ---------------------------------------------------------------------------

_SLASH, _BACK, _COLON = "/", chr(92), ":"


@pytest.mark.parametrize(
    "bad",
    [
        ".." + _SLASH + ".." + _SLASH + "elsewhere",
        ".." + _BACK + "elsewhere",
        _SLASH + "abs",
        chr(67) + _COLON + _SLASH + "x",
        "0123456789abcde",
        "0123456789abcdef0",
        "ABCDEF0123456789",
        "*",
        "",
    ],
)
def test_W4_withdraw_refuses_an_id_of_the_wrong_shape(tmp_path: Path, bad: str) -> None:
    host = Host(**NO_ENTRY)
    tools, tree, _ = _tools(tmp_path, host)
    _store(tree, ".json")
    before = _snapshot(tmp_path)

    with pytest.raises(proposals.ProposalNotFound):
        tools.withdraw_document(bad)

    assert host.calls == [], "the host was asked about an id that names nothing"
    assert _snapshot(tmp_path) == before, "a file was created or changed"


# ---------------------------------------------------------------------------
# W6 -- the pending list
# ---------------------------------------------------------------------------


def test_W6_the_pending_list_is_what_propose_returned(tmp_path: Path) -> None:
    tools, _, _ = _tools(tmp_path, None)
    first = tools.propose_document(_graph("Alder", "Quillon"))
    second = tools.propose_document(_graph("Bryony", "Thistlewick"))

    listed = tools.pending_documents()["pending"]

    assert isinstance(listed, list)
    by_id = {entry["proposal_id"]: entry for entry in listed}
    assert set(by_id) == {first["proposal_id"], second["proposal_id"]}
    for reply in (first, second):
        entry = by_id[reply["proposal_id"]]
        assert entry["summary"] == reply["summary"]
        assert entry["preview"] == reply["preview"]
        assert isinstance(entry["created"], str)
        assert set(entry) == {"proposal_id", "created", "summary", "preview"}
    assert "session" not in json.dumps(listed)


def test_W6_claimed_and_withdrawn_proposals_are_not_listed(tmp_path: Path) -> None:
    host = Host(**NO_ENTRY, **{"/document": {"ok": True, "shown": True}})
    tools, _, _ = _tools(tmp_path, host)
    kept = tools.propose_document(_graph("Alder", "Quillon"))["proposal_id"]
    sent = tools.propose_document(_graph("Bryony", "Thistlewick"))["proposal_id"]
    dropped = tools.propose_document(_graph("Corvin", "Ashgrove"))["proposal_id"]

    assert tools.approve_document(str(sent))["shown"] is True
    tools.withdraw_document(str(dropped))

    assert [e["proposal_id"] for e in tools.pending_documents()["pending"]] == [kept]


def test_W6_a_claim_beside_its_original_is_not_listed(tmp_path: Path) -> None:
    tools, tree, _ = _tools(tmp_path, None)
    _store(tree, ".json")
    _store(tree, ".claimed.json")
    assert tools.pending_documents() == {"pending": []}


def test_W6_an_unreadable_proposal_is_listed_with_nulls(tmp_path: Path) -> None:
    tools, tree, _ = _tools(tmp_path, None)
    (_documents(tree) / f"{ID}.json").write_text("{ not json", encoding="utf-8")
    other = "fedcba9876543210"
    (_documents(tree) / f"{other}.json").write_text(
        json.dumps(dict(id=other, graph="not a graph")), encoding="utf-8"
    )

    assert tools.pending_documents() == {
        "pending": [
            {"proposal_id": ID, "created": None, "summary": None, "preview": None},
            {"proposal_id": other, "created": None, "summary": None, "preview": None},
        ]
    }


def test_W6_oldest_first_and_older_proposals_last(tmp_path: Path) -> None:
    tools, tree, _ = _tools(tmp_path, None)
    directory = _documents(tree)
    rows = [
        ("00000000000000aa", None),
        ("00000000000000bb", "2026-12-02T10:00:00+00:00"),
        ("00000000000000cc", "2026-12-01T10:00:00+00:00"),
        ("0000000000000001", None),
    ]
    for proposal_id, created in rows:
        record: dict[str, Any] = dict(id=proposal_id, graph=dict(people=[]))
        if created is not None:
            record["created"] = created
        (directory / f"{proposal_id}.json").write_text(json.dumps(record), encoding="utf-8")

    listed = tools.pending_documents()["pending"]
    assert isinstance(listed, list)
    assert [e["proposal_id"] for e in listed] == [
        "00000000000000cc",
        "00000000000000bb",
        "0000000000000001",
        "00000000000000aa",
    ]


def test_W6_names_that_are_not_proposals_are_ignored(tmp_path: Path) -> None:
    tools, tree, _ = _tools(tmp_path, None)
    directory = _documents(tree)
    (directory / "notes.json").write_text("{}", encoding="utf-8")
    (directory / "ABCDEF0123456789.json").write_text("{}", encoding="utf-8")
    (directory / f"{ID}.json.partial").write_text("{}", encoding="utf-8")
    assert tools.pending_documents() == {"pending": []}


def test_W6_no_store_yet_is_an_empty_list(tmp_path: Path) -> None:
    tools, _, _ = _tools(tmp_path, None)
    assert tools.pending_documents() == {"pending": []}


def test_W6_the_pending_list_asks_the_host_nothing(tmp_path: Path) -> None:
    host = Host(**NO_ENTRY)
    tools, tree, _ = _tools(tmp_path, host)
    _store(tree, ".json")
    assert len(tools.pending_documents()["pending"]) == 1
    assert host.calls == []


def test_propose_records_when_it_was_created(tmp_path: Path) -> None:
    tools, tree, _ = _tools(tmp_path, None)
    reply = tools.propose_document(_graph("Alder", "Quillon"))
    stored = json.loads(
        (_documents(tree) / f"{reply['proposal_id']}.json").read_text(encoding="utf-8")
    )
    assert isinstance(stored["created"], str) and stored["created"].endswith("+00:00")


# ---------------------------------------------------------------------------
# Registered, described, within budget
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "description"),
    [
        ("withdraw_document", mcp_server.WITHDRAW_DOCUMENT_DESCRIPTION),
        ("pending_documents", mcp_server.PENDING_DOCUMENTS_DESCRIPTION),
    ],
)
def test_both_tools_are_registered_with_their_descriptions(
    tmp_path: Path, name: str, description: str
) -> None:
    tools, _, _ = _tools(tmp_path, None)
    listed = asyncio.run(mcp_server.build_server(tools).list_tools())
    [tool] = [t for t in listed if t.name == name]
    assert tool.description == description
    assert name in mcp_server.TOOL_NAMES
    assert len(description) <= mcp_server.DESCRIPTION_BUDGET


def test_status_and_approve_descriptions_name_withdrawal() -> None:
    assert "withdrawn" in mcp_server.DOCUMENT_STATUS_DESCRIPTION
    assert "withdrawn proposal is refused" in mcp_server.APPROVE_DOCUMENT_DESCRIPTION
    for description in (
        mcp_server.DOCUMENT_STATUS_DESCRIPTION,
        mcp_server.APPROVE_DOCUMENT_DESCRIPTION,
    ):
        assert len(description) <= mcp_server.DESCRIPTION_BUDGET
