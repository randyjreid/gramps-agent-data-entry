"""G1: ``document_status`` at the MCP layer -- what it gathers, and what it never returns.

The rule itself (``outcomes.decide``) and every plugin exit are covered on the
core leg in ``tests/unit/test_outcomes.py`` and ``tests/unit/test_approval_result.py``.
What is asserted here is the WIRING: which sources the tool reads, that the host
is asked only for the live entry and the privacy check, that an id is never
returned unchecked (A7), that a bad id is refused (A6), and that
``approve_document``'s answer is unchanged while its request carries the id (A5).
"""

from __future__ import annotations

import importlib.util
import io
import json
import urllib.error
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

# ⛔ ``find_spec``, not ``pytest.importorskip`` -- the guard the other MCP test
# modules use. It skips only when the optional extra is absent; every other
# import error still fails collection.
if importlib.util.find_spec("mcp") is None:  # pragma: no cover - installed in dev
    pytest.skip(
        "the MCP server is an optional extra and it is not installed, so there is "
        "nothing to cover here -- gramps_live_api_mcp.server cannot be imported at "
        "all. CI's mcp leg installs '.[mcp]' and asserts these tests actually ran.",
        allow_module_level=True,
    )

from gramps_live_api import config  # noqa: E402
from gramps_live_api.core import proposals  # noqa: E402
from gramps_live_api.host import document, outcomes, paths  # noqa: E402
from gramps_live_api_mcp import server as mcp_server  # noqa: E402
from tests.fixtures.trees import blessed  # noqa: E402
from tests.unit.test_cli import equipped  # noqa: E402

ID = "0123456789abcdef"


class _Answer:
    def __init__(self, payload: dict[str, Any], status: int = 200) -> None:
        self._body = json.dumps(payload).encode("utf-8")
        self.status = status

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _Answer:
        return self

    def __exit__(self, *_: object) -> None:
        return None


class Host:
    """A stand-in host answering by route. ``None`` for a route means 404."""

    def __init__(self, **routes: Any) -> None:
        self.routes = routes
        self.calls: list[tuple[str, dict[str, Any] | None, dict[str, list[str]]]] = []

    def __call__(self, request: Any, timeout: float | None = None) -> _Answer:
        target = urlsplit(request.full_url)
        body = json.loads(request.data.decode("utf-8")) if request.data else None
        self.calls.append((target.path, body, parse_qs(target.query)))
        reply = self.routes.get(target.path)
        if callable(reply):
            reply = reply(body)
        if reply is None or isinstance(reply, int):
            code = reply or 404
            raise urllib.error.HTTPError(
                request.full_url, code, "refused", {}, io.BytesIO(b'{"ok": false}')
            )
        return _Answer(reply, 202 if target.path == "/document" else 200)

    def asked(self, path: str) -> list[tuple[dict[str, Any] | None, dict[str, list[str]]]]:
        return [(body, query) for each, body, query in self.calls if each == path]


@pytest.fixture(autouse=True)
def _restore_urlopen() -> Any:
    original = mcp_server.urllib.request.urlopen
    yield
    mcp_server.urllib.request.urlopen = original  # type: ignore[assignment]


def _tools(tmp_path: Path, host: Host | None) -> tuple[Any, Path, Path]:
    copy = blessed(tmp_path / "tree")
    environ = dict(equipped(tmp_path, **{config.ENV_COPY: copy.tree_dir}))
    environ["XDG_CONFIG_HOME"] = str(tmp_path / "xdg")
    environ["HOME"] = str(tmp_path / "home")
    state = paths.state_directory(environ)
    assert tmp_path in state.parents
    state.mkdir(parents=True, exist_ok=True)
    if host is not None:
        (state / "port").write_text("55555", encoding="utf-8")
        (state / "token").write_text("a-token", encoding="utf-8")
        mcp_server.urllib.request.urlopen = host  # type: ignore[assignment]
    return mcp_server.Tools(environ, session="sess0001"), Path(copy.tree_dir), state


def _store(tree: Path, suffix: str) -> None:
    directory = Path(proposals.store_directory(str(tree))) / "documents"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{ID}{suffix}").write_text(
        json.dumps({"id": ID, "graph": {"people": []}}), encoding="utf-8"
    )


