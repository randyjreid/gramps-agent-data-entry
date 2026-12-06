"""M9: ``propose_media`` at the MCP layer (M1's routing rows, R2, binding Y1, end to end).

⭐ **End to end where it matters**: the tool posts to the REAL loopback host's
``/resolve`` over a fake tree and a fake disk, the server binds each entry to the
base path's digest and stores the graph, and the approval half takes the stored
graph through the bound parse, the re-resolve and the real writer. The stale
case is the demo's last step: a file changed between propose and approve,
refused, nothing written.

⚠️ Every name, ID and path is invented.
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
from gramps_live_api.host import accessor, document, media  # noqa: E402
from gramps_live_api_mcp import server as mcp_server  # noqa: E402
from tests.fixtures.edits import DbState, Log, writer_module  # noqa: E402
from tests.fixtures.host import FakeDbState  # noqa: E402
from tests.fixtures.media import (  # noqa: E402
    JPEG,
    PDF,
    FakeDisk,
    Holder,
    MediaTree,
    install_media_gramps,
    nt_base,
    sha256_of,
)
from tests.unit.test_propose_edit import _environment, _stored  # noqa: E402
from tests.unit.test_propose_edit import _propose_live as _propose_edit_live  # noqa: E402

WRITER = writer_module("a_writer_for_propose_media")
MARKER = "Marker-Folder-7Q"
OTHER_TOOLS = [
    "propose_document",
    "propose_edit",
    "propose_links",
    "propose_citation_edits",
    "propose_family_edits",
]


def entry(**overrides: Any) -> dict[str, Any]:
    one: dict[str, Any] = dict(id="m1", path="Sub/a.jpg", sha256=sha256_of(JPEG), attach_to=["c1"])
    one.update(overrides)
    return one


def graph(*entries: dict[str, Any]) -> dict[str, Any]:
    return dict(citations=[dict(id="c1", gramps_id="C9001")], media=list(entries) or [entry()])


def world() -> tuple[MediaTree, FakeDisk]:
    disk = FakeDisk()
    disk.file("Sub", "a.jpg", data=JPEG)
    disk.file("Sub", "b.pdf", data=PDF)
    disk.file(MARKER, "c.jpg", data=b"invented c")
    return MediaTree(Holder("H_C1", "C9001", "citation"), mediapath=nt_base()), disk


@pytest.fixture
def disk_of(monkeypatch: pytest.MonkeyPatch) -> Any:
    def use(disk: FakeDisk) -> None:
        monkeypatch.setattr(
            accessor, "_media_environment", lambda: (disk.file_system(), "nt", None)
        )

    return use


def _propose_live(tmp_path: Path, database: Any, body: dict[str, Any]) -> tuple[Any, Path]:
    """``propose_media`` against the REAL host: ``test_propose_edit``'s driver."""
    original = mcp_server.Tools.propose_edit
    mcp_server.Tools.propose_edit = mcp_server.Tools.propose_media  # type: ignore[method-assign]
    try:
        return _propose_edit_live(tmp_path, database, body)
    finally:
        mcp_server.Tools.propose_edit = original  # type: ignore[method-assign]


def _approve(database: MediaTree, path: Path, proposal_id: str) -> tuple[Any, document.Resolution]:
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
# The surface and R2
# ---------------------------------------------------------------------------


def test_propose_media_is_in_the_surface() -> None:
    assert "propose_media" in mcp_server.TOOL_NAMES


def test_r2_the_description_fits_and_names_every_key_and_target_kind() -> None:
    text = mcp_server.PROPOSE_MEDIA_DESCRIPTION
    assert len(text) <= mcp_server.DESCRIPTION_BUDGET
    assert text.isascii() and chr(0x2014) not in text
    assert "--" not in text.replace("---", "")
    for key in sorted(document.MEDIA_KEYS):
        assert f'"{key}"' in text, key
    for kind in ("citation", "events", "people"):
        assert kind in text, kind
    for tool in ("propose_edit", "propose_links", "propose_citation_edits", "approve_document"):
        assert tool in text


