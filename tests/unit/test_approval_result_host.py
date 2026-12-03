"""G1, the host half: the proposal id on ``/document``, ``/document/progress``, ``/visible``.

Over a real loopback socket with a fake tree, on the CORE leg -- the same
``running_host`` harness every other route uses.

- **A5**: ``/document`` still answers 202 straight after scheduling.
- **A6**: an id of the wrong shape is a 400 before the body is read.
- **A7**: ``/visible`` drops private and missing ids alike, and anything but
  the same open, blessed tree is a 409 that lists nothing.
- **A9**: ``service._document`` creates the live entry only if none exists, and
  a failed ``schedule`` removes only the entry it made.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import pytest

from gramps_live_api.host import accessor, document, httpd, mainthread, outcomes, service
from tests.fixtures.host import FakeDbState, MainLoop, ask, running_host
from tests.fixtures.trees import blessed

ID = "0123456789abcdef"

BAD_IDS = (
    "../x",
    "/abs",
    chr(67) + ":x",
    "0123456789abcde",
    "0123456789abcdef0",
    "0123456789ABCDEF",
    "*",
    "",
)


@pytest.fixture(autouse=True)
def _no_live_entries() -> Any:
    outcomes.PROGRESS.clear()
    yield
    outcomes.PROGRESS.clear()


class Record:
    """A Gramps object as far as the privacy gate is concerned."""

    def __init__(self, gramps_id: str, *, private: bool = False) -> None:
        self.gramps_id = gramps_id
        self._private = private

    def get_privacy(self) -> bool:
        return self._private


class Tree:
    """An open tree at ``path``: people and citations by Gramps ID, some private."""

    def __init__(self, path: str, *records: tuple[str, Record]) -> None:
        self._path = path
        self._held = dict((f"{kind}:{r.gramps_id}", r) for kind, r in records)
        self.open = True

    def is_open(self) -> bool:
        return self.open

    def get_save_path(self) -> str:
        return self._path

    def _get(self, kind: str, gramps_id: str) -> Record | None:
        return self._held.get(f"{kind}:{gramps_id}")

    def get_person_from_gramps_id(self, gramps_id: str) -> Record | None:
        return self._get("person", gramps_id)

    def get_citation_from_gramps_id(self, gramps_id: str) -> Record | None:
        return self._get("citation", gramps_id)

    def get_source_from_gramps_id(self, gramps_id: str) -> Record | None:
        return self._get("source", gramps_id)

    def get_note_from_gramps_id(self, gramps_id: str) -> Record | None:
        return self._get("note", gramps_id)

    def __getattr__(self, name: str) -> Any:
        if name.startswith("get_") and name.endswith("_from_gramps_id"):
            return lambda gramps_id: None
        raise AttributeError(name)


def post(
    host: service.Host,
    loop: MainLoop,
    route: str,
    payload: dict[str, Any],
    *,
    token: str | None = None,
) -> tuple[int, dict[str, Any]]:
    """A POST from a worker thread while this thread runs the loop, like ``ask``."""
    request = urllib.request.Request(
        f"http://{httpd.LOOPBACK}:{host.port}{route}",
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"Authorization": f"Bearer {host.token if token is None else token}"},
    )
    outcome: dict[str, Any] = {}

    def call() -> None:
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                outcome["answer"] = (response.status, json.loads(response.read()))
        except urllib.error.HTTPError as refusal:
            outcome["answer"] = (refusal.code, json.loads(refusal.read()))

    thread = threading.Thread(target=call)
    thread.start()
    while thread.is_alive():
        loop.drain()
        time.sleep(0.005)
    thread.join(timeout=30)
    return outcome["answer"]


def _graph() -> dict[str, Any]:
    return dict(people=[dict(id="p1", given="Ada", surname="Invented")])


# ---------------------------------------------------------------------------
# A6 -- the id on /document and /document/progress
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad", BAD_IDS)
def test_A6_document_refuses_an_id_of_the_wrong_shape_before_the_body(
    tmp_path: Path, bad: str
) -> None:
    copy = blessed(tmp_path / "tree")
    with running_host(tmp_path / "state", FakeDbState(db=Tree(copy.tree_dir))) as (host, loop):
        route = httpd.DOCUMENT_ROUTE + "?" + urlencode({"proposal": bad})
        status, body = post(host, loop, route, {"not": "a graph"})
    assert status == 400
    assert body == {"ok": False, "error": httpd.PROPOSAL_ID_INVALID}


@pytest.mark.parametrize("bad", BAD_IDS)
def test_A6_progress_refuses_an_id_of_the_wrong_shape(tmp_path: Path, bad: str) -> None:
    with running_host(tmp_path, FakeDbState(db=None)) as (host, loop):
        answer = ask(host, loop, route=httpd.PROGRESS_ROUTE + "?" + urlencode({"proposal": bad}))
    assert answer.status == 400
    assert answer.body["error"] == httpd.PROPOSAL_ID_INVALID


def test_the_id_is_checked_AFTER_origin_and_token(tmp_path: Path) -> None:
    """The same order as every other route: Origin, then token, then the rest."""
    with running_host(tmp_path, FakeDbState(db=None)) as (host, loop):
        route = httpd.PROGRESS_ROUTE + "?proposal=../x"
        assert ask(host, loop, route=route, origin="http://example.invalid").status == 403
        assert ask(host, loop, route=route, token="wrong").status == 401


def test_progress_answers_the_live_entry_and_null(tmp_path: Path) -> None:
    with running_host(tmp_path, FakeDbState(db=None)) as (host, loop):
        route = httpd.PROGRESS_ROUTE + "?" + urlencode({"proposal": ID})
        assert ask(host, loop, route=route).body == {"ok": True, "progress": None}
        outcomes.begin(ID)
        assert ask(host, loop, route=route).body == {"ok": True, "progress": "dispatched"}
        outcomes.mark_shown(ID)
        assert ask(host, loop, route=route).body == {"ok": True, "progress": "shown"}


def test_progress_answers_while_the_main_loop_is_busy(tmp_path: Path) -> None:
    """⛔ Process memory, not a marshalled read: a dialog holding the loop does not stop it."""
    outcomes.begin(ID)
    with running_host(tmp_path, FakeDbState(db=None), timeout=0.2) as (host, loop):
        route = httpd.PROGRESS_ROUTE + "?" + urlencode({"proposal": ID})
        answer = ask(host, loop, route=route, drain=False)
    assert answer.status == 200 and answer.body["progress"] == "dispatched"


# ---------------------------------------------------------------------------
# A5 -- /document still answers 202 straight after scheduling, with the id
# ---------------------------------------------------------------------------


def test_A5_document_answers_202_and_carries_the_id_to_the_presenter(tmp_path: Path) -> None:
    copy = blessed(tmp_path / "tree")
    presented: list[tuple[Any, Any]] = []
    loop = MainLoop()
    accessor.forget()
    accessor.bind(FakeDbState(db=Tree(copy.tree_dir)))
    host = service.start(
        schedule=loop.schedule,
        environ={"APPDATA": str(tmp_path / "state")},
        platform="win32",
        present=lambda graph, proposal_id=None: presented.append((graph, proposal_id)),
    )
    try:
        route = httpd.DOCUMENT_ROUTE + "?" + urlencode({"proposal": ID})
        status, body = post(host, loop, route, _graph())
        assert (status, body) == (202, {"ok": True, "shown": True})
        assert outcomes.progress(ID) == "dispatched"
        loop.drain()
        assert presented and presented[0][1] == ID

        # And with no id: still 202, still scheduled, nothing recorded.
        status, body = post(host, loop, httpd.DOCUMENT_ROUTE, _graph())
        loop.drain()
        assert (status, body) == (202, {"ok": True, "shown": True})
        assert presented[-1][1] is None
    finally:
        host.stop()
        accessor.forget()


# ---------------------------------------------------------------------------
# A9 -- the live entry, at dispatch
# ---------------------------------------------------------------------------


class _Marshal:
    def call(self, work: Any) -> Any:
        return work()


def _dispatch(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, schedule: Any) -> Any:
    copy = blessed(tmp_path / "tree")
    monkeypatch.setattr(accessor, "blessing", lambda: document.Blessing(True, copy.tree_dir))
    monkeypatch.setattr(accessor, "resolve_nodes", lambda graph: document.Resolution())
    marshal: Any = _Marshal()
    return service._document(marshal, schedule, lambda *a: None, _graph(), ID)


def test_A9_a_failed_schedule_removes_the_entry_it_made(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def broken(work: Any) -> None:
        raise RuntimeError("idle_add failed")

    with pytest.raises(RuntimeError):
        _dispatch(monkeypatch, tmp_path, broken)
    assert outcomes.progress(ID) is None


def test_A9_a_failed_schedule_leaves_an_entry_it_did_not_make(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    outcomes.begin(ID)
    outcomes.mark_shown(ID)

    def broken(work: Any) -> None:
        raise RuntimeError("idle_add failed")

    with pytest.raises(RuntimeError):
        _dispatch(monkeypatch, tmp_path, broken)
    assert outcomes.progress(ID) == "shown", "a retry's failure erased the dialog on screen"


def test_A9_a_redispatch_does_not_downgrade_shown(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    outcomes.begin(ID)
    outcomes.mark_shown(ID)
    _dispatch(monkeypatch, tmp_path, lambda work: None)
    assert outcomes.progress(ID) == "shown"


def test_a_refusal_before_scheduling_makes_no_entry(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(accessor, "blessing", lambda: document.Blessing(False, "no tree is open"))
    marshal: Any = _Marshal()
    service._document(marshal, lambda work: None, lambda *a: None, _graph(), ID)
    assert outcomes.progress(ID) is None


# ---------------------------------------------------------------------------
# A7 -- /visible
# ---------------------------------------------------------------------------


def _visible_host(tmp_path: Path, db: Any) -> Any:
    return running_host(tmp_path / "state", FakeDbState(db=db))


def test_A7_private_and_missing_ids_are_dropped_the_same_way(tmp_path: Path) -> None:
    copy = blessed(tmp_path / "tree")
    db = Tree(
        copy.tree_dir,
        ("person", Record("I9001")),
        ("person", Record("I9002", private=True)),
        ("citation", Record("C9001")),
        ("note", Record("N9001", private=True)),
    )
    asked = {
        "person": ["I9001", "I9002", "I9404", "a1b2c3d4e5f6handle"],
        "citation": ["C9001"],
        "note": ["N9001"],
        "nonsense": ["X1"],
    }
    with _visible_host(tmp_path, db) as (host, loop):
        status, body = post(host, loop, httpd.VISIBLE_ROUTE, {"tree": copy.tree_dir, "ids": asked})
    assert status == 200
    assert body == {"ok": True, "ids": {"person": ["I9001"], "citation": ["C9001"], "note": []}}
    assert "I9002" not in json.dumps(body) and "N9001" not in json.dumps(body)


def test_A7_the_same_tree_by_another_spelling_is_the_same_tree(tmp_path: Path) -> None:
    copy = blessed(tmp_path / "tree")
    db = Tree(copy.tree_dir, ("person", Record("I9001")))
    spelled = str(Path(copy.tree_dir) / ".." / "tree")
    with _visible_host(tmp_path, db) as (host, loop):
        status, body = post(
            host, loop, httpd.VISIBLE_ROUTE, {"tree": spelled, "ids": {"person": ["I9001"]}}
        )
    assert (status, body["ids"]) == (200, {"person": ["I9001"]})


@pytest.mark.parametrize("which", ["different", "unblessed", "closed"])
def test_A7_anything_but_the_same_blessed_open_tree_is_409(tmp_path: Path, which: str) -> None:
    copy = blessed(tmp_path / "tree")
    other = blessed(tmp_path / "other")
    db = Tree(copy.tree_dir, ("person", Record("I9001")))
    if which == "unblessed":
        (Path(copy.tree_dir) / "gramps-live-api-WRITABLE").unlink(missing_ok=True)
        for sentinel in Path(copy.tree_dir).iterdir():
            if sentinel.name != "name.txt":
                sentinel.unlink()
    if which == "closed":
        db.open = False
    tree = other.tree_dir if which == "different" else copy.tree_dir
    with _visible_host(tmp_path, db) as (host, loop):
        status, body = post(
            host, loop, httpd.VISIBLE_ROUTE, {"tree": tree, "ids": {"person": ["I9001"]}}
        )
    assert status == 409
    assert body == {"ok": False, "error": httpd.DIFFERENT_TREE}


def test_A7_a_malformed_request_is_400_not_a_list(tmp_path: Path) -> None:
    copy = blessed(tmp_path / "tree")
    with _visible_host(tmp_path, Tree(copy.tree_dir)) as (host, loop):
        for payload in ({}, {"tree": copy.tree_dir}, {"tree": 3, "ids": {}}):
            status, body = post(host, loop, httpd.VISIBLE_ROUTE, payload)
            assert status == 400 and "ids" not in body


def test_visible_ids_refuses_off_the_main_thread() -> None:
    failures: list[BaseException] = []

    def call() -> None:
        try:
            accessor.visible_ids("t", {})
        except BaseException as failure:
            failures.append(failure)

    thread = threading.Thread(target=call)
    thread.start()
    thread.join()
    assert failures and isinstance(failures[0], mainthread.WrongThread)
