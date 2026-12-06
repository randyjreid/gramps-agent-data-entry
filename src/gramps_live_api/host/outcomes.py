"""What happened to one proposal, from the three sources that can vouch for it.

⭐ **Due-out M1.** ``approve_document`` answers *shown* and returns, so every
write ended with somebody asking the owner *did it go through?* This module is
what lets ``document_status`` answer that without asking, and without
``approve_document`` ever waiting.

**Three sources, each used only for what it can vouch for:**

- **The intent journal** is written before ``writer.write`` and fsynced, and its
  failure already refuses the write. It carries the proposal id, so it vouches
  that a write MAY have happened, and once completed, what it did.
- **The running host's memory** (``PROGRESS``) vouches that a proposal is in
  progress right now. A Gramps that closed, crashed or restarted has no entry.
- **Ended records**, under the host's state directory, say how a proposal ended.
  They are a convenience and not durable: losing one makes the answer
  *unknown*, never *wrong*.

⛔ **The reader's rule: a state is reported only when something positively
vouches for it; otherwise it is unknown.** Once a write may have happened, only
a recorded end can say what it did. ``decide`` is that rule, as a pure function,
so the table of every combination runs on the core CI leg.

⚠️ **Nothing here spells the database and nothing here can refuse a write.**
Every function that touches the disk swallows its own failure: a status record
that could veto the write it describes would be a new, unreported write veto.
"""

from __future__ import annotations

import datetime
import json
import os
import threading
from collections.abc import Iterable, Mapping
from typing import Any

from gramps_live_api.core import proposals
from gramps_live_api.host import paths

# -- the states -------------------------------------------------------------

PENDING = "pending"
DISPATCHED = "dispatched"
SHOWN = "shown"
WRITTEN = "written"
UNCHANGED = "unchanged"
CANCELLED = "cancelled"
REFUSED = "refused"
FAILED = "failed"
UNKNOWN = "unknown"
WITHDRAWN = "withdrawn"
"""A STORE fact (M3), so it is not in ``ENDED_STATES``: nothing ended in Gramps."""

ENDED_STATES = (WRITTEN, UNCHANGED, CANCELLED, REFUSED, FAILED)
"""What an ended record may say. ⛔ Anything else read back is ignored."""

# -- the reasons, fixed strings and never free text --------------------------

IN_FLIGHT = "in-flight"
TARGET_REFUSED = "target-refused"
NOT_BLESSED = "not-blessed"
NO_BACKUP = "no-backup"
ERROR = "error"
TREE_CHANGED = "tree-changed"
INTENT_NOT_RECORDED = "intent-not-recorded"
STILL_HANDLING = "still-handling"
END_NOT_RECORDED = "end-not-recorded"
NOT_HANDLED = "claimed-not-handled"
COMMITS_NOT_RECORDED = "commits-not-recorded"
JOURNAL_NOT_FOUND = "journal-not-found"
STALE = "stale"
"""An edit's expectation about the tree failed after the dialog (C2 PR 1)."""
DATE_UNREADABLE = "date-unreadable"
"""A date EDIT the writer cannot read as a date, refused before the backup (C2 PR 2)."""
DATE_UNCHANGED = "date-unchanged"
"""A date EDIT whose stored form is the date already there, refused before the backup."""

DIRECTORY = "outcomes"
"""Under the host's state directory. ⚠️ Not inside the tree: an ended record
names no person and holds no tree data beyond Gramps IDs, and it must be
writable even when the refusal was that the tree could not be written."""

ENDED = "ended"
_STEPS = (ENDED,)

JOURNAL_SUFFIX = "-document"
"""The tail every document journal's stem already carries."""

# -- the live entry -----------------------------------------------------------

_LOCK = threading.Lock()
PROGRESS: dict[str, str] = {}
"""Proposal id to ``dispatched`` or ``shown``, for THIS process only.

⚠️ **Process memory on purpose.** A Gramps that closed or crashed takes it with
it, so a stale "in progress" cannot outlive the thing it describes -- which is
exactly what an on-disk marker would do."""


def valid(proposal_id: object) -> bool:
    """Whether ``proposal_id`` is the shape ``proposals.new_session`` mints."""
    return isinstance(proposal_id, str) and proposals._ID.fullmatch(proposal_id) is not None


