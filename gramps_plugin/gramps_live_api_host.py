"""The hook Gramps fires at startup, and the smallest thing it could be.

⚠️ **Nothing here is imported at module level from ``gramps`` or ``gi``, and that
is deliberate rather than tidy.** Every Gramps-shaped line lives inside
``load_on_reg``, so this module imports on an ordinary machine and
``tests/unit/test_host_plugin.py`` exercises ``start_host`` -- the whole plugin
half except the three lines that reach ``gi`` and Gramps' signal. What CI cannot
cover is then three lines instead of a file.

⚠️ **``load_on_reg`` swallows exceptions and the all-in-one build has no
console.** R8's accepted risk 2. So this never raises: the ordinary failure goes
to ``host.log`` through ``service.start_and_report``, and the failure that
happens BEFORE the package is importable -- a wrong junction, a moved checkout --
goes through ``_last_resort_note``, which is the only reason this file computes a
path of its own.

⚠️ **The hook fires with NO TREE OPEN.** ``uistate`` is ``None`` and
``dbstate.db`` is a ``DummyDb``; the probe measured both. So the host starts in
that state and learns about a tree from ``database-changed``.

⚠️ **This source must parse on Python 3.10 and will execute on Python 3.14.** The
AIO ships 3.14.4 and this repository's gates run 3.10-3.12, so neither end is
observable from the other. The stdlib used here is deliberately ancient -- ``os``,
``sys``, ``traceback`` -- because ``mypy src`` does not reach this directory and
nothing else would catch a call that arrived after the floor.
"""

import contextlib
import dataclasses
import os
import sys
import traceback
import uuid

DIRECTORY_NAME = "gramps-live-api"
LOG_FILE = "host.log"
"""⚠️ Duplicated from ``gramps_live_api.host.paths`` ON PURPOSE, and pinned by
test. The one failure this file exists to make visible is the one where that
module cannot be imported, so the last-resort writer cannot ask it where to
write. ``tests/unit/test_host_plugin.py`` asserts the two answers agree, which is
what stops the copy drifting into a second directory nobody looks in."""

NAME_FILE = "name.txt"
"""What Gramps calls a tree, read as a FILE rather than through the database.

⛔ This module may not touch ``dbstate.db`` -- it is host code by the rule in
``tests/fixtures/host_sources.py`` -- so the backup directory is named from the
tree's own ``name.txt``, which is an ordinary file read.

⚠️ **This constant was missing at first and the failure was invisible.**
``_tree_name`` referenced it, raised ``NameError``, and the broad ``except``
below returned the fallback -- so every backup would have landed in a directory
called ``tree``. A test asserting the POSITIVE case caught it; one asserting only
the fallback would have passed."""

_IN_FLIGHT = {"present": False, "id": None}
"""Whether an approval is already on screen, and which proposal. ⛔ One at a time.

⭐ **The id is held so a refusal can tell a RETRY from a second proposal.** The
same proposal dispatched again -- a lost 202 retried -- is refused and records
nothing, so the dialog the owner is reading keeps reading ``shown``.

⚠️ **This is a bound on a class, not a fix for an instance.** Four review rounds
found four different consequences of two approvals interleaving; see ``_present``
for the list. A GTK modal spins a nested main loop, so *"it runs on the main
thread"* has never meant *"nothing else runs"*."""

_RUNNING = {}
"""The started host, kept so a later slice has something to stop. Gramps' exit
takes the daemon thread with it, so nothing here needs to."""


def load_on_reg(dbstate, uistate=None, plugin=None, *rest):
    """Gramps' startup hook. Runs on the main thread, before any tree is open.

    Never raises. There is nowhere for an exception to go: the caller prints a
    traceback into a console the all-in-one build does not have, and startup
    carries on as though the plugin were fine.

    ⚠️ **The trailing parameters are defaulted and open-ended deliberately.** A
    signature mismatch raises in GRAMPS' code, before this body -- so the
    ``try`` below cannot catch it, ``host.log`` never gets a line, and the whole
    slice fails in the one way nothing here can report. Nothing on this machine
    can check what Gramps actually passes, so the call is made impossible to get
    wrong instead of being got right by guessing. ``uistate`` is ``None`` at this
    point anyway, which the probe measured.
    """
    try:
        _put_the_package_on_the_path()

        # gi is imported HERE rather than at module level so this file stays
        # importable, and therefore testable, on a machine with no GTK.
        from gi.repository import GLib

        started = start_host(dbstate, GLib.idle_add, uistate)
        if started is not None:
            from gramps_live_api.host import service

            # ⚠️ ``*ignored`` for the reason load_on_reg's signature is open:
            # Gramps' Callback.emit unpacks whatever the emitter passed, and a
            # handler that disagreed about the count would raise inside the
            # signal rather than anywhere this can report. The argument is not
            # wanted in any case -- the accessor reads dbstate live.
            dbstate.connect(
                "database-changed",
                lambda *ignored: service.database_changed(started),
            )
    except Exception:
        traceback.print_exc()
        _last_resort_note(traceback.format_exc())


def start_host(dbstate, schedule, uistate=None):
    """Hand Gramps' possessions to the package and start listening.

    ``dbstate`` goes straight into the accessor -- the one module allowed to
    spell the database -- and ``schedule`` is ``GLib.idle_add``, which is how
    anything gets back onto this thread. Returns the running host, or ``None``
    if it did not start, in which case ``host.log`` says why.

    ⭐ **``present`` is the third possession and the newest.** The package can
    validate a graph and render it as prose, but it cannot show a window: the
    Gtk classes live here. So the host is handed a callable that takes a graph,
    puts it in front of the owner, and writes it if he says yes.
    """
    from gramps_live_api.host import accessor, service

    accessor.bind(dbstate)
    host = service.start_and_report(
        schedule=schedule,
        environ=os.environ,
        present=lambda graph, proposal_id=None: _present(
            dbstate, uistate, graph, proposal_id=proposal_id
        ),
    )
    _RUNNING["host"] = host
    return host


