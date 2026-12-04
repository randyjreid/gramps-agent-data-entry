"""G4 PR 1: link edits through the plugin's approval flow (G4-1, G4-3, Status, stored refusals).

⭐ **The REAL accessor and the REAL writer**, over the fakes in
``tests/fixtures/link_edits.py``; only the dialog stands in, because it is GTK.
Each test reads the outcome back the way ``document_status`` does.

⛔ **No tree value in a stored refusal**: every refusal's ended record and every
host log line is checked for the names and roles the tree holds.

⚠️ Every name and ID is invented; fixtures are keyword arguments.
"""

from __future__ import annotations

from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from gramps_live_api.host import accessor, outcomes
from tests.fixtures.edits import Log
from tests.fixtures.link_edits import FakeRoleType, LinkEventRef, LinkPerson, install_link_gramps
from tests.unit.test_edit_approval import (
    ID,
    DbState,
    _Dialog,
    _Host,
    _journals,
    _setup,
    _status,
    plugin,  # noqa: F401 - a fixture
    tree,  # noqa: F401 - a fixture
)
from tests.unit.test_link_writer import delete, remove, share, world

VALUES = ("Larkwell", "Quorvane", "Ashwen", "Hidden", "Witness", "Clergy", "Census")


def _approve(
    plugin: ModuleType,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tree: Path,  # noqa: F811
    database: Any,
    graph: dict[str, Any],
    log: Log,
    *,
    during_dialog: Any = None,
) -> tuple[_Dialog, list[str], _Host]:
    dialog = _Dialog(during_dialog=during_dialog)
    discarded = _setup(plugin, monkeypatch, tree, database, dialog, log)
    install_link_gramps(monkeypatch, log)
    host = _Host()
    monkeypatch.setitem(plugin._RUNNING, "host", host)
    plugin._present(DbState(database), None, graph, proposal_id=ID)
    return dialog, discarded, host


def _no_values(read: dict[str, Any], host: _Host) -> None:
    assert host.lines, "nothing was logged, so this proves nothing about the log"
    for value in VALUES:
        assert value not in str(read.get("detail")), read
        assert not [line for line in host.lines if value in line], host.lines


def test_status_an_approved_d7_shape_reads_edited_and_deleted(
    plugin: ModuleType,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tree: Path,  # noqa: F811
) -> None:
    log = Log()
    database = world(log)
    graph = dict(edits=[remove(database), delete(database)])
    dialog, _, _ = _approve(plugin, monkeypatch, tree, database, graph, log)

    (journal,) = _journals(tree)
    assert journal.get("write_confirmed") is not False, "the intent was never completed"
    assert journal["edited_existing"] == {"people": ["I8001"]}
    assert journal["deleted_existing"] == {"events": ["E8001"]}
    assert [e["field"] for e in journal["edits"]] == ["remove_event", "delete_event"]
    assert journal["edits"][1]["restore"]["event"]["gramps_id"] == "E8001"
    read = _status(tree)
    assert read["state"] == "written"
    assert read["edited"] == {"people": ["I8001"]} and read["deleted"] == {"events": ["E8001"]}
    (title, body) = dialog.told[-1]
    assert title == "Written" and "deleted 1 events" in body
    assert "x DELETE this event from the tree" in dialog.confirmed[0]


def test_status_a_share_alone_reads_no_deleted(
    plugin: ModuleType,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tree: Path,  # noqa: F811
) -> None:
    log = Log()
    database = world(log)
    _approve(plugin, monkeypatch, tree, database, dict(edits=[share()]), log)
    (journal,) = _journals(tree)
    assert "deleted_existing" not in journal
    read = _status(tree)
    assert read["state"] == "written" and "deleted" not in read