def begin(proposal_id: str) -> bool:
    """Mark ``dispatched`` only if there is no entry. Returns whether one was created.

    ⛔ **Never overwrites.** Dispatching the same id again -- a lost 202 retried
    -- must not downgrade a dialog the owner is reading from ``shown`` back to
    ``dispatched``.
    """
    with _LOCK:
        if proposal_id in PROGRESS:
            return False
        PROGRESS[proposal_id] = DISPATCHED
        return True


def mark_shown(proposal_id: str) -> None:
    with _LOCK:
        PROGRESS[proposal_id] = SHOWN


def end(proposal_id: str) -> None:
    with _LOCK:
        PROGRESS.pop(proposal_id, None)


def progress(proposal_id: str) -> str | None:
    with _LOCK:
        return PROGRESS.get(proposal_id)


# -- ended records -------------------------------------------------------------


def path_for(directory: str, proposal_id: str, step: str) -> str:
    """Where ``step`` for ``proposal_id`` lives. ⛔ Refuses an id of the wrong shape.

    The id is agent-supplied text joined into a filename, so it is refused by
    SHAPE, the rule ``core.proposals`` already applies to its own store.
    """
    if not valid(proposal_id):
        raise ValueError(f"{proposal_id!r} is not the name of a document proposal")
    if step not in _STEPS:
        raise ValueError(f"{step!r} is not a step this records")
    return os.path.join(directory, f"{proposal_id}-{step}.json")


def state_for(commits: object) -> str | None:
    """⛔ ONE rule for E12 to E14 and for the reader: written if commits > 0, else unchanged.

    ``None`` when the count is missing or not a count, which the reader turns
    into *unknown*: a write whose size nobody recorded is not "unchanged".
    """
    if isinstance(commits, bool) or not isinstance(commits, int):
        return None
    return WRITTEN if commits > 0 else UNCHANGED