def _present(dbstate, uistate, graph, proposal_id=None):
    """Show what would be written, and write it if the owner says so.

    ⭐ **``proposal_id`` is only for the record of how it ended** (G1). Every
    exit below records one, so ``document_status`` can answer without asking
    the owner. With no id nothing is recorded, and nothing else changes: the
    recorder never raises and never decides anything.

    ⚠️ **Runs on the GTK main thread, inside a ``GLib.idle_add`` callback**, and
    ``confirm`` spins a nested main loop there. ``spike/dialogprobe.py`` measured
    that working before anything was built on it: dialog shown from inside the
    callback, answer returned after 3.9 s, ``DbTxn`` committed and read back.

    ⭐ **The preview is rendered from the graph that arrived**, which the MCP
    server loaded from its own stored record -- never from anything an agent
    passed at approval time. That is what carries the approval binding across
    from the console to this dialog.

    Never raises. It is reached from a hook whose exceptions go nowhere, so
    everything lands in ``host.log`` instead.
    """
    from gramps_live_api.host import document

    host = _RUNNING.get("host")

    def note(level, message):
        if host is not None:
            host.note(level, message)

    # ⛔ ONE APPROVAL IN FLIGHT AT A TIME. A second is REFUSED, not queued.
    #
    # ⚠️ **There is no "synchronous" in a GTK application with modal dialogs.**
    # ``writer.confirm`` spins a NESTED main loop, so other ``GLib.idle_add``
    # callbacks -- including another ``_present`` -- run inside it. Moving the
    # backup off its worker shortened the window and **serialised nothing.**
    #
    # ⭐ Four rounds of review found four different consequences of that one
    # missing requirement: two documents snapshotting the same database so the
    # second's backup restored away the first's write · a cancelled preview
    # evicting the pre-write backup · re-entry through the dialog's nested loop ·
    # an interleaved completion truncating the intent journal. **They are not
    # four defects. They are one, seen four times**, which is why this is a bound
    # rather than a fourth patch.
    #
    # ⛔ Refused rather than queued, and no dialog: a second modal stacked on the
    # one the owner is reading is worse than the refusal it announces. The route
    # answers 202 before any of this, so the refusal goes to the log, and to the
    # ended record ``document_status`` reads (G1).
    record = _outcome_recorder(proposal_id, note)
    if _IN_FLIGHT["present"]:
        note(
            "ERROR",
            "document: REFUSED -- another document is already awaiting approval. "
            "Finish or cancel that dialog before proposing again. Nothing was "
            "written for this one.",
        )
        # ⛔ The SAME proposal, dispatched again, records nothing and ends
        # nothing: the dialog on screen is that proposal, and it is still shown.
        if proposal_id is None or proposal_id != _IN_FLIGHT["id"]:
            record("refused", "in-flight")
            record.end()
        return False

    _IN_FLIGHT["present"] = True
    _IN_FLIGHT["id"] = proposal_id
    try:
        import gramps_live_api_writer as writer

        # ⛔ ``bound=True``: the stored graph, so every removal carries the
        # server's ``matched`` (plan C2).
        parsed = document.parse(graph, bound=True)

        # ⭐ The names in the dialog are read from the TREE, not from the graph.
        # If the model picked the wrong Gramps ID the owner sees the wrong
        # person and cancels, and that is the only check there is. Resolving
        # here rather than trusting what the route resolved keeps the lookup
        # adjacent to the rendering it feeds.
        from gramps_live_api.host import accessor

        # ⚠️ The keyword is passed only for a graph with edits or media (M9), so
        # a graph with neither makes the exact call it always made.
        if parsed.edits or parsed.media:
            resolution = accessor.resolve_nodes(graph, bound=True)
        else:
            resolution = accessor.resolve_nodes(graph)
        # ⛔ ``refusal()`` and not ``missing``. This re-resolve happens AFTER the
        # route's, so a target can have become private in between -- and checking
        # ``missing`` alone reported it as absent, losing ruling 1's second
        # enforcement point to a call-site convention. The order lives in the
        # method now, so this site cannot get it wrong.
        refusal = resolution.refusal()
        if refusal is not None:
            note("ERROR", "document: refusing: " + refusal)
            # ⭐ The same text the route already sends the agent for this refusal.
            record("refused", "target-refused", detail=refusal)
            writer.tell(uistate, "Nothing was written", refusal)
            return

        # ⛔ **The date verdict is the WRITER'S, and it is obtained by asking the
        # writer.** A date Gramps cannot read is not stored as a date -- the
        # writer folds it into the description -- and the preview drew it as a
        # date field anyway, so the owner approved a field the record would not
        # have.
        #
        # ⚠️ **It happens HERE and not in the accessor**, and the boundary decides
        # that, not preference: the parser is ``gramps.gen.datehandler`` and
        # nothing under ``src/`` may import ``gramps``. This file already may.
        #
        # ⭐ **``_gramps_date`` and nothing else.** A second implementation of
        # *does this parse* is this project's most-recorded defect class, and it
        # would sit on the one surface where the preview and the write must agree.
        resolution = _with_date_verdicts(resolution, parsed, writer, note)

        # ⛔ **A DATE EDIT's verdict fails CLOSED** (plan C2, step 2), unlike the
        # created events' above: an edit cannot fold an unreadable date into the
        # description without editing a field nobody named. Only for a graph
        # with edits, so every other graph takes the path it always took.
        if parsed.edits:
            resolution, refused, reason = _with_edit_dates(resolution, parsed, writer)
            if refused is not None:
                note("ERROR", "document: refusing: " + refused)
                record("refused", reason, detail=refused)
                writer.tell(uistate, "Nothing was written", refused)
                return

        # ⛔ M9: each linked file's date and MIME type are the WRITER'S (OQ-13),
        # obtained before the backup; a date Gramps reads only as text refuses.
        # Only for a graph with media, so every other graph takes the path it
        # always took. ⛔ No path in the refusal (Y4).
        if parsed.media:
            resolution, refused, reason = _with_media_verdicts(resolution, parsed, writer)
            if refused is not None:
                note("ERROR", "document: refusing: " + refused)
                record("refused", reason, detail=refused)
                writer.tell(uistate, "Nothing was written", refused)
                return

        note("INFO", "document: showing " + document.summary(parsed))

        # ⛔ The blessing is checked BEFORE the backup. A tree that may not be
        # written does not get copied.
        #
        # ⚠️ Through the ACCESSOR, not through ``dbstate.db``. This file is host
        # code by the rule in ``tests/fixtures/host_sources.py`` -- it imports the
        # host package -- so reaching the database here is exactly the trespass
        # the boundary test refuses, and it caught this on the first run.
        from gramps_live_api.host import accessor

        outcome = accessor.blessing()
        if not outcome.blessed:
            note("ERROR", "document: refused before backup: " + outcome.message)
            record("refused", "not-blessed", detail=outcome.message)
            writer.tell(uistate, "Nothing was written", outcome.message)
            return

        # ⭐ Counted IMMEDIATELY before the copy, on this thread, with nothing
        # able to run in between.
        #
        # ⚠️ These numbers are what the restore procedure tells the owner to check
        # against after replacing the file, so they have to describe **the
        # snapshot**, not some earlier moment. While the backup ran on a worker
        # they described a database version that could already have moved on --
        # a check whose numbers come from a different instant than the thing it
        # names, which is this project's most common defect class.
        totals = accessor.tree_totals()

        # ⛔ THE BACKUP RUNS HERE, ON THIS THREAD, BEFORE THE DIALOG.
        #
        # ⚠️ **It used to run on a worker with the result marshalled back**, to
        # respect R8's cap on work inside one ``GLib.idle_add`` callback. That
        # design produced three correctness defects the synchronous one cannot
        # have -- two documents snapshotting the same pre-A database so the
        # second's backup restored away the first's write · a dialog rendering a
        # resolution taken before the copy while the writer resolved live · totals
        # counted at a moment unrelated to the snapshot they name. **Every one of
        # them needed an interval, and there is no longer an interval.**
        #
        # ⭐ **The measured cost it avoided was 108 ms** on the owner's real tree
        # (24 MB, 5,894 pages, one page each, zero restarts) -- against the
        # **343-402 ms** of main-thread cost this project already accepts for a
        # name search, once, immediately before a dialog he is about to read.
        # **The trade was wrong and is reversed.**
        taken = _take_backup(outcome.message, note)
        if not taken.ok:
            # ⛔ Refuse-to-arm, in the ruling's own words: it does not fall back
            # to an export, it does not write without a backup, and it does not
            # continue quietly. ⭐ And NO DIALOG -- one that opened and then said
            # "the backup failed" would already have spent his attention on a
            # decision that could not be honoured.
            note("ERROR", "document: REFUSED TO ARM -- " + taken.message)
            record("refused", "no-backup")
            # ⛔ Discard here too. A refusal is a pre-write exit like any other,
            # and a partially-successful backup -- copied, but with a directory
            # entry that could not be flushed -- has a path on disk that would
            # otherwise survive to consume a retention slot, evicting a real one.
            _discard_quietly(taken, note)
            writer.tell(
                uistate,
                "Nothing was written -- no backup",
                taken.message + "\n\nThe write path refuses to arm without a backup. "
                "Nothing in your tree was touched.",
            )
            return

        # ⛔ **Nothing between a live backup and the function that owns its
        # lifecycle.** The "backup ok" line is logged inside ``_write_after_backup``,
        # within the try whose ``finally`` discards -- not here.
        #
        # ⚠️ Any statement in this interval is outside every discard path: it
        # would leak an ok backup with no discard, consuming a retention slot per
        # occurrence, which is the exact eviction the bound was built to end.
        # Today nothing here can realistically raise, and *today* is not a
        # property -- a later edit inherits the gap silently.
        return _write_after_backup(
            dbstate,
            uistate,
            graph,
            parsed,
            resolution,
            taken,
            totals,
            note,
            backed_up_tree=outcome.message,
            record=record,
        )

    except Exception:
        note("ERROR", "document: the write failed: " + traceback.format_exc())
        # ⭐ Nothing was attempted from here: ``_write_after_backup`` never raises,
        # so an exception reaching this handler came before it. No traceback is
        # recorded -- ``host.log`` stays the only place the detail is.
        record("failed", "error")
        try:
            import gramps_live_api_writer as writer

            writer.tell(uistate, "The document could not be written", traceback.format_exc()[:2000])
        except Exception:
            pass
    finally:
        # ⛔ In a ``finally``, so every exit clears it -- refusals, cancellation,
        # a raise inside the nested loop. A flag left set would refuse every
        # later proposal for the lifetime of the process, which is a worse
        # failure than the one it prevents.
        _IN_FLIGHT["present"] = False
        _IN_FLIGHT["id"] = None
        # ⛔ AFTER any ended record was written, so a reader never sees neither.
        record.end()