def _journal(tree: Path, **fields: Any) -> None:
    directory = tree / document.UNDO_DIRECTORY
    directory.mkdir(parents=True, exist_ok=True)
    fields.setdefault("proposal_id", ID)
    fields.setdefault("tree", str(tree))
    (directory / f"20261202T000000Z-abcd1234-{ID}-document.json").write_text(
        json.dumps(fields), encoding="utf-8"
    )


def _ended(where: Path, **fields: Any) -> None:
    assert outcomes.record_ended(
        str(where / outcomes.DIRECTORY),
        ID,
        fields.pop("state"),
        fields.pop("reason", None),
        **fields,
    )


# ---------------------------------------------------------------------------
# A5 -- approve_document: same answer, id in the query only
# ---------------------------------------------------------------------------


def test_A5_approve_sends_the_id_in_the_query_and_answers_as_before(tmp_path: Path) -> None:
    host = Host(**{"/document": {"ok": True, "shown": True}})
    tools, tree, _ = _tools(tmp_path, host)
    _store(tree, ".json")

    assert tools.approve_document(ID) == {"shown": True, "status": 202}

    [(body, query)] = host.asked("/document")
    assert query == {"proposal": [ID]}
    assert body == {"people": []}, "the body is the stored graph and nothing else"


# ---------------------------------------------------------------------------
# A6 -- a bad id is refused before anything is read
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    [
        "../x",
        "/abs",
        chr(67) + ":x",
        "0123456789abcde",
        "0123456789abcdef0",
        "ABCDEF0123456789",
        "*",
    ],
)
def test_A6_document_status_refuses_an_id_of_the_wrong_shape(tmp_path: Path, bad: str) -> None:
    host = Host()
    tools, _, _ = _tools(tmp_path, host)
    with pytest.raises(proposals.ProposalNotFound):
        tools.document_status(bad)
    assert host.calls == []


# ---------------------------------------------------------------------------
# The states it gathers
# ---------------------------------------------------------------------------


def test_a_stored_proposal_reads_pending(tmp_path: Path) -> None:
    tools, tree, _ = _tools(
        tmp_path, Host(**{"/document/progress": {"ok": True, "progress": None}})
    )
    _store(tree, ".json")
    assert tools.document_status(ID) == {
        "proposal_id": ID,
        "state": "pending",
        "created": None,
        "attached": None,
    }


def test_the_live_entry_comes_from_the_host(tmp_path: Path) -> None:
    host = Host(**{"/document/progress": {"ok": True, "progress": "shown"}})
    tools, tree, _ = _tools(tmp_path, host)
    _store(tree, ".claimed.json")
    assert tools.document_status(ID)["state"] == "shown"
    [(_, query)] = host.asked("/document/progress")
    assert query == {"proposal": [ID]}


@pytest.mark.parametrize("host", [None, Host()], ids=["no-host", "pre-G1-host-404"])
def test_a_claim_with_no_host_or_an_old_one_reads_unknown(tmp_path: Path, host: Any) -> None:
    tools, tree, _ = _tools(tmp_path, host)
    _store(tree, ".claimed.json")
    answer = tools.document_status(ID)
    assert answer["state"] == "unknown" and answer["reason"] == "claimed-not-handled"


@pytest.mark.parametrize(
    "host",
    [None, Host(**{"/document/progress": {"ok": True, "progress": None}})],
    ids=["no-host", "host-with-no-entry"],
)
def test_a_claim_beside_a_pending_file_reads_the_claim_not_pending(
    tmp_path: Path, host: Any
) -> None:
    """PR #286 bot finding: ``claim_document`` can leave both files behind.

    It creates the claim, then unlinks the original with the failure suppressed
    -- a crash between the two, or a sharing violation on Windows. The proposal
    is claimed and ``approve_document`` refuses it, so it is not ``pending``.
    """
    tools, tree, _ = _tools(tmp_path, host)
    _store(tree, ".json")
    _store(tree, ".claimed.json")
    answer = tools.document_status(ID)
    assert answer["state"] != "pending", "a claimed proposal read as never sent"
    assert answer["state"] == "unknown" and answer["reason"] == "claimed-not-handled"


def test_nothing_at_all_is_not_found(tmp_path: Path) -> None:
    tools, _, _ = _tools(tmp_path, None)
    with pytest.raises(proposals.ProposalNotFound):
        tools.document_status(ID)


def test_a_refusal_reads_from_the_ended_record(tmp_path: Path) -> None:
    tools, tree, state = _tools(tmp_path, None)
    _store(tree, ".claimed.json")
    _ended(state, state="refused", reason="in-flight")
    assert tools.document_status(ID) == {
        "proposal_id": ID,
        "state": "refused",
        "reason": "in-flight",
        "created": None,
        "attached": None,
    }