def record_ended(
    directory: str, proposal_id: str, state: str, reason: str | None = None, **fields: Any
) -> bool:
    """Write how ``proposal_id`` ended. ⛔ Never raises; returns whether it landed.

    Owner-only temporary file, then ``os.replace``, so a reader sees either the
    old record or the new one. **No fsync**: this is a convenience, and losing
    it reads *unknown*, never wrong.
    """
    try:
        if state not in ENDED_STATES:
            return False
        path = path_for(directory, proposal_id, ENDED)
        record: dict[str, Any] = {
            "state": state,
            "utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }
        if reason is not None:
            record["reason"] = reason
        record.update(fields)
        os.makedirs(directory, exist_ok=True)
        partial = path + ".partial"
        paths.create_file_owner_only(partial)
        with open(partial, "w", encoding="utf-8") as handle:
            json.dump(record, handle, ensure_ascii=False, sort_keys=True)
        os.replace(partial, path)
        return True
    except Exception:
        return False


def read_ended(directory: str, proposal_id: str) -> dict[str, Any] | None:
    """The ended record, or ``None`` if there is none or it is not one. Never raises."""
    try:
        with open(path_for(directory, proposal_id, ENDED), encoding="utf-8") as handle:
            record = json.load(handle)
    except Exception:
        return None
    if not isinstance(record, dict) or record.get("state") not in ENDED_STATES:
        return None
    return record


# -- journals ---------------------------------------------------------------------


def journal_stem(stamp: str, suffix: str, proposal_id: str | None) -> str:
    """``<stamp>-<uuid8>-<id>-document``, or the pre-G1 name when there is no id."""
    if proposal_id is None:
        return f"{stamp}-{suffix}{JOURNAL_SUFFIX}"
    return f"{stamp}-{suffix}-{proposal_id}{JOURNAL_SUFFIX}"


JOURNAL_FIELDS = (
    "write_confirmed",
    "created",
    "attached_to_existing",
    "commits",
    "tree",
    "edited_existing",
    "deleted_existing",
)
"""⛔ The only fields the reader takes from a journal. The graph and the preview
it also holds are the owner's data and are never read here.

⭐ ``edited_existing`` names the records an edit changed (plan C2). A journal
written for a proposal without edits has none, and it reads as nothing.
``deleted_existing`` names the events a link edit deleted (plan G4), the same way."""


def find_journals(
    tree_dirs: Iterable[str], proposal_id: str, undo_directory: str
) -> list[tuple[str, dict[str, Any]]]:
    """Every journal for ``proposal_id`` under each tree's undo directory.

    Returns ``(file name, the JOURNAL_FIELDS)``. ⛔ A file must CARRY the id, not
    merely be named for it. Unreadable files are skipped: they are not this
    proposal's as far as anything here can prove, and the intent rule below is
    what keeps a lost file from reading as success.
    """
    if not valid(proposal_id):
        return []
    tail = f"-{proposal_id}{JOURNAL_SUFFIX}.json"
    seen: set[str] = set()
    found: list[tuple[str, dict[str, Any]]] = []
    for tree_dir in tree_dirs:
        if not tree_dir:
            continue
        directory = os.path.join(tree_dir, undo_directory)
        try:
            names = sorted(os.listdir(directory))
        except OSError:
            continue
        for name in names:
            if not name.endswith(tail):
                continue
            path = os.path.join(directory, name)
            key = os.path.normcase(os.path.realpath(path))
            if key in seen:
                continue
            seen.add(key)
            try:
                with open(path, encoding="utf-8") as handle:
                    record = json.load(handle)
            except Exception:
                continue
            if not isinstance(record, dict) or record.get("proposal_id") != proposal_id:
                continue
            found.append((name, {field: record.get(field) for field in JOURNAL_FIELDS}))
    return found


def _is_intent(journal: Mapping[str, Any]) -> bool:
    return journal.get("write_confirmed") is False


def _stem(name: str) -> str:
    return name[: -len(".json")] if name.endswith(".json") else name


def _ids(value: object) -> dict[str, list[str]]:
    if not isinstance(value, dict):
        return {}
    return {
        str(kind): [str(each) for each in ids]
        for kind, ids in value.items()
        if isinstance(ids, list) and ids
    }


def _merge(into: dict[str, list[str]], more: dict[str, list[str]]) -> None:
    for kind, ids in more.items():
        bucket = into.setdefault(kind, [])
        bucket.extend(each for each in ids if each not in bucket)


# -- the reader's rule ------------------------------------------------------------


def decide(
    proposal_id: str,
    *,
    journals: Iterable[tuple[str, Mapping[str, Any]]],
    ended: Mapping[str, Any] | None,
    live: str | None,
    store: str | None,
) -> dict[str, Any]:
    """The state, from what vouches for it. First match wins.

    ``journals`` is ``find_journals``' answer; ``ended`` the ended record;
    ``live`` the host's entry; ``store`` is ``"pending"``, ``"claimed"``,
    ``"withdrawn"`` or ``None``. Returns the answer before the privacy check: ``created`` and
    ``attached`` here are unchecked and carry a ``trees`` key the caller uses
    and never returns.

    1. **Any intent with no recorded end makes the answer unknown**, whatever
       else exists (BQ-1). An intent is *voided* only by the E10 record naming
       that exact file, and *covered* only by an E14 record naming that exact
       stem. A completed journal beside an uncovered intent is a first attempt
       beside a second that may have changed the tree.
    2. **Otherwise completed journals, and covered intents:** written if any
       commits > 0, unchanged if all are 0, unknown if any count is missing.
       ⭐ A completed journal is authoritative even when its directory entry
       was not flushed -- ``write_journal`` replaces the file before it learns
       that (BQ-2) -- and ``journal_completed`` then comes from the ended
       record, which recorded the verdict.
    3. **Otherwise an ended record** that is not a write: its state. An ended
       record claiming a write with no journal at all reads unknown.
    4. **Otherwise the live entry.**
    5. **Otherwise the store:** pending, a claim nothing handled (unknown), or
       withdrawn. ⛔ Withdrawn is checked LAST: a journal, an ended record or a
       live entry outranks it, so a withdrawal never reads as having undone a
       dialog or a write (M3, W3).
    """
    ended = dict(ended) if ended else None
    voided = str(ended.get("void_intent") or "") if ended else ""
    covering = ""
    if ended and ended.get("state") in (WRITTEN, UNCHANGED):
        covering = str(ended.get("journal") or "")

    completed: list[Mapping[str, Any]] = []
    completed_stems: set[str] = set()
    covered = False
    uncovered = False
    for name, journal in journals:
        if _is_intent(journal):
            if voided and name == voided:
                continue
            if covering and _stem(name) == covering:
                covered = True
                continue
            uncovered = True
        else:
            completed.append(journal)
            completed_stems.add(_stem(name))

    answer: dict[str, Any] = {"proposal_id": proposal_id}

    if uncovered:
        answer.update(
            state=UNKNOWN,
            reason=STILL_HANDLING if live is not None else END_NOT_RECORDED,
            detail=(
                "the write may have happened and its end was not recorded; "
                "check the tree before proposing again"
            ),
        )
        return answer

    if completed or covered:
        states: list[str | None] = [state_for(j.get("commits")) for j in completed]
        created: dict[str, list[str]] = {}
        attached: dict[str, list[str]] = {}
        edited: dict[str, list[str]] = {}
        deleted: dict[str, list[str]] = {}
        trees: list[str] = []
        for journal in completed:
            _merge(created, _ids(journal.get("created")))
            _merge(attached, _ids(journal.get("attached_to_existing")))
            _merge(edited, _ids(journal.get("edited_existing")))
            _merge(deleted, _ids(journal.get("deleted_existing")))
            trees.append(str(journal.get("tree") or ""))
        if covered and ended is not None:
            states.append(state_for(ended.get("commits")))
            _merge(created, _ids(ended.get("created")))
            _merge(attached, _ids(ended.get("attached")))
            _merge(edited, _ids(ended.get("edited")))
            _merge(deleted, _ids(ended.get("deleted")))
            trees.append(str(ended.get("tree") or ""))
        if any(state is None for state in states):
            answer.update(state=UNKNOWN, reason=COMMITS_NOT_RECORDED)
            return answer
        answer["state"] = WRITTEN if WRITTEN in states else UNCHANGED
        answer["created"] = created
        answer["attached"] = attached
        # ⛔ BR-3: ``edited`` only when a write edited something, so every answer
        # for a proposal without edits is exactly what it was.
        if edited:
            answer["edited"] = edited
        # ⛔ Plan G4, the same rule: ``deleted`` only when a write deleted something.
        if deleted:
            answer["deleted"] = deleted
        answer["trees"] = [tree for tree in dict.fromkeys(trees) if tree]
        if covered:
            answer["journal_completed"] = False
        elif (
            ended is not None
            and covering in completed_stems
            and isinstance(ended.get("journal_completed"), bool)
        ):
            # ⛔ Only from the record naming THIS journal's stem: another
            # dispatch's record cannot vouch for this file's directory entry.
            answer["journal_completed"] = ended["journal_completed"]
        return answer

    if ended is not None:
        state = ended.get("state")
        if state in (WRITTEN, UNCHANGED):
            answer.update(state=UNKNOWN, reason=JOURNAL_NOT_FOUND)
            return answer
        answer["state"] = state
        if isinstance(ended.get("reason"), str):
            answer["reason"] = ended["reason"]
        if isinstance(ended.get("detail"), str):
            answer["detail"] = ended["detail"]
        return answer

    if live in (DISPATCHED, SHOWN):
        answer["state"] = live
        return answer

    if store == PENDING:
        answer["state"] = PENDING
        return answer
    if store == "claimed":
        answer.update(
            state=UNKNOWN,
            reason=NOT_HANDLED,
            detail="handed to Gramps, nothing recorded, and Gramps is not handling it now",
        )
        return answer
    if store == WITHDRAWN:
        answer["state"] = WITHDRAWN
        return answer

    raise proposals.ProposalNotFound(f"no document proposal called {proposal_id!r}")


# -- privacy-checked ids ------------------------------------------------------------

COLLECTION_KINDS = {
    "people": "person",
    "events": "event",
    "places": "place",
    "families": "family",
    "citations": "citation",
    "notes": "note",
    "sources": "source",
    "media": "media",
}
"""The writer's collection names, to the kinds ``accessor.visible_ids`` checks."""
