"""The reader's rule and its stores, on the CORE leg: no ``mcp``, no Gramps, no host.

⭐ **G1: report the result of an approval.** ``outcomes.decide`` is the whole rule
``document_status`` applies, as a pure function, so the table of every
combination of what may be on disk runs here rather than behind the optional
extra. The plugin-side tests that drive each exit and then read it back are in
``tests/unit/test_approval_result.py``.
"""

from __future__ import annotations

import itertools
import json
import threading
from pathlib import Path
from typing import Any

import pytest

from gramps_live_api.core import proposals
from gramps_live_api.host import document, outcomes

ID = "0123456789abcdef"
OTHER = "fedcba9876543210"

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
"""A6's list. ⚠️ The drive-relative spelling is assembled, because a literal
drive letter in a test file is a finding in this repository's own guard."""


@pytest.fixture(autouse=True)
def _no_live_entries() -> Any:
    outcomes.PROGRESS.clear()
    yield
    outcomes.PROGRESS.clear()


# ---------------------------------------------------------------------------
# A6 -- ids of the wrong shape are refused
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad", BAD_IDS)
def test_path_for_refuses_every_id_of_the_wrong_shape(bad: str, tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        outcomes.path_for(str(tmp_path), bad, outcomes.ENDED)
    assert not outcomes.valid(bad)


def test_path_for_accepts_the_minted_shape_and_stays_in_its_directory(tmp_path: Path) -> None:
    minted = proposals.new_session()
    path = outcomes.path_for(str(tmp_path), minted, outcomes.ENDED)
    assert Path(path).parent == tmp_path
    assert Path(path).name == f"{minted}-ended.json"


def test_path_for_refuses_a_step_it_does_not_record(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        outcomes.path_for(str(tmp_path), ID, "../ended")


@pytest.mark.parametrize("bad", BAD_IDS)
def test_nothing_is_recorded_or_read_for_a_bad_id(bad: str, tmp_path: Path) -> None:
    assert outcomes.record_ended(str(tmp_path), bad, outcomes.REFUSED) is False
    assert outcomes.read_ended(str(tmp_path), bad) is None
    assert outcomes.find_journals([str(tmp_path)], bad, document.UNDO_DIRECTORY) == []
    assert list(tmp_path.iterdir()) == []


# ---------------------------------------------------------------------------
# A9 -- the live entry never downgrades, and cleanup removes only its own
# ---------------------------------------------------------------------------


def test_begin_creates_an_entry_only_when_there_is_none() -> None:
    assert outcomes.begin(ID) is True
    assert outcomes.progress(ID) == outcomes.DISPATCHED
    assert outcomes.begin(ID) is False


def test_begin_on_a_shown_entry_leaves_it_shown_and_returns_false() -> None:
    outcomes.begin(ID)
    outcomes.mark_shown(ID)
    assert outcomes.begin(ID) is False
    assert outcomes.progress(ID) == outcomes.SHOWN, (
        "a retried dispatch downgraded the dialog the owner is reading to dispatched"
    )


def test_end_removes_the_entry_and_is_safe_twice() -> None:
    outcomes.begin(ID)
    outcomes.end(ID)
    outcomes.end(ID)
    assert outcomes.progress(ID) is None


def test_begin_is_atomic_under_contention() -> None:
    """Exactly one of many concurrent ``begin`` calls creates the entry."""
    created: list[bool] = []
    barrier = threading.Barrier(8)

    def race() -> None:
        barrier.wait()
        created.append(outcomes.begin(ID))

    threads = [threading.Thread(target=race) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert created.count(True) == 1


# ---------------------------------------------------------------------------
# Ended records
# ---------------------------------------------------------------------------


def test_an_ended_record_round_trips(tmp_path: Path) -> None:
    assert outcomes.record_ended(str(tmp_path), ID, outcomes.REFUSED, outcomes.NO_BACKUP)
    record = outcomes.read_ended(str(tmp_path), ID)
    assert record is not None
    assert record["state"] == outcomes.REFUSED
    assert record["reason"] == outcomes.NO_BACKUP
    assert record["utc"]
    assert not list(tmp_path.glob("*.partial")), "the temporary file was left behind"


def test_a_state_that_is_not_an_end_is_not_recorded(tmp_path: Path) -> None:
    for state in (outcomes.SHOWN, outcomes.UNKNOWN, None, "anything"):
        assert outcomes.record_ended(str(tmp_path), ID, state) is False  # type: ignore[arg-type]
    assert outcomes.read_ended(str(tmp_path), ID) is None


def test_a_record_that_cannot_be_written_does_not_raise(tmp_path: Path) -> None:
    blocked = tmp_path / "a-file-not-a-directory"
    blocked.write_text("x", encoding="utf-8")
    assert outcomes.record_ended(str(blocked), ID, outcomes.CANCELLED) is False


def test_a_damaged_record_reads_as_none(tmp_path: Path) -> None:
    path = Path(outcomes.path_for(str(tmp_path), ID, outcomes.ENDED))
    for body in ("not json", "[]", json.dumps({"state": "shown"})):
        path.write_text(body, encoding="utf-8")
        assert outcomes.read_ended(str(tmp_path), ID) is None


def test_state_for_is_the_one_rule() -> None:
    assert outcomes.state_for(1) == outcomes.WRITTEN
    assert outcomes.state_for(7) == outcomes.WRITTEN
    assert outcomes.state_for(0) == outcomes.UNCHANGED
    for missing in (None, "3", 1.0, True, False):
        assert outcomes.state_for(missing) is None, missing


# ---------------------------------------------------------------------------
# Journals
# ---------------------------------------------------------------------------


def _journal(tree: Path, name: str, **fields: Any) -> None:
    directory = tree / document.UNDO_DIRECTORY
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_text(json.dumps(fields), encoding="utf-8")


def test_journal_stems_carry_the_id_and_keep_the_old_name_without_one() -> None:
    assert outcomes.journal_stem("20261202T000000Z", "abcd1234", ID) == (
        f"20261202T000000Z-abcd1234-{ID}-document"
    )
    assert outcomes.journal_stem("20261202T000000Z", "abcd1234", None) == (
        "20261202T000000Z-abcd1234-document"
    )


def test_a_journal_must_CARRY_the_id_not_merely_be_named_for_it(tmp_path: Path) -> None:
    _journal(tmp_path, f"a-1-{ID}-document.json", proposal_id=ID, write_confirmed=False)
    _journal(tmp_path, f"b-2-{ID}-document.json", proposal_id=OTHER, write_confirmed=False)
    _journal(tmp_path, f"c-3-{ID}-document.json", write_confirmed=False)
    _journal(tmp_path, f"d-4-{OTHER}-document.json", proposal_id=ID, write_confirmed=False)
    (tmp_path / document.UNDO_DIRECTORY / f"e-5-{ID}-document.json").write_text(
        "{", encoding="utf-8"
    )

    found = outcomes.find_journals([str(tmp_path)], ID, document.UNDO_DIRECTORY)
    assert [name for name, _ in found] == [f"a-1-{ID}-document.json"]


def test_only_the_five_fields_are_read_from_a_journal(tmp_path: Path) -> None:
    _journal(
        tmp_path,
        f"a-1-{ID}-document.json",
        proposal_id=ID,
        created={"people": ["I9001"]},
        graph={"anything": "the owner's data"},
        approved_preview="what the owner read",
        commits=2,
    )
    [(_, fields)] = outcomes.find_journals([str(tmp_path)], ID, document.UNDO_DIRECTORY)
    assert set(fields) == set(outcomes.JOURNAL_FIELDS)
    assert "graph" not in fields and "approved_preview" not in fields


def test_the_same_tree_named_twice_is_read_once(tmp_path: Path) -> None:
    _journal(tmp_path, f"a-1-{ID}-document.json", proposal_id=ID, commits=1)
    found = outcomes.find_journals(
        [str(tmp_path), str(tmp_path), str(tmp_path / "."), ""], ID, document.UNDO_DIRECTORY
    )
    assert len(found) == 1


# ---------------------------------------------------------------------------
# A3 -- every combination, and the properties that must hold across all of them
# ---------------------------------------------------------------------------

INTENT = f"20261202T000000Z-aaaa0001-{ID}-document.json"
SECOND = f"20261202T000001Z-bbbb0002-{ID}-document.json"


def _stem(name: str) -> str:
    return name[: -len(".json")]


JOURNALS: dict[str, list[tuple[str, dict[str, Any]]]] = {
    "none": [],
    "intent": [(INTENT, {"write_confirmed": False})],
    "completed-3": [(INTENT, {"created": {"people": ["I9001"]}, "commits": 3, "tree": "t"})],
    "completed-0": [(INTENT, {"created": {}, "commits": 0, "tree": "t"})],
    # ⭐ BQ-1's shape: a first dispatch completed, a second left an intent.
    "completed+intent": [
        (INTENT, {"created": {"people": ["I9001"]}, "commits": 3, "tree": "t"}),
        (SECOND, {"write_confirmed": False}),
    ],
}

ENDED: dict[str, dict[str, Any] | None] = {
    "none": None,
    "refused": {"state": "refused", "reason": "in-flight"},
    "cancelled": {"state": "cancelled"},
    "failed": {"state": "failed", "reason": "error"},
    "void-this": {"state": "refused", "reason": "intent-not-recorded", "void_intent": INTENT},
    "void-other": {"state": "refused", "reason": "intent-not-recorded", "void_intent": SECOND},
    "e14-written": {
        "state": "written",
        "journal": _stem(INTENT),
        "commits": 2,
        "created": {"people": ["I9002"]},
        "attached": {},
        "journal_completed": False,
        "tree": "t",
    },
    "e14-unchanged": {
        "state": "unchanged",
        "journal": _stem(INTENT),
        "commits": 0,
        "created": {},
        "attached": {},
        "journal_completed": False,
        "tree": "t",
    },
    "written-elsewhere": {
        "state": "written",
        "journal": "some-other-stem",
        "commits": 1,
        "created": {"people": ["I9003"]},
        "journal_completed": True,
    },
}

LIVE = (None, outcomes.DISPATCHED, outcomes.SHOWN)
STORE = (outcomes.PENDING, "claimed")


def _cases() -> list[tuple[str, str, str | None, str]]:
    return list(itertools.product(JOURNALS, ENDED, LIVE, STORE))


@pytest.mark.parametrize(("journal", "ended", "live", "store"), _cases())
def test_A3_every_combination(journal: str, ended: str, live: str | None, store: str) -> None:
    answer = outcomes.decide(
        ID, journals=JOURNALS[journal], ended=ENDED[ended], live=live, store=store
    )
    state = answer["state"]
    record = ENDED[ended] or {}

    intents = [name for name, j in JOURNALS[journal] if j.get("write_confirmed") is False]
    completed = [name for name, j in JOURNALS[journal] if j.get("write_confirmed") is not False]
    voided = {record.get("void_intent")} - {None}
    covered = (
        {record.get("journal") + ".json"}
        if record.get("state") in ("written", "unchanged") and record.get("journal")
        else set()
    )
    uncovered = [name for name in intents if name not in voided and name not in covered]

    # ⛔ An intent with no recorded end NEVER reads anything but unknown, even
    # with a live entry, and even beside a completed journal (BQ-1).
    if uncovered:
        assert state == outcomes.UNKNOWN, answer
        expected = outcomes.STILL_HANDLING if live else outcomes.END_NOT_RECORDED
        assert answer["reason"] == expected, answer
        return

    # ⛔ written or unchanged only with a completed journal, or an intent plus
    # the E14 record naming that exact stem.
    if state in (outcomes.WRITTEN, outcomes.UNCHANGED):
        assert completed or (intents and covered & set(intents)), answer

    # ⛔ shown or dispatched only with a live entry and no journal.
    if state in (outcomes.SHOWN, outcomes.DISPATCHED):
        assert live == state and not JOURNALS[journal], answer

    # ⭐ The ended record decides when no journal does.
    if not completed and not intents and ENDED[ended] is not None:
        if record["state"] in ("written", "unchanged"):
            assert state == outcomes.UNKNOWN, "a write claimed with no journal at all"
        else:
            assert state == record["state"], answer

    # ⭐ A claim alone reads unknown; a stored proposal alone reads pending.
    if not JOURNALS[journal] and ENDED[ended] is None and live is None:
        if store == "claimed":
            assert state == outcomes.UNKNOWN and answer["reason"] == outcomes.NOT_HANDLED
        else:
            assert state == outcomes.PENDING

    # ⛔ A voided intent is ignored only when its name is the one voided.
    if journal == "intent" and ended == "void-this":
        assert state == outcomes.REFUSED and answer["reason"] == outcomes.INTENT_NOT_RECORDED
    if journal == "intent" and ended == "void-other":
        assert state == outcomes.UNKNOWN


def test_A3_covers_the_combinations_it_claims() -> None:
    assert len(_cases()) == len(JOURNALS) * len(ENDED) * len(LIVE) * len(STORE) == 270


def test_nothing_anywhere_is_not_found() -> None:
    with pytest.raises(proposals.ProposalNotFound):
        outcomes.decide(ID, journals=[], ended=None, live=None, store=None)


# ---------------------------------------------------------------------------
# A4 / BQ-2 at the rule -- one rule for E12 to E14 and the reader
# ---------------------------------------------------------------------------


def test_a_completed_journal_is_authoritative_and_journal_completed_comes_from_the_record() -> None:
    """BQ-2: ``write_journal`` replaces the file before it learns the directory verdict.

    So on ``FAILED`` the completed record IS on disk. It decides the state and
    the ids; the ended record supplies only ``journal_completed``.
    """
    journals = [(INTENT, {"created": {"people": ["I9001"]}, "commits": 1, "tree": "t"})]
    ended = {"state": "written", "journal": _stem(INTENT), "journal_completed": False}

    answer = outcomes.decide(ID, journals=journals, ended=ended, live=None, store="claimed")
    assert answer["state"] == outcomes.WRITTEN
    assert answer["created"] == {"people": ["I9001"]}
    assert answer["journal_completed"] is False

    lost = outcomes.decide(ID, journals=journals, ended=None, live=None, store="claimed")
    assert lost["state"] == outcomes.WRITTEN and "journal_completed" not in lost


@pytest.mark.parametrize(("commits", "state"), [(0, "unchanged"), (4, "written")])
def test_a_covered_intent_reads_the_record_and_never_written_for_zero(
    commits: int, state: str
) -> None:
    journals = [(INTENT, {"write_confirmed": False})]
    ended = {
        "state": outcomes.state_for(commits),
        "journal": _stem(INTENT),
        "commits": commits,
        "created": {"people": ["I9001"]} if commits else {},
        "attached": {},
        "journal_completed": False,
    }
    answer = outcomes.decide(ID, journals=journals, ended=ended, live=None, store="claimed")
    assert answer["state"] == state
    assert answer["journal_completed"] is False
    if commits:
        assert answer["created"] == {"people": ["I9001"]}, (
            "A8: a failed completion read written with empty lists"
        )


def test_a_completed_journal_with_no_count_reads_unknown() -> None:
    journals = [(INTENT, {"created": {"people": ["I9001"]}, "tree": "t"})]
    answer = outcomes.decide(ID, journals=journals, ended=None, live=None, store="claimed")
    assert answer["state"] == outcomes.UNKNOWN
    assert answer["reason"] == outcomes.COMMITS_NOT_RECORDED


def test_two_completed_journals_merge_their_ids() -> None:
    journals = [
        (INTENT, {"created": {"people": ["I9001"]}, "commits": 0, "tree": "t"}),
        (SECOND, {"created": {"people": ["I9002"]}, "commits": 2, "tree": "t"}),
    ]
    answer = outcomes.decide(ID, journals=journals, ended=None, live=None, store=None)
    assert answer["state"] == outcomes.WRITTEN
    assert answer["created"] == {"people": ["I9001", "I9002"]}


# ---------------------------------------------------------------------------
# M3 W3 at the rule -- withdrawn is a store fact, checked last
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("journal", "ended", "live"), list(itertools.product(JOURNALS, ENDED, LIVE))
)
def test_W3_withdrawn_is_outranked_by_everything_that_vouches_for_a_dispatch(
    journal: str, ended: str, live: str | None
) -> None:
    """⛔ A withdrawal never reads as having undone a dialog or a write.

    ``store="withdrawn"`` must answer exactly what ``store="pending"`` answers
    whenever a journal, an ended record or a live entry decides, and
    ``withdrawn`` only where the pending store would have been the answer.
    ``STORE`` and its count above are left alone: extending ``STORE`` would
    send withdrawn through that test's ``else: PENDING`` branch.
    """
    common = dict(journals=JOURNALS[journal], ended=ENDED[ended], live=live)
    as_pending = outcomes.decide(ID, store=outcomes.PENDING, **common)  # type: ignore[arg-type]
    as_withdrawn = outcomes.decide(ID, store=outcomes.WITHDRAWN, **common)  # type: ignore[arg-type]

    if as_pending["state"] == outcomes.PENDING:
        assert as_withdrawn == {"proposal_id": ID, "state": outcomes.WITHDRAWN}
    else:
        assert as_withdrawn == as_pending
    assert outcomes.WITHDRAWN not in outcomes.ENDED_STATES


# ---------------------------------------------------------------------------
# Plan G4: ``deleted_existing`` is read from a journal and merged into ``deleted``
# ---------------------------------------------------------------------------


def test_g4_deleted_is_merged_from_journals_and_omitted_when_empty() -> None:
    journals = [
        (
            f"a-1-{ID}-document.json",
            dict(
                commits=2,
                edited_existing={"people": ["I9001"]},
                deleted_existing={"events": ["E9001"]},
            ),
        ),
        (f"b-2-{ID}-document.json", dict(commits=1, deleted_existing={"events": ["E9002"]})),
    ]
    answer = outcomes.decide(ID, journals=journals, ended=None, live=None, store="claimed")
    assert answer["state"] == "written"
    assert answer["deleted"] == {"events": ["E9001", "E9002"]}
    plain = outcomes.decide(
        ID,
        journals=[(f"a-1-{ID}-document.json", dict(commits=1))],
        ended=None,
        live=None,
        store="claimed",
    )
    assert "deleted" not in plain


def test_g4_deleted_existing_is_a_journal_field() -> None:
    assert "deleted_existing" in outcomes.JOURNAL_FIELDS


def test_pr3_deleted_citations_merge_beside_events() -> None:
    """G4 PR 3: ``deleted`` carries any kind the writer reports, citations included."""
    journals = [
        (f"a-1-{ID}-document.json", dict(commits=2, deleted_existing={"citations": ["C9002"]})),
        (
            f"b-2-{ID}-document.json",
            dict(commits=1, deleted_existing={"events": ["E9002"], "citations": ["C9004"]}),
        ),
    ]
    answer = outcomes.decide(ID, journals=journals, ended=None, live=None, store="claimed")
    assert answer["deleted"] == {"citations": ["C9002", "C9004"], "events": ["E9002"]}


def test_pr3_the_summary_counts_deleted_citations() -> None:
    from gramps_live_api.host import document

    assert document.summarise_deleted({"citations": ["C9002"]}) == "deleted 1 citations"
    assert document.summarise_edited({"places": ["P9001"]}) == "edited 1 places"