# ---------------------------------------------------------------------------
# A7 -- the ids are privacy-checked on the same tree, or not returned
# ---------------------------------------------------------------------------


def _written(tmp_path: Path, host: Host | None) -> tuple[Any, Path]:
    tools, tree, state = _tools(tmp_path, host)
    _store(tree, ".claimed.json")
    _journal(
        tree,
        created={"people": ["I9001", "I9002"], "citations": ["C9001"]},
        attached_to_existing={"sources": ["S9001"]},
        commits=4,
    )
    _ended(
        state,
        state="written",
        journal=f"20261202T000000Z-abcd1234-{ID}-document",
        journal_completed=True,
        tree=str(tree),
    )
    return tools, tree


def test_A7_written_ids_pass_the_privacy_check_on_the_journals_tree(tmp_path: Path) -> None:
    def visible(body: dict[str, Any]) -> dict[str, Any]:
        # I9002 has since been marked private, so the host leaves it out.
        return {"ok": True, "ids": {"person": ["I9001"], "citation": ["C9001"], "source": []}}

    host = Host(**{"/document/progress": {"ok": True, "progress": None}, "/visible": visible})
    tools, tree = _written(tmp_path, host)

    answer = tools.document_status(ID)
    assert answer == {
        "proposal_id": ID,
        "state": "written",
        "created": {"people": ["I9001"], "citations": ["C9001"]},
        "attached": {},
        "journal_completed": True,
    }
    [(body, _)] = host.asked("/visible")
    assert body is not None and body["tree"] == str(tree)
    assert body["ids"] == {
        "person": ["I9001", "I9002"],
        "citation": ["C9001"],
        "source": ["S9001"],
    }
    assert "I9002" not in json.dumps(answer)
    assert str(tree) not in json.dumps(answer), "a path reached the agent"


@pytest.mark.parametrize(
    "visible",
    [None, 409, 500, {"ok": True}, {"ok": False, "ids": {}}],
    ids=["no-route", "different-tree", "error", "no-ids", "not-ok"],
)
def test_A7_no_check_means_no_ids(tmp_path: Path, visible: Any) -> None:
    routes: dict[str, Any] = {"/document/progress": {"ok": True, "progress": None}}
    routes["/visible"] = visible
    tools, _ = _written(tmp_path, Host(**routes))

    answer = tools.document_status(ID)
    assert answer["state"] == "written"
    assert answer["created"] is None and answer["attached"] is None


def test_A7_no_host_at_all_means_no_ids(tmp_path: Path) -> None:
    tools, _ = _written(tmp_path, None)
    answer = tools.document_status(ID)
    assert answer["state"] == "written"
    assert answer["created"] is None and answer["attached"] is None


# ---------------------------------------------------------------------------
# A10 -- registered, described, within budget
# ---------------------------------------------------------------------------


def test_document_status_is_registered_with_its_description(tmp_path: Path) -> None:
    import asyncio

    tools, _, _ = _tools(tmp_path, None)
    listed = asyncio.run(mcp_server.build_server(tools).list_tools())
    [tool] = [t for t in listed if t.name == "document_status"]
    assert tool.description == mcp_server.DOCUMENT_STATUS_DESCRIPTION
    assert len(mcp_server.DOCUMENT_STATUS_DESCRIPTION) <= mcp_server.DESCRIPTION_BUDGET
    assert "document_status reports it afterwards" in mcp_server.APPROVE_DOCUMENT_DESCRIPTION


# ---------------------------------------------------------------------------
# BR-3 (plan C2): ``edited`` through the same /visible gate, and ONLY when the
# write edited something, so every existing answer is unchanged.
# ---------------------------------------------------------------------------


def _edited(tmp_path: Path, host: Host | None) -> tuple[Any, Path]:
    tools, tree, state = _tools(tmp_path, host)
    _store(tree, ".claimed.json")
    _journal(
        tree,
        created={},
        attached_to_existing={},
        edited_existing={"people": ["I9001", "I9002"]},
        commits=1,
    )
    _ended(
        state,
        state="written",
        journal=f"20261202T000000Z-abcd1234-{ID}-document",
        journal_completed=True,
        tree=str(tree),
    )
    return tools, tree