def _with_date_verdicts(resolution, parsed, writer, note):
    """``resolution``, plus the local ids of events whose date Gramps cannot read.

    ⛔ **Asks the writer, and parses nothing itself.** ``_gramps_date`` is the
    function the write will use; a second copy of that judgement here is exactly
    the disagreement this whole change exists to remove.

    ⚠️ **Every failure answers *readable*, which renders as the dialog always
    has.** A verdict this could not obtain must not invent an unreadable date and
    move a real one into the description -- that would be a new wrong preview in
    place of the old one. **Silence degrades to the previous behaviour, never past
    it.**
    """
    unreadable = []
    try:
        for event in parsed.events:
            local_id = event.get("id")
            text = event.get("date")
            if not local_id or not text:
                continue
            # ⛔ An event ALREADY in the tree keeps the date it has -- ``parse``
            # refuses participants on one and the writer never touches its
            # fields -- so its date is not being written and not being previewed
            # as written.
            if event.get("gramps_id"):
                continue
            if writer._gramps_date(text) is None:
                unreadable.append(str(local_id))
    except Exception:
        note("INFO", "document: could not obtain date verdicts; dates render as before")
        return resolution
    if not unreadable:
        return resolution
    return dataclasses.replace(resolution, unparseable_dates=tuple(unreadable))


def _with_edit_dates(resolution, parsed, writer):
    """``(resolution with each date edit's stored form, refusal or None, reason)``.

    ⭐ **The writer decides**: ``writer.edit_date`` is ``_gramps_date`` read
    strictly (a text-only verdict is unreadable, measured in the PR 2 probe).
    ⛔ **Fails closed**: no verdict, or any failure obtaining one, refuses
    (``date-unreadable``); a stored form equal to the date the event already
    holds refuses as "would not change" (``date-unchanged``). Neither message
    carries a value: they reach the ended record and host.log.
    """
    from gramps_live_api.host import outcomes

    states = resolution.edit_states()
    stored = {}
    for edit in parsed.edits:
        if edit.get("field") != "date":
            continue
        local = str(edit.get("id"))
        where = f"date on {edit.get('gramps_id')} (edit {local!r})"
        try:
            verdict = writer.edit_date(edit.get("now"))
            shown = None if verdict is None else str(verdict)
        except Exception:
            shown = None
        if shown is None:
            return (
                resolution,
                f"{where}: Gramps cannot read the new date as a date, and an edit "
                "refuses it rather than storing it as text. Nothing was written.",
                outcomes.DATE_UNREADABLE,
            )
        state = states.get(local)
        if state is not None and shown == state.before:
            return (
                resolution,
                f"{where}: Gramps stores the new date in the form the event already "
                "holds, so the edit would not change it. Nothing was written.",
                outcomes.DATE_UNCHANGED,
            )
        stored[local] = shown
    if not stored:
        return resolution, None, None
    edits = tuple(
        dataclasses.replace(state, stored=stored[state.local_id])
        if state.local_id in stored
        else state
        for state in resolution.edits
    )
    return dataclasses.replace(resolution, edits=edits), None, None


