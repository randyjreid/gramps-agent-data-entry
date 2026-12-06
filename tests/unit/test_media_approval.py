"""M9: linked files through the plugin's approval flow (M3 and M10 at the re-resolve and
after the dialog, OQ-13, and the written status).

⭐ **The REAL accessor and the REAL writer**, over the fake tree and the fake disk;
only the dialog is a stand-in, because it is GTK. Each test reads the outcome
back the way ``document_status`` does.

⛔ M10: an OS error carrying the file's path, injected at the re-resolve and at
the writer's read after the dialog, never reaches the ended record's detail or a
``host.log`` line, and no exception escapes to the catch-all that would log a
traceback.

⚠️ Every name, ID and path is invented.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from gramps_live_api.host import accessor, backup, document, media, outcomes, paths
from tests.fixtures.edits import Log, writer_module
from tests.fixtures.host import FakeDbState
from tests.fixtures.media import (
    JPEG,
    FakeDisk,
    Holder,
    MediaTree,
    install_media_gramps,
    nt_base,
    resolved,
    sha256_of,
)
from tests.unit.test_host_plugin import load_the_plugin

ID = "0123456789abcdef"
MARKER = "Marker-Folder-7Q"


class _Dialog(ModuleType):
    """The real writer, with ``confirm`` and ``tell`` standing in for GTK.

    ⚠️ The real module is kept as ``real``: its functions read their own globals,
    so the fake disk is installed THERE.
    """

    def __init__(self, during_dialog: Any = None) -> None:
        super().__init__("gramps_live_api_writer")
        self.real = writer_module("a_writer_behind_the_media_dialog")
        self.__dict__.update({k: v for k, v in vars(self.real).items() if not k.startswith("__")})
        self.confirmed: list[str] = []
        self.told: list[tuple[str, str]] = []
        self.wrote: list[Any] = []
        self._during_dialog = during_dialog

        def confirm(uistate: Any, text: str) -> bool:
            self.confirmed.append(text)
            if self._during_dialog is not None:
                self._during_dialog()
            return True

        def tell(uistate: Any, title: str, body: str) -> None:
            self.told.append((title, body))

        def write(dbstate: Any, graph: Any, **kwargs: Any) -> Any:
            self.wrote.append(graph)
            return self.real.write(dbstate, graph, **kwargs)

        self.confirm = confirm
        self.tell = tell
        self.write = write


class _Host:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def note(self, level: str, message: str) -> None:
        self.lines.append(f"{level} {message}")


class DbState:
    def __init__(self, db: Any) -> None:
        self.db = db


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


def _status() -> dict[str, Any]:
    ended = outcomes.read_ended(str(paths.state_directory(os.environ) / outcomes.DIRECTORY), ID)
    assert ended is not None
    return ended


def _setup(
    plugin: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tree: Path,
    database: MediaTree,
    disk: FakeDisk,
    dialog: _Dialog,
    log: Log,
) -> tuple[list[str], _Host]:
    discarded: list[str] = []
    monkeypatch.setitem(sys.modules, "gramps_live_api_writer", dialog)
    install_media_gramps(monkeypatch, log)
    monkeypatch.setattr(dialog.real, "_media_files", disk.writer_files)
    monkeypatch.setattr(dialog.real, "_media_flavour", lambda: "nt")
    monkeypatch.setattr(accessor, "_media_environment", lambda: (disk.file_system(), "nt", None))
    taken = backup.Outcome(
        ok=True, path=str(tree.parent / "b.sqlite"), message="ok", taken_utc="t", seconds=0.1
    )
    monkeypatch.setattr(plugin, "_take_backup", lambda tree_dir, note: taken)
    monkeypatch.setattr(plugin, "_discard_quietly", lambda t, note: discarded.append(t.path))
    monkeypatch.setattr(plugin, "_prune_quietly", lambda t, note: None)
    host = _Host()
    monkeypatch.setitem(plugin._RUNNING, "host", host)
    accessor.bind(FakeDbState(db=database))
    outcomes.begin(ID)
    return discarded, host


def world(log: Log) -> tuple[MediaTree, FakeDisk]:
    disk = FakeDisk()
    disk.file(MARKER, "a.jpg", data=JPEG)
    database = MediaTree(Holder("H_C1", "C9001", "citation", log=log), mediapath=nt_base(), log=log)
    return database, disk


def stored_graph(**overrides: Any) -> dict[str, Any]:
    one: dict[str, Any] = dict(
        id="m1",
        path=MARKER + "/a.jpg",
        sha256=sha256_of(JPEG),
        attach_to=["c1"],
        matched=media.resolve_base(nt_base(), "nt").digest,
    )
    one.update(overrides)
    return dict(citations=[dict(id="c1", gramps_id="C9001")], media=[one])


def no_path_anywhere(read: dict[str, Any], host: _Host) -> None:
    assert host.lines, "nothing was logged, so this proves nothing about the log"
    for text in [str(read.get("detail") or ""), *host.lines]:
        assert MARKER not in text, text
        assert "invented-archive" not in text.lower(), text
        assert "Traceback" not in text, text


def test_a_linked_file_is_shown_written_and_reported(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    log = Log()
    database, disk = world(log)
    dialog = _Dialog()
    _discarded, host = _setup(plugin, monkeypatch, tree, database, disk, dialog, log)

    plugin._present(DbState(database), None, stored_graph(), proposal_id=ID)

    (shown,) = dialog.confirmed
    assert resolved(MARKER, "a.jpg") in shown
    assert "type image/jpeg" in shown
    assert "          " + sha256_of(JPEG) in shown.splitlines()
    read = _status()
    assert read["state"] == "written" and read["created"]["media"] == ["O0900"]
    assert read["attached"]["citations"] == ["C9001"]
    assert [ref.ref for ref in database.holders["H_C1"].media_list] == ["H_O900"]
    no_path_anywhere(read, host)


@pytest.mark.parametrize("operation", ["lstat", "listdir", "open"])
@pytest.mark.parametrize("error", [FileNotFoundError, PermissionError, IsADirectoryError, OSError])
def test_m10_an_os_error_at_the_re_resolve_reaches_no_record_or_log(
    plugin: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tree: Path,
    operation: str,
    error: type[OSError],
) -> None:
    log = Log()
    database, disk = world(log)
    dialog = _Dialog()
    _discarded, host = _setup(plugin, monkeypatch, tree, database, disk, dialog, log)
    disk.fail[operation] = error(13, "denied", disk.path(MARKER, "a.jpg"))

    plugin._present(DbState(database), None, stored_graph(), proposal_id=ID)

    read = _status()
    assert read["state"] == "refused" and read["reason"] == outcomes.TARGET_REFUSED
    assert read["detail"] == f"media 'm1': {media.MISSING}. Nothing was written."
    assert dialog.confirmed == [] and dialog.wrote == []
    no_path_anywhere(read, host)


@pytest.mark.parametrize("operation", ["lstat", "listdir", "open"])
@pytest.mark.parametrize("error", [FileNotFoundError, PermissionError, IsADirectoryError, OSError])
def test_m10_an_os_error_after_the_dialog_reaches_no_record_or_log(
    plugin: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tree: Path,
    operation: str,
    error: type[OSError],
) -> None:
    log = Log()
    database, disk = world(log)

    def fail() -> None:
        disk.fail[operation] = error(13, "denied", disk.path(MARKER, "a.jpg"))

    dialog = _Dialog(during_dialog=fail)
    discarded, host = _setup(plugin, monkeypatch, tree, database, disk, dialog, log)

    plugin._present(DbState(database), None, stored_graph(), proposal_id=ID)

    read = _status()
    assert read["state"] == "refused" and read["reason"] == outcomes.STALE
    assert read["detail"] == f"media 'm1': {media.MISSING}. Nothing was written."
    assert dialog.wrote == [] and discarded, "a refused write kept its backup"
    no_path_anywhere(read, host)


def test_m3_a_file_changed_during_the_dialog_is_refused_after_it(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    log = Log()
    database, disk = world(log)

    def hand_edit() -> None:
        disk.file(MARKER, "a.jpg", data=JPEG + b"edited")

    dialog = _Dialog(during_dialog=hand_edit)
    discarded, host = _setup(plugin, monkeypatch, tree, database, disk, dialog, log)

    plugin._present(DbState(database), None, stored_graph(), proposal_id=ID)

    read = _status()
    assert read["state"] == "refused" and read["reason"] == outcomes.STALE
    assert "the file changed after it was proposed" in read["detail"]
    assert dialog.wrote == [] and discarded
    assert database.media == {}
    no_path_anywhere(read, host)


def test_m3_a_base_changed_before_approval_is_refused_at_the_re_resolve(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    log = Log()
    database, disk = world(log)
    dialog = _Dialog()
    _discarded, host = _setup(plugin, monkeypatch, tree, database, disk, dialog, log)
    database.mediapath = nt_base() + "\\" + MARKER

    plugin._present(DbState(database), None, stored_graph(), proposal_id=ID)

    read = _status()
    assert read["detail"] == f"media 'm1': {media.BASE_CHANGED}. Nothing was written."
    assert dialog.confirmed == []
    no_path_anywhere(read, host)


def test_oq13_a_date_gramps_cannot_read_is_refused_before_the_backup(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    """No date handler is installed here, so the writer's verdict is unreadable."""
    log = Log()
    database, disk = world(log)
    dialog = _Dialog()
    _discarded, host = _setup(plugin, monkeypatch, tree, database, disk, dialog, log)
    backups: list[str] = []
    monkeypatch.setattr(plugin, "_take_backup", lambda tree_dir, note: backups.append(tree_dir))

    plugin._present(DbState(database), None, stored_graph(date="about Lent"), proposal_id=ID)

    read = _status()
    assert read["state"] == "refused" and read["reason"] == outcomes.DATE_UNREADABLE
    assert "media 'm1'" in read["detail"] and "about Lent" not in read["detail"]
    assert backups == [] and dialog.confirmed == []
    no_path_anywhere(read, host)


def test_an_unreadable_configuration_refuses_after_the_dialog(
    plugin: ModuleType, monkeypatch: pytest.MonkeyPatch, tree: Path
) -> None:
    log = Log()
    database, disk = world(log)
    dialog = _Dialog()
    _discarded, host = _setup(plugin, monkeypatch, tree, database, disk, dialog, log)
    monkeypatch.setattr(plugin, "_media_refused_setting", lambda: dialog.real.REFUSED_NOT_GIVEN)

    plugin._present(DbState(database), None, stored_graph(), proposal_id=ID)

    read = _status()
    assert read["reason"] == outcomes.STALE
    assert media.REFUSED_UNREADABLE in read["detail"] and dialog.wrote == []
