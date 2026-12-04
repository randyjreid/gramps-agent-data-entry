"""C2 PR 1: edits through the plugin's approval flow (E3 at approval, E5 journals, Status).

⭐ **The REAL accessor and the REAL writer's edit functions**, over the fake tree;
only the dialog is a stand-in, because it is GTK. Each test reads the outcome
back the way ``document_status`` does.

⚠️ Every name and ID is invented; fixtures are keyword arguments.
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
from tests.fixtures.edits import (
    FakeName,
    FakePerson,
    FakeTree,
    Log,
    install_fake_gramps,
    writer_module,
)
from tests.fixtures.host import FakeDbState
from tests.unit.test_host_plugin import load_the_plugin

ID = "0123456789abcdef"


class _Dialog(ModuleType):
    """The real writer, with ``confirm`` and ``tell`` standing in for GTK."""

    def __init__(self, during_dialog: Any = None) -> None:
        super().__init__("gramps_live_api_writer")
        real = writer_module("a_writer_behind_the_dialog")
        self.__dict__.update({k: v for k, v in vars(real).items() if not k.startswith("__")})
        self.confirmed: list[str] = []
        self.told: list[tuple[str, str]] = []
        self.wrote: list[Any] = []
        self._real_write = real.write
        self._during_dialog = during_dialog

        def confirm(uistate: Any, text: str) -> bool:
            self.confirmed.append(text)
            if self._during_dialog is not None:
                self._during_dialog()
            return True

        def tell(uistate: Any, title: str, body: str) -> None:
            self.told.append((title, body))

        def write(dbstate: Any, graph: Any) -> Any:
            self.wrote.append(graph)
            return self._real_write(dbstate, graph)

        self.confirm = confirm
        self.tell = tell
        self.write = write


@pytest.fixture
def plugin() -> ModuleType:
    return load_the_plugin()


@pytest.fixture
def tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    for name in ("APPDATA", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(name, str(tmp_path / "state-home"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    outcomes.PROGRESS.clear()
    directory = tmp_path / "tree"
    directory.mkdir()
    monkeypatch.setattr(accessor, "blessing", lambda: document.Blessing(True, str(directory)))
    monkeypatch.setattr(accessor, "tree_totals", lambda: {"people": 1})
    yield directory
    outcomes.PROGRESS.clear()
    accessor.forget()


def _status(tree: Path) -> dict[str, Any]:
    ended = outcomes.read_ended(str(paths.state_directory(os.environ) / outcomes.DIRECTORY), ID)
    journals = outcomes.find_journals([str(tree)], ID, document.UNDO_DIRECTORY)
    return outcomes.decide(
        ID, journals=journals, ended=ended, live=outcomes.progress(ID), store="claimed"
    )


def _journals(tree: Path) -> list[dict[str, Any]]:
    undo = tree / document.UNDO_DIRECTORY
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(undo.glob("*.json"))]


def _setup(
    plugin: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tree: Path,
    database: FakeTree,
    dialog: _Dialog,
    log: Log,
) -> list[str]:
    discarded: list[str] = []
    monkeypatch.setitem(sys.modules, "gramps_live_api_writer", dialog)
    install_fake_gramps(monkeypatch, log)
    taken = backup.Outcome(
        ok=True, path=str(tree.parent / "b.sqlite"), message="ok", taken_utc="t", seconds=0.1
    )
    monkeypatch.setattr(plugin, "_take_backup", lambda tree_dir, note: taken)
    monkeypatch.setattr(plugin, "_discard_quietly", lambda t, note: discarded.append(t.path))
    monkeypatch.setattr(plugin, "_prune_quietly", lambda t, note: None)
    accessor.bind(FakeDbState(db=database))
    outcomes.begin(ID)
    return discarded


def _person(log: Log) -> FakePerson:
    return FakePerson(
        "H_P1", "I7001", FakeName("Quill", ("Fernwick",), log=log, label="primary"), log=log
    )


def _given(**fields: Any) -> dict[str, Any]:
    edit: dict[str, Any] = dict(
        id="x1", gramps_id="I7001", field="given", was="Quill", now="Quillon"
    )
    edit.update(fields)
    return edit


def test_e3_a_stale_edit_is_refused_at_re_resolve_before_the_backup(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    log = Log()
    database = FakeTree(_person(log), log=log)
    dialog = _Dialog()
    _setup(plugin, monkeypatch, tree, database, dialog, log)
    backups: list[str] = []
    monkeypatch.setattr(plugin, "_take_backup", lambda tree_dir, note: backups.append(tree_dir))

    plugin._present(DbState(database), None, dict(edits=[_given(was="Quilly")]), proposal_id=ID)

    read = _status(tree)
    assert read["state"] == "refused" and read["reason"] == "target-refused"
    # ⛔ The ended record holds no tree data beyond Gramps IDs (/code-review r1).
    assert "x1" in read["detail"] and "given" in read["detail"]
    for value in ("Quill", "Quilly", "Quillon"):
        assert value not in read["detail"]
    assert dialog.confirmed == [] and backups == [] and dialog.wrote == []
    assert log.calls == []


def test_e3_a_change_during_the_dialog_is_refused_after_it_and_the_backup_discarded(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    """``edit_befores``, the second line: pre-write, so the backup is discarded."""
    log = Log()
    person = _person(log)
    database = FakeTree(person, log=log)

    def hand_edit() -> None:
        person.primary_name.first_name = "Quillan"

    dialog = _Dialog(during_dialog=hand_edit)
    discarded = _setup(plugin, monkeypatch, tree, database, dialog, log)

    plugin._present(DbState(database), None, dict(edits=[_given()]), proposal_id=ID)

    read = _status(tree)
    assert read["state"] == "refused" and read["reason"] == "stale"
    assert dialog.wrote == [], "writer.write was called for a stale edit"
    assert discarded, "the backup of a refused write was kept"
    assert _journals(tree) == [], "an intent was recorded for a refused write"


def test_e5_status_an_approved_edit_is_journalled_and_reads_edited(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    log = Log()
    database = FakeTree(_person(log), log=log)
    dialog = _Dialog()
    _setup(plugin, monkeypatch, tree, database, dialog, log)

    plugin._present(DbState(database), None, dict(edits=[_given()]), proposal_id=ID)

    (journal,) = _journals(tree)
    assert journal.get("write_confirmed") is not False, "the intent was never completed"
    assert journal["edited_existing"] == {"people": ["I7001"]}
    assert journal["edits"] == [
        dict(
            id="x1",
            gramps_id="I7001",
            field="given",
            before="Quill",
            after="Quillon",
            restore=dict(before="Quill"),
        )
    ]
    read = _status(tree)
    assert read["state"] == "written" and read["edited"] == {"people": ["I7001"]}
    (title, body) = dialog.told[-1]
    assert title == "Written" and "edited 1 people" in body


def test_e5_the_intent_journal_carries_the_before_values(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    """Durable BEFORE the transaction: the intent is what a crash leaves behind."""
    log = Log()
    database = FakeTree(_person(log), log=log)
    dialog = _Dialog()
    _setup(plugin, monkeypatch, tree, database, dialog, log)
    seen: list[dict[str, Any]] = []

    def crash(dbstate: Any, graph: Any) -> Any:
        seen.extend(_journals(tree))
        raise RuntimeError("the write fell over")

    dialog.write = crash
    plugin._present(DbState(database), None, dict(edits=[_given()]), proposal_id=ID)

    (intent,) = seen
    assert intent["write_confirmed"] is False
    assert intent["edits"] == [dict(id="x1", gramps_id="I7001", field="given", before="Quill")]


class DbState:
    def __init__(self, db: Any) -> None:
        self.db = db


# ---------------------------------------------------------------------------
# /code-review r1: a stored or logged refusal carries no tree value
# ---------------------------------------------------------------------------


class _Host:
    """Stands in for the running host so the plugin's ``note`` lines are kept."""

    def __init__(self) -> None:
        self.lines: list[str] = []

    def note(self, level: str, message: str) -> None:
        self.lines.append(f"{level} {message}")