def _with_media_verdicts(resolution, parsed, writer):
    """``(resolution with each file's stored date and MIME type, refusal or None, reason)``.

    ⭐ **The writer decides** (M9, OQ-13): the date through ``writer.edit_date``,
    read strictly as an edit's is, so a date Gramps holds only as text refuses
    (``date-unreadable``); the MIME type through ``writer.media_mime``, which is
    what the write stores. ⛔ Neither message carries a value or a path.
    """
    from gramps_live_api.host import outcomes

    by_id = {str(entry.get("id")): entry for entry in parsed.media}
    states = []
    for state in resolution.media:
        entry = by_id.get(state.local_id) or {}
        stored_date = None
        if entry.get("date"):
            try:
                verdict = writer.edit_date(entry.get("date"))
                stored_date = None if verdict is None else str(verdict)
            except Exception:
                stored_date = None
            if stored_date is None:
                return (
                    resolution,
                    f"media {state.local_id!r}: Gramps cannot read the date as a date, and "
                    "a linked file refuses it rather than storing it as text. Nothing was "
                    "written.",
                    outcomes.DATE_UNREADABLE,
                )
        try:
            mime = writer.media_mime(state.stored) if state.stored else ""
        except Exception:
            mime = ""
        states.append(dataclasses.replace(state, stored_date=stored_date, mime=mime))
    return dataclasses.replace(resolution, media=tuple(states)), None, None


def _media_refused_setting():
    """The owner's ``media_refused_folders`` (M9, OQ-6), or the writer's "not
    given" marker when the configuration cannot be read, which refuses every entry."""
    import gramps_live_api_writer as writer

    try:
        from gramps_live_api import config

        return config.load(os.environ).media_refused_folders
    except Exception:
        return writer.REFUSED_NOT_GIVEN


def _take_backup(tree_dir, note):
    """Copy the tree, on THIS thread, and return the outcome.

    ⛔ **No worker, no continuation, no marshalling back.** The asynchronous
    version existed to keep one ``GLib.idle_add`` callback short; it bought 108 ms
    and cost three correctness defects that all needed the interval it created.

    Never raises -- a refusal is a result, because the caller has to tell the
    owner either way.
    """
    import datetime

    from gramps_live_api.host import backup, paths

    try:
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        directory = os.path.join(paths.state_directory(os.environ), "backups")
        destination = backup.destination_for(
            directory, _tree_name(tree_dir), stamp, tree_dir=tree_dir
        )
        note("INFO", "document: taking a backup before writing")
        outcome = backup.take(os.path.join(tree_dir, "sqlite.db"), destination)
        # ⛔ The folder is an opaque digest so a rename cannot scatter retention;
        # this is how a human tells one folder from another under stress.
        backup.note_which_tree(destination, _tree_name(tree_dir), tree_dir)

        # ⛔ The directory verdict is READ, and read HERE -- once, where both
        # callers already go -- rather than checked at each call site.
        #
        # ⚠️ An earlier version added ``directory_synced`` and then never looked
        # at it: a fact measured, reported, and ignored, which is worth exactly
        # as much as never measuring it. Checking it at the two call sites would
        # have been the enumeration this project keeps paying for; folding it
        # into ``ok`` means the refuse-to-arm path that already exists handles
        # it, and a third call site cannot forget.
        #
        # ⭐ **FAILED refuses. UNSUPPORTED proceeds and is recorded.** Windows
        # cannot fsync a directory at all, so refusing on ``unsupported`` would
        # refuse every write on the owner's only platform -- that is not a
        # durability guarantee, it is an outage. A genuine ``OSError`` from a
        # platform that CAN do it is a real failure and refuses.
        if outcome.ok and outcome.directory_synced == paths.FAILED:
            return backup.Outcome(
                ok=False,
                path=outcome.path,
                message=(
                    "the backup was copied but its directory entry could not be "
                    "flushed, so a power loss could lose the backup while keeping "
                    "the change"
                ),
                pages=outcome.pages,
                attempts=outcome.attempts,
                seconds=outcome.seconds,
                directory_synced=outcome.directory_synced,
                taken_utc=outcome.taken_utc,
            )
        return outcome
    except Exception:
        return backup.Outcome(
            ok=False, path=None, message="the backup raised: " + traceback.format_exc()
        )


def _tree_name(tree_dir):
    """The tree's own name, read from ``name.txt``. ⛔ A file read, never the database."""
    try:
        with open(os.path.join(tree_dir, NAME_FILE), encoding="utf-8") as handle:
            return handle.read().strip() or "tree"
    except Exception:
        return "tree"


class _Recorder:
    """How one proposal ended, written where ``document_status`` reads it (G1).

    ⛔ **Never raises and never decides.** Every call is wrapped, and nothing
    this returns is read by the write path: a record that could veto the write
    it describes would be a new, unreported write veto. Losing a record makes
    the status *unknown*, never wrong.

    ⭐ **With no proposal id it does nothing at all**, so every caller that
    passes none -- every existing test among them -- behaves exactly as before.
    """

    def __init__(self, proposal_id, note):
        self.proposal_id = proposal_id
        self._note = note

    def __call__(self, state, reason=None, **fields):
        if self.proposal_id is None:
            return
        try:
            from gramps_live_api.host import outcomes, paths

            directory = os.path.join(str(paths.state_directory(os.environ)), outcomes.DIRECTORY)
            if not outcomes.record_ended(directory, self.proposal_id, state, reason, **fields):
                self._note("ERROR", "document: could not record how this proposal ended")
        except Exception:
            with contextlib.suppress(Exception):
                self._note("ERROR", "document: could not record how this proposal ended")

    def shown(self):
        """The dialog is about to open. ⛔ Immediately before ``writer.confirm``."""
        if self.proposal_id is None:
            return
        try:
            from gramps_live_api.host import outcomes

            outcomes.mark_shown(self.proposal_id)
        except Exception:
            pass

    def end(self):
        """Remove the live entry. ⛔ Only after any ended record was written."""
        if self.proposal_id is None:
            return
        try:
            from gramps_live_api.host import outcomes

            outcomes.end(self.proposal_id)
        except Exception:
            pass