def test_the_intent_journal_carries_the_link_before_values(
    plugin: ModuleType,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tree: Path,  # noqa: F811
) -> None:
    log = Log()
    database = world(log)
    dialog = _Dialog()
    _setup(plugin, monkeypatch, tree, database, dialog, log)
    install_link_gramps(monkeypatch, log)
    seen: list[dict[str, Any]] = []

    def crash(dbstate: Any, graph: Any) -> Any:
        seen.extend(_journals(tree))
        raise RuntimeError("the write fell over")

    dialog.write = crash
    graph = dict(edits=[remove(database), delete(database)])
    plugin._present(DbState(database), None, graph, proposal_id=ID)
    (intent,) = seen
    assert intent["write_confirmed"] is False
    assert intent["edits"][0]["before"]["index"] == 1
    assert intent["edits"][1]["before"]["event"]["gramps_id"] == "E8001"


def test_g4_1_r1_finding_1_is_refused_generically_at_the_re_resolve(
    plugin: ModuleType,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tree: Path,  # noqa: F811
) -> None:
    """A public person with a public and a private reference; the graph removes the public one."""
    log = Log()
    database = world(log)
    graph = dict(edits=[remove(database), delete(database)])
    database.people["H_P1"].event_ref_list.append(LinkEventRef("H_E1", private=True))
    dialog, _, host = _approve(plugin, monkeypatch, tree, database, graph, log)
    read = _status(tree)
    assert read["state"] == "refused" and read["reason"] == outcomes.TARGET_REFUSED
    assert accessor._still_in_use("E8001") in read["detail"]
    assert "I8001" not in read["detail"]
    assert dialog.confirmed == [] and dialog.wrote == []
    _no_values(read, host)


def test_g4_1_a_hidden_referrer_added_during_the_dialog_is_refused_after_it(
    plugin: ModuleType,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tree: Path,  # noqa: F811
) -> None:
    """The writer's own recount: generic, pre-write, backup discarded, nothing written."""
    log = Log()
    database = world(log)
    graph = dict(edits=[remove(database), delete(database)])

    def hand_edit() -> None:
        database.people["H_P3"] = LinkPerson(
            "H_P3", "I8003", "Hidden", LinkEventRef("H_E1"), private=True
        )

    dialog, discarded, host = _approve(
        plugin, monkeypatch, tree, database, graph, log, during_dialog=hand_edit
    )
    read = _status(tree)
    assert read["state"] == "refused" and read["reason"] == outcomes.STALE
    assert read["detail"].startswith(accessor._still_in_use("E8001"))
    assert "I8003" not in read["detail"]
    assert dialog.wrote == [] and discarded and _journals(tree) == []
    assert "H_E1" in database.events
    _no_values(read, host)


def test_g4_3_a_reference_changed_during_the_dialog_is_refused_after_it(
    plugin: ModuleType,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tree: Path,  # noqa: F811
) -> None:
    log = Log()
    database = world(log)
    graph = dict(edits=[remove(database)])

    def hand_edit() -> None:
        database.people["H_P1"].event_ref_list[1].role = FakeRoleType(FakeRoleType.CLERGY)

    dialog, discarded, host = _approve(
        plugin, monkeypatch, tree, database, graph, log, during_dialog=hand_edit
    )
    read = _status(tree)
    assert read["state"] == "refused" and read["reason"] == outcomes.STALE
    assert "r1" in read["detail"]
    assert dialog.wrote == [] and discarded and _journals(tree) == []
    _no_values(read, host)


def test_g4_3_an_event_changed_before_approval_is_refused_at_the_re_resolve(
    plugin: ModuleType,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tree: Path,  # noqa: F811
) -> None:
    log = Log()
    database = world(log)
    graph = dict(edits=[remove(database), delete(database)])
    database.events["H_E1"].citation_list.append("H_C9")
    dialog, discarded, host = _approve(plugin, monkeypatch, tree, database, graph, log)
    read = _status(tree)
    assert read["state"] == "refused" and read["reason"] == outcomes.TARGET_REFUSED
    assert "d1" in read["detail"]
    assert dialog.confirmed == [] and dialog.wrote == []
    _no_values(read, host)