VALUES = ("Quill", "Quillan", "Quilly", "Quillon")


def test_r1_a_re_resolve_refusal_keeps_values_out_of_the_record_and_the_log(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    log = Log()
    database = FakeTree(_person(log), log=log)
    _setup(plugin, monkeypatch, tree, database, _Dialog(), log)
    host = _Host()
    monkeypatch.setitem(plugin._RUNNING, "host", host)

    plugin._present(DbState(database), None, dict(edits=[_given(was="Quilly")]), proposal_id=ID)

    read = _status(tree)
    assert read["reason"] == outcomes.TARGET_REFUSED and "x1" in read["detail"]
    assert host.lines, "nothing was logged, so this test proves nothing about the log"
    for value in VALUES:
        assert value not in read["detail"]
        assert not [line for line in host.lines if value in line], host.lines


def test_r1_an_after_dialog_refusal_is_STALE_and_keeps_values_out(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    log = Log()
    person = _person(log)
    database = FakeTree(person, log=log)

    def hand_edit() -> None:
        person.primary_name.first_name = "Quillan"

    _setup(plugin, monkeypatch, tree, database, _Dialog(during_dialog=hand_edit), log)
    host = _Host()
    monkeypatch.setitem(plugin._RUNNING, "host", host)

    plugin._present(DbState(database), None, dict(edits=[_given()]), proposal_id=ID)

    read = _status(tree)
    assert read["state"] == "refused" and read["reason"] == outcomes.STALE
    assert "x1" in read["detail"] and "given" in read["detail"]
    assert host.lines
    for value in VALUES:
        assert value not in read["detail"]
        assert not [line for line in host.lines if value in line], host.lines