def _outcome_recorder(proposal_id, note):
    """The recorder for ``proposal_id``, or one that records nothing for ``None``."""
    return _Recorder(proposal_id, note)


def _record_intent(
    document,
    outcome,
    parsed,
    approved,
    taken,
    totals,
    note,
    proposal_id=None,
    record=None,
    edits=None,
):
    """Write the backup mapping BEFORE the transaction. ``None`` means refuse.

    ⛔ **This is A4's durability**, and it is why it runs first: *the backup's age
    relative to the write is visible without archaeology* is only true if the
    link survives the write failing to be recorded.

    ⭐ **It records its own refusal (E10)**, because only it knows the file name.
    ``write_journal`` publishes the file BEFORE it learns whether the directory
    flushed, so on ``FAILED`` an intent file exists for a write that is refused.
    The ended record names that exact file as ``void_intent`` and the reader
    ignores exactly it -- no other intent, so a second dispatch's possible write
    is never hidden. On an exception nothing says whether a file was published,
    so no ``void_intent`` is named and any leftover intent reads unknown.
    """
    import datetime

    from gramps_live_api.host import outcomes, paths

    if record is None:
        record = _outcome_recorder(None, note)
    try:
        stamped = datetime.datetime.now(datetime.timezone.utc)
        # ⚠️ Named ``intent`` and no longer ``record``: that name is now the
        # outcome recorder, and the journal record is not it.
        intent = document.journal_record(
            parsed,
            {},
            {},
            tree_dir=outcome.message,
            written_utc="",
            approved_preview=approved,
            backup_path=taken.path or "",
            backup_utc=taken.taken_utc,
            totals_before=totals,
            # ⭐ The before-values, durable BEFORE the transaction (plan C2, A4's
            # shape). ``None`` for a graph with no edits writes no key at all.
            edits=edits,
        )
        intent["write_confirmed"] = False
        if proposal_id is not None:
            intent["proposal_id"] = proposal_id
        path, verdict = document.write_journal(
            outcome.message,
            intent,
            # ⛔ A collision-free suffix, the SAME bound the backup's filename
            # already uses. Two runs in one UTC second produced one stem, so a
            # completion could name an existing intent file -- and
            # ``write_journal`` opens with "w". **The already-fsynced backup
            # mapping was truncated after the database had committed.** Second
            # location, same defect: bound rather than patched.
            #
            # ⭐ With a proposal id the stem carries it, so ``document_status``
            # finds this file by name; without one it is the name it always was.
            stem=outcomes.journal_stem(
                stamped.strftime("%Y%m%dT%H%M%SZ"), uuid.uuid4().hex[:8], proposal_id
            ),
        )
        # ⛔ The journal's OWN directory verdict, read for the same reason. An
        # earlier version called ``sync_directory`` and discarded the answer.
        if verdict == paths.FAILED:
            note("ERROR", "document: the journal's directory entry could not be flushed")
            record("refused", "intent-not-recorded", void_intent=os.path.basename(path))
            return None
        note("INFO", "document: backup recorded before writing: " + path)
        return path
    except Exception:
        note("ERROR", "document: could not record the backup: " + traceback.format_exc())
        record("refused", "intent-not-recorded")
        return None


def _same_blessed_tree(backed_up_tree, note, writer, uistate):
    """The blessing, re-checked and required to name the tree that was backed up.

    Returns the blessing, or ``None`` after telling the owner why not.

    ⛔ **A backup of a different tree is not a backup.** R4's guarantee is
    *recoverable-after*, and it is only true if the copy on disk is of the tree
    that is about to change.
    """
    from gramps_live_api.host import accessor

    outcome = accessor.blessing()
    if not outcome.blessed:
        note("ERROR", "document: refused at write time: " + outcome.message)
        writer.tell(uistate, "Nothing was written", outcome.message)
        return None
    if backed_up_tree and outcome.message != backed_up_tree:
        message = (
            "the open tree changed after the backup was taken. The backup is of "
            + str(backed_up_tree)
            + " and the tree now open is "
            + str(outcome.message)
            + ". Nothing was written."
        )
        note("ERROR", "document: refused -- " + message)
        writer.tell(uistate, "Nothing was written -- the tree changed", message)
        return None
    return outcome


def _discard_quietly(taken, note):
    """Remove a backup that protects nothing. ⛔ Never fatal.

    ⚠️ This deletes **this run's own output**, on a path it just built, for a
    write that did not happen. It is never a tree file and never something the
    owner made.
    """
    from gramps_live_api.host import backup

    try:
        if taken.path:
            backup.discard(taken.path)
            note("INFO", "document: discarded a backup that preceded no write")
    except Exception:
        note("ERROR", "document: could not discard the backup: " + traceback.format_exc())


def _prune_quietly(taken, note):
    """Drop old backups. Never fatal -- the write's outcome does not depend on it."""
    from gramps_live_api.host import backup

    try:
        if taken.path:
            # ⛔ The copy just taken is named, not inferred from ordering.
            backup.prune(os.path.dirname(taken.path), protect=taken.path)
    except Exception:
        note("ERROR", "document: pruning old backups failed: " + traceback.format_exc())


