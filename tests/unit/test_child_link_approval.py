"""G4 PR 2 (M6): child edits through the plugin's approval flow (G4-3, G4-7, Status).

⭐ **The REAL accessor and the REAL writer**, over the fakes in
``tests/fixtures/link_edits.py``; only the dialog stands in, because it is GTK.
Each test reads the outcome back the way ``document_status`` does.

⛔ **No tree value in a stored refusal**: every refusal's ended record and every
host log line is checked for the names and relationship types the tree holds.

⚠️ Every name and ID is invented; fixtures are keyword arguments.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from gramps_live_api.host import outcomes
from tests.fixtures.edits import Log
from tests.fixtures.link_edits import FakeChildRefType, LinkChildRef
from tests.unit.test_child_link_writer import child_ref, kin, relate, unchild
from tests.unit.test_edit_approval import (
    _journals,
    _status,
    plugin,  # noqa: F401 - a fixture
    tree,  # noqa: F401 - a fixture
)
from tests.unit.test_link_approval import _approve

VALUES = ("Larkwell", "Ashwen", "Brindle", "Wardship", "Adopted", "Foster", "Stepchild")


def _no_values(read: dict[str, Any], host: Any) -> None:
    lines = host.lines
    assert lines, "nothing was logged, so this proves nothing about the log"
    for value in VALUES:
        assert value not in str(read.get("detail")), read
        assert not [line for line in lines if value in line], lines


def test_status_a_removal_reads_the_family_and_the_child_as_edited(
    plugin: ModuleType,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tree: Path,  # noqa: F811
) -> None:
    log = Log()
    database = kin(log)
    dialog, _, _ = _approve(
        plugin, monkeypatch, tree, database, dict(edits=[unchild(database)]), log
    )
    (journal,) = _journals(tree)
    assert journal.get("write_confirmed") is not False
    assert journal["edited_existing"] == {"people": ["I8002"], "families": ["F8001"]}
    (entry,) = journal["edits"]
    assert entry["field"] == "remove_child"
    assert (entry["restore"]["index"], entry["restore"]["family_index"]) == (1, 1)
    assert "deleted_existing" not in journal
    read = _status(tree)
    assert read["state"] == "written"
    assert read["edited"] == {"people": ["I8002"], "families": ["F8001"]}
    assert "deleted" not in read
    (title, body) = dialog.told[-1]
    assert title == "Written" and "1 families" in body
    assert "- child:" in dialog.confirmed[0]


def test_status_a_relation_change_reads_the_family_only(
    plugin: ModuleType,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tree: Path,  # noqa: F811
) -> None:
    log = Log()
    database = kin(log)
    graph = dict(edits=[relate(database), relate(database, id="k2", side="mother", now="Foster")])
    _approve(plugin, monkeypatch, tree, database, graph, log)
    (journal,) = _journals(tree)
    assert journal["edited_existing"] == {"families": ["F8001"]}
    held = child_ref(database, "F8001", 1)
    assert (held.frel.value, held.mrel.value) == (FakeChildRefType.ADOPTED, FakeChildRefType.FOSTER)


def test_a_private_link_never_reaches_the_journalled_preview(
    plugin: ModuleType,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tree: Path,  # noqa: F811
) -> None:
    log = Log()
    database = kin(log)
    database.families["H_F1"].child_ref_list.append(
        LinkChildRef("H_P3", "custom:Wardship", private=True, citations=("H_C9",))
    )
    _approve(plugin, monkeypatch, tree, database, dict(edits=[unchild(database)]), log)
    (journal,) = _journals(tree)
    assert "- child:" in str(journal["approved_preview"]), "no preview, so this proves nothing"
    assert "Wardship" not in json.dumps(journal) and "H_C9" not in json.dumps(journal)


@pytest.mark.parametrize("make", ["unchild", "relate"])
def test_the_bound_link_made_private_during_the_dialog_is_refused_after_it(
    plugin: ModuleType,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tree: Path,  # noqa: F811
    make: str,
) -> None:
    """r1 finding 2: the writer pre-flight's bounded privacy re-check; backup discarded."""
    log = Log()
    database = kin(log)
    edit = unchild(database) if make == "unchild" else relate(database)

    def hand_edit() -> None:
        child_ref(database, "F8001", 1).private = True

    dialog, discarded, host = _approve(
        plugin, monkeypatch, tree, database, dict(edits=[edit]), log, during_dialog=hand_edit
    )
    read = _status(tree)
    assert read["state"] == "refused" and read["reason"] == outcomes.STALE
    assert edit["id"] in str(read["detail"])
    assert dialog.wrote == [] and discarded and _journals(tree) == []
    assert [r.ref for r in database.families["H_F1"].child_ref_list] == ["H_P3", "H_P2", "H_P4"]
    assert database.people["H_P2"].parent_family_list == ["H_F2", "H_F1"]
    _no_values(read, host)


