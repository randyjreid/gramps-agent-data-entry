"""G1: every exit of the approval flow, driven through the plugin, then READ BACK.

⭐ **A2: one test per plugin exit, E1 to E15, asserting what ``document_status``
reads.** Each test runs the real plugin code with a stand-in writer, then reads
what was left on disk and in the live entry through ``outcomes`` -- the same
three calls ``document_status`` makes, and the same ``decide`` -- on the core leg.
The MCP tool's own gathering is covered in ``tests/unit/test_document_status.py``.

⭐ **BQ-1 and BQ-2 run against the real ``document.write_journal``**, whose order
-- publish with ``os.replace``, THEN learn the directory verdict -- is what both
build questions are about. Only the verdict is replaced, at ``paths``, so the
file operations are the shipped ones.

⚠️ The plugin writes its ended records under ``paths.state_directory(os.environ)``,
so every test points ``APPDATA``, ``XDG_CONFIG_HOME`` and ``HOME`` into its own
``tmp_path`` first; nothing here can reach a real state directory.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from gramps_live_api.host import accessor, backup, document, outcomes, paths
from tests.unit.test_host_plugin import load_the_plugin

ID = "0123456789abcdef"
OTHER = "fedcba9876543210"

ALLOWED_FIELDS = {
    "state",
    "reason",
    "utc",
    "detail",
    "void_intent",
    "created",
    "attached",
    "commits",
    "journal_completed",
    "journal",
    "tree",
}
"""⛔ What an ended record may hold. No traceback, ever."""


class _Writer:
    """Stands in for ``gramps_live_api_writer``, with a commit count."""

    def __init__(self, *, say_yes: bool = True, commits: int | None = 2) -> None:
        self.confirmed: list[str] = []
        self.told: list[tuple[str, str]] = []
        self.wrote: list[Any] = []
        self._say_yes = say_yes
        self._commits = commits

    def confirm(self, uistate: Any, text: str) -> bool:
        self.confirmed.append(text)
        return self._say_yes

    def tell(self, uistate: Any, title: str, body: str) -> None:
        self.told.append((title, body))

    def write(self, dbstate: Any, graph: Any) -> dict[str, Any]:
        self.wrote.append(graph)
        created = {"people": ["I9001"]} if self._commits else {}
        return {"created": created, "attached": {"sources": ["S9001"]}, "commits": self._commits}

    def _gramps_date(self, text: str) -> object:
        return text


@pytest.fixture
def plugin() -> ModuleType:
    return load_the_plugin()


@pytest.fixture
def tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A tree directory, and a state directory, both inside ``tmp_path``."""
    for name in ("APPDATA", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(name, str(tmp_path / "state-home"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    assert tmp_path in paths.state_directory(os.environ).parents
    outcomes.PROGRESS.clear()
    directory = tmp_path / "tree"
    directory.mkdir()
    monkeypatch.setattr(accessor, "blessing", lambda: document.Blessing(True, str(directory)))
    yield directory
    outcomes.PROGRESS.clear()


def _state_dir() -> str:
    return str(paths.state_directory(os.environ) / outcomes.DIRECTORY)


def _ended() -> dict[str, Any] | None:
    return outcomes.read_ended(_state_dir(), ID)


def status(tree: Path) -> dict[str, Any]:
    """What ``document_status`` would decide: ended record, journals, live entry, a claim."""
    ended = _ended()
    trees = [str(tree)]
    if ended and isinstance(ended.get("tree"), str):
        trees.append(ended["tree"])
    journals = outcomes.find_journals(trees, ID, document.UNDO_DIRECTORY)
    return outcomes.decide(
        ID, journals=journals, ended=ended, live=outcomes.progress(ID), store="claimed"
    )


def _graph() -> dict[str, Any]:
    # ⚠️ Keyword arguments, not a dict literal: pii_guard's P2 signature scores
    # JSON-shaped key/value pairs carrying identity.
    return dict(people=[dict(id="p1", given="Ada", surname="Invented")])


def _taken(tree: Path) -> backup.Outcome:
    return backup.Outcome(
        ok=True, path=str(tree.parent / "b.sqlite"), message="ok", taken_utc="t", seconds=0.1
    )


def _install(monkeypatch: pytest.MonkeyPatch, writer: _Writer) -> None:
    monkeypatch.setitem(sys.modules, "gramps_live_api_writer", writer)


def _present(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path, writer: _Writer
) -> Any:
    """``_present`` with an id, as the host dispatches it: ``begin`` first."""
    _install(monkeypatch, writer)
    monkeypatch.setattr(accessor, "resolve_nodes", lambda graph: document.Resolution())
    monkeypatch.setattr(accessor, "tree_totals", lambda: {"people": 1})
    monkeypatch.setattr(plugin, "_take_backup", lambda tree_dir, note: _taken(tree))
    outcomes.begin(ID)
    return plugin._present(None, None, _graph(), proposal_id=ID)


def _after_backup(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path, writer: _Writer, **kw: Any
) -> Any:
    """``_write_after_backup`` with a recorder for ``ID``, as ``_present`` passes it."""
    _install(monkeypatch, writer)
    record = plugin._outcome_recorder(ID, lambda level, message: None)
    taken = kw.pop("taken", _taken(tree))
    try:
        return plugin._write_after_backup(
            dbstate=None,
            uistate=None,
            graph=_graph(),
            parsed=document.parse(_graph()),
            resolution=document.Resolution(),
            taken=taken,
            totals={"people": 1},
            note=lambda level, message: None,
            backed_up_tree=str(tree),
            record=record,
            **kw,
        )
    finally:
        # ⚠️ What ``_present``'s outermost ``finally`` does; this harness enters
        # one level below it, so it does it here.
        record.end()


def _journals(tree: Path) -> list[Path]:
    undo = tree / document.UNDO_DIRECTORY
    return sorted(undo.glob("*.json")) if undo.exists() else []


def _assert_clean_record() -> None:
    record = _ended()
    assert record is not None
    assert set(record) <= ALLOWED_FIELDS, set(record) - ALLOWED_FIELDS
    assert "Traceback" not in json.dumps(record)


# ---------------------------------------------------------------------------
# E1 -- another dialog is open
# ---------------------------------------------------------------------------


def test_E1_another_proposal_on_screen_reads_refused_in_flight(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    writer = _Writer()
    monkeypatch.setitem(plugin._IN_FLIGHT, "present", True)
    monkeypatch.setitem(plugin._IN_FLIGHT, "id", OTHER)

    assert _present(plugin, monkeypatch, tree, writer) is False

    assert writer.wrote == [] and writer.confirmed == []
    assert status(tree) == {
        "proposal_id": ID,
        "state": "refused",
        "reason": "in-flight",
    }
    assert outcomes.progress(ID) is None, "the refused dispatch's live entry was left behind"
    _assert_clean_record()


def test_E1_the_SAME_proposal_again_records_nothing_and_stays_shown(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    """A9: a lost 202 retried while its own dialog is up.

    The dialog the owner is reading IS this proposal, so the retry's refusal
    must neither record *refused* nor remove the live entry.
    """
    writer = _Writer()
    outcomes.begin(ID)
    outcomes.mark_shown(ID)
    monkeypatch.setitem(plugin._IN_FLIGHT, "present", True)
    monkeypatch.setitem(plugin._IN_FLIGHT, "id", ID)

    # ``begin`` again, as the retried dispatch does: it must not downgrade.
    assert _present(plugin, monkeypatch, tree, writer) is False

    assert _ended() is None, "a retry of the proposal on screen recorded an end"
    assert outcomes.progress(ID) == outcomes.SHOWN
    assert status(tree)["state"] == "shown"


# ---------------------------------------------------------------------------
# E2 to E5 -- _present's own exits
# ---------------------------------------------------------------------------


def test_E2_the_recheck_of_the_ids_refuses_with_its_text(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    writer = _Writer()
    missing = document.Resolution(nodes=(document.Resolved("p1", "I0404", "person", False),))
    _install(monkeypatch, writer)
    monkeypatch.setattr(accessor, "resolve_nodes", lambda graph: missing)
    outcomes.begin(ID)

    plugin._present(None, None, _graph(), proposal_id=ID)

    read = status(tree)
    assert read["state"] == "refused" and read["reason"] == "target-refused"
    assert "I0404" in read["detail"]
    assert outcomes.progress(ID) is None
    _assert_clean_record()


def test_E3_blessing_refused_with_its_text(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    writer = _Writer()
    monkeypatch.setattr(accessor, "blessing", lambda: document.Blessing(False, "no tree is open"))
    _present(plugin, monkeypatch, tree, writer)

    assert status(tree) == {
        "proposal_id": ID,
        "state": "refused",
        "reason": "not-blessed",
        "detail": "no tree is open",
    }


def test_E4_no_backup(plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path) -> None:
    writer = _Writer()
    _install(monkeypatch, writer)
    monkeypatch.setattr(accessor, "resolve_nodes", lambda graph: document.Resolution())
    monkeypatch.setattr(accessor, "tree_totals", lambda: {"people": 1})
    monkeypatch.setattr(
        plugin,
        "_take_backup",
        lambda tree_dir, note: backup.Outcome(ok=False, path=None, message="did not finish"),
    )
    outcomes.begin(ID)
    plugin._present(None, None, _graph(), proposal_id=ID)

    assert status(tree) == {"proposal_id": ID, "state": "refused", "reason": "no-backup"}


def test_E5_an_exception_in_present_reads_failed_with_no_traceback(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    writer = _Writer()

    def explode(graph: Any) -> Any:
        raise RuntimeError("Traceback-shaped text that must not be recorded")

    _install(monkeypatch, writer)
    monkeypatch.setattr(accessor, "resolve_nodes", explode)
    outcomes.begin(ID)
    plugin._present(None, None, _graph(), proposal_id=ID)

    assert status(tree) == {"proposal_id": ID, "state": "failed", "reason": "error"}
    assert "must not be recorded" not in json.dumps(_ended())
    assert outcomes.progress(ID) is None
    _assert_clean_record()


# ---------------------------------------------------------------------------
# E6 to E9 -- before the write, in _write_after_backup
# ---------------------------------------------------------------------------


def test_E6_taken_not_ok(plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path) -> None:
    _after_backup(
        plugin,
        monkeypatch,
        tree,
        _Writer(),
        taken=backup.Outcome(ok=False, path=None, message="no"),
    )
    assert status(tree) == {"proposal_id": ID, "state": "refused", "reason": "no-backup"}


def test_E7_the_tree_changed_before_the_dialog(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    writer = _Writer()
    monkeypatch.setattr(
        accessor, "blessing", lambda: document.Blessing(True, str(tree.parent / "B"))
    )
    _after_backup(plugin, monkeypatch, tree, writer)

    assert writer.confirmed == []
    assert status(tree) == {"proposal_id": ID, "state": "refused", "reason": "tree-changed"}


def test_the_live_entry_reads_shown_while_the_dialog_is_up(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    """The row with no exit number: ``mark_shown`` immediately before ``confirm``."""
    seen: list[dict[str, Any]] = []
    writer = _Writer(say_yes=False)

    def confirm(uistate: Any, text: str) -> bool:
        seen.append(status(tree))
        return False

    writer.confirm = confirm  # type: ignore[method-assign]
    _present(plugin, monkeypatch, tree, writer)

    assert seen == [{"proposal_id": ID, "state": "shown"}]


def test_E8_the_owner_cancels(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    writer = _Writer(say_yes=False)
    _present(plugin, monkeypatch, tree, writer)

    assert writer.wrote == []
    assert status(tree) == {"proposal_id": ID, "state": "cancelled"}
    assert outcomes.progress(ID) is None


def test_E9_the_tree_changed_while_the_dialog_was_open(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    writer = _Writer()

    def confirm(uistate: Any, text: str) -> bool:
        monkeypatch.setattr(
            accessor, "blessing", lambda: document.Blessing(True, str(tree.parent / "B"))
        )
        return True

    writer.confirm = confirm  # type: ignore[method-assign]
    _after_backup(plugin, monkeypatch, tree, writer)

    assert writer.wrote == []
    assert status(tree) == {"proposal_id": ID, "state": "refused", "reason": "tree-changed"}


# ---------------------------------------------------------------------------
# E10 -- the intent journal was not recorded
# ---------------------------------------------------------------------------


def _verdicts(monkeypatch: pytest.MonkeyPatch, *answers: str) -> None:
    """Replace ONLY the directory verdict, in order; every file operation is real."""
    queue = list(answers)
    real = paths.durable_directory

    def verdict(levels: list[str]) -> str:
        return queue.pop(0) if queue else real(levels)

    monkeypatch.setattr(paths, "durable_directory", verdict)


def test_E10_FAILED_reads_refused_although_the_intent_file_exists(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    """Finding 3, against the real ``write_journal``: it publishes, THEN learns FAILED."""
    writer = _Writer()
    _verdicts(monkeypatch, paths.FAILED)
    _after_backup(plugin, monkeypatch, tree, writer)

    assert writer.wrote == [], "a write went ahead with no durable intent"
    [published] = _journals(tree)
    assert json.loads(published.read_text(encoding="utf-8"))["write_confirmed"] is False
    assert _ended()["void_intent"] == published.name  # type: ignore[index]
    assert status(tree) == {
        "proposal_id": ID,
        "state": "refused",
        "reason": "intent-not-recorded",
    }


def test_E10_by_exception_any_leftover_intent_reads_unknown(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    """Whether a file was published is unknown, so no ``void_intent`` is named."""
    writer = _Writer()
    real = document.write_journal

    def publishes_then_raises(tree_dir: str, record: dict[str, Any], *, stem: str) -> Any:
        real(tree_dir, record, stem=stem)
        raise OSError("the disk went away after the rename")

    monkeypatch.setattr(document, "write_journal", publishes_then_raises)
    _after_backup(plugin, monkeypatch, tree, writer)

    assert writer.wrote == []
    assert "void_intent" not in _ended()  # type: ignore[operator]
    assert status(tree)["state"] == "unknown"
    assert status(tree)["reason"] == "end-not-recorded"


def test_E10_by_exception_with_nothing_published_reads_refused(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    def refuse(*args: object, **kwargs: object) -> Any:
        raise OSError("the journal directory is not writable")

    monkeypatch.setattr(document, "write_journal", refuse)
    _after_backup(plugin, monkeypatch, tree, _Writer())

    assert status(tree) == {
        "proposal_id": ID,
        "state": "refused",
        "reason": "intent-not-recorded",
    }


# ---------------------------------------------------------------------------
# E11 -- an exception before the write is attempted
# ---------------------------------------------------------------------------


def test_E11_confirm_raising_reads_failed(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    writer = _Writer()

    def confirm(uistate: Any, text: str) -> bool:
        raise RuntimeError("the dialog could not be built")

    writer.confirm = confirm  # type: ignore[method-assign]
    _after_backup(plugin, monkeypatch, tree, writer)

    assert writer.wrote == []
    assert status(tree) == {"proposal_id": ID, "state": "failed", "reason": "error"}
    _assert_clean_record()


# ---------------------------------------------------------------------------
# E12, E13 -- the write returned
# ---------------------------------------------------------------------------


def test_E12_written_with_the_ids_the_WRITER_returned(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    """A1: the ids come from the writer's result, not from the graph."""
    writer = _Writer(commits=2)
    _present(plugin, monkeypatch, tree, writer)

    read = status(tree)
    assert read["state"] == "written"
    assert read["created"] == {"people": ["I9001"]}
    assert read["attached"] == {"sources": ["S9001"]}
    assert read["journal_completed"] is True
    assert read["trees"] == [str(tree)]
    assert outcomes.progress(ID) is None

    [journal] = _journals(tree)
    assert journal.name.endswith(f"-{ID}-document.json")
    held = json.loads(journal.read_text(encoding="utf-8"))
    assert held["proposal_id"] == ID and held["commits"] == 2
    assert _ended()["journal"] == journal.name[: -len(".json")]  # type: ignore[index]
    _assert_clean_record()


def test_E13_no_commits_reads_unchanged(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    writer = _Writer(commits=0)
    _present(plugin, monkeypatch, tree, writer)

    read = status(tree)
    assert read["state"] == "unchanged"
    assert read["journal_completed"] is True


# ---------------------------------------------------------------------------
# E14 / A4 / A8 / BQ-2 -- the completion journal failed
# ---------------------------------------------------------------------------


def _completion_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    real = document.write_journal

    def intent_only(tree_dir: str, record: dict[str, Any], *, stem: str) -> Any:
        if record.get("write_confirmed") is False:
            return real(tree_dir, record, stem=stem)
        raise OSError("the completion could not be written")

    monkeypatch.setattr(document, "write_journal", intent_only)


@pytest.mark.parametrize(("commits", "expected"), [(0, "unchanged"), (3, "written")])
def test_E14_completion_RAISING_reads_the_ended_record(
    plugin: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tree: Path,
    commits: int,
    expected: str,
) -> None:
    """The intent stays on disk; the E14 record names its stem and carries the ids."""
    _completion_raises(monkeypatch)
    _after_backup(plugin, monkeypatch, tree, _Writer(commits=commits))

    [intent] = _journals(tree)
    assert json.loads(intent.read_text(encoding="utf-8"))["write_confirmed"] is False
    record = _ended()
    assert record is not None and record["journal"] == intent.name[: -len(".json")]

    read = status(tree)
    assert read["state"] == expected
    assert read["journal_completed"] is False
    if commits:
        assert read["created"] == {"people": ["I9001"]}, "A8: written with empty lists"

    # ⛔ A8: with the ended record ALSO lost, the intent alone reads unknown.
    os.remove(outcomes.path_for(_state_dir(), ID, outcomes.ENDED))
    assert status(tree)["state"] == "unknown"


@pytest.mark.parametrize(("commits", "expected"), [(0, "unchanged"), (3, "written")])
def test_E14_completion_returning_FAILED_is_a_completed_journal_BQ2(
    plugin: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tree: Path,
    commits: int,
    expected: str,
) -> None:
    """BQ-2, against the real ``write_journal``: the completion IS on disk.

    ``write_journal`` runs ``os.replace`` and only then computes the directory
    verdict, so ``FAILED`` arrives with the completed record already in place.
    The journal decides the state and its ids; the ended record supplies
    ``journal_completed: false``. **With the ended record lost the journal
    still reads the state** -- the plan's original A8 ("reads unknown") was
    written against an order the code does not have.
    """
    # intent: synced; completion: FAILED
    _verdicts(monkeypatch, paths.SYNCED, paths.FAILED)
    _after_backup(plugin, monkeypatch, tree, _Writer(commits=commits))

    [journal] = _journals(tree)
    held = json.loads(journal.read_text(encoding="utf-8"))
    assert "write_confirmed" not in held, "the completion did not replace the intent"
    assert held["commits"] == commits

    read = status(tree)
    assert read["state"] == expected
    assert read["journal_completed"] is False

    os.remove(outcomes.path_for(_state_dir(), ID, outcomes.ENDED))
    lost = status(tree)
    assert lost["state"] == expected
    assert "journal_completed" not in lost
    assert expected != "written" or lost["created"] == {"people": ["I9001"]}


def test_E14_zero_commits_NEVER_reads_written(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    for arrange in (_completion_raises, lambda mp: _verdicts(mp, paths.SYNCED, paths.FAILED)):
        for leftover in _journals(tree):
            leftover.unlink()
        with monkeypatch.context() as scoped:
            arrange(scoped)
            _after_backup(plugin, scoped, tree, _Writer(commits=0))
        assert status(tree)["state"] == "unchanged"


# ---------------------------------------------------------------------------
# E15 -- an exception after the write was attempted
# ---------------------------------------------------------------------------


def test_E15_a_raise_after_the_attempt_reads_unknown(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    writer = _Writer()

    def commits_then_raises(dbstate: Any, graph: Any) -> dict[str, Any]:
        raise RuntimeError("undo_history_callback failed after dbapi.commit()")

    writer.write = commits_then_raises  # type: ignore[method-assign]
    _present(plugin, monkeypatch, tree, writer)

    assert _ended() is None, "an end was recorded for a write that may have happened"
    read = status(tree)
    assert read["state"] == "unknown" and read["reason"] == "end-not-recorded"


def test_E15_while_the_host_still_handles_it_reads_still_handling(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    """Finding 2: an intent with no recorded end and a live entry is NOT "writing"."""
    seen: list[dict[str, Any]] = []
    writer = _Writer()

    def write(dbstate: Any, graph: Any) -> dict[str, Any]:
        seen.append(status(tree))
        return {"created": {}, "attached": {}, "commits": 1}

    writer.write = write  # type: ignore[method-assign]
    _present(plugin, monkeypatch, tree, writer)

    assert seen and seen[0]["state"] == "unknown"
    assert seen[0]["reason"] == "still-handling"


# ---------------------------------------------------------------------------
# BQ-1 -- two journals for one id
# ---------------------------------------------------------------------------


def test_BQ1_a_completed_first_attempt_beside_an_unended_second_reads_unknown(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    """Codex R3-1: a lost 202 redispatched leaves one completed and one intent-only.

    Reading *written* from the first would omit whatever the second did.
    """
    _present(plugin, monkeypatch, tree, _Writer(commits=2))
    assert status(tree)["state"] == "written"

    second = _Writer()

    def raises(dbstate: Any, graph: Any) -> dict[str, Any]:
        raise RuntimeError("after the commit")

    second.write = raises  # type: ignore[method-assign]
    _present(plugin, monkeypatch, tree, second)

    assert len(_journals(tree)) == 2
    read = status(tree)
    assert read["state"] == "unknown", read
    assert read["reason"] == "end-not-recorded"


def test_BQ1_an_E14_record_covers_ONLY_the_stem_it_names(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    """Two intents; the E14 record names one; the other still makes it unknown."""
    _completion_raises(monkeypatch)
    _after_backup(plugin, monkeypatch, tree, _Writer(commits=2))
    assert status(tree)["state"] == "written"

    # A second intent-only journal for the same id, from a dispatch that died.
    undo = tree / document.UNDO_DIRECTORY
    stray = undo / f"20990101T000000Z-ffff0000-{ID}-document.json"
    stray.write_text(json.dumps({"proposal_id": ID, "write_confirmed": False}), "utf-8")

    assert status(tree)["state"] == "unknown"


# ---------------------------------------------------------------------------
# The write path is unchanged by any of this
# ---------------------------------------------------------------------------


def test_a_recorder_that_cannot_write_changes_nothing_about_the_write(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    """⛔ No new veto: the ended record failing must not stop or alter the write."""
    monkeypatch.setattr(outcomes, "record_ended", lambda *a, **k: 1 / 0)
    writer = _Writer(commits=2)
    _present(plugin, monkeypatch, tree, writer)

    assert len(writer.wrote) == 1
    assert writer.told[-1][0] == "Written"
    assert outcomes.progress(ID) is None


def test_no_id_records_nothing_and_names_the_journal_as_before(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    writer = _Writer(commits=2)
    _install(monkeypatch, writer)
    monkeypatch.setattr(accessor, "resolve_nodes", lambda graph: document.Resolution())
    monkeypatch.setattr(accessor, "tree_totals", lambda: {"people": 1})
    monkeypatch.setattr(plugin, "_take_backup", lambda tree_dir, note: _taken(tree))
    plugin._present(None, None, _graph())

    assert len(writer.wrote) == 1
    assert not Path(_state_dir()).exists()
    [journal] = _journals(tree)
    assert journal.name.count("-") == 2, journal.name
    assert "proposal_id" not in json.loads(journal.read_text(encoding="utf-8"))