def test_br3_edited_passes_the_privacy_check(tmp_path: Path) -> None:
    def visible(body: dict[str, Any]) -> dict[str, Any]:
        # I9002 has since been marked private, so the host leaves it out.
        return {"ok": True, "ids": {"person": ["I9001"]}}

    host = Host(**{"/document/progress": {"ok": True, "progress": None}, "/visible": visible})
    tools, _ = _edited(tmp_path, host)

    answer = tools.document_status(ID)
    assert answer["state"] == "written"
    assert answer["edited"] == {"people": ["I9001"]}
    assert "I9002" not in json.dumps(answer)


def test_br3_no_check_means_no_edited_ids(tmp_path: Path) -> None:
    tools, _ = _edited(tmp_path, None)
    answer = tools.document_status(ID)
    assert answer["state"] == "written" and answer["edited"] is None


def test_br3_a_proposal_without_edits_carries_no_edited_key(tmp_path: Path) -> None:
    def visible(body: dict[str, Any]) -> dict[str, Any]:
        return {"ok": True, "ids": {"person": ["I9001"], "citation": ["C9001"]}}

    host = Host(**{"/document/progress": {"ok": True, "progress": None}, "/visible": visible})
    tools, _ = _written(tmp_path, host)
    assert "edited" not in tools.document_status(ID)


def test_br3_a_state_that_is_not_a_write_carries_no_edited_key(tmp_path: Path) -> None:
    tools, tree, state = _tools(tmp_path, None)
    _store(tree, ".claimed.json")
    _ended(state, state="refused", reason="stale")
    assert "edited" not in tools.document_status(ID)


def test_r1_the_STALE_reason_reads_back_through_document_status(tmp_path: Path) -> None:
    """/code-review r1: the declared constant round-trips, with its detail."""
    tools, tree, state = _tools(tmp_path, None)
    _store(tree, ".claimed.json")
    _ended(state, state="refused", reason=outcomes.STALE, detail="edit 'x1' (given on I0001)")
    answer = tools.document_status(ID)
    assert answer["state"] == "refused" and answer["reason"] == "stale" == outcomes.STALE
    assert answer["detail"] == "edit 'x1' (given on I0001)"


# ---------------------------------------------------------------------------
# Plan G4 (OQ-6, the owner's ruling): ``deleted`` lists the journal's IDs
# UNCHECKED, and only when the write deleted something.
# ---------------------------------------------------------------------------


def _deleted(tmp_path: Path, host: Host | None) -> tuple[Any, Path]:
    tools, tree, state = _tools(tmp_path, host)
    _store(tree, ".claimed.json")
    _journal(
        tree,
        created={},
        attached_to_existing={},
        edited_existing={"people": ["I9001"]},
        deleted_existing={"events": ["E9001"]},
        commits=2,
    )
    _ended(
        state,
        state="written",
        journal=f"20261202T000000Z-abcd1234-{ID}-document",
        journal_completed=True,
        tree=str(tree),
    )
    return tools, tree


def test_g4_deleted_is_listed_unchecked(tmp_path: Path) -> None:
    """``/visible`` drops an ID the tree no longer holds, which is every deleted one."""

    def visible(body: dict[str, Any]) -> dict[str, Any]:
        return {"ok": True, "ids": {"person": ["I9001"]}}

    host = Host(**{"/document/progress": {"ok": True, "progress": None}, "/visible": visible})
    tools, _ = _deleted(tmp_path, host)
    answer = tools.document_status(ID)
    assert answer["state"] == "written"
    assert answer["deleted"] == {"events": ["E9001"]}
    assert answer["edited"] == {"people": ["I9001"]}


def test_g4_deleted_is_listed_even_with_no_check(tmp_path: Path) -> None:
    tools, _ = _deleted(tmp_path, None)
    assert tools.document_status(ID)["deleted"] == {"events": ["E9001"]}


def test_g4_a_proposal_without_a_delete_carries_no_deleted_key(tmp_path: Path) -> None:
    tools, _ = _edited(tmp_path, None)
    assert "deleted" not in tools.document_status(ID)


def test_g4_a_state_that_is_not_a_write_carries_no_deleted_key(tmp_path: Path) -> None:
    tools, tree, state = _tools(tmp_path, None)
    _store(tree, ".claimed.json")
    _ended(state, state="refused", reason="stale")
    assert "deleted" not in tools.document_status(ID)