def test_364_the_description_says_a_count_of_0_passes_where_the_drive_has_no_hard_links() -> None:
    text = " ".join(mcp_server.PROPOSE_MEDIA_DESCRIPTION.split())
    assert "a drive that cannot say" not in text
    assert "unless on Windows its drive says it cannot hold hard links" in text


def test_r2_the_getting_started_prompt_names_propose_media() -> None:
    assert 'propose_media takes "media"' in mcp_server.GETTING_STARTED


def test_r2_read_record_says_what_a_media_read_answers() -> None:
    text = mcp_server.READ_RECORD_DESCRIPTION
    assert len(text) <= mcp_server.DESCRIPTION_BUDGET and text.isascii()
    for word in ("referrers", "checksum_md5", "absolute true", "citation, note or media"):
        assert word in text, word


# ---------------------------------------------------------------------------
# M1: routing, by name, storing nothing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("tool", OTHER_TOOLS)
def test_m1_every_other_tool_refuses_media_naming_propose_media(tmp_path: Path, tool: str) -> None:
    """NC6's target, for ``propose_document``."""
    environ, tree, _ = _environment(tmp_path)
    tools = mcp_server.Tools(environ, session="sess0001")
    with pytest.raises(mcp_server.ToolRefusal) as refused:
        getattr(tools, tool)(graph())
    assert str(refused.value) == (
        f"{tool} does not take 'media': linking files already on this computer goes "
        "through propose_media. Nothing was stored."
    )
    assert _stored(tree) == []


def test_m1_propose_media_refuses_edits_naming_the_edit_tools(tmp_path: Path) -> None:
    environ, tree, _ = _environment(tmp_path)
    tools = mcp_server.Tools(environ, session="sess0001")
    with pytest.raises(mcp_server.ToolRefusal) as refused:
        tools.propose_media(
            dict(graph(), edits=[dict(id="x1", gramps_id="I9001", field="given", was="A", now="B")])
        )
    message = str(refused.value)
    for tool in ("propose_edit", "propose_links", "propose_citation_edits", "propose_family_edits"):
        assert tool in message
    assert _stored(tree) == []


def test_m1_an_agent_supplied_matched_is_refused(tmp_path: Path) -> None:
    environ, tree, _ = _environment(tmp_path)
    tools = mcp_server.Tools(environ, session="sess0001")
    with pytest.raises(document.GraphInvalid, match="only the server sets"):
        tools.propose_media(graph(entry(matched="ab" * 32)))
    assert _stored(tree) == []


def test_an_answer_without_a_verdict_for_an_entry_refuses_it() -> None:
    parsed = document.parse(graph(entry(), entry(id="m2", path="b.pdf", sha256="cd" * 32)))
    problems, matched = mcp_server._media_verdicts(parsed, [dict(id="m1", matched="ef" * 32)])
    assert matched == {"m1": "ef" * 32}
    assert problems == [("m2", mcp_server.MEDIA_NOT_CHECKED)]
    assert mcp_server.MEDIA_NOT_CHECKED == media.NOT_CHECKED
    problems, matched = mcp_server._media_verdicts(parsed, None)
    assert matched == {} and [p[0] for p in problems] == ["m1", "m2"]


# ---------------------------------------------------------------------------
# Y1: the server binds the base, the store holds it, the approval checks it
# ---------------------------------------------------------------------------