@pytest.mark.parametrize("make", ["unchild", "relate"])
def test_g4_3_the_link_changed_during_the_dialog_is_refused_after_it(
    plugin: ModuleType,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tree: Path,  # noqa: F811
    make: str,
) -> None:
    log = Log()
    database = kin(log)
    edit = unchild(database) if make == "unchild" else relate(database)

    def hand_edit() -> None:
        child_ref(database, "F8001", 1).mrel = FakeChildRefType(FakeChildRefType.FOSTER)

    dialog, discarded, host = _approve(
        plugin, monkeypatch, tree, database, dict(edits=[edit]), log, during_dialog=hand_edit
    )
    read = _status(tree)
    assert read["state"] == "refused" and read["reason"] == outcomes.STALE
    assert dialog.wrote == [] and discarded and _journals(tree) == []
    _no_values(read, host)


@pytest.mark.parametrize("make", ["unchild", "relate"])
def test_g4_3_the_link_changed_before_approval_is_refused_at_the_re_resolve(
    plugin: ModuleType,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tree: Path,  # noqa: F811
    make: str,
) -> None:
    log = Log()
    database = kin(log)
    edit = unchild(database) if make == "unchild" else relate(database)
    child_ref(database, "F8001", 1).frel = FakeChildRefType(FakeChildRefType.STEPCHILD)
    dialog, _, host = _approve(plugin, monkeypatch, tree, database, dict(edits=[edit]), log)
    read = _status(tree)
    assert read["state"] == "refused" and read["reason"] == outcomes.TARGET_REFUSED
    assert edit["id"] in str(read["detail"]) or "F8001" in str(read["detail"])
    assert dialog.confirmed == [] and dialog.wrote == []
    _no_values(read, host)


def test_g4_7_a_removal_refused_in_pre_flight_leaves_both_and_discards_the_backup(
    plugin: ModuleType,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tree: Path,  # noqa: F811
) -> None:
    log = Log()
    database = kin(log)

    def hand_edit() -> None:
        database.people["H_P2"].parent_family_list.remove("H_F1")

    dialog, discarded, host = _approve(
        plugin,
        monkeypatch,
        tree,
        database,
        dict(edits=[unchild(database)]),
        log,
        during_dialog=hand_edit,
    )
    read = _status(tree)
    assert read["state"] == "refused" and read["reason"] == outcomes.STALE
    assert dialog.wrote == [] and discarded and _journals(tree) == []
    assert [r.ref for r in database.families["H_F1"].child_ref_list] == ["H_P3", "H_P2", "H_P4"]
    _no_values(read, host)


@pytest.mark.parametrize("make", ["unchild", "relate"])
def test_a_hidden_second_link_added_during_the_dialog_is_refused_after_it(
    plugin: ModuleType,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tree: Path,  # noqa: F811
    make: str,
) -> None:
    """/code-review r1 finding A at the writer: STALE, nothing written, backup discarded.

    ⛔ The private link's type and citation reach neither the stored refusal nor the log.
    """
    log = Log()
    database = kin(log)
    edit = unchild(database) if make == "unchild" else relate(database)

    def hand_edit() -> None:
        database.families["H_F1"].child_ref_list.append(
            LinkChildRef("H_P2", "custom:Wardship", "Foster", private=True, citations=("H_C9",))
        )

    dialog, discarded, host = _approve(
        plugin, monkeypatch, tree, database, dict(edits=[edit]), log, during_dialog=hand_edit
    )
    read = _status(tree)
    assert read["state"] == "refused" and read["reason"] == outcomes.STALE
    assert "cannot be changed by this tool" in str(read["detail"])
    assert "H_C9" not in str(read["detail"])
    assert dialog.wrote == [] and discarded and _journals(tree) == []
    assert database.people["H_P2"].parent_family_list == ["H_F2", "H_F1"]
    _no_values(read, host)