def _write_after_backup(
    dbstate,
    uistate,
    graph,
    parsed,
    resolution,
    taken,
    totals,
    note,
    backed_up_tree=None,
    record=None,
):
    """Back on the MAIN THREAD, with the backup's verdict. Show, then write.

    ⛔ **Refuse-to-arm, in the ruling's own words:** *if the backup cannot be
    taken, the host refuses to arm its write path and says so. It does not fall
    back to an export, it does not write without a backup, and it does not
    continue quietly.*

    ⛔ **No dialog is shown before the backup succeeds.** A dialog that opens and
    then reports "the backup failed, nothing was written" has already spent the
    owner's attention on a decision that could not be honoured.
    """
    # ⛔ **The backup is provisional until the write is ATTEMPTED**, and this flag
    # is the whole of what says so.
    #
    # ⛔⛔ **It says "attempted", not "committed", and the difference is the whole
    # finding.** A previous version set it AFTER ``writer.write`` returned, which
    # reads as "the transaction committed" and is not the same claim. In the
    # shipped Gramps 6.0.8, ``dbapi.transaction_commit`` runs ``self.dbapi.commit()``
    # -- the SQLite COMMIT -- and only THEN emits signals, commits the undo
    # database, and calls ``_after_commit``, which invokes ``undo_callback``,
    # ``redo_callback`` and ``undo_history_callback`` **unguarded** (the real UI
    # sets these to update the Edit menu). An exception in any of them leaves
    # ``write()`` with **the tree durably changed** -- and the old flag still
    # False, so the ``finally`` deleted the only recovery point of a write that
    # had already landed. **R4's guarantee destroyed by the machinery built to
    # maintain it**, and the test asserting it encoded the false premise.
    #
    # ⭐ So the question is not *did it commit* -- which cannot be known from out
    # here -- but *do we know for certain that nothing was attempted*. Keep on
    # unknown. The worst case is one retention slot spent on a backup for a write
    # that failed early; the other way round costs the guarantee.
    #
    # ⚠️ Discarding it used to be one enumerated branch -- the owner pressing
    # Cancel. Every OTHER pre-write exit leaked it: the tree closed or swapped
    # inside ``confirm``'s nested loop, the intent record refusing to write, and
    # any exception at all. Each leaked copy is a snapshot of a tree nobody
    # changed, and because ``RETAIN`` counts FILES, each one pushes a real
    # journal-linked pre-write backup out of the window. **Enough abandoned
    # previews silently evict every recovery point that could undo a real write.**
    #
    # ⭐ The second instance of an enumerated rule standing in for a bound, in
    # this same file, this same week. Bounded rather than patched: *committed or
    # discarded*, decided in one place, with no branch able to forget.
    write_attempted = False
    # ⭐ The outcome recorder (G1). ⛔ It never raises and decides nothing; with
    # no proposal id it records nothing at all.
    if record is None:
        record = _outcome_recorder(None, note)

    try:
        # ⛔ Inside the try, so even an import failure reaches the ``finally``.
        import gramps_live_api_writer as writer

        from gramps_live_api.host import document, outcomes, paths

        if not taken.ok:
            note("ERROR", "document: REFUSED TO ARM -- " + taken.message)
            record("refused", "no-backup")
            # ⛔ No discard call here -- ``write_attempted`` is False, so the
            # ``finally`` at the end of this function covers this branch
            # along with every other pre-write exit.
            writer.tell(
                uistate,
                "Nothing was written -- no backup",
                taken.message + "\n\nThe write path refuses to arm without a backup. "
                "Nothing in your tree was touched.",
            )
            return False

        # ⛔ Logged HERE and only here. ⚠️ It used to be logged by ``_present``
        # as well, so every approved write produced TWO identical lines and any
        # count of them in ``host.log`` read double -- a reader trusting a
        # miscounting diagnostic is this project's most expensive habit.
        note(
            "INFO",
            f"document: backup ok in {taken.seconds:.3f} s "
            f"({taken.pages} pages, attempt {taken.attempts}, "
            f"directory {taken.directory_synced}): {taken.path}",
        )

        # ⛔ The blessing AGAIN -- and it must be the SAME TREE, not merely a
        # blessed one.
        #
        # ⚠️ **Checking only "is this blessed" reopened the hole the backup
        # exists to close.** Switch from blessed tree A to blessed tree B while
        # the worker is copying and the check passes, the write lands in B, and
        # the backup on disk is of A. **Recoverable-after is then false while
        # every individual check reads as green** -- the guarantee gone, and
        # nothing saying so.
        # ⚠️ **Redundant now, and kept deliberately.** With the backup synchronous
        # nothing can run between the blessing check in ``_present`` and this
        # line -- ``backup.take`` is plain Python and SQLite, and enters no GTK
        # loop. **It is retained because the check below it is NOT redundant**,
        # and a reader deleting this one as dead weight would be one step from
        # deleting that one too. Three lines is a cheap way to keep the pair
        # legible.
        outcome = _same_blessed_tree(backed_up_tree, note, writer, uistate)
        if outcome is None:
            record("refused", "tree-changed")
            return False

        # ⭐ Rendered BEFORE the live entry says ``shown``, so a preview that
        # raises reads ``failed`` rather than a dialog that never opened.
        shown_preview = document.preview(parsed, resolution)
        record.shown()
        if not writer.confirm(uistate, shown_preview):
            note("INFO", "document: the owner said no. Nothing was written.")
            record("cancelled")
            # ⛔ DISCARD it, do not merely prune around it.
            #
            # ⚠️ **A cancelled preview's backup protects nothing** -- no write
            # happened, so it is a snapshot of a tree nobody changed. Keeping it
            # was actively harmful, not merely wasteful: ``RETAIN`` declined
            # previews create newer files that push the **journal-linked
            # pre-write backup** out of the window, leaving twenty copies and
            # none that can undo the write they were supposed to protect.
            #
            # ⭐ Counting only backups that precede a real write is what makes
            # retention a bound on RECOVERY POINTS rather than on files.
            #
            # ⛔ No ``_discard_quietly`` call here any more -- ``write_attempted``
            # is still False, so the ``finally`` below does it for this branch and
            # for every other pre-write exit alike.
            return False

        # ⛔ And AGAIN after the dialog -- **this is the one that earns its
        # keep.** ``confirm`` spins a NESTED GTK main loop, so arbitrary real
        # time passes inside that call and other idle callbacks run: the tree can
        # be closed or swapped while the owner is reading. Making the backup
        # synchronous removed the interval before the dialog; it did nothing
        # about the interval inside it.
        outcome = _same_blessed_tree(backed_up_tree, note, writer, uistate)
        if outcome is None:
            record("refused", "tree-changed")
            return False

        # ⭐ Edits: read the before-values and re-check every ``was`` and every
        # removal's digest, AFTER the dialog and still before the write (plan C2,
        # step 4). A second line behind the re-resolve: the dialog is modal and
        # ``_IN_FLIGHT`` refuses another proposal while it is open. ⛔ A stale
        # edit refuses here, pre-write, so the ``finally`` discards the backup.
        # Only for a graph with edits: every other graph takes the exact path
        # it always took.
        befores = None
        if parsed.edits:
            try:
                befores = writer.edit_befores(dbstate, graph)
            except writer.StaleEdit as stale:
                note("ERROR", "document: refused after the dialog: " + str(stale))
                record("refused", outcomes.STALE, detail=str(stale))
                writer.tell(uistate, "Nothing was written", str(stale))
                return False

        # ⛔ M9: every linked file re-read by the WRITER after the dialog and
        # before the intent record (plan Q1, point 3): base digest, every path
        # and file rule, the SHA-256, duplicates. A refusal here is pre-write,
        # so the ``finally`` discards the backup. ⛔ The message names the entry
        # and the rule, never a path (Y4). Only for a graph with media.
        media_refused = None
        if parsed.media:
            media_refused = _media_refused_setting()
            try:
                writer.media_befores(dbstate, graph, media_refused)
            except writer.StaleMedia as stale:
                note("ERROR", "document: refused after the dialog: " + str(stale))
                record("refused", outcomes.STALE, detail=str(stale))
                writer.tell(uistate, "Nothing was written", str(stale))
                return False

        approved = document.preview(parsed, resolution)

        # ⛔ THE BACKUP MAPPING IS WRITTEN BEFORE THE TRANSACTION, and a failure
        # to write it REFUSES the write.
        #
        # ⚠️ The journal used to be written afterwards with its failure caught,
        # so a disk, permission or serialisation error left **a committed write
        # with no durable record of which backup precedes it** -- which is A4
        # defeated entirely, and recoverable-after reduced to filesystem
        # archaeology at the moment it is needed.
        #
        # ⭐ The intent record costs nothing if the write then fails: it names a
        # backup and an approved preview, and says the write was not confirmed.
        # A record of a write that did not happen is recoverable by reading it;
        # a write with no record is not.
        intent = _record_intent(
            document,
            outcome,
            parsed,
            approved,
            taken,
            totals,
            note,
            proposal_id=record.proposal_id,
            record=record,
            edits=befores,
        )
        if intent is None:
            # ⛔ No record here: ``_record_intent`` recorded E10 itself, because
            # only it knows which file it published.
            writer.tell(
                uistate,
                "Nothing was written",
                "the backup could not be recorded, so the write was refused. "
                "Without that record there would be no durable link between "
                "your tree and the backup that precedes it.",
            )
            return False

        # ⛔ **BEFORE the call, not after it.** Once control enters ``write`` the
        # tree may change, and from out here there is no way to learn whether it
        # did. Everything above this line is a genuine pre-write exit; nothing
        # below it is.
        write_attempted = True
        # ⚠️ ``media_refused`` only for a graph with media, so every other graph
        # makes the exact call it always made.
        if parsed.media:
            result = writer.write(dbstate, graph, media_refused=media_refused)
        else:
            result = writer.write(dbstate, graph)
        # ⛔ Summarised HERE, from what the write actually created. The writer
        # cannot do it: importing the host package would make it host code and
        # forbid it the database access it exists for.
        summary = document.summarise_created(result["created"])
        # ⭐ What the write EDITED, by the same rule: summarised from the result.
        # Absent for a graph with no edits, so the summary is what it always was.
        edited_summary = document.summarise_edited(result.get("edited") or {})
        if edited_summary:
            summary = summary + "; " + edited_summary
        # ⭐ Plan G4: what the write DELETED, by the same rule. Absent unless
        # an event was deleted, so every other summary is what it always was.
        deleted_summary = document.summarise_deleted(result.get("deleted") or {})
        if deleted_summary:
            summary = summary + "; " + deleted_summary
        note("INFO", "document: wrote " + summary)

        # ⛔ Journal it. Gramps' own undo is a process-local list discarded on
        # close, so without this a six-object write is unrecoverable the moment
        # Gramps quits -- which has already cost one manual cleanup.
        # ⚠️ AFTER the commit, deliberately: a record of a write that did not
        # happen is worse than no record, and the transaction has returned by here.
        # ⭐ The same file, completed with what the write actually did. The
        # mapping was already durable before the transaction; this adds the ids.
        journal = intent
        # ⭐ The commit count decides *written* or *unchanged*, by the one rule in
        # ``outcomes.state_for`` (G1). Read with ``get``: it decides nothing about
        # the write, which has already happened.
        commits = result.get("commits")
        stem = os.path.basename(intent)[: -len(".json")]
        # ⚠️ **"completed" means the completed record is on disk AND its directory
        # entry flushed.** ``write_journal`` replaces the file BEFORE it learns the
        # verdict, so on ``FAILED`` the completed record IS there and the reader
        # takes its ids from it; only this flag says it may not survive (BQ-2).
        journal_completed = False
        try:
            import datetime

            written_utc = datetime.datetime.now(datetime.timezone.utc)
            completed = document.journal_record(
                parsed,
                result["created"],
                result["attached"],
                tree_dir=outcome.message,
                written_utc=written_utc.isoformat(),
                approved_preview=approved,
                backup_path=taken.path or "",
                backup_utc=taken.taken_utc,
                totals_before=totals,
                edited=result.get("edited"),
                edits=result.get("edits"),
                deleted=result.get("deleted"),
            )
            completed["commits"] = commits
            if record.proposal_id is not None:
                completed["proposal_id"] = record.proposal_id
            journal, completion_verdict = document.write_journal(
                outcome.message,
                completed,
                # ⛔ The intent's OWN stem, reused. Recomputing one independently
                # is what let a same-second completion truncate a different
                # record -- the completion must finish the file it started.
                stem=stem,
            )
            journal_completed = completion_verdict != paths.FAILED
            # ⛔ Read, not discarded -- the round-3 finding one line-fix away at
            # a second call site. ⚠️ It does NOT refuse: the write has already
            # committed, so refusing is not available and what is at risk is the
            # ids list, not the backup mapping, which was made durable before the
            # transaction. It is recorded so the log says which happened.
            note("INFO", f"document: journalled ({completion_verdict}) to {journal}")
            if completion_verdict == paths.FAILED:
                note(
                    "ERROR",
                    "document: the completed record's directory entry was not "
                    "flushed. The backup mapping written before the write is "
                    "unaffected; the list of created ids may not survive a power "
                    "loss.",
                )
        except Exception:
            # ⚠️ A failed completion must not un-write the tree, and must not be
            # silent. ⭐ Unlike before, the backup mapping is ALREADY on disk --
            # what is lost here is the list of ids, not the recovery path.
            note("ERROR", "document: the journal was not completed: " + traceback.format_exc())

        # ⭐ E12 to E14, one rule. Recorded BEFORE the owner is told, so a raise
        # in ``tell`` cannot lose it. ``journal`` names the stem this record
        # covers, so an intent left behind by a failed completion is covered by
        # THIS record and no other (BQ-1). ``tree`` stays on disk only.
        # ⭐ ``edited`` rides on the ended record only when the write edited
        # something, so every other ended record is exactly what it was.
        edited_fields = {"edited": result["edited"]} if result.get("edited") else {}
        # ⭐ ``deleted`` likewise (plan G4): Gramps IDs only, never a value.
        if result.get("deleted"):
            edited_fields["deleted"] = result["deleted"]
        record(
            outcomes.state_for(commits),
            created=result["created"],
            attached=result["attached"],
            commits=commits,
            journal_completed=journal_completed,
            journal=stem,
            tree=outcome.message,
            **edited_fields,
        )

        writer.tell(
            uistate,
            "Written",
            summary
            + "\n\nUndo record: "
            + journal
            + "\n\nBackup taken first: "
            + (taken.path or "(none)")
            + "\n\nEdit > Undo in Gramps also works, until Gramps closes.",
        )

        # ⛔ No prune call here -- the ``finally`` prunes whenever the backup was
        # KEPT, which is a strictly larger set than "the write succeeded".

        # ⛔ FALSE, always. This value becomes ``_present``'s, and ``_present`` is
        # reached from a ``GLib.idle_add`` callback where a TRUTHY return
        # reschedules -- which would run the whole write again.
        return False
    except Exception:
        note("ERROR", "document: the write failed: " + traceback.format_exc())
        # ⛔ E11 or E15, decided by the same flag that decides the backup. Before
        # the attempt nothing was written: ``failed``. After it the tree may have
        # changed, and only the intent journal speaks -- nothing is recorded, so
        # the reader says unknown rather than guessing.
        if not write_attempted:
            record("failed", "error")
        try:
            import gramps_live_api_writer as writer

            writer.tell(uistate, "The document could not be written", traceback.format_exc()[:2000])
        except Exception:
            pass
        return False
    finally:
        # ⛔ Every path out of this function passes here. A backup is removed only
        # when the write was NEVER ATTEMPTED -- never merely because it did not
        # visibly succeed.
        if not write_attempted:
            _discard_quietly(taken, note)
        else:
            # ⛔ **Kept implies pruned.** Pruning sat on the success path only,
            # which was correct while "kept" and "succeeded" named the same set.
            # They stopped naming the same set the moment a backup was kept after
            # a raise -- one fix opening a gap in a neighbouring bound.
            #
            # ⚠️ Otherwise a persistent post-commit callback failure, exactly the
            # one this file now documents, adds a full copy on **every retry** --
            # and the owner, told the document could not be written, retries. The
            # folder would grow without bound during the one situation in which
            # these backups matter most.
            #
            # ⭐ It cannot remove the copy just taken -- because that copy is
            # named to ``prune`` explicitly. ⚠️ This comment previously said the
            # newest stamp made it safe, which was a claim about the clock rather
            # than about the code, and false whenever the clock moves backward.
            _prune_quietly(taken, note)