def test_y1_a_proposal_is_stored_bound_to_the_base_and_answers_a_preview(
    tmp_path: Path, disk_of: Any
) -> None:
    tree, disk = world()
    disk_of(disk)
    answer, root = _propose_live(
        tmp_path, tree, graph(entry(), entry(id="m2", path="Sub/b.pdf", sha256=sha256_of(PDF)))
    )
    assert isinstance(answer, dict), answer
    assert answer["summary"] == "0 people, 1 citations, 2 media"
    assert answer["preview"].startswith("LINKING FILES (nothing is copied")
    (stored,) = _stored(root)
    record = json.loads(stored.read_text(encoding="utf-8"))
    base = media.resolve_base(nt_base(), "nt")
    assert [one["matched"] for one in record["graph"]["media"]] == [base.digest] * 2
    assert "invented-archive" not in json.dumps(answer).lower()


def test_y1_m3_a_digest_mismatch_at_the_proposal_is_refused_and_nothing_stored(
    tmp_path: Path, disk_of: Any
) -> None:
    tree, disk = world()
    disk_of(disk)
    answer, root = _propose_live(
        tmp_path, tree, graph(entry(path=MARKER + "/c.jpg", sha256="ab" * 32))
    )
    assert isinstance(answer, mcp_server.ToolRefusal)
    assert str(answer) == (
        f"media 'm1': the file's SHA-256 is {sha256_of(b'invented c')}, the proposal says "
        + "ab" * 32
        + ". Nothing was stored."
    )
    assert _stored(root) == []


def test_y1_end_to_end_the_stored_graph_is_approved_and_written(
    tmp_path: Path, disk_of: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    tree, disk = world()
    disk_of(disk)
    answer, root = _propose_live(tmp_path, tree, graph())
    assert isinstance(answer, dict), answer
    (stored,) = _stored(root)
    parsed, resolution = _approve(tree, stored, str(answer["proposal_id"]))
    assert resolution.refusal() is None
    assert "Sub/a.jpg" in document.preview(parsed, resolution)
    log = Log()
    install_media_gramps(monkeypatch, log)
    monkeypatch.setattr(WRITER, "_media_files", disk.writer_files)
    monkeypatch.setattr(WRITER, "_media_flavour", lambda: "nt")
    result = WRITER.write(DbState(tree), parsed.as_dict(), media_refused=None)
    assert result["created"]["media"] == ["O0900"]
    assert [ref.ref for ref in tree.holders["H_C1"].media_list] == ["H_O900"]


def test_y1_m3_a_file_changed_after_proposing_is_refused_at_approval(
    tmp_path: Path, disk_of: Any
) -> None:
    """The demo's stale case: nothing is written."""
    tree, disk = world()
    disk_of(disk)
    answer, root = _propose_live(tmp_path, tree, graph())
    assert isinstance(answer, dict), answer
    disk.file("Sub", "a.jpg", data=JPEG + b"edited by hand")
    (stored,) = _stored(root)
    _parsed, resolution = _approve(tree, stored, str(answer["proposal_id"]))
    refusal = resolution.refusal()
    assert refusal is not None and "the file changed after it was proposed" in refusal
    assert refusal.endswith("Nothing was written.")


def test_y1_a_base_changed_after_proposing_is_refused_at_approval(
    tmp_path: Path, disk_of: Any
) -> None:
    tree, disk = world()
    disk_of(disk)
    answer, root = _propose_live(tmp_path, tree, graph())
    assert isinstance(answer, dict), answer
    tree.mediapath = nt_base() + "\\Sub"
    (stored,) = _stored(root)
    _parsed, resolution = _approve(tree, stored, str(answer["proposal_id"]))
    assert resolution.refusal() == f"media 'm1': {media.BASE_CHANGED}. Nothing was written."


def test_pending_documents_lists_a_stored_media_proposal(tmp_path: Path, disk_of: Any) -> None:
    tree, disk = world()
    disk_of(disk)
    answer, root = _propose_live(tmp_path, tree, graph())
    assert isinstance(answer, dict), answer
    (stored,) = _stored(root)
    entry_shown = mcp_server.Tools._pending_entry(str(stored), str(answer["proposal_id"]))
    assert entry_shown["summary"] == answer["summary"]
    assert entry_shown["preview"] == answer["preview"]