# ---------------------------------------------------------------------------
# G4 PR 3 (OQ-C, the ruling extended): ``deleted.citations`` unchecked;
# ``edited.places`` through ``/visible`` like every other edited kind.
# ---------------------------------------------------------------------------


def _merged(tmp_path: Path, host: Host | None) -> Any:
    tools, tree, state = _tools(tmp_path, host)
    _store(tree, ".claimed.json")
    _journal(
        tree,
        created={},
        attached_to_existing={"families": ["F9001"], "citations": ["C9001"]},
        edited_existing={"families": ["F9001"], "places": ["P9001"]},
        deleted_existing={"citations": ["C9002"]},
        commits=3,
    )
    _ended(
        state,
        state="written",
        journal=f"20261205T000000Z-abcd1234-{ID}-document",
        journal_completed=True,
        tree=str(tree),
    )
    return tools


def test_pr3_deleted_citations_are_listed_unchecked_and_edited_places_are_checked(
    tmp_path: Path,
) -> None:
    asked: list[dict[str, Any]] = []

    def visible(body: dict[str, Any]) -> dict[str, Any]:
        asked.append(body["ids"])
        return {"ok": True, "ids": {"family": ["F9001"], "citation": ["C9001"]}}

    host = Host(**{"/document/progress": {"ok": True, "progress": None}, "/visible": visible})
    answer = _merged(tmp_path, host).document_status(ID)
    assert answer["state"] == "written"
    assert answer["deleted"] == {"citations": ["C9002"]}
    # ⛔ P9001 went through /visible and the open tree did not answer it: dropped.
    assert answer["edited"] == {"families": ["F9001"]}
    assert any("P9001" in (ids.get("place") or []) for ids in asked)
    assert all("C9002" not in (ids.get("citation") or []) for ids in asked)


def test_pr3_deleted_citations_are_listed_even_with_no_check(tmp_path: Path) -> None:
    assert _merged(tmp_path, None).document_status(ID)["deleted"] == {"citations": ["C9002"]}


# ---------------------------------------------------------------------------
# M7 PR A: an ``add_parent`` edits a family and a person; both kinds go through
# ``/visible`` like every other edited kind, and nothing is deleted.
# ---------------------------------------------------------------------------


def test_m7a_an_added_parent_reports_the_family_and_the_person_checked(
    tmp_path: Path,
) -> None:
    tools, tree, state = _tools(
        tmp_path,
        Host(
            **{
                "/document/progress": {"ok": True, "progress": None},
                # The person has since been marked private: the host leaves them out.
                "/visible": lambda body: {"ok": True, "ids": {"family": ["F9001"]}},
            }
        ),
    )
    _store(tree, ".claimed.json")
    _journal(
        tree,
        created={},
        attached_to_existing={},
        edited_existing={"people": ["I9002"], "families": ["F9001"]},
        commits=2,
    )
    _ended(
        state,
        state="written",
        journal=f"20261205T000000Z-abcd1234-{ID}-document",
        journal_completed=True,
        tree=str(tree),
    )
    answer = tools.document_status(ID)
    assert answer["state"] == "written"
    assert answer["edited"] == {"families": ["F9001"]}
    assert "I9002" not in json.dumps(answer)
    assert "deleted" not in answer


# ---------------------------------------------------------------------------
# M9: ``created.media`` goes through ``/visible`` like every other created kind;
# without ``media`` in ``COLLECTION_KINDS`` every ID in the answer is blanked.
# ---------------------------------------------------------------------------


def test_m9_created_media_is_reported_through_the_privacy_check(tmp_path: Path) -> None:
    tools, tree, state = _tools(
        tmp_path,
        Host(
            **{
                "/document/progress": {"ok": True, "progress": None},
                # O9002 has since been marked private: the host leaves it out.
                "/visible": lambda body: {"ok": True, "ids": {"media": ["O9001"]}},
            }
        ),
    )
    _store(tree, ".claimed.json")
    _journal(tree, created={"media": ["O9001", "O9002"]}, attached_to_existing={}, commits=3)
    _ended(
        state,
        state="written",
        journal=f"20261205T000000Z-abcd1234-{ID}-document",
        journal_completed=True,
        tree=str(tree),
    )
    answer = tools.document_status(ID)
    assert answer["state"] == "written"
    assert answer["created"] == {"media": ["O9001"]}
    assert "O9002" not in json.dumps(answer)
    assert outcomes.COLLECTION_KINDS["media"] == "media"