def _put_the_package_on_the_path():
    """Make ``gramps_live_api`` importable inside Gramps' own frozen interpreter.

    Gramps runs on its own Python with its own ``sys.path``, and nothing this
    project installs is on it. Two answers, in order:

    ``GRAMPS_LIVE_API_SRC``
        an explicit directory, for an owner who put the checkout somewhere this
        cannot infer.
    the checkout beside this file
        the plugin directory is a hand-made junction into the checkout, so
        resolving symbolic links and stepping up one level lands on the checkout
        root. ``realpath`` is what follows the junction; ``dirname(__file__)``
        alone would land in Gramps' plugin folder, where there is no ``src``.

    ⚠️ **And this directory itself, which is the third answer and was learned
    the hard way.** Gramps ``exec``s a plugin rather than importing it, so the
    plugin folder is NOT on ``sys.path`` and a sibling module -- the writer --
    cannot be imported by name. Observed as ``ModuleNotFoundError: No module
    named 'gramps_live_api_writer'`` on the first real request, with the route
    already answered 202 and the failure visible only in ``host.log``.
    """
    named = os.environ.get("GRAMPS_LIVE_API_SRC")
    here = os.path.dirname(os.path.realpath(__file__))
    for candidate in (named, os.path.join(os.path.dirname(here), "src"), here):
        if candidate and os.path.isdir(candidate) and candidate not in sys.path:
            sys.path.insert(0, candidate)


def last_resort_log_path(environ, platform):
    """Where to write when ``gramps_live_api`` itself could not be imported.

    Public, and only so a test can pin it against the real one. See the note on
    ``DIRECTORY_NAME`` above for why the copy exists at all.
    """
    if platform == "win32":
        base = environ.get("APPDATA", "")
    else:
        base = environ.get("XDG_CONFIG_HOME") or os.path.join(environ.get("HOME", ""), ".config")
    return os.path.join(base, DIRECTORY_NAME, LOG_FILE)


def _inside_gramps():
    """Whether this module is really executing inside a Gramps process.

    ⛔ **``host.log`` is the ONLY place a genuinely failed start is visible.**
    ``load_on_reg`` swallows exceptions and the all-in-one build has no console
    -- R8's accepted risk 2 -- so a line in that file has to mean something
    happened to the real host.

    ⚠️ **It stopped meaning that.** The unit suite calls ``load_on_reg(None)`` to
    assert the hook never raises, which is exactly right; the hook then fails at
    ``from gi.repository import GLib`` and reported it to the PRODUCTION log.
    Sixty-eight such tracebacks accumulated against twenty-five real lines --
    **and a reader came one message from reporting the host down because of
    them.** A log that cries wolf is the same defect as a guard that fires on
    every route literal: it trains the reader to skip the one that matters.

    ``gramps`` is in ``sys.modules`` whenever Gramps' own code is running, and
    is not importable at all in this project's environment, so the check costs
    nothing and cannot be satisfied by accident. A failure that IS inside Gramps
    still reports, because Gramps got far enough to exec this file.
    """
    return "gramps" in sys.modules


def _last_resort_note(detail):
    """One ERROR line, written with nothing but built-ins. Silent if even that fails.

    ⛔ Refuses outside Gramps -- see ``_inside_gramps``. The traceback still
    reaches stderr through ``load_on_reg``, which is where a test or a probe
    should be reading it from anyway.
    """
    if not _inside_gramps():
        return
    try:
        path = last_resort_log_path(os.environ, sys.platform)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("ERROR the host plugin could not start: " + detail.strip() + "\n")
    except Exception:
        # There is genuinely nowhere left to report this, and raising would put
        # the exception back into the hook that eats it.
        pass
