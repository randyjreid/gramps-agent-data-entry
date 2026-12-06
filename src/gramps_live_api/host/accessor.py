"""The one module that touches the Gramps database. Everything here refuses the wrong thread.

⚠️ **This file is load-bearing by being the ONLY one.** R8: *"one accessor
module owns the boundary, and a test asserts that calling any DB helper from a
non-main thread raises."* ``tests/unit/test_host_thread_boundary.py`` asserts
both halves -- every public ``def`` here refuses a non-main thread, and no other
file the host consists of spells the database at all.

**So two rules apply to edits here, and both are checked:**

1. Every public function wears ``@on_main_thread``. It is not a reminder; the
   test calls each one from a spawned thread and requires ``WrongThread``.
2. Nothing callable is imported into this namespace. Import the module and reach
   through it -- ``status.TreeStatus``, never ``from .status import TreeStatus``
   -- because the test discovers helpers by reading this file's ``def``s, and an
   imported callable would be reachable on the module and invisible to that
   read.

⭐ **The database is read live, not cached from the signal.** ``dbstate.db`` is
rebound by Gramps itself before ``database-changed`` is emitted, so asking for it
at the moment of the request is both simpler and safer than mirroring it here: a
signal this host never received -- because it subscribed late, or because a
handler raised -- would otherwise leave ``/health`` confidently describing a tree
that is no longer open. The subscription's job is the log and the record, not the
answer.
"""

from __future__ import annotations

import os
import re
import sqlite3
import typing

from gramps_live_api import config
from gramps_live_api.core import _event_slot_names
from gramps_live_api.host import document, log, mainthread, media, reads, status

# ⚠️ Every import here is a MODULE, including ``typing``. Rule 2 above is
# checked with no exemption list, and ``from typing import Any`` would need one
# -- which is the enumeration failure this project refuses everywhere else: an
# exemption for a callable that is obviously harmless is an exemption the next
# callable slips through behind.

_DBSTATE: typing.Any = None
"""Gramps' ``DbState``, handed over once by the plugin at ``load_on_reg``.

Deliberately private and deliberately module-level: a caller that cannot name it
cannot pass the database to a thread, and the boundary test refuses this spelling
in every other file the host consists of.
"""


@mainthread.on_main_thread
def bind(dbstate: typing.Any) -> None:
    """Take Gramps' ``DbState``. Called once, from ``load_on_reg``, on the main thread."""
    global _DBSTATE
    _DBSTATE = dbstate


@mainthread.on_main_thread
def forget() -> None:
    """Drop it again -- used at shutdown, and by tests that need a known state."""
    global _DBSTATE
    _DBSTATE = None


@mainthread.on_main_thread
def tree_status() -> status.TreeStatus:
    """Whether a tree is open, and if so its name and how many people it holds.

    ⚠️ **Both reads are O(1) and that is a requirement, not an observation.**
    This is the only thing the host ever schedules onto the GTK loop, and R8's
    accepted risk 4 is that long work inside ``idle_add`` blocks that loop.
    ``get_dbname`` reads a cached string and ``get_number_of_people`` a table
    count; anything that walks people belongs behind a route this slice does not
    have.

    ⛔ **No tree text leaves here.** A name and a count, which is what keeps this
    slice unblocked by R3.

    ``load_on_reg`` fires with no tree open and ``dbstate.db`` a ``DummyDb``,
    which is the state this must start in -- so "closed" is the ordinary answer
    and not an error.
    """
    if _DBSTATE is None:
        return status.TreeStatus(open=False)

    database = _DBSTATE.db
    if database is None or not database.is_open():
        return status.TreeStatus(open=False)

    return status.TreeStatus(
        open=True,
        name=database.get_dbname(),
        people=database.get_number_of_people(),
    )


def _public(obj: typing.Any) -> typing.Any:
    """``obj``, or ``None`` if the tree marks it private. ⛔ EVERY fetch goes through this.

    ⭐ **The bound is on the whole reachable graph, not on the object asked for.**
    Two leaks of one class got through review as separate patches -- a public
    person leaking a PRIVATE birth event's date, and a public event leaking a
    PRIVATE place's name -- because the criterion asked *is the thing being
    returned private?* and the leaks were in what it **pointed at**. A third
    instance was then found by audit rather than by review, which is the
    signature of a rule that is enumerated rather than bounded.

    ⚠️ **A helper alone would not bound it**, because the next read route is
    written by somebody who has to remember. ``tests/unit/test_accessor_privacy_gate.py``
    reads THIS FILE and asserts that every ``get_*_from_handle`` and
    ``get_*_from_gramps_id`` call is wrapped here -- the same shape as the
    thread-boundary test, which discovers accessor helpers by reading the source
    instead of trusting a list. **A new route inherits the bound by being
    written, not by being remembered.**

    ⛔ **``None`` carries TWO facts and a direct target must tell them apart.**
    *Absent* and *present but private* are different answers, and collapsing them
    is ruling 1's second enforcement point broken. Adding this gate DID break it
    -- ``list_events`` on a private person started answering 200/empty instead of
    403 -- so a route with a direct target keeps the ungated fetch beside the
    gated one purely to distinguish, and reads only from the gated one.

    ⚠️ **A gate that answers two questions with one value is a gate that will be
    got wrong again**, which is why it is written down here rather than left to
    each call site to remember.
    """
    if obj is None:
        return None
    try:
        if obj.get_privacy():
            return None
    except AttributeError:
        # Not everything Gramps returns carries the flag. A thing that cannot be
        # private cannot be leaked by being private.
        return obj
    return obj


WITHHELD = "(name withheld)"
"""What a private name renders as.

⛔ **The person may be public while their NAME is not** -- the frozen checklist
records ``name/priv`` beside ``person/priv``. There is no way to show a name that
is marked private, so the identity check the display exists for degrades to *you
cannot confirm this, so do not proceed*. That is the correct failure: the owner
cancels. ⚠️ It is NOT the same as the private-birth-date case, where hiding the
date must never cost the name -- here the name itself is the private thing."""


def _name_spellings(name: typing.Any) -> list[str]:
    """Every spelling inside one ``Name``, or nothing if that name is private.

    ⛔ **This is the INDEXING half, and it is the subtler leak.** The search
    corpus was built from the primary name and every alternate, ungated -- so a
    private alternate spelling was *searchable*. The name itself never reached
    the wire, which is exactly what made it hard to see: **the route became an
    oracle for a name marked private**, and nothing on the wire looked wrong.
    """
    if _public(name) is None:
        return []
    given = name.get_first_name()
    surnames = [name.get_surname()]
    for surname in name.get_surname_list() or []:
        surnames.append(surname.get_surname())

    out = [given, *surnames]
    # ⛔ **The JOINED spellings, in both orders.**
    #
    # ⚠️ Without them a full-name search finds NOBODY. ``matches_term`` asks
    # whether the term is a substring of any ONE candidate, and the parts above
    # are exactly that -- parts. A term spanning given and surname is a substring
    # of neither, so it matches nothing, and empty reads as *not in the tree*,
    # which routes to CREATE. Issue #176; the chain it feeds is #177.
    #
    # ⭐ Joining here rather than splitting the TERM is deliberate, and the plan
    # argues it: ``matches_term`` serves find_place, find_source and
    # find_citation too, so splitting would change what "contains" means for
    # every one of them and would widen what matches with ``RESULT_CAP``
    # downstream. This widens nothing -- a person matches only if the term really
    # is a substring of a name they hold.
    #
    # ⛔ And it cannot reach either privacy bound: the private-name gate is the
    # line above, and ``reads.bound`` drops private rows before counting.
    # ⛔ The COMPLETE recorded surname, assembled here rather than assumed.
    #
    # ⚠️ A name may hold several surname components, each with a prefix written
    # before it (`van`, `de`) and a connector written after it (Spanish `y`) --
    # and those are literal text of the recorded name, not decoration. Joining
    # the given name to each raw component separately never produces what the
    # tree actually shows, so a search for the name as written still finds
    # nobody, and empty routes to CREATE.
    #
    # ⭐ Assembled explicitly rather than trusting `get_surname()` to render it.
    # This project's own note says `SurnameBase.get_surname` renders prefix,
    # surname, connector -- so the composed form may duplicate it, which costs a
    # redundant candidate and nothing else. Relying on that reading and being
    # wrong costs a person who cannot be found by their own name.
    composed = " ".join(
        piece
        for surname in name.get_surname_list() or []
        for piece in (
            str(getattr(surname, "get_prefix", lambda: "")() or ""),
            str(surname.get_surname() or ""),
            str(getattr(surname, "get_connector", lambda: "")() or ""),
        )
        if piece
    ).strip()
    if composed:
        surnames.append(composed)

    for surname in surnames:
        if given and surname:
            out.append(f"{given} {surname}")
            out.append(f"{surname} {given}")
    return [part for part in dict.fromkeys(out) if part]


def _name_shown(name: typing.Any) -> str:
    """One ``Name`` as the owner reads it, or ``WITHHELD``. ⛔ The RENDERING half."""
    if _public(name) is None:
        return WITHHELD
    parts = [part for part in (name.get_surname(), name.get_first_name()) if part]
    return ", ".join(parts) or "(no name)"


def _person_names(person: typing.Any) -> list[str]:
    """Every spelling of a person's name the tree holds -- primary AND alternates.

    ⭐ **The alternates are the point, and it is confirmed against the tree.** A
    search for one spelling misses somebody whose PRIMARY name uses another and
    who carries the searched spelling only as an alternate name. Measured on the
    owner's copy: one person's primary surname uses an umlaut while the ``ue``
    spelling sits in her alternate names, so a primary-only search does not find
    her -- one step from entering a duplicate mother.
    """
    out: list[str] = []
    for name in [person.get_primary_name(), *person.get_alternate_names()]:
        if name is None:
            continue
        out.extend(_name_spellings(name))
    return out


def _person_display(person: typing.Any, database: typing.Any) -> str:
    shown = _name_shown(person.get_primary_name())
    try:
        birth = person.get_birth_ref()
        # ⛔ The REFERENCE carries its own ``priv``, separately from the event
        # it points at. A public person joined to a public event by a PRIVATE
        # EventRef was leaking the date the reference was marked to hide.
        if birth is not None and _public(birth) is not None:
            event = _public(database.get_event_from_handle(birth.ref))
            # ⛔ The EVENT's own flag, not just the person's. A public person
            # whose birth event is marked private was leaking that event's date
            # through the person's display -- private text reached the wire via
            # a public related record, which is the `priv` bound bypassed rather
            # than enforced.
            if event is not None and not event.get_privacy():
                date = event.get_date_object()
                if date is not None and not date.is_empty():
                    shown += f"  (b. {date.get_year() or date})"
    except Exception:
        pass
    return shown


@mainthread.on_main_thread
def find_people(term: str) -> reads.Found:
    """People whose name contains ``term``, private ones excluded and uncounted.

    ⭐ **Measured live, and ACCEPTED at the measured cost.** A full walk of the
    owner's 2,933-person tree through this route takes **343-402 ms**. An earlier
    proxy said ~48 ms; that was raw sqlite plus ``json.loads`` and Gramps' own
    ``Person`` construction is roughly seven times it. **The proxy was wrong and
    the live number is the one that counts.**

    ⛔ **It is not optimised, and the ~200 ms figure it exceeds has been
    withdrawn.** That threshold came from R8's general caution about blocking the
    GTK loop, not from how this route is used: a handful of searches per
    document, driven by an agent, while the owner is reading a chat window and
    not looking at Gramps.

    ⛔ **The fast alternatives are refused on correctness, not on effort.** The
    indexed ``given_name``/``surname`` columns read all 2,933 rows in ~7 ms but
    hold no alternate names -- which is the entire reason this walk exists. And a
    hybrid that queried the index first and fell back to the walk only on an
    empty result would stop after finding three primary-name matches and silently
    miss a fourth carrying the name only as an alternate: **the ``Kuenkele``
    failure wearing a performance costume.**

    **If a third-of-a-second hitch turns out to annoy the owner while he is
    working in Gramps, that is the use-derived trigger to chunk this across
    callbacks. Not before.**
    """
    wanted = reads.require_term(term)
    if _DBSTATE is None:
        return reads.Found()
    database = _DBSTATE.db
    rows = []
    for person in database.iter_people():
        if not reads.matches_term(wanted, *_person_names(person)):
            continue
        rows.append(
            (
                bool(person.get_privacy()),
                reads.Match(
                    gramps_id=person.get_gramps_id(),
                    display=_person_display(person, database),
                ),
            )
        )
    return reads.bound(rows)


@mainthread.on_main_thread
def find_place(term: str) -> reads.Found:
    """Places whose name, title or ``hierarchy`` contains ``term`` (plan M8).

    Five Unterensingen variants already exist. ⭐ **The enclosing chain is matched
    too**, so a county created under an existing state is found by the state's
    text, and a row whose chain is not empty carries it as ``hierarchy``.

    ⚠️ **A deliberate deviation from keyed lookups, and it adds no database
    reads.** The walk below already visits every place once; it builds an index
    of PUBLIC places only, each mapped to its name, its Gramps ID and the handle
    from ``_first_ref``, and every chain is assembled from that index. A private
    place is never in it, so a private enclosing place ends the chain exactly as
    on ``read_record``'s keyed path, and its name is neither shown nor matched.

    ⛔ **Own-name matches come first** (``/code-review`` round 1). A row whose
    name or title holds the term goes before a row that matched only on its
    chain, each group in walk order, and ``reads.bound`` caps the joined list.
    So the first ``min(RESULT_CAP, own-name matches)`` rows are exactly the rows
    this read returned before the chain was matched: a village's spelling
    variants are never withheld behind the churches and farms inside it.
    ``matched`` still counts every public match of both kinds.
    """
    wanted = reads.require_term(term)
    if _DBSTATE is None:
        return reads.Found()
    database = _DBSTATE.db
    index: dict[str, tuple[str, str, str | None]] = {}
    walked: list[tuple[bool, str, str, str, str]] = []
    for place in database.iter_places():
        handle = str(place.get_handle())
        public = _public(place) is not None
        if public:
            index[handle] = (_place_label(place), str(place.get_gramps_id()), _first_ref(place))
        name = place.get_name().get_value() or place.get_title() or ""
        walked.append((public, handle, str(place.get_gramps_id()), name, place.get_title()))
    named: list[tuple[bool, reads.Match]] = []
    enclosed: list[tuple[bool, reads.Match]] = []
    for public, handle, gramps_id, name, title in walked:
        hierarchy = ""
        if public:
            label, _gramps_id, start = index[handle]
            hierarchy, _enclosed_by = _chain_text(label, handle, start, index.get)
        by_name = reads.matches_term(wanted, name, title)
        if not by_name and not reads.matches_term(wanted, hierarchy):
            continue
        detail: dict[str, str | int | bool | reads.Found] = (
            {"hierarchy": hierarchy} if hierarchy else {}
        )
        (named if by_name else enclosed).append((not public, reads.Match(gramps_id, name, detail)))
    return reads.bound(named + enclosed)


@mainthread.on_main_thread
def find_source(term: str) -> reads.Found:
    """Sources whose title or author contains ``term``."""
    wanted = reads.require_term(term)
    if _DBSTATE is None:
        return reads.Found()
    database = _DBSTATE.db
    rows = []
    for source in database.iter_sources():
        title = source.get_title() or ""
        author = source.get_author() or ""
        if not reads.matches_term(wanted, title, author):
            continue
        shown = f"{title} -- {author}" if author else title
        rows.append((bool(source.get_privacy()), reads.Match(source.get_gramps_id(), shown)))
    return reads.bound(rows)


@mainthread.on_main_thread
def find_citation(source_gramps_id: str, page: str = "") -> reads.Found:
    """⭐ *Has this document already been entered?* -- the question whose absence
    caused three documents to be entered twice.

    Citations of one source, optionally narrowed by page. ⚠️ **The source id is
    the search term here**, so this is not a way to list every citation.
    """
    wanted = reads.require_term(source_gramps_id)
    if _DBSTATE is None:
        return reads.Found()
    database = _DBSTATE.db
    # ⚠️ ``_public`` returns None for TWO different facts -- absent, and present
    # but private -- and a direct target must tell them apart. Collapsing them is
    # ruling 1's second enforcement point broken, so the raw fetch is kept to
    # distinguish, and only the gated one is ever read from.
    raw = database.get_source_from_gramps_id(wanted)
    source = _public(raw)
    if raw is not None and source is None:
        raise reads.TargetIsPrivate(f"source {wanted} is marked private in this tree")
    if source is None:
        return reads.Found()
    handle = source.get_handle()
    narrow = str(page or "").strip()
    rows = []
    for citation in database.iter_citations():
        if citation.get_reference_handle() != handle:
            continue
        this_page = citation.get_page() or ""
        if narrow and not reads.matches_term(narrow, this_page):
            continue
        rows.append(
            (
                bool(citation.get_privacy()),
                reads.Match(citation.get_gramps_id(), this_page or "(no page)"),
            )
        )
    return reads.bound(rows)


@mainthread.on_main_thread
def list_events(person_gramps_id: str) -> reads.Found:
    """One person's events, so citing an existing one stops meaning duplicating it.

    ⛔ **Refused BY NAME if that person is private** -- ruling 1's second
    enforcement point. Reporting them absent would leave the caller unable to
    tell *no such person* from *that person is private*.
    """
    wanted = reads.require_term(person_gramps_id)
    if _DBSTATE is None:
        return reads.Found()
    database = _DBSTATE.db
    # ⚠️ Same as ``find_citation``: absent and private are different answers and
    # the gate cannot carry the difference on its own.
    raw = database.get_person_from_gramps_id(wanted)
    person = _public(raw)
    if raw is not None and person is None:
        raise reads.TargetIsPrivate(
            f"{wanted} is marked private in this tree, so their events cannot be listed"
        )
    if person is None:
        return reads.Found()
    rows = []
    # ⚠️ **``get_event_ref_list()`` ALREADY contains the birth and the death.**
    #
    # ⛔ A review round reported that it does not -- that Gramps keeps them in
    # ``birth_ref``/``death_ref`` slots this loop never walked, so births and
    # deaths had no citable Gramps ID. **That is false, and it was fixed before it
    # was checked.** Gramps' ``Person.get_birth_ref`` is
    # ``event_ref_list[birth_ref_index]`` (``gen/lib/person.py:814``) -- an INDEX
    # into this very list -- and ``set_birth_ref`` appends to it. There is no
    # state in which a birth is reachable by the slot and not by this loop.
    #
    # ⚠️ **The negative control fired anyway**, which is the part worth
    # remembering. The fixture's fake ``Person`` returned the slots separately
    # from its ref list, so it encoded the false premise; deleting the traversal
    # then failed a test that was only ever asserting the fixture's own shape.
    # **A control proves the code satisfies the fixture, not that the defect was
    # real.** Confirmed against the live tree: a person's birth is returned by
    # this loop with no slot traversal at all.
    for ref in person.get_event_ref_list():
        if _public(ref) is None:
            continue
        event = _public(database.get_event_from_handle(ref.ref))
        if event is None:
            continue
        # ⚠️ No local date handling any more: the shared renderer reads the
        # date itself, and a second copy here is what let the two drift.
        place = ""
        if event.get_place_handle():
            found = _public(database.get_place_from_handle(event.get_place_handle()))
            # ⛔ The PLACE's own flag too. A public event referencing a private
            # place was putting that place's name on the wire -- the same bypass
            # as the birth date above, one relation further out.
            if found is not None and not found.get_privacy():
                place = found.get_name().get_value() or found.get_title() or ""
        # ⛔ **ONE renderer, shared with the approval dialog.** Not a tidy-up --
        # this is the third time these two descriptions of an event disagreed on
        # this branch alone: first the place, then the date's precision, then the
        # description. Each was a real way for the caller to pick an id it could
        # see was distinct and hand the owner a line that was not.
        #
        # ⚠️ Two events sharing a type, date and place differ ONLY by their
        # description -- two Occupation rows, two Residence rows in one census --
        # and this renderer omitted it while the dialog showed it. **The caller
        # had to guess**, in the lookup the workflow tells it to trust.
        #
        # ⭐ Sharing the renderer ends the class rather than fixing its third
        # instance: what the caller reads and what the owner approves are now the
        # same string, produced once.
        shown = _event_display(event, place)
        rows.append((bool(event.get_privacy()), reads.Match(event.get_gramps_id(), shown)))
    return reads.bound(rows)


def _family_display(database: typing.Any, family: typing.Any) -> str:
    """A family as the owner recognises it: the couple, and how many children."""
    parts = []
    for handle in (family.get_father_handle(), family.get_mother_handle()):
        if not handle:
            continue
        person = _public(database.get_person_from_handle(handle))
        if person is not None:
            parts.append(_person_display(person, database))
    shown = " + ".join(parts) or "(no parents recorded)"
    # ⛔ Counted through the gate, exactly like the parents above. A raw
    # ``len(get_child_ref_list())`` on a PUBLIC family reports its private
    # children too -- "[3 children]" where two are public announces that a
    # hidden one exists. That is the leak by arithmetic ``reads.bound`` is built
    # to prevent, arriving through a display string instead of through a count.
    children = 0
    for ref in family.get_child_ref_list():
        if _public(ref) is None:
            continue
        if _public(database.get_person_from_handle(ref.ref)) is not None:
            children += 1
    return shown + (f"  [{children} children]" if children else "")


def _membership_is_public(family: typing.Any, person_handle: typing.Any) -> bool:
    """Whether this person's membership of this family may be shown at all.

    ⛔ **The backlink carries no reference, which is why this is needed.**
    ``get_parent_family_handle_list()`` returns HANDLES, so the ``ChildRef``
    marked private lives on the FAMILY's side and nothing on the person's side
    points at it. Walking from the child therefore reached a public family with
    public parents and returned it, publishing the one fact that was marked
    private: **that this child belongs to this household.**

    ⚠️ **The reference gate does not cover this, and the difference is worth
    stating.** ``test_every_reference_is_gated_before_it_is_followed`` bounds
    dereferences of a ``.ref``; there is no ``.ref`` on this path. A rule about
    how references are followed cannot see a leak that follows a bare handle.

    Returns True when the person is not a child of this family -- a spouse link
    is two handle slots on the family and carries no privacy flag of its own.
    """
    for ref in family.get_child_ref_list():
        if ref.ref == person_handle:
            return _public(ref) is not None
    return True


@mainthread.on_main_thread
def find_families(person_gramps_id: str) -> reads.Found:
    """The families one person belongs to, as spouse or as child.

    ⭐ **This is what closes the gap that a Marriage License exposed.** A marriage
    belongs to a FAMILY, and ``list_events`` takes a person -- so the state of a
    family-level record could not be determined at all, and the same wall stands
    in front of every household census.

    ⛔ **Refused BY NAME if the person is private**, and a private family is
    dropped from the listing rather than reported -- ruling 1's two enforcement
    points, as everywhere else.
    """
    wanted = reads.require_term(person_gramps_id)
    if _DBSTATE is None:
        return reads.Found()
    database = _DBSTATE.db
    existed, person = _by_gramps_id(database, "person", wanted)
    if existed and person is None:
        raise reads.TargetIsPrivate(
            f"{wanted} is marked private in this tree, so their families cannot be listed"
        )
    if person is None:
        return reads.Found()
    return _families_of(database, person)


def _families_of(database: typing.Any, person: typing.Any) -> reads.Found:
    """The families one PUBLIC person belongs to, as spouse or as child, bounded.

    ⭐ **Moved here unchanged from ``find_families``**, so ``read_record`` gives a
    person's families by the same code. The existing ``find_families`` tests are
    what prove the move changed nothing.
    """
    rows = []
    seen = set()
    for handle in [
        *person.get_family_handle_list(),
        *person.get_parent_family_handle_list(),
    ]:
        if handle in seen:
            continue
        seen.add(handle)
        raw = database.get_family_from_handle(handle)
        family = _public(raw)
        if family is None:
            continue
        # ⛔ The MEMBERSHIP can be private while both ends are public.
        if not _membership_is_public(family, person.get_handle()):
            continue
        rows.append((False, reads.Match(family.get_gramps_id(), _family_display(database, family))))
    return reads.bound(rows)


@mainthread.on_main_thread
def list_family_events(family_gramps_id: str) -> reads.Found:
    """A family's own events -- marriage, and anything else recorded on the couple.

    ⚠️ **Marriages are not on either person.** Asking a person for their events
    and concluding there is no marriage is how a second marriage record gets
    entered for a couple who already have one.
    """
    wanted = reads.require_term(family_gramps_id)
    if _DBSTATE is None:
        return reads.Found()
    database = _DBSTATE.db
    existed, family = _by_gramps_id(database, "family", wanted)
    if existed and family is None:
        raise reads.TargetIsPrivate(f"family {wanted} is marked private in this tree")
    if family is None:
        return reads.Found()

    rows = []
    for ref in family.get_event_ref_list():
        if _public(ref) is None:
            continue
        raw = database.get_event_from_handle(ref.ref)
        event = _public(raw)
        if event is None:
            continue
        # ⚠️ No local date handling any more: the shared renderer reads the
        # date itself, and a second copy here is what let the two drift.
        place = ""
        if event.get_place_handle():
            found = _public(database.get_place_from_handle(event.get_place_handle()))
            if found is not None:
                place = found.get_name().get_value() or found.get_title() or ""
        # ⛔ The same one renderer -- see ``list_events``. A family's marriage is
        # chosen from this list exactly as a person's events are chosen from that
        # one, so it needs the same completeness.
        shown = _event_display(event, place)
        rows.append((False, reads.Match(event.get_gramps_id(), shown)))
    return reads.bound(rows)


@mainthread.on_main_thread
def list_notes(gramps_id: str, kind: str = "person") -> reads.Found:
    """The notes attached to one record, so a manual cleanup can name them.

    ⚠️ **Written because the note IDs for a cleanup could not be produced at
    all** -- they were reachable only by reading an export by hand.
    """
    wanted = reads.require_term(gramps_id)
    asked = str(kind or "person")
    if asked not in NOTE_KINDS:
        # ⛔ Refuse rather than default to "person". Silently retargeting means a
        # misspelt kind answers about a different object entirely, and "no
        # notes" is a result a caller acts on.
        raise reads.UnknownKind(
            f"{asked!r} is not a kind of record this can look up. "
            "Use one of: " + ", ".join(NOTE_KINDS)
        )
    if _DBSTATE is None:
        return reads.Found()
    database = _DBSTATE.db
    existed, obj = _by_gramps_id(database, asked, wanted)
    if existed and obj is None:
        raise reads.TargetIsPrivate(f"{wanted} is marked private in this tree")
    if obj is None:
        return reads.Found()

    rows = []
    for handle in obj.get_note_list():
        raw = database.get_note_from_handle(handle)
        note = _public(raw)
        if note is None:
            continue
        text = " ".join((note.get() or "").split())
        rows.append(
            (
                False,
                reads.Match(note.get_gramps_id(), text[:200] + ("..." if len(text) > 200 else "")),
            )
        )
    return reads.bound(rows)


@mainthread.on_main_thread
def list_associations(person_gramps_id: str) -> reads.Found:
    """A person's associations -- godparents and the like. ⛔ READ ONLY.

    ⚠️ **Stored as ``personref`` with a relationship string**, and findable until
    now only by grepping an export. Exposing them prevents entering a godparent
    who is already recorded; ⛔ **writing them is a vocabulary change and has no
    use-derived trigger**, so this reads and nothing more.
    """
    wanted = reads.require_term(person_gramps_id)
    if _DBSTATE is None:
        return reads.Found()
    database = _DBSTATE.db
    existed, person = _by_gramps_id(database, "person", wanted)
    if existed and person is None:
        raise reads.TargetIsPrivate(
            f"{wanted} is marked private in this tree, so their associations cannot be listed"
        )
    if person is None:
        return reads.Found()

    rows = []
    for ref in person.get_person_ref_list():
        if _public(ref) is None:
            continue
        raw = database.get_person_from_handle(ref.ref)
        other = _public(raw)
        if other is None:
            continue
        relation = ref.get_relation() or "(unspecified)"
        rows.append(
            (
                False,
                reads.Match(
                    other.get_gramps_id(), f"{relation}: {_person_display(other, database)}"
                ),
            )
        )
    return reads.bound(rows)


@mainthread.on_main_thread
def resolve_nodes(graph: dict[str, typing.Any], *, bound: bool = False) -> document.Resolution:
    """Look up every node that says it already exists, and read its name from the TREE.

    ⭐ **The display string comes from Gramps, never from the graph.** If the
    model picked the wrong Gramps ID, the owner reads the wrong person's name in
    the dialog and cancels -- echoing back the name the model supplied would
    defeat the only check there is.

    ⚠️ **What one call reads, on the main thread** (R8's accepted risk 4 caps what
    one ``idle_add`` callback may do). **No call iterates a table of the tree,
    with ONE stated exception:** a graph that links files (``media``, plan M9)
    walks the media table once, in ``_media_held``, because Gramps indexes media
    by description and Gramps ID only and a duplicate by path or digest cannot be
    found otherwise (OQ-4). ``tests/unit/test_media_resolution.py`` walks this
    module's syntax and fails if any other ``iter_*`` call is reachable from here.
    That graph also reads files from disk: ``lstat`` and a listing for each name
    below the media base path, and one read of each file of at most
    ``media.MEDIA_MAX_BYTES`` (``_media_states``). Every other database read is
    one of:

    - a lookup by Gramps ID of a record the graph names: a node with a
      ``gramps_id``, an edit's target, the event, child or record a link or
      citation edit names, the person a family edit names, or a place edit's
      new place (``_by_gramps_id``);
    - ``find_backlink_handles`` on a record the graph names;
    - a lookup by handle of one of those backlinks, or of a record reached from
      a record already read by following a handle it holds (a reference, a
      citation, a note, a place, a source, a parent or a child).

    The helpers that make them are ``_by_gramps_id``, ``_display_of``,
    ``_children_of``, ``_prior_events_of``, ``_already_sourced`` and
    ``_edit_states`` with the functions it calls. A
    document names a handful of records, but **one record can hold, or be
    referred to by, hundreds of others, so the cost grows with the records the
    graph names, what they hold and what refers to them, not with the
    document's length.**

    A node that does not resolve comes back with ``found=False`` rather than
    raising, so the caller can refuse the **whole batch** naming every missing
    id at once instead of one per round trip.

    ⭐ **Edits resolve here too, by the same function at proposal and approval**
    (plan C2). ``bound`` is the graph's shape: unbound (the agent's, from
    ``/resolve``) matches a removal by its name and RETURNS the digest of what it
    matched; bound (the stored graph, at approval) matches by name AND digest.
    """
    # ⛔ A READ: this resolves ids and writes nothing, so the
    # committed-change rule does not apply -- see ``document.parse``.
    parsed = document.parse(graph, writes=False, bound=bound)
    if _DBSTATE is None:
        return document.Resolution(
            nodes=tuple(
                document.Resolved(r.local_id, r.gramps_id, r.kind, found=False)
                for r in document.requested(parsed)
            )
            + tuple(
                document.Resolved(r.local_id, r.gramps_id, r.kind, found=False, purpose="edit")
                for r in document.edit_targets(parsed) + document.link_targets(parsed)
            ),
            # ⛔ M9: with no tree there is no base path, so no file is checked.
            media=tuple(
                document.MediaState(str(entry.get("id")), problem=media.NOT_CHECKED)
                for entry in parsed.media
            ),
        )
    database = _DBSTATE.db
    found: list[document.Resolved] = []
    # ⭐ The GATED objects, by local id, kept for the already-cited check below.
    # Nothing ungated is stored: every entry came out of ``_by_gramps_id``.
    gated: dict[str, typing.Any] = {}
    # ⭐ Computed once from the graph, not per node: it is a property of the
    # proposal, and asking it inside the loop would walk the events N times.
    touched = document.types_the_proposal_touches(parsed)
    for request in document.requested(parsed):
        # ⛔ The gate lives inside the fetch now, so nothing ungated arrives here.
        # ``/resolve`` used to answer found=True for a private record, which
        # confirmed its existence to the agent -- the same class as the display
        # leaks, on the WRITE path rather than a read.
        existed, obj = _by_gramps_id(database, request.kind, request.gramps_id)
        private = existed and obj is None
        if obj is not None:
            gated[request.local_id] = obj
        found.append(
            document.Resolved(
                local_id=request.local_id,
                gramps_id=request.gramps_id,
                kind=request.kind,
                found=obj is not None,
                display=_display_of(database, request.kind, obj) if obj is not None else "",
                private=private,
                children=_children_of(database, request.kind, obj),
                prior_events=_prior_events_of(database, request, obj, touched),
            )
        )
    # ⭐ The record each edit changes, through the SAME gated fetch, so a private
    # target is refused by name and a missing one reported missing (ruling 1).
    # ⛔ Never put in ``gated``: an edit target is not an attachment target, and
    # ``_already_cited`` must not test the owner's citation list for a citation
    # aimed at an added name, which holds none yet (review r2 finding 1).
    targets: dict[str, typing.Any] = {}
    # ⭐ Plan G4: the event a share or removal names resolves through the SAME
    # gated fetch, under the synthetic id ``<edit id>:event``.
    for request in document.edit_targets(parsed) + document.link_targets(parsed):
        existed, obj = _by_gramps_id(database, request.kind, request.gramps_id)
        if obj is not None:
            targets[request.local_id] = obj
        found.append(
            document.Resolved(
                local_id=request.local_id,
                gramps_id=request.gramps_id,
                kind=request.kind,
                found=obj is not None,
                display=_display_of(database, request.kind, obj) if obj is not None else "",
                private=existed and obj is None,
                purpose="edit",
            )
        )
    return document.Resolution(
        nodes=tuple(found),
        already_cited=_already_cited(parsed, found, gated),
        already_sourced=_already_sourced(database, parsed, found, gated),
        edits=_edit_states(database, parsed, targets, bound=bound),
        media=_media_states(database, parsed, bound=bound),
    )


# ---------------------------------------------------------------------------
# Edits (plan C2): the tree forms each edit is compared against.
#
# ⛔ **The writer carries a copy of every comparator below**, because the plugin
# may not import the package. ``tests/unit/test_edit_resolution.py`` runs both
# copies over the same fake objects and asserts they agree, the precedent the
# note types set.
# ---------------------------------------------------------------------------


def _name_fields(name: typing.Any) -> tuple[str, str | None, str] | None:
    """``(given, single surname, every surname as written)`` of a PUBLIC name, or ``None``.

    ⛔ **The third name reader, and it gates first** (owner's ruling, 3 Dec 2026,
    on the C2 PR 1 build). ``_name_spellings`` and ``_name_shown`` cannot give the
    exact parts an edit is compared against, so this is the one other function
    allowed to take a ``Name`` apart. A private name answers ``None`` and none of
    its parts is read.

    * ``given``: the given name exactly as the tree holds it;
    * single surname: ``""`` for none, ``None`` for more than one component,
      because an edit changes only a single surname;
    * every surname as written: prefix, surname and connector of each component,
      for the dialog's removal line.
    """
    if _public(name) is None:
        return None
    given = str(name.get_first_name() or "")
    surnames = list(name.get_surname_list() or [])
    single: str | None
    if not surnames:
        single = ""
    elif len(surnames) > 1:
        single = None
    else:
        single = str(surnames[0].get_surname() or "")
    written = " ".join(
        piece
        for surname in surnames
        for piece in (
            str(getattr(surname, "get_prefix", lambda: "")() or ""),
            str(surname.get_surname() or ""),
            str(getattr(surname, "get_connector", lambda: "")() or ""),
        )
        if piece
    )
    return given, single, written


def _type_key_of(name: typing.Any) -> str:
    """A name's type as the frozen ENGLISH key, or ``""``. ⛔ Never localised ``str()``.

    ``xml_str`` is Gramps' own ``_DATAMAP`` key, which is what the frozen table
    was derived from. A custom type answers ``""`` even when its text equals a
    key, so a custom "Married Name" never matches the built-in one.
    """
    try:
        kind = name.get_type()
        if kind.is_custom():
            return ""
        key = str(kind.xml_str())
    except Exception:
        return ""
    return key if key in document.NAME_TYPES else ""


def _state_of(obj: typing.Any) -> typing.Any:
    """A Gramps object as Gramps 6's own JSON object form.

    ⛔ **A copy of ``gramps.gen.lib.json_utils.object_to_dict``**, because ``src/``
    may not import ``gramps``. The PR 1 probe ran this copy and Gramps' own over
    real ``Name`` objects (custom type, private, dated, cited) and they agreed;
    the writer holds the same copy, bound by test.
    """
    if obj is None or isinstance(obj, (float, int, str)):
        return obj
    if isinstance(obj, (list, tuple)):
        return [_state_of(item) for item in obj]
    return {key: _state_of(value) for key, value in obj.get_object_state().items()}


def _name_digest(name: typing.Any) -> str:
    """The SHA-256 of one whole ``Name`` in that form, as JSON with sorted keys."""
    import hashlib
    import json

    text = json.dumps(_state_of(name), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _shown_surname(fields: tuple[str, str | None, str]) -> str:
    """The surname ``read_record``'s ``name_details`` shows, from an already-gated tuple.

    ⭐ **ONE value for two jobs**: what the agent is told to copy, and what an
    alternate name is compared against (C2 PR 1, Codex r1). The single surname
    when there is one component (or none), else every component as written.
    ⛔ Reads no part of a name itself: ``fields`` is ``_name_fields``' answer.
    The writer's ``_shown_surname_of`` is its twin, bound by test.
    """
    _given, single, written = fields
    return single if single is not None else written


def _name_parts(name: typing.Any, fields: tuple[str, str | None, str]) -> str:
    """Every part of a PUBLIC name as the tree holds it, for the removal line.

    ``fields`` is ``_name_fields(name)``, already gated. ⭐ **Every part, not the
    triple**: what the owner is agreeing to remove is the whole name, so a suffix
    or a call name the triple does not carry is shown.
    """
    given, _single, surnames = fields
    shown = " ".join(part for part in (given, surnames) if part) or "(no name)"
    extras = []
    for label, getter in (
        ("suffix", "get_suffix"),
        ("title", "get_title"),
        ("call name", "get_call_name"),
        ("nickname", "get_nick_name"),
        ("family nickname", "get_family_nick_name"),
    ):
        value = str(getattr(name, getter, lambda: "")() or "")
        if value:
            extras.append(f"{label} {value}")
    try:
        date = name.get_date_object()
        if date is not None and not date.is_empty():
            extras.append(f"date {date}")
    except Exception:
        pass
    return shown + (f" ({'; '.join(extras)})" if extras else "")


WITHHELD_REFERENCE = "(withheld: marked private)"
"""⛔ What a removed name's private citation or note renders as. Never its ID
(plan C2, review r4 finding 3)."""


def _name_references(database: typing.Any, name: typing.Any) -> tuple[str, ...]:
    """A removed name's citations and notes: public ones by Gramps ID, private as withheld.

    ⛔ **Each fetch through ``_public``**, the way ``_citations_of`` and
    ``list_notes`` already do, so the privacy-gate test sees it.
    """
    shown: list[str] = []
    for handle in name.get_citation_list() or []:
        citation = _public(database.get_citation_from_handle(handle))
        shown.append(
            "citation " + str(citation.get_gramps_id())
            if citation is not None
            else "citation " + WITHHELD_REFERENCE
        )
    for handle in name.get_note_list() or []:
        note = _public(database.get_note_from_handle(handle))
        shown.append(
            "note " + str(note.get_gramps_id())
            if note is not None
            else "note " + WITHHELD_REFERENCE
        )
    return tuple(shown)


def _edit_states(
    database: typing.Any,
    parsed: document.Graph,
    targets: dict[str, typing.Any],
    *,
    bound: bool,
) -> tuple[document.EditState, ...]:
    """What the tree says about every edit, in graph order (plan C2).

    ⚠️ **An edit whose target did not resolve gets no state here**: it is refused
    as private or missing first, by ``Resolution.refusal``'s order.
    """
    states: list[document.EditState] = []
    # ⭐ One participant read per event, however many of its fields are edited.
    shared: dict[str, tuple[tuple[str, ...], bool]] = {}
    for edit in parsed.edits:
        local = str(edit["id"])
        record = targets.get(local)
        if record is None:
            continue
        if document.is_link_field(edit["field"]):
            states.append(_link_edit_state(database, parsed, edit, targets, bound=bound))
            continue
        kind = document.EDIT_FIELDS[str(edit["field"])]
        if kind == "event":
            gramps_id = str(edit["gramps_id"])
            if gramps_id not in shared:
                shared[gramps_id] = _participants_shown(database, record)
            states.append(_event_edit_state(database, edit, record, shared[gramps_id]))
        elif kind == "note":
            states.append(_note_edit_state(edit, record))
        else:
            states.append(_edit_state(database, edit, record, bound=bound))
    return tuple(states)


def _participants_shown(database: typing.Any, event: typing.Any) -> tuple[tuple[str, ...], bool]:
    """Every PUBLIC participant as the dialog names it, and whether one is private.

    ⭐ **Every one, not the first 25**: the owner is agreeing to change an event
    these records share, so the list is not capped the way a read's is.
    """
    rows, hidden = _participant_rows(database, event)
    shown = tuple(
        f"{match.gramps_id}  {match.display} ({match.detail.get('role')})" for _, match in rows
    )
    return shown, hidden


def _event_date(event: typing.Any) -> str:
    """An event's date exactly as ``read_record`` shows it, ``""`` for none.

    ⛔ ``_event_detail``'s form, and the writer's ``_date_of`` is its twin, bound
    by test (plan C2, E8).
    """
    date = event.get_date_object()
    return str(date) if date is not None and not date.is_empty() else ""


def _event_description(event: typing.Any) -> str:
    """An event's description as ``read_record`` shows it. The writer's twin is bound."""
    return str(event.get_description() or "")


def _note_digest(note: typing.Any) -> str:
    """⛔ The SHA-256 hex of a PUBLIC note's whole text, what ``prepend``'s ``was`` is.

    ``read_record`` shows it as ``text_sha256``; the writer's ``_note_digest`` is
    its twin, bound by test. A digest reveals nothing of the text (plan OQ-8).
    """
    import hashlib

    return hashlib.sha256(str(note.get() or "").encode("utf-8")).hexdigest()


def _event_edit_state(
    database: typing.Any,
    edit: dict[str, typing.Any],
    event: typing.Any,
    shared: tuple[tuple[str, ...], bool],
) -> document.EditState:
    """What the tree says about one ``date``, ``place`` or ``description`` edit (PR 2).

    ⛔ **``problem`` names the edit field and Gramps IDs only, never a value**
    (C2 PR 1, /code-review r1): it reaches the ended record and host.log. The
    tree's current value rides in ``current``, for the agent only.
    """
    local, gramps_id, field_name = str(edit["id"]), str(edit["gramps_id"]), str(edit["field"])
    participants, hidden = shared

    def state(**fields: typing.Any) -> document.EditState:
        return document.EditState(
            local_id=local,
            gramps_id=gramps_id,
            field=field_name,
            participants=participants,
            hidden_participants=hidden,
            **fields,
        )

    stale = f"{field_name} on {gramps_id}: the tree no longer holds the value this edit expects"
    if field_name == "date":
        current = _event_date(event)
    elif field_name == "description":
        current = _event_description(event)
    else:
        current_place = None
        handle = event.get_place_handle()
        if handle:
            held = database.get_place_from_handle(handle)
            current_place = _public(held)
            if held is not None and current_place is None:
                # ⛔ **Never applied, and refused GENERICALLY** (owner's ruling, 4
                # Dec 2026, on the C2 PR 2 build): naming the place, or saying it
                # is private, would tell the agent a private place is linked to
                # this event -- the leak ruling 2 closed for private names.
                # ``read_record`` shows this event's ``place_id`` as "".
                return state(problem=document.place_not_editable(gramps_id))
        current = str(current_place.get_gramps_id()) if current_place is not None else ""
        if current != edit["was"]:
            return state(before=current, current=current, problem=stale)
        wanted = str(edit["now"])
        existed, destination = _by_gramps_id(database, "place", wanted)
        if not existed:
            return state(
                problem=f"place on {gramps_id}: the new place {wanted} is not in the open tree"
            )
        if destination is None:
            return state(
                problem=(
                    f"place on {gramps_id}: the new place {wanted} is marked private in this "
                    "tree, and a private record cannot be written to"
                )
            )
        shown_before = (
            f"{current}  {_display_of(database, 'place', current_place)}"
            if current_place is not None
            else ""
        )
        return state(
            before=shown_before,
            after=f"{destination.get_gramps_id()}  {_display_of(database, 'place', destination)}",
        )
    if current != edit["was"]:
        return state(before=current, current=current, problem=stale)
    return state(before=current)


def _note_edit_state(edit: dict[str, typing.Any], note: typing.Any) -> document.EditState:
    """What the tree says about one ``prepend`` (PR 2, N1).

    ⛔ **The note's text never goes into ``problem`` or ``current``**: a note can
    be long and personal. A stale one names the edit, the field and the Gramps
    ID, and tells the agent the CURRENT DIGEST, which reveals nothing.
    """
    local, gramps_id = str(edit["id"]), str(edit["gramps_id"])
    digest = _note_digest(note)
    if digest != edit["was"]:
        return document.EditState(
            local_id=local,
            gramps_id=gramps_id,
            field=document.PREPEND,
            current=digest,
            problem=(
                f"prepend on {gramps_id}: the note's text is no longer the text this edit "
                "expects (its text_sha256 differs)"
            ),
        )
    return document.EditState(
        local_id=local, gramps_id=gramps_id, field=document.PREPEND, before=str(note.get() or "")
    )


def _edit_state(
    database: typing.Any, edit: dict[str, typing.Any], person: typing.Any, *, bound: bool
) -> document.EditState:
    local, gramps_id, field_name = str(edit["id"]), str(edit["gramps_id"]), str(edit["field"])

    def state(**fields: typing.Any) -> document.EditState:
        return document.EditState(local_id=local, gramps_id=gramps_id, field=field_name, **fields)

    if field_name in document.SCALAR_EDIT_FIELDS:
        primary = person.get_primary_name()
        fields = _name_fields(primary) if primary is not None else None
        if fields is None:
            return state(problem=f"{field_name} on {gramps_id}: the primary name is marked private")
        current = fields[0] if field_name == "given" else fields[1]
        if current is None:
            return state(
                problem=(
                    f"surname on {gramps_id}: the primary name holds more than one surname "
                    "component, which an edit does not change"
                )
            )
        if current != edit["was"]:
            # ⛔ **No value in ``problem``** (C2 PR 1, /code-review r1): it reaches
            # the ended record and host.log, which hold no tree data beyond Gramps
            # IDs. The tree's value rides in ``current``, for the agent only.
            return state(
                before=current,
                current=current,
                problem=(
                    f"{field_name} on {gramps_id}: the tree no longer holds the value "
                    "this edit expects"
                ),
            )
        return state(before=current)

    wanted = (edit["given"], edit["surname"], edit["type"])

    # ⛔ **Private alternate names are invisible here, as in ``read_record``**
    # (owner's ruling, 3 Dec 2026): never compared, never counted, and a removal
    # that would match only a private name is answered "matches no alternate
    # name", so the answer cannot reveal that one exists. ``_name_fields`` gates
    # each name before reading any part of it.
    #
    # ⚠️ Iterated straight off the getter, the shape the privacy-container
    # ratchet can see. The index counts every alternate, private ones included,
    # because it is the position in the list the writer changes.
    #
    # ⭐ **An alternate name's surname is compared against what ``name_details``
    # shows** (``_shown_surname``), so a name copied from ``read_record`` matches
    # (C2 PR 1, Codex r1). A removal matches that value only; an addition is
    # refused as a duplicate under it OR the as-written form, because a missed
    # duplicate writes one and a false one fails closed.
    public: list[tuple[int, typing.Any, tuple[str, str | None, str]]] = []
    duplicate = False
    index = -1
    for name in person.get_alternate_names() or []:
        index += 1
        fields = _name_fields(name)
        if fields is None:
            continue
        kind = _type_key_of(name)
        if (fields[0], _shown_surname(fields), kind) == wanted:
            public.append((index, name, fields))
            duplicate = True
        elif (fields[0], fields[2], kind) == wanted:
            duplicate = True
    if field_name == document.ADD_NAME:
        if duplicate:
            return state(
                problem=(
                    f"add_alternate_name on {gramps_id}: that {edit['type']} name is already there"
                )
            )
        return state()

    # A removal.
    if bound:
        bound_to = [entry for entry in public if _name_digest(entry[1]) == edit[document.MATCHED]]
        if len(bound_to) != 1:
            return state(
                problem=(
                    f"remove_alternate_name on {gramps_id}: the name this proposal matched "
                    "has changed or is gone"
                )
            )
        index, name, fields = bound_to[0]
    else:
        if len(public) > 1:
            return state(
                problem=(
                    f"remove_alternate_name on {gramps_id}: matches {len(public)} alternate "
                    "names, so which one to remove is ambiguous"
                )
            )
        if not public:
            primary = person.get_primary_name()
            primary_fields = _name_fields(primary) if primary is not None else None
            if (
                primary_fields is not None
                and (primary_fields[0], _shown_surname(primary_fields), _type_key_of(primary))
                == wanted
            ):
                reason = "it matches only the primary name, which cannot be removed"
            else:
                reason = "it matches no alternate name"
            return state(problem=f"remove_alternate_name on {gramps_id}: {reason}")
        index, name, fields = public[0]
    return state(
        before=_name_parts(name, fields),
        matched=_name_digest(name),
        index=index,
        references=_name_references(database, name),
    )


# ---------------------------------------------------------------------------
# Link edits (plan G4): share an event, remove a person's reference, delete an
# unused event. ⛔ The writer carries a twin of ``_digest``, bound by test.
# ---------------------------------------------------------------------------


def _digest(obj: typing.Any) -> str:
    """The SHA-256 of any Gramps object in its JSON object form, sorted keys.

    ⭐ The same shape as ``_name_digest``, for an ``EventRef`` or a whole
    ``Event``. The writer's ``_digest`` is its twin, bound by test.
    """
    import hashlib
    import json

    text = json.dumps(_state_of(obj), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _vital_slot(event: typing.Any) -> str:
    """``"birth"`` or ``"death"`` for a built-in Birth or Death event, else ``""``.

    ⛔ **Never the localised text, and never a custom type**: the PR 1 probe
    measured a CUSTOM type named "Birth" with ``xml_str`` "Birth", which the
    writer's ``kind == EventType.BIRTH`` does NOT treat as a birth.
    """
    try:
        kind = event.get_type()
        if kind.is_custom():
            return ""
        key = str(kind.xml_str())
    except Exception:
        return ""
    return {"Birth": "birth", "Death": "death"}.get(key, "")


def _slot_index(person: typing.Any, slot: str) -> int:
    """A person's ``birth_ref_index`` or ``death_ref_index``, ``-1`` when unreadable.

    ⚠️ **An attribute, not a getter**: Gramps 6.0.8's ``Person`` has no
    ``get_birth_ref_index`` (measured on the G4 build). An int, so reading it
    reads nothing private. The writer's ``_slot_index`` is its twin.
    """
    value = getattr(person, slot + "_ref_index", -1)
    return value if isinstance(value, int) and not isinstance(value, bool) else -1


def _created_vital_slot(event_type: typing.Any) -> str:
    """The slot a NEW event of this ``type`` fills, by the writer's ``_event_type`` key.

    ⛔ A copy of the writer's rule, bound by test: ``type.strip().upper()`` with
    spaces as underscores is the ``EventType`` attribute name the writer takes.
    ⭐ **The names that fill a slot are the FROZEN table's** (G4 PR 1,
    /code-review r2), derived from Gramps' own source: ``BIRTH``, ``DEATH`` and
    the alias ``_DEFAULT = BIRTH`` on 6.0.8. Two literal keys missed the alias.
    """
    key = str(event_type or "").strip().upper().replace(" ", "_")
    return dict(_event_slot_names.VITAL_SLOT_NAMES).get(key, "")


def _slot_filled_earlier(
    parsed: document.Graph,
    edit: dict[str, typing.Any],
    targets: dict[str, typing.Any],
    slot: str,
) -> bool:
    """Whether the writer fills this share's slot before the share is applied.

    ⭐ **The writer's order**, read from ``write()``: the events loop (each new
    event fills an empty slot of each person it names), then the link pass
    (per person, shares in graph order, then removals). A removal never frees
    a slot ahead of a share, so only these two can take it first.
    """
    person = str(edit["gramps_id"])
    attached = {
        str(node.get("id")): str(node["gramps_id"])
        for node in parsed.people
        if node.get("gramps_id")
    }
    for event in parsed.events:
        if event.get("gramps_id") or _created_vital_slot(event.get("type")) != slot:
            continue
        if any(attached.get(str(local)) == person for local in event.get("people") or []):
            return True
    for earlier in parsed.edits:
        if earlier is edit:
            break
        if earlier.get("field") != document.SHARE_EVENT or str(earlier["gramps_id"]) != person:
            continue
        shared = targets.get(str(earlier["id"]) + document.LINKED_SUFFIX)
        if shared is not None and _vital_slot(shared) == slot:
            return True
    return False


class _Referrer(typing.NamedTuple):
    """One record that points at an event, as far as privacy lets it be read.

    ⛔ ``gramps_id`` is ``None`` for a PRIVATE record, whose references are never
    read. For a public record, ``roles`` are its PUBLIC references' roles and
    ``private`` counts its private references -- each read only for its ``ref``
    handle, to be counted, and never rendered, returned or logged.
    """

    kind: str
    gramps_id: str | None
    shown: str
    roles: tuple[str, ...]
    private: int


def _event_referrers(database: typing.Any, event: typing.Any) -> list[_Referrer]:
    """Every Person and Family referring to ``event``. ⛔ Raises if the lookup fails.

    ⭐ **References, not referrers** (plan G4, r1 finding 1): a public person
    holding one public and one private reference to the event counts two. The
    backlink lookup is the same call ``_participant_rows`` makes; a failure
    raises rather than reading as *nobody*, the ``find_orphans`` doctrine.
    """
    handle = event.get_handle()
    out: list[_Referrer] = []
    seen = set()
    for class_name, other in database.find_backlink_handles(handle):
        if (class_name, other) in seen:
            continue
        seen.add((class_name, other))
        if class_name == "Person":
            record = _public(database.get_person_from_handle(other))
            what = "person"
        elif class_name == "Family":
            record = _public(database.get_family_from_handle(other))
            what = "family"
        else:
            # ⛔ **Any other backlink is a reference that remains** (G4 PR 1,
            # /code-review r1): measured on Gramps 6.0.8, a Note whose text
            # links to the event is one. Nothing of it is read; it refuses a
            # delete generically and is never named (OQ-5).
            out.append(_Referrer("other", None, "", (), 0))
            continue
        if record is None:
            out.append(_Referrer(what, None, "", (), 0))
            continue
        roles: list[str] = []
        private = 0
        for ref in record.get_event_ref_list():
            if ref.ref != handle:
                continue
            if _public(ref) is None:
                private += 1
                continue
            roles.append(_text(ref.get_role()))
        shown = (
            _person_display(record, database)
            if what == "person"
            else _family_display(database, record)
        )
        out.append(_Referrer(what, str(record.get_gramps_id()), shown, tuple(roles), private))
    return out


def _removed_from(parsed: document.Graph, event_gramps_id: str) -> set[str]:
    """The people this graph removes from ``event_gramps_id``, by Gramps ID."""
    return {
        str(edit["gramps_id"])
        for edit in parsed.edits
        if edit.get("field") == document.REMOVE_EVENT and str(edit["event"]) == event_gramps_id
    }


def _event_references(database: typing.Any, event: typing.Any) -> tuple[str, ...]:
    """An event's own citations, notes and place: public by Gramps ID, private withheld.

    ⛔ Each fetch through ``_public``. They do not block a delete: the event
    points at them, and nothing in them points back.
    """
    shown: list[str] = []
    for handle in event.get_citation_list() or []:
        citation = _public(database.get_citation_from_handle(handle))
        shown.append(
            "citation " + (str(citation.get_gramps_id()) if citation else WITHHELD_REFERENCE)
        )
    for handle in event.get_note_list() or []:
        note = _public(database.get_note_from_handle(handle))
        shown.append("note " + (str(note.get_gramps_id()) if note else WITHHELD_REFERENCE))
    place_handle = event.get_place_handle()
    if place_handle:
        place = _public(database.get_place_from_handle(place_handle))
        shown.append("place " + (str(place.get_gramps_id()) if place else WITHHELD_REFERENCE))
    return tuple(shown)


def _still_in_use(gramps_id: str) -> str:
    """⛔ The generic delete refusal (OQ-5): no referrer, no count. The writer's twin is bound."""
    return f"delete_event on {gramps_id}: this event is still in use and cannot be deleted"


def _link_edit_state(
    database: typing.Any,
    parsed: document.Graph,
    edit: dict[str, typing.Any],
    targets: dict[str, typing.Any],
    *,
    bound: bool,
) -> document.EditState:
    """What the tree says about one link edit (plan G4). ⛔ ``problem`` is value-free.

    ``targets`` holds the GATED record each edit names, and the gated event a
    share or removal names under ``<edit id>:event``. A missing or private one
    is refused by ``Resolution.refusal`` before any edit problem, so an edit
    whose event did not resolve gets an empty state here.
    """
    local, gramps_id, field_name = str(edit["id"]), str(edit["gramps_id"]), str(edit["field"])
    record = targets[local]

    def state(**fields: typing.Any) -> document.EditState:
        return document.EditState(local_id=local, gramps_id=gramps_id, field=field_name, **fields)

    if field_name == document.DELETE_EVENT:
        return _delete_state(database, parsed, edit, record, state, bound=bound)
    if field_name == document.DELETE_CITATION:
        return _citation_delete_state(database, parsed, edit, record, state, bound=bound)
    if field_name == document.REMOVE_CITATION:
        holder = targets.get(local + document.FROM_SUFFIX)
        if holder is None:
            return state()
        return _citation_remove_state(edit, record, holder, state, bound=bound)
    if field_name in (document.REMOVE_CHILD, document.CHILD_RELATION):
        child = targets.get(local + document.CHILD_SUFFIX)
        if child is None:
            return state()
        return _child_link_state(database, edit, record, child, state, bound=bound)
    if field_name == document.ADD_PARENT:
        person = targets.get(local + document.PERSON_SUFFIX)
        if person is None:
            return state()
        return _add_parent_state(database, edit, record, person, state, bound=bound)
    event = targets.get(local + document.LINKED_SUFFIX)
    if event is None:
        return state()
    event_id = str(edit["event"])
    handle = event.get_handle()
    if field_name == document.SHARE_EVENT:
        held = 0
        for ref in record.get_event_ref_list():
            held += 1
            if _public(ref) is None:
                continue
            if ref.ref == handle:
                return state(problem=f"share_event on {gramps_id}: it is already on {event_id}")
        participants, hidden = _participants_shown(database, event)
        slot = _vital_slot(event)
        # ⭐ The create path's slot rule, mirrored (writer, events loop): a
        # Birth or Death fills the slot only when ``get_birth_ref()`` (or
        # ``get_death_ref()``) is None, which Gramps 6.0.8 answers from the
        # slot's index: None unless ``0 <= index < len(event_ref_list)``.
        # ⚠️ Read as the INDEX, so whether a reference fills the slot is known
        # without reading that reference, which may be private.
        if slot and 0 <= _slot_index(record, slot) < held:
            slot = ""
        # ⛔ **And in the writer's order** (G4 PR 1, /code-review r1): a new
        # event of the graph, written before the link pass, or an earlier share
        # to this person, fills the slot first.
        if slot and _slot_filled_earlier(parsed, edit, targets, slot):
            slot = ""
        return state(
            role=document.share_role_shown(edit["role"]),
            slot=slot,
            participants=participants,
            hidden_participants=hidden,
        )

    # A removal: the person's PUBLIC references to the event. The index counts
    # every reference, private ones included: it is the writer's position.
    candidates: list[tuple[int, typing.Any]] = []
    index = -1
    for ref in record.get_event_ref_list():
        index += 1
        if _public(ref) is None:
            continue
        if ref.ref == handle:
            candidates.append((index, ref))
    if bound:
        candidates = [pair for pair in candidates if _digest(pair[1]) == edit[document.MATCHED]]
        if len(candidates) != 1:
            return state(
                problem=(
                    f"remove_event on {gramps_id}: the reference to {event_id} this proposal "
                    "matched has changed or is gone"
                )
            )
    elif not candidates:
        # ⛔ The C2 private-name ruling: a private reference is never revealed.
        return state(
            problem=f"remove_event on {gramps_id}: it matches no event reference to {event_id}"
        )
    elif len(candidates) > 1:
        return state(
            problem=(
                f"remove_event on {gramps_id}: it matches {len(candidates)} references to "
                f"{event_id}, so which one to remove is ambiguous"
            )
        )
    index, ref = candidates[0]
    slot = ""
    if index == _slot_index(record, "birth"):
        slot = "birth"
    elif index == _slot_index(record, "death"):
        slot = "death"
    left, hidden = _left_on_event(database, parsed, event, event_id, targets)
    return state(
        role=_text(ref.get_role()),
        slot=slot,
        matched=_digest(ref),
        index=index,
        references=_name_references(database, ref),
        left_on_event=left,
        left_hidden=hidden,
    )


def _relation_shown(value: typing.Any) -> str:
    """One side of a PUBLIC ``ChildRef`` as the dialog shows it (plan G4 PR 2).

    ⛔ **By the frozen table, never the translated text**: a built-in type is its
    key in ``CHILD_RELATION_KEYS`` (``None`` for NONE); a custom type is its own
    text, as ``read_record`` shows it; any other value is ``Unknown value``.
    """
    try:
        custom = bool(value.is_custom())
        key = document.child_relation_key(value.value, custom)
        if key is not None:
            return document.child_relation_shown(key)
        return str(value.string) if custom else "Unknown value"
    except Exception:
        return document.NOT_READ


def _child_link_state(
    database: typing.Any,
    edit: dict[str, typing.Any],
    family: typing.Any,
    child: typing.Any,
    state: typing.Callable[..., document.EditState],
    *,
    bound: bool,
) -> document.EditState:
    """``remove_child`` and ``child_relation`` (plan G4 PR 2): the ChildRef match.

    ⛔ **The candidates are the family's PUBLIC ``ChildRef``s to the child**,
    ``_public(ref)`` FIRST, the gate ``_family_children`` applies (r1 finding 2).
    A private ``ChildRef`` is never a candidate, and nothing of it is read past
    the gate. The index counts every ``ChildRef``, private ones included: it is
    the writer's position.

    * none: ``matches no child link`` -- the SAME text whether there is no link
      or only a private one (the C2 private-name precedent);
    * more than one: ambiguous (r1 finding 3), for both fields;
    * bound: matched by digest among the public candidates, else stale;
    * exactly one public, but more than one link to the child counting private
      ones: ``document.child_link_unchangeable``, which names nothing of the
      other link (/code-review r1 finding A), unbound and bound alike.

    ``remove_child`` also needs the family exactly once in the child's
    parent-family list (the writer pops it there). ``child_relation`` refuses a
    custom side first, then compares ``was`` by VALUE (the owner's ruling).
    """
    field_name, family_id = str(edit["field"]), str(edit["gramps_id"])
    child_id = str(edit["child"])
    handle = child.get_handle()
    candidates: list[tuple[int, typing.Any]] = []
    index = -1
    total = 0
    for ref in family.get_child_ref_list():
        index += 1
        # ⛔ **Every link to the child is COUNTED, private ones included** (G4 PR 2,
        # /code-review r1 finding A): a private one is read for its target handle
        # only, the way ``_event_referrers`` counts private references, and
        # nothing else of it is read, returned or logged.
        if ref.ref != handle:
            continue
        total += 1
        if _public(ref) is None:
            continue
        candidates.append((index, ref))
    if bound:
        candidates = [pair for pair in candidates if _digest(pair[1]) == edit[document.MATCHED]]
        if len(candidates) != 1:
            return state(
                problem=(
                    f"{field_name} on {family_id}: the child link to {child_id} this proposal "
                    "matched has changed or is gone"
                )
            )
    elif not candidates:
        return state(problem=f"{field_name} on {family_id}: matches no child link for {child_id}")
    elif len(candidates) > 1:
        return state(
            problem=(
                f"{field_name} on {family_id}: matches {len(candidates)} child links for "
                f"{child_id}, so which one is meant is ambiguous"
            )
        )
    if total > 1:
        # ⛔ One public link and another the gate withholds (finding A): removing
        # the public one would leave the family pointing at the child while the
        # child no longer lists it, and Gramps' Check and Repair keeps only the
        # FIRST of two links. Refused for both fields, naming nothing of the
        # other link: no ID, no count (OQ-5's form). The writer's
        # ``_bound_child_index`` refuses the same case before the transaction.
        return state(problem=document.child_link_unchangeable(field_name, family_id, child_id))
    index, ref = candidates[0]
    if field_name == document.CHILD_RELATION:
        side = str(edit["side"])
        relation = ref.get_father_relation() if side == "father" else ref.get_mother_relation()
        try:
            key = document.child_relation_key(relation.value, bool(relation.is_custom()))
        except Exception:
            key = None
        if key is None:
            return state(
                problem=(
                    f"child_relation on {family_id}: the {side} relation of {child_id} is not "
                    "one this tool changes"
                )
            )
        if key != edit["was"]:
            # ⛔ Value-free ``problem``; the current key goes to the AGENT only,
            # as C2's stale scalar does: it is what ``read_record`` shows.
            return state(
                problem=(
                    f"child_relation on {family_id}: the {side} relation of {child_id} is no "
                    "longer the one this edit expects"
                ),
                current=key,
            )
        return state(before=key, matched=_digest(ref), index=index)
    positions = [
        at
        for at, family_handle in enumerate(child.get_parent_family_handle_list() or [])
        if family_handle == family.get_handle()
    ]
    if len(positions) != 1:
        return state(
            problem=(
                f"remove_child on {family_id}: {child_id} lists {family_id} "
                f"{len(positions)} times among its parent families, not once"
            )
        )
    return state(
        matched=_digest(ref),
        index=index,
        family_index=positions[0],
        relations=(
            _relation_shown(ref.get_father_relation()),
            _relation_shown(ref.get_mother_relation()),
        ),
        references=_name_references(database, ref),
    )


_GENDERS: dict[int, str] = {0: "female", 1: "male", 2: "unknown", 3: "other"}
"""Gramps 6.0.8's ``Person`` gender constants (``gen/lib/person.py``: ``FEMALE`` 0,
``MALE`` 1, ``UNKNOWN`` 2, ``OTHER`` 3), measured by the M7 PR A step 0 probe in
Gramps' own interpreter. Shown in the dialog only, never checked (OQ-5)."""


def _gender_shown(person: typing.Any) -> str:
    """A PUBLIC person's recorded gender by its VALUE, never the translated text."""
    try:
        value = person.get_gender()
    except Exception:
        return document.NOT_READ
    if isinstance(value, bool) or not isinstance(value, int):
        return document.NOT_READ
    return _GENDERS.get(value, "a value this tool does not name")


def _add_parent_state(
    database: typing.Any,
    edit: dict[str, typing.Any],
    family: typing.Any,
    person: typing.Any,
    state: typing.Callable[..., document.EditState],
    *,
    bound: bool,
) -> document.EditState:
    """``add_parent`` (plan M7 PR A): the side is empty and the person is not in the family.

    ``family`` and ``person`` are the GATED records the caller named, so a
    private one never arrives here: it is refused by name first (ruling 1).

    * bound: the family's digest must equal ``matched``, else the value-free
      stale text, which names no member;
    * the person on the OTHER side, or already on this side: refused by name;
    * the side held by someone else: named when that person is public,
      otherwise ``document.family_edit_hidden`` (PR 1 OQ-5's form);
    * the person a child of the family: named through a PUBLIC child link,
      otherwise (a private link only) the same generic text. ⛔ Every link is
      read for its target handle only; nothing else of a private one is read;
    * the person's own family list already holding the family: refused. That
      list is not bound: the writer appends, so a reorder of the person's other
      families changes nothing this edit claims (plan item 3).

    Otherwise ``matched`` is the family's digest, and the dialog's facts are
    read: the person's recorded gender (OQ-5), the other side, and each PUBLIC
    child's relationship to the side added (OQ-6), a private link only flagged.
    """
    family_id, person_id = str(edit["gramps_id"]), str(edit["person"])
    side = str(edit["side"])
    other_side = "mother" if side == "father" else "father"
    handle = person.get_handle()
    father, mother = family.get_father_handle(), family.get_mother_handle()
    held, other = (father, mother) if side == "father" else (mother, father)
    digest = _digest(family)
    if bound and digest != edit[document.MATCHED]:
        return state(
            problem=(
                f"add_parent on {family_id}: the family this proposal matched has changed, "
                "so its side may no longer be empty"
            )
        )
    if other and other == handle:
        return state(problem=f"add_parent on {family_id}: {person_id} is already its {other_side}")
    if held:
        if held == handle:
            return state(problem=f"add_parent on {family_id}: {person_id} is already its {side}")
        holder = _public(database.get_person_from_handle(held))
        if holder is None:
            return state(problem=document.family_edit_hidden(document.ADD_PARENT, family_id))
        return state(
            problem=(
                f"add_parent on {family_id}: its {side} side is not empty, it holds "
                f"{holder.get_gramps_id()}"
            )
        )
    public_child = private_child = False
    for ref in family.get_child_ref_list():
        if ref.ref != handle:
            continue
        if _public(ref) is None:
            private_child = True
            continue
        public_child = True
    if public_child:
        return state(problem=f"add_parent on {family_id}: {person_id} is a child in this family")
    if private_child:
        return state(problem=document.family_edit_hidden(document.ADD_PARENT, family_id))
    if family.get_handle() in (person.get_family_handle_list() or []):
        return state(
            problem=(
                f"add_parent on {family_id}: {person_id}'s own family list already holds "
                f"{family_id}"
            )
        )
    if other:
        shown = _public(database.get_person_from_handle(other))
        other_parent = (
            f"{other_side} {shown.get_gramps_id()}"
            if shown is not None
            else f"a {other_side} marked private, not named here"
        )
    else:
        other_parent = f"no {other_side}"
    children: list[str] = []
    hidden = False
    for ref in family.get_child_ref_list():
        if _public(ref) is None:
            hidden = True
            continue
        child = _public(database.get_person_from_handle(ref.ref))
        if child is None:
            hidden = True
            continue
        relation = ref.get_father_relation() if side == "father" else ref.get_mother_relation()
        children.append(
            f"{child.get_gramps_id()}  {_display_of(database, 'person', child)}: "
            f"relationship to {side} {_relation_shown(relation)}"
        )
    return state(
        matched=digest,
        gender=_gender_shown(person),
        other_parent=other_parent,
        children=tuple(children),
        hidden_children=hidden,
    )


def _left_on_event(
    database: typing.Any,
    parsed: document.Graph,
    event: typing.Any,
    event_id: str,
    targets: dict[str, typing.Any],
) -> tuple[tuple[str, ...], bool]:
    """Who is on an event after every link edit of this graph (G4-2), public only.

    ⭐ **Shares count**: a move (share to one person, remove from another) leaves
    the event with the person it was shared with, and saying "nobody" would be
    false. ⛔ A private record, or a private reference, is never named; whether
    one remains is the second value, for the owner's dialog only.
    """
    removed = _removed_from(parsed, event_id)
    shown: list[str] = []
    hidden = False
    for referrer in _event_referrers(database, event):
        if referrer.kind == "other":
            # A note's link is not a participant, private or otherwise.
            continue
        if referrer.gramps_id is None:
            hidden = True
            continue
        roles = list(referrer.roles)
        if referrer.kind == "person" and referrer.gramps_id in removed and roles:
            roles.pop(0)
        if referrer.private:
            hidden = True
        if roles:
            shown.append(f"{referrer.gramps_id}  {referrer.shown} ({', '.join(roles)})")
    for edit in parsed.edits:
        if edit.get("field") != document.SHARE_EVENT or str(edit["event"]) != event_id:
            continue
        person = targets.get(str(edit["id"]))
        if person is None:
            continue
        shown.append(
            f"{person.get_gramps_id()}  {_person_display(person, database)} "
            f"({document.share_role_shown(edit['role'])}, shared by this proposal)"
        )
    return tuple(shown), hidden


def _delete_state(
    database: typing.Any,
    parsed: document.Graph,
    edit: dict[str, typing.Any],
    event: typing.Any,
    state: typing.Callable[..., document.EditState],
    *,
    bound: bool,
) -> document.EditState:
    """``delete_event`` (G4-1): refused while any reference remains, net of this graph's removals.

    ⭐ **Counts references, public and private** (r1 finding 1). A family always
    remains; a private person always remains; a public person remains while any
    reference of theirs to the event remains after this graph's one bound
    removal. ⛔ **Referrers are named only when every remaining reference is
    public on a public record**; otherwise the refusal is ``_still_in_use``'s,
    naming nothing (OQ-5, the owner's ruling).
    """
    gramps_id = str(edit["gramps_id"])
    try:
        referrers = _event_referrers(database, event)
    except Exception:
        return state(
            problem=(
                f"delete_event on {gramps_id}: what refers to it could not be read, so it "
                "is not deleted"
            )
        )
    removed = _removed_from(parsed, gramps_id)
    remaining: list[str] = []
    private_remains = False
    removals_first = False
    for referrer in referrers:
        if referrer.gramps_id is None:
            private_remains = True
            remaining.append("")
            continue
        count = len(referrer.roles) + referrer.private
        if referrer.kind == "person" and referrer.gramps_id in removed and referrer.roles:
            count -= 1
            removals_first = True
        if count > 0:
            remaining.append(f"{referrer.gramps_id} ({referrer.kind})")
            if referrer.private:
                private_remains = True
    if remaining:
        if private_remains:
            return state(problem=_still_in_use(gramps_id))
        return state(
            problem=(
                f"delete_event on {gramps_id}: it is still referred to by "
                + ", ".join(remaining)
                + "; remove those references first"
            )
        )
    digest = _digest(event)
    if bound and digest != edit[document.MATCHED]:
        return state(
            problem=f"delete_event on {gramps_id}: the event this proposal matched has changed"
        )
    return state(
        matched=digest,
        references=_event_references(database, event),
        removals_first=removals_first,
    )


# ---------------------------------------------------------------------------
# Citation edits (plan G4 PR 3): take a citation off a record's own list, and
# delete a citation nothing cites. ⛔ Every ``problem`` is value-free.
# ---------------------------------------------------------------------------

_CITING_CLASSES = {"Person": "person", "Event": "event", "Family": "family", "Place": "place"}
"""The backlink classes whose citations this tool reads, part by part. Any other
class (Media, Source, Citation, Repository, Note) remains, unnamed."""


class _Citing(typing.NamedTuple):
    """One record that cites a citation, as far as privacy lets it be read.

    ⛔ ``gramps_id`` is ``None`` for a PRIVATE record or a backlink of another
    class, whose citations are never read. For a public record: ``own`` counts
    the handle in its OWN list; ``nested`` and ``nested_private`` count it in its
    parts (a name, an event reference, an attribute, ...), recursively, where an
    occurrence is private when any part on its path is. A private part is read
    only for whether its list holds the handle, to be counted: nothing of it is
    rendered, returned or logged (the ``_Referrer`` doctrine).
    """

    kind: str
    gramps_id: str | None
    own: int
    nested: int
    nested_private: int


def _citations_in_parts(obj: typing.Any, handle: str, hidden: bool) -> tuple[int, int]:
    """``(public, private)`` occurrences of ``handle`` in ``obj``'s parts, every level.

    ⭐ **Walks ``get_citation_child_list`` itself**, never Gramps'
    ``get_all_citation_lists``, which the PR 3 probe measured MUTATING the
    record's own list, and which stops at two levels.
    """
    public = private = 0
    for part in obj.get_citation_child_list() or []:
        inside = hidden or _public(part) is None
        held = sum(1 for cited in part.get_citation_list() or [] if cited == handle)
        if inside:
            private += held
        else:
            public += held
        more_public, more_private = _citations_in_parts(part, handle, inside)
        public += more_public
        private += more_private
    return public, private


def _citation_referrers(database: typing.Any, citation: typing.Any) -> list[_Citing]:
    """Every record citing ``citation``, per ``find_backlink_handles``. ⛔ Raises on failure.

    The PR 3 probe measured, on Gramps 6.0.8, that a citation held anywhere in a
    record's parts, two levels deep included, is a backlink of the PRIMARY
    record, and that a Note linking to it is a backlink of class Note.
    """
    handle = citation.get_handle()
    out: list[_Citing] = []
    seen = set()
    for class_name, other in database.find_backlink_handles(handle):
        if (class_name, other) in seen:
            continue
        seen.add((class_name, other))
        kind = _CITING_CLASSES.get(class_name)
        if kind == "person":
            record = _public(database.get_person_from_handle(other))
        elif kind == "event":
            record = _public(database.get_event_from_handle(other))
        elif kind == "family":
            record = _public(database.get_family_from_handle(other))
        elif kind == "place":
            record = _public(database.get_place_from_handle(other))
        else:
            out.append(_Citing("other", None, 0, 0, 0))
            continue
        if record is None:
            out.append(_Citing(kind, None, 0, 0, 0))
            continue
        own = sum(1 for cited in record.get_citation_list() or [] if cited == handle)
        nested, nested_private = _citations_in_parts(record, handle, False)
        out.append(_Citing(kind, str(record.get_gramps_id()), own, nested, nested_private))
    return out


def _citation_still_in_use(gramps_id: str) -> str:
    """⛔ The generic citation delete refusal (OQ-5's form). The writer's twin is bound."""
    return f"delete_citation on {gramps_id}: this citation is still in use and cannot be deleted"


CITATION_IN_A_PART = (
    "a citation inside a part of a record (a name, an event reference) cannot be removed "
    "by this tool"
)
"""Appended when a NAMED holder still cites the citation inside a public part (OQ-D)."""


def _citation_remove_state(
    edit: dict[str, typing.Any],
    citation: typing.Any,
    holder: typing.Any,
    state: typing.Callable[..., document.EditState],
    *,
    bound: bool,
) -> document.EditState:
    """``remove_citation`` (PR 3): the holder's OWN list holds the citation exactly once.

    ⛔ **The own list only**, never a part: the count is of ``get_citation_list()``
    and nothing else, so "absent", "held only inside a part" and "held only
    inside a private part" give one identical text (the C2 private-name
    precedent). More than once is ambiguous. ``matched`` is the CITATION's digest
    (OQ-E); bound, the digest must be equal AND the own count still one.
    """
    citation_id, from_id = str(edit["gramps_id"]), str(edit["from"])
    handle = citation.get_handle()
    positions = [
        index for index, cited in enumerate(holder.get_citation_list() or []) if cited == handle
    ]
    digest = _digest(citation)
    if bound:
        if len(positions) != 1 or digest != edit[document.MATCHED]:
            return state(
                problem=(
                    f"remove_citation on {citation_id}: the citation this proposal matched, or "
                    f"its one reference on {from_id}, has changed or is gone"
                )
            )
    elif not positions:
        return state(
            problem=(
                f"remove_citation on {citation_id}: {from_id} holds no citation reference to "
                "it that this tool can remove"
            )
        )
    elif len(positions) > 1:
        return state(
            problem=(
                f"remove_citation on {citation_id}: {from_id} holds it {len(positions)} times "
                "in its own list, so which to remove is ambiguous"
            )
        )
    return state(matched=digest, index=positions[0])


def _removed_citation_from(parsed: document.Graph, citation_id: str) -> set[tuple[str, str]]:
    """The ``(from_kind, from)`` records this graph removes ``citation_id`` from."""
    return {
        (str(edit["from_kind"]), str(edit["from"]))
        for edit in parsed.edits
        if edit.get("field") == document.REMOVE_CITATION and str(edit["gramps_id"]) == citation_id
    }


def _citation_references(database: typing.Any, citation: typing.Any) -> tuple[str, ...]:
    """A citation's own source, notes and media: public by Gramps ID, private withheld.

    ⛔ Each fetch through ``_public``; a private media REFERENCE is withheld too.
    They do not block a delete: the citation points at them, not they at it.
    """
    shown: list[str] = []
    source_handle = citation.get_reference_handle()
    if source_handle:
        source = _public(database.get_source_from_handle(source_handle))
        shown.append("source " + (str(source.get_gramps_id()) if source else WITHHELD_REFERENCE))
    for handle in citation.get_note_list() or []:
        note = _public(database.get_note_from_handle(handle))
        shown.append("note " + (str(note.get_gramps_id()) if note else WITHHELD_REFERENCE))
    for ref in citation.get_media_list() or []:
        media = (
            _public(database.get_media_from_handle(ref.ref)) if _public(ref) is not None else None
        )
        shown.append("media " + (str(media.get_gramps_id()) if media else WITHHELD_REFERENCE))
    return tuple(shown)


def _citation_delete_state(
    database: typing.Any,
    parsed: document.Graph,
    edit: dict[str, typing.Any],
    citation: typing.Any,
    state: typing.Callable[..., document.EditState],
    *,
    bound: bool,
) -> document.EditState:
    """``delete_citation`` (PR 3): refused while anything cites it, net of this graph's removals.

    ⭐ **Every occurrence counts**: a public Person, Event, Family or Place backlink
    remains while its own list or any part (two levels deep included) holds the
    handle, less one for this graph's removal from that record. A private record,
    and any backlink of another class, always remains.

    ⛔ **Holders are named only when every remaining occurrence is public on a
    public record** (OQ-D), with ``CITATION_IN_A_PART`` appended when a named
    holder's remaining occurrence is inside a part; otherwise the refusal is
    ``_citation_still_in_use``'s, naming nothing (OQ-5's form).
    """
    gramps_id = str(edit["gramps_id"])
    try:
        referrers = _citation_referrers(database, citation)
    except Exception:
        return state(
            problem=(
                f"delete_citation on {gramps_id}: what cites it could not be read, so it is "
                "not deleted"
            )
        )
    removed = _removed_citation_from(parsed, gramps_id)
    remaining: list[str] = []
    private_remains = False
    in_a_part = False
    removals_first = False
    for referrer in referrers:
        if referrer.gramps_id is None:
            private_remains = True
            remaining.append("")
            continue
        own = referrer.own
        if (referrer.kind, referrer.gramps_id) in removed and own > 0:
            own -= 1
            removals_first = True
        if own + referrer.nested + referrer.nested_private > 0:
            remaining.append(f"{referrer.gramps_id} ({referrer.kind})")
            if referrer.nested_private:
                private_remains = True
            if referrer.nested:
                in_a_part = True
    if remaining:
        if private_remains:
            return state(problem=_citation_still_in_use(gramps_id))
        return state(
            problem=(
                f"delete_citation on {gramps_id}: it is still cited by "
                + ", ".join(remaining)
                + "; remove it from those first"
                + ("; " + CITATION_IN_A_PART if in_a_part else "")
            )
        )
    digest = _digest(citation)
    if bound and digest != edit[document.MATCHED]:
        return state(
            problem=(
                f"delete_citation on {gramps_id}: the citation this proposal matched has changed"
            )
        )
    return state(
        matched=digest,
        references=_citation_references(database, citation),
        removals_first=removals_first,
    )


def _already_cited(
    parsed: document.Graph,
    found: list[document.Resolved],
    gated: dict[str, typing.Any],
) -> tuple[tuple[str, str], ...]:
    """Every ``(citation, target)`` edge whose target ALREADY holds that citation.

    ⛔ **Gramps' ``add_citation`` makes no attachment when the handle is already
    present**, so the dialog would show an edge the write does not make.
    ``Resolution.refusal`` refuses on this; the writer's ``is not False`` commit
    guard is the second line behind it, because the tree can change in between.

    ⭐ **One membership test per edge, and only between two FOUND attached
    records.** A target the graph creates cannot already hold anything, so it is
    skipped. Both objects came out of ``_by_gramps_id``, so no ungated object is
    read here -- and only the target's own handle list is consulted, never a
    citation behind it.
    """
    by_local = {node.local_id: node for node in found if node.found}
    pairs: list[tuple[str, str]] = []
    for citation in parsed.citations:
        local = str(citation.get("id"))
        node = by_local.get(local)
        if node is None or node.kind != "citation" or local not in gated:
            continue
        handle = gated[local].get_handle()
        # ⚠️ One pair per target even when ``attach_to`` names it twice: the
        # writer collapses that to one edge, so the refusal names it once.
        seen: set[str] = set()
        for target in citation.get("attach_to") or []:
            held = by_local.get(target)
            if held is None or target not in gated or target in seen:
                continue
            seen.add(target)
            try:
                if handle in gated[target].get_citation_list():
                    pairs.append((node.gramps_id, held.gramps_id))
            except Exception:
                # ⚠️ A record whose citation list cannot be read is NOT reported
                # as already holding it. The writer's commit guard still stops a
                # no-op commit; the cost of guessing "already cited" is a refusal
                # the owner cannot act on.
                continue
    return tuple(pairs)


def _already_sourced(
    database: typing.Any,
    parsed: document.Graph,
    found: list[document.Resolved],
    gated: dict[str, typing.Any],
) -> tuple[document.SourceAlreadyCited, ...]:
    """Every NEW citation whose existing target already cites its source (#328).

    ⭐ **An entry exists only if W1 to W6 all hold:** the citation is new (W1);
    its source, its own or the graph's by the writer's fallback, resolved found
    and public, so it is in ``gated`` (W2); a target resolved found, public and
    attach-purpose, so it is in ``gated`` too -- edit targets never are (W3); that
    target holds a public citation of that same source that this proposal does
    not remove from it (W4, G4 PR 3 Codex r1: a ``remove_citation`` of that
    citation from that record, keyed by the citation's Gramps ID, ``from_kind``
    and ``from``, the strings the writer looks up); only public
    citations are named, a private one neither named nor counted, and an
    unreadable list gives no entry (W5); and at most one entry per (citation,
    target), in ``attach_to``'s first-occurrence order (W6).

    ⛔ **A new source or a new target can never match**: neither is in ``gated``.

    ⚠️ The read is the one ``list_citations`` makes: the target's own handle
    list, each citation fetched through ``_public``, its source compared by
    handle. Nothing ungated is read.

    ⚠️ **One list read and one fetch per citation of each existing target, once
    per call**, on the main thread, however many new citations reach that
    target. R8's accepted risk 4 caps per-callback work; a record can hold
    hundreds of citations, so this scales with the records the graph names.
    """
    by_local = {node.local_id: node for node in found if node.found}
    fallback = parsed.source.get("id") if parsed.source else None
    entries: list[document.SourceAlreadyCited] = []
    # ⭐ W4's netting: the writer removes these before the citations pass attaches
    # the new citation, so the record no longer holds them by then. From the
    # graph alone; no tree read.
    removed = {
        (str(edit["gramps_id"]), str(edit["from_kind"]), str(edit["from"]))
        for edit in parsed.edits
        if edit.get("field") == document.REMOVE_CITATION
    }
    # ⭐ **Each target walked ONCE per call** (/code-review r1): target handle ->
    # {source handle -> its PUBLIC citation IDs, in the target's list order}.
    # ``None`` records a list that could not be read, so it gives no entry and
    # is not read again for the next new citation. Never returned or logged.
    index: dict[typing.Any, dict[typing.Any, tuple[str, ...]] | None] = {}

    def cited_by(record: typing.Any) -> dict[typing.Any, tuple[str, ...]] | None:
        by_source: dict[typing.Any, list[str]] = {}
        named: set[typing.Any] = set()
        try:
            for handle in record.get_citation_list():
                if handle in named:
                    continue
                named.add(handle)
                # ⛔ A private citation is skipped here: never named, never counted.
                other = _public(database.get_citation_from_handle(handle))
                if other is None:
                    continue
                by_source.setdefault(other.get_reference_handle(), []).append(
                    str(other.get_gramps_id())
                )
        except Exception:
            # ⚠️ An unreadable list is NOT reported: an absent warning makes no
            # claim, and a guessed one would be a claim about the tree.
            return None
        return {source: tuple(ids) for source, ids in by_source.items()}

    for citation in parsed.citations:
        if citation.get("gramps_id"):
            continue
        source_local = str(citation.get("source") or fallback or "")
        source_node = by_local.get(source_local)
        if source_node is None or source_node.kind != "source" or source_local not in gated:
            continue
        try:
            source_handle = gated[source_local].get_handle()
        except Exception:
            continue
        # ⚠️ One entry per target even when ``attach_to`` names it twice: the
        # writer collapses that to one edge (W6).
        seen: set[typing.Any] = set()
        for target in citation.get("attach_to") or []:
            held = by_local.get(target)
            if held is None or target not in gated:
                continue
            try:
                record = gated[target]
                target_handle = record.get_handle()
            except Exception:
                continue
            if target_handle in seen:
                continue
            seen.add(target_handle)
            if target_handle not in index:
                index[target_handle] = cited_by(record)
            held_by_source = index[target_handle]
            through = held_by_source.get(source_handle, ()) if held_by_source else ()
            through = tuple(
                cited for cited in through if (cited, held.kind, held.gramps_id) not in removed
            )
            if through:
                entries.append(
                    document.SourceAlreadyCited(
                        citation=str(citation.get("id")),
                        source=source_node.gramps_id,
                        kind=held.kind,
                        target=held.gramps_id,
                        # ⭐ The ``attach_to`` entry itself: what the agent drops.
                        target_local=str(target),
                        through=through,
                    )
                )
    return tuple(entries)


def _prior_events_of(
    database: typing.Any,
    request: typing.Any,
    obj: typing.Any,
    touched: dict[str, tuple[str, ...]],
) -> tuple[str, ...] | None:
    """What this person already holds, of the types the proposal adds to them.

    ⛔ **Three answers, and the third is why this returns ``None`` rather than
    ``()``.** ``None`` means *not asked, or the read failed*; ``()`` means *asked,
    and they hold none of these*. An absent line reads as "holds nothing", so a
    failure must never be reported by omitting one.

    ⚠️ **Every fetch through ``_public``, and the type comparison is
    case-folded** -- the graph carries the word a document used, the tree carries
    Gramps' own spelling, and *census* must match *Census*.

    ⭐ **Rendered by ``_event_display``, the renderer the dialog and the read
    route already share.** A fourth description of an event is how the first
    three disagreed.
    """
    if request.kind != "person" or obj is None:
        return None
    wanted = touched.get(str(request.local_id))
    if not wanted:
        return None
    folded = {kind.casefold() for kind in wanted}
    shown: list[str] = []
    try:
        for ref in obj.get_event_ref_list():
            if _public(ref) is None:
                continue
            event = _public(database.get_event_from_handle(ref.ref))
            if event is None:
                continue
            if str(event.get_type()).casefold() not in folded:
                continue
            place = ""
            handle = event.get_place_handle()
            if handle:
                where = _public(database.get_place_from_handle(handle))
                if where is not None and not where.get_privacy():
                    place = where.get_name().get_value() or where.get_title() or ""
            shown.append(_event_display(event, place))
    except Exception:
        # ⛔ **The dialog still opens, and says the read failed.** Criterion 5:
        # never silently omit, because an absent line is indistinguishable from
        # "this person holds none".
        return None
    return tuple(shown)


def _children_of(database: typing.Any, kind: str, obj: typing.Any) -> tuple[str, ...]:
    """The Gramps IDs a FAMILY already holds as children. ``()`` for anything else.

    ⛔ **The tree's answer to a question the renderer cannot ask.** ``write``
    appends only children a family does not already hold, and the preview listed
    every named child -- so it promised additions the write skips. This is the
    fact that closes that gap, handed across the ``preview(graph, resolution)``
    seam as plain data.

    ⚠️ **Through ``_public``, like every other fetch in this module.** A private
    child is dropped rather than reported, so it cannot reach the renderer and
    cannot be named in a dialog. **A child dropped here is classified as *being
    added*, which is the safe direction**: the dialog then says the write will do
    something it may not, rather than concealing a person the owner may not see.
    A private child the agent names is refused before any of this, by
    ``Resolution.refusal``.

    ⚠️ **One extra read per child of one family**, on the main thread. R8's
    accepted risk 4 caps per-callback work; a household holds a handful of
    children, and this runs only for a family the graph names by ``gramps_id``.
    """
    if kind != "family" or obj is None:
        return ()
    ids: list[str] = []
    try:
        # ⛔ **Iterated straight off the getter and gated per reference**, which
        # is the shape every other ref walk in this module uses -- and the shape
        # #103's ratchet can see. Binding the list to a variable first put the
        # gate on the elements while the ratchet looked at the variable, so it
        # reported ``childref`` ungated. **It was right to**: a reader cannot
        # tell the two apart either.
        #
        # ⚠️ A ``ChildRef`` carries its own ``priv``: the person can be public
        # while their MEMBERSHIP of this family is not. Reading the person alone
        # would answer *already a child* from a reference the tree marks private.
        #
        # ⭐ A dropped reference classifies that child as *being added*, which is
        # the safe direction: the dialog claims an addition that may not happen
        # rather than disclosing a private membership.
        for ref in obj.get_child_ref_list():
            if _public(ref) is None:
                continue
            child = _public(database.get_person_from_handle(ref.ref))
            if child is None:
                continue
            gramps_id = child.get_gramps_id()
            if gramps_id:
                ids.append(str(gramps_id))
    except Exception:
        return ()
    return tuple(ids)


NOTE_KINDS = ("person", "place", "source", "family")
"""Every kind ``_by_gramps_id`` can look up, and therefore every kind a read may
name.

⚠️ **This is a second list of something the code below already spells**, which is
precisely the shape that produced the counter bug this branch also fixes -- two
tallies with nothing making them agree. It is not derived here because deriving
it at import time would mean parsing our own source to answer a constant. So it
is **pinned by test instead**: ``tests/unit/test_accessor_reads.py`` reads
``_by_gramps_id``'s branches and fails if the two ever disagree."""


def _by_gramps_id(database: typing.Any, kind: str, gramps_id: str) -> tuple[bool, typing.Any]:
    """``(it exists, the GATED object)`` for a Gramps ID. ⛔ Never creates anything.

    ⭐ **No raw object leaves this function**, and that is the point of the return
    shape. It used to hand one back and rely on ``resolve_nodes`` to gate it --
    issue #103's first bullet, where a future edit to the caller would remove the
    protection and nothing would fire.

    The boolean carries the one fact the caller needs that the gated object
    cannot: **present-but-private** looks exactly like **absent** once gated, and
    ruling 1 requires those two to stay distinguishable.

    ⚠️ **Explicit branches rather than a ``getattr`` dispatch**, also deliberate:
    the dispatch was invisible to ``tests/unit/test_accessor_privacy_gate.py``,
    whose pattern needs a call whose callee is syntactically an attribute.
    Spelled out, every fetch here is one the guard can see.
    """
    try:
        if kind == "person":
            obj = database.get_person_from_gramps_id(gramps_id)
            return obj is not None, _public(obj)
        if kind == "place":
            obj = database.get_place_from_gramps_id(gramps_id)
            return obj is not None, _public(obj)
        if kind == "source":
            obj = database.get_source_from_gramps_id(gramps_id)
            return obj is not None, _public(obj)
        if kind == "family":
            obj = database.get_family_from_gramps_id(gramps_id)
            return obj is not None, _public(obj)
        if kind == "event":
            obj = database.get_event_from_gramps_id(gramps_id)
            return obj is not None, _public(obj)
        if kind == "citation":
            obj = database.get_citation_from_gramps_id(gramps_id)
            return obj is not None, _public(obj)
        if kind == "note":
            # ⭐ For ``read_record`` and, since C2 PR 2, for a ``prepend`` edit's
            # target through ``resolve_nodes``: a note is never ATTACHED to, but
            # an edit reaches it here so a private note is refused by name.
            obj = database.get_note_from_gramps_id(gramps_id)
            return obj is not None, _public(obj)
        if kind == "media":
            # ⭐ M9: for ``read_record`` and ``visible_ids`` only. A media object
            # is never attached to; a private one is refused by name.
            obj = database.get_media_from_gramps_id(gramps_id)
            return obj is not None, _public(obj)
    except Exception:
        return False, None
    return False, None


def _display_of(database: typing.Any, kind: str, obj: typing.Any) -> str:
    """How the owner will recognise it: the name Gramps holds, and a birth year.

    ⚠️ **A birth year is what makes two people with one name distinguishable**, so
    it is worth the extra lookup -- it is the difference between *Standlake,
    Peregrine* and *the right Standlake, Peregrine*.
    """
    try:
        if kind == "person":
            shown = _name_shown(obj.get_primary_name())
            birth = obj.get_birth_ref()
            if birth is not None and _public(birth) is not None:
                event = _public(database.get_event_from_handle(birth.ref))
                # ⛔ ``None`` here means the birth event is PRIVATE, and only the
                # DATE is dropped for it -- never the name.
                #
                # ⚠️ Letting that ``None`` fall through raised, the broad handler
                # below caught it, and the whole display became "(could not read
                # its name)". ``document.preview`` relies on this tree-read name
                # for the owner to notice he is attaching to the WRONG person, so
                # hiding a private date was silently disabling the identity check
                # on the write path. **A privacy fix must not cost a safety
                # check.**
                if event is not None:
                    date = event.get_date_object()
                    if date is not None and not date.is_empty():
                        shown += f"  (b. {date.get_year() or date})"
            return shown
        if kind == "place":
            # ⭐ ``name.value`` FIRST, ``title`` only as a fallback. Measured on
            # the owner's copy: of 2,256 places, 7 differ between the two, and
            # ``title`` carries an umlaut in NONE of them while ``name.value``
            # does in four -- so where they differ, ``title`` is the damaged
            # one. ⚠️ And four places have a ``name.value`` with no ``title`` at
            # all, which rendered as nothing.
            return str(obj.get_name().get_value() or obj.get_title() or "(unnamed place)")
        if kind == "source":
            title = str(obj.get_title() or "(untitled)")
            author = str(obj.get_author() or "")
            return f"{title} -- {author}" if author else title
        if kind == "family":
            # ⛔ Without this branch a resolved family fell through to "(could
            # not read its name)" while ``preview`` ALSO listed it under CREATING
            # NEW -- so the dialog described creating a household that the writer
            # was going to append children to. **The owner would have approved a
            # different operation from the one that runs**, which is R3's whole
            # criterion. ``document.preview`` is what renders this.
            return _family_display(database, obj)
        if kind == "event":
            # ⛔ **Type, date and description read from the TREE**, never from the
            # payload that named the id.
            #
            # ⭐ This is the mechanism, not a nicety. A citation attaching to the
            # wrong event is invisible unless the dialog shows what that event
            # actually IS -- and the same read is what caught a wrong Gramps ID
            # on the family path. ⚠️ Without a branch here a resolved event fell
            # through to "(could not read its name)" while the preview also
            # listed it under CREATING NEW, which is the family defect exactly.
            # ⛔ **With its PLACE**, because the place is often the only thing
            # telling two events apart.
            #
            # ⚠️ Two events of the same type and date differ only by place -- two
            # Residence rows in one census year, for instance -- and without it
            # the dialog shows the same string for both. **The owner cannot
            # notice a citation landing on the wrong one**, which is exactly the
            # identity check this display exists to provide.
            place = ""
            if obj.get_place_handle():
                held = _public(database.get_place_from_handle(obj.get_place_handle()))
                # ⛔ The place's own privacy flag, same as ``list_events``.
                if held is not None:
                    place = str(held.get_name().get_value() or held.get_title() or "")
            #
            # ⛔ Handed to the renderer, not appended after it -- see
            # ``_event_display``, which owns the grammar for both call sites.
            return _event_display(obj, place)
        if kind == "citation":
            # ⛔ **The claim as the TREE holds it** -- source title, page, date --
            # never the graph's page, which is dropped for an attached citation.
            # The owner reads which certificate this is and cancels if it is the
            # wrong one; that is the same identity check every other branch gives.
            #
            # ⚠️ **The SOURCE is gated separately.** The citation can be public
            # while the source it cites is private, and its title is then shown as
            # withheld rather than read.
            source_title = "(no source)"
            source_handle = obj.get_reference_handle()
            if source_handle:
                source = _public(database.get_source_from_handle(source_handle))
                source_title = (
                    str(source.get_title() or "(untitled)") if source is not None else WITHHELD
                )
            parts = [source_title]
            if obj.get_page():
                parts.append(f"p.{obj.get_page()}")
            date = obj.get_date_object()
            if date is not None and not date.is_empty():
                parts.append(str(date))
            return "  ".join(parts)
        if kind == "note":
            # ⭐ The same rendering ``list_notes`` gives: whitespace collapsed,
            # cut at 200 characters. For ``read_record`` only.
            text = " ".join((obj.get() or "").split())
            return text[:200] + ("..." if len(text) > 200 else "")
        if kind == "media":
            # ⭐ M9: its title as Gramps holds it, else the file name. Never a
            # full path (OQ-11).
            return str(obj.get_description() or "") or _media_path_shown(obj)[0]
    except Exception:
        # A display string is not worth failing a lookup over. The id resolved;
        # that is the load-bearing fact.
        return "(could not read its name)"
    return ""


# ---------------------------------------------------------------------------
# M9: linking a file already on disk. The rules are ``media``'s; this is where
# they meet the tree.
# ---------------------------------------------------------------------------

MEDIA_UNREADABLE = object()
"""The refused-folder setting when the configuration cannot be read: every
media entry is then refused (OQ-6)."""


def _media_environment() -> tuple[media.FileSystem, str, typing.Any]:
    """The disk, the path flavour and the owner's refused-folder setting.

    ⭐ One seam, so a test supplies a disk with a junction, a hard link and a
    cloud placeholder in it. ⛔ An unreadable configuration answers
    ``MEDIA_UNREADABLE``, never ``None``: no list is not an empty list.
    """
    try:
        refused: typing.Any = config.load(os.environ).media_refused_folders
    except Exception:
        refused = MEDIA_UNREADABLE
    return media.real_file_system(), ("nt" if os.name == "nt" else "posix"), refused


def _read_flavour() -> str:
    """The host's path flavour for a READ: ``os.name``'s, the rule
    ``_media_environment`` uses. ⛔ Never through ``_media_environment``, so no read
    touches the configuration or the disk (M9 fix round 1)."""
    return "nt" if os.name == "nt" else "posix"


def _media_path_shown(obj: typing.Any) -> tuple[str, bool]:
    """``(path as shown, absolute)``: a relative stored path in full, a rooted one
    as its file name only (OQ-11), so a read never carries a full path.

    ⭐ Rooted by ``media.is_rooted`` under the host's flavour (M9 fix rounds 1 and
    2): under posix a name holding ``\\`` or ``:`` is a relative name, and under
    nt a drive-relative path (a drive letter with no separator after it) is shown
    in full, as before fix round 1."""
    stored = str(obj.get_path() or "")
    flavour = _read_flavour()
    if media.is_rooted(stored, flavour):
        separators = r"[\\/]" if flavour == "nt" else "/"
        return re.split(separators, stored)[-1], True
    return stored, False


def _media_sha256(obj: typing.Any) -> str:
    """The SHA-256 a PUBLIC ``SHA-256`` attribute holds, ``""`` for none."""
    for raw in obj.get_attribute_list() or []:
        attribute = _public(raw)
        if attribute is None:
            continue
        if str(attribute.get_type()) == media.SHA256_ATTRIBUTE:
            return str(attribute.get_value() or "").lower()
    return ""


def _media_held(
    database: typing.Any, base: media.Base, flavour: str
) -> list[tuple[str, str, str, str]]:
    """``(identity, md5, sha256, public Gramps ID or "")`` for every media in the tree.

    ⛔ **The ONE table walk ``resolve_nodes`` makes** (plan M9, OQ-4): Gramps
    indexes media by description and Gramps ID only, so a duplicate by path or
    digest cannot be found any other way. Run once per call, only for a graph
    that links files. A private media object, or a match through a private
    attribute, carries no Gramps ID, so a refusal it causes names nothing.
    """
    held: list[tuple[str, str, str, str]] = []
    # ⛔ No per-record ``except``: a media object that cannot be read raises to
    # ``_media_states``, which refuses (fails closed) rather than skipping it.
    for raw in database.iter_media():
        visible = _public(raw)
        identity = media.held_identity(raw.get_path(), base, flavour) or ""
        md5 = str(raw.get_checksum() or "").lower()
        digests: list[tuple[str, bool]] = []
        for raw_attribute in raw.get_attribute_list() or []:
            attribute = _public(raw_attribute)
            shown = attribute if attribute is not None else raw_attribute
            if str(shown.get_type()) == media.SHA256_ATTRIBUTE:
                digests.append((str(shown.get_value() or "").lower(), attribute is not None))
        named = str(visible.get_gramps_id()) if visible is not None else ""
        held.append((identity, md5, "", named))
        for digest, public in digests:
            held.append(("", "", digest, named if public else ""))
    return held


def _media_states(
    database: typing.Any, parsed: document.Graph, *, bound: bool
) -> tuple[document.MediaState, ...]:
    """One ``MediaState`` per media entry: the base, every path and file rule, the
    digest, and the duplicates (plan M9). ⛔ **Never raises**, and no exception's
    text reaches a problem (Y4): every failure is a fixed rule."""
    if not parsed.media:
        return ()
    locals_ = [str(entry.get("id")) for entry in parsed.media]
    try:
        files, flavour, refused_raw = _media_environment()
        refused = media.refused_names(refused_raw, flavour)
        base = media.resolve_base(database.get_mediapath(), flavour)
    except media.MediaRefused as refusal:
        return tuple(document.MediaState(local, problem=refusal.rule) for local in locals_)
    except Exception:
        return tuple(document.MediaState(local, problem=media.NOT_CHECKED) for local in locals_)

    states: list[document.MediaState] = []
    held: list[tuple[str, str, str, str]] | None = None
    seen: dict[str, str] = {}
    for entry in parsed.media:
        local = str(entry.get("id"))
        wanted = str(entry.get("sha256") or "").lower()
        try:
            if bound and entry.get(document.MATCHED) != base.digest:
                raise media.MediaRefused(media.BASE_CHANGED)
            parts = media.relative_parts(entry.get("path"), base, flavour)
            facts = media.check_file(base, parts, flavour, files, refused=refused)
        except media.MediaRefused as refusal:
            states.append(document.MediaState(local, problem=refusal.rule, matched=base.digest))
            continue
        except Exception:
            states.append(
                document.MediaState(local, problem=media.NOT_CHECKED, matched=base.digest)
            )
            continue
        problem: str | None = None
        if facts.sha256 != wanted:
            problem = (
                f"the file changed after it was proposed (SHA-256 now {facts.sha256}, "
                f"proposed {wanted})"
                if bound
                else f"the file's SHA-256 is {facts.sha256}, the proposal says {wanted}"
            )
        identity = media.full_identity(base, parts, flavour)
        if problem is None and (identity in seen or facts.sha256 in seen.values()):
            problem = media.SAME_FILE
        seen[identity] = facts.sha256
        if problem is None:
            try:
                if held is None:
                    held = _media_held(database, base, flavour)
                matches = [
                    named
                    for held_identity, md5, digest, named in held
                    if (held_identity and held_identity == identity)
                    or (md5 and md5 == facts.md5)
                    or (digest and digest == facts.sha256)
                ]
            except Exception:
                matches, problem = [], media.NOT_CHECKED
            if matches:
                public = next((named for named in matches if named), "")
                problem = f"{media.ALREADY_HELD} as {public}" if public else media.ALREADY_HELD
        states.append(
            document.MediaState(
                local,
                problem=problem,
                matched=base.digest,
                stored=media.stored_path(parts),
                base=base.resolved,
                full=media.full_path(base, parts),
                size=facts.size,
                sha256=facts.sha256,
            )
        )
    return tuple(states)


def _media_referrers(database: typing.Any, obj: typing.Any) -> reads.Found:
    """Every record linking this media object that may be shown (plan M9, Y3).

    ⛔ ``find_backlink_handles`` does not check a reference's privacy, so this
    does, for every backlink class: a Person, Family, Event, Place, Source or
    Citation is listed only when it is public AND holds a public ``MediaRef`` to
    this object; a Note only when it is public. Anything else -- another class,
    a private record, a private reference, a failed fetch -- is left out, never
    named and never counted.
    """
    handle = obj.get_handle()
    rows: list[tuple[bool, reads.Match]] = []
    for class_name, held in database.find_backlink_handles(handle):
        holder: typing.Any = None
        try:
            if class_name == "Person":
                holder = _public(database.get_person_from_handle(held))
            elif class_name == "Family":
                holder = _public(database.get_family_from_handle(held))
            elif class_name == "Event":
                holder = _public(database.get_event_from_handle(held))
            elif class_name == "Place":
                holder = _public(database.get_place_from_handle(held))
            elif class_name == "Source":
                holder = _public(database.get_source_from_handle(held))
            elif class_name == "Citation":
                holder = _public(database.get_citation_from_handle(held))
            elif class_name == "Note":
                note = _public(database.get_note_from_handle(held))
                if note is not None:
                    rows.append((False, reads.Match(str(note.get_gramps_id()), "note")))
                continue
            else:
                continue
            if holder is None:
                continue
            linked = False
            for ref in holder.get_media_list() or []:
                # ⛔ The REFERENCE's own privacy (Y3), read before it is followed.
                if _public(ref) is not None and ref.ref == handle:
                    linked = True
                    break
            if not linked:
                continue
        except Exception:
            continue
        kind = class_name.lower()
        rows.append(
            (False, reads.Match(str(holder.get_gramps_id()), _display_of(database, kind, holder)))
        )
    return reads.bound(rows)


def _citation_media_of(database: typing.Any, citation: typing.Any) -> reads.Found:
    """A citation's media, in its own order (plan M9, Y3).

    ⛔ Only a PUBLIC ``MediaRef`` to a PUBLIC media object is listed; anything
    else is left out and not counted. No file is read: the digest is the one the
    tree holds."""
    rows: list[tuple[bool, reads.Match]] = []
    for ref in citation.get_media_list() or []:
        if _public(ref) is None:
            continue
        held = _public(database.get_media_from_handle(ref.ref))
        if held is None:
            continue
        path, absolute = _media_path_shown(held)
        detail: dict[str, str | int | bool | reads.Found] = {
            "path": path,
            "description": str(held.get_description() or ""),
            "sha256": _media_sha256(held),
        }
        if absolute:
            detail["absolute"] = True
        rows.append(
            (
                False,
                reads.Match(
                    str(held.get_gramps_id()), _display_of(database, "media", held), detail
                ),
            )
        )
    return reads.bound(rows)


def _media_detail(obj: typing.Any) -> dict[str, str | int | bool]:
    """A media object's own facts for ``read_record`` (plan M9). ⛔ No full path (OQ-11)."""
    path, absolute = _media_path_shown(obj)
    date = obj.get_date_object()
    detail: dict[str, str | int | bool] = {
        "path": path,
        "mime": str(obj.get_mime_type() or ""),
        "date": str(date) if date is not None and not date.is_empty() else "",
        "sha256": _media_sha256(obj),
        "checksum_md5": str(obj.get_checksum() or ""),
    }
    if absolute:
        detail["absolute"] = True
    return detail


@mainthread.on_main_thread
def blessing() -> document.Blessing:
    """Whether the OPEN tree may be written to, and the message if it may not.

    ⚠️ **The path comes from the open database, never from an argument**, the
    same rule ``core/apply`` follows: a refusal then names the tree that is
    actually open rather than one a caller nominated.

    ⛔ **Two files, both required** -- ``name.txt`` says it is a Gramps tree at
    all, and the sentinel says the owner is willing to have it written to. Same
    two conditions ``core/apply.authorise`` applies.
    """
    if _DBSTATE is None:
        return document.Blessing(blessed=False, message="no tree is open")
    database = _DBSTATE.db
    if database is None or not database.is_open():
        return document.Blessing(blessed=False, message="no tree is open")
    return document.blessing_of(database.get_save_path())


@mainthread.on_main_thread
def person_status(gramps_id: str) -> status.PersonStatus:
    """Whether that Gramps ID names somebody, and whether they are private.

    ⭐ **The Person object is MATERIALISED, and that is the whole point of this
    helper.** ``get_person_from_gramps_id`` fetches the record; both booleans are
    then read off what came back. An answer taken from an index without the fetch
    would be cheaper, would look identical on the wire, and would **measure
    nothing** -- and measuring is what this route is for: it is F3's falsifier,
    *a single-person read round trip through the main-thread hop exceeds ~2 s*,
    which the ``/health`` timing could not touch because ``tree_status`` reads two
    O(1) values and walks nothing.

    ⚠️ **This is a keyed fetch, not a walk.** ``tree_status``'s note that
    "anything that walks people belongs behind a route this slice does not have"
    is about scanning the table; one lookup by Gramps ID is the smallest read
    that exists and is still one lookup, which is what keeps R8's accepted risk 4
    -- long work inside ``idle_add`` blocking the GTK loop -- where it was.

    ⭐ **The flag is REPORTED here and the response is decided above**, which is
    the separation ``core/people.py`` already draws: its reader returns private
    people and its ``search`` filters them, deliberately, so that ruling 1's two
    enforcement points can be answered independently. A2 is a target lookup, so
    it is the second point -- *a target is refused BY NAME rather than reported
    absent* -- and an accessor that dropped private people here could only answer
    it wrongly.

    ⚠️ **A CLOSED TREE IS ANSWERED ``found: false``, and that is a decision this
    slice's brief did not make.** It is recorded rather than presented as
    settled. The reasoning taken: no Gramps ID names a person in a tree that is
    not open, so the answer is true as stated; ``/health`` is the route that says
    whether one is open, so nothing is unanswerable from the pair; and the
    alternatives -- a fourth payload state, a fourth status code, or an exception
    turning an ordinary startup state into a 500 -- each add vocabulary that R3
    or a ruling would have to settle. **``load_on_reg`` fires with no tree open,
    so this branch is reached on every launch and could not be left undefined.**
    """
    if _DBSTATE is None:
        return status.PersonStatus(found=False)

    database = _DBSTATE.db
    if database is None or not database.is_open():
        return status.PersonStatus(found=False)

    person = database.get_person_from_gramps_id(gramps_id)
    if person is None:
        return status.PersonStatus(found=False)

    # ``get_privacy`` rather than the ``private`` attribute beside it: Gramps'
    # ``PrivacyBase`` exposes both, and the accessor is the one reader, so it
    # reads through the documented one.
    return status.PersonStatus(found=True, private=bool(person.get_privacy()))


@mainthread.on_main_thread
def note_connection_shape(note: typing.Callable[[str, str], None]) -> None:
    """Report-only, for R7: what the open database keeps its connection in, if anything.

    ⛔ **Nothing is written, nothing is backed up, and nothing depends on the
    answer.** R7 -- what takes a backup of a tree Gramps is holding open -- is
    unruled and is the owner's. What it lacked was a fact: whether a process that
    already holds the handle can reach the connection object at all. This writes
    one INFO line saying what it found, and the slice ships whichever way that
    reads.

    ⚠️ **Best-effort by construction, and "I could not find one" is a RESULT.**
    The attribute path into Gramps' DB-API backend is unknown from this
    repository, so this never names one: naming a path would measure our guess
    rather than the tree. It walks instance dictionaries instead -- see
    ``_reachable_connections`` for why that and not ``getattr`` -- and reports
    the types it reached, never a value, a repr or a filename.

    ⛔ **It may not raise, and the guard is here rather than inside.** This rides
    on ``database-changed``, whose handlers Gramps dispatches inside its own
    ``emit`` -- so an exception escaping a report-only probe would land in the
    signal, where nothing this project owns can report it. Catching at the one
    place that has somewhere to write means every step below is covered,
    including ``is_open`` itself, and not merely the walk.
    """
    try:
        shape = _connection_shape()
    except Exception as failure:  # noqa: BLE001 -- report-only; the failure IS the result
        shape = f"the probe failed with {type(failure).__name__}"
    note(log.INFO, "connection probe: " + shape)


_PROBE_DEPTH = 4
"""How far below the database object the probe will look. Bounded so an object
graph with a cycle in it cannot make a report-only walk run forever."""

_PROBE_OBJECTS = 500
"""And how many objects it will look at, for the same reason from the other side.
Depth alone does not bound a wide graph."""

_PROBE_REPORTED = 5
"""How many candidates reach the log line. A report nobody can read is not one."""

_CONNECTION_METHODS = ("close", "commit", "cursor")
"""What makes an object a connection, taken from PEP 249's own Connection object.

⚠️ **Not an enumeration of Gramps internals**, which is what this rule refuses
everywhere else: it is a published, externally specified interface, on the same
footing as the other tables here that are derived rather than remembered. A
wrapper that satisfies it is worth reporting whether or not it is the bottom of
the stack -- which is why the walk descends THROUGH a match rather than stopping
at one.
"""


def _connection_shape() -> str:
    """One line describing what the walk found, in every case including failure."""
    if _DBSTATE is None:
        return "no dbstate is bound"

    database = _DBSTATE.db
    if database is None or not database.is_open():
        return "no tree is open"

    found = _reachable_connections(database)
    if not found:
        return (
            "nothing shaped like a PEP 249 connection was reachable through instance "
            f"attributes within depth {_PROBE_DEPTH}"
        )

    return "; ".join(
        f"{path} is {type(obj).__module__}.{type(obj).__qualname__} "
        f"(sqlite3.Connection={isinstance(obj, sqlite3.Connection)})"
        for path, obj in found
    )


def _reachable_connections(database: typing.Any) -> list[tuple[str, typing.Any]]:
    """Every connection-shaped object under ``database``, nearest first, capped.

    ⚠️ **``vars`` rather than ``getattr``, and it is the load-bearing choice.**
    Reading an instance dictionary runs none of the object's own code;
    interrogating an arbitrary object by attribute name does, because a property
    can do anything at all -- including raise, or touch the database from
    wherever this happens to be called. A report-only probe may not have side
    effects, so it never asks the object a question the object can answer with
    code.

    ⚠️ **It descends THROUGH a match rather than stopping at one**, because
    Gramps' DB-API layer wraps the real connection in one of its own and the
    wrapper satisfies the same interface. Stopping at the first would report the
    wrapper and answer the question with the wrong object.
    """
    seen = {id(database)}
    frontier: list[tuple[str, typing.Any, int]] = [("db", database, 0)]
    found: list[tuple[str, typing.Any]] = []
    visited = 0

    while frontier and len(found) < _PROBE_REPORTED and visited < _PROBE_OBJECTS:
        path, obj, depth = frontier.pop(0)
        visited += 1

        if depth and _looks_like_a_connection(obj):
            found.append((path, obj))

        if depth >= _PROBE_DEPTH:
            continue

        for name, value in _instance_attributes(obj):
            if id(value) in seen:
                continue
            seen.add(id(value))
            frontier.append((f"{path}.{name}", value, depth + 1))

    return found


def _instance_attributes(obj: typing.Any) -> list[tuple[str, typing.Any]]:
    """What ``obj`` holds in its own ``__dict__``, or nothing if it has none."""
    try:
        contents = vars(obj)
    except TypeError:
        # ``__slots__``, or a built-in. Neither is on the way to a connection.
        return []
    return list(contents.items())


def _looks_like_a_connection(obj: typing.Any) -> bool:
    """Whether ``obj`` presents PEP 249's Connection interface.

    The methods are looked up **on the type**, so a property or a descriptor on
    the instance is never evaluated -- the same restraint ``_instance_attributes``
    keeps, for the same reason.
    """
    if isinstance(obj, sqlite3.Connection):
        return True
    if isinstance(obj, (str, bytes, bytearray, int, float, bool, type(None))):
        return False
    return all(callable(getattr(type(obj), name, None)) for name in _CONNECTION_METHODS)


CITED_KINDS = ("person", "event", "family", "place", "citation")
"""What ``list_citations`` will look up.

⛔ **Pinned against ``_by_gramps_id``'s branches by test**, like ``NOTE_KINDS``.
⚠️ **It was not, at first, and the omission cost exactly what the pin exists to
prevent:** this advertised ``event`` and ``citation`` while the lookup had no
branch for either, so asking *is this event cited?* returned a **successful empty
result** -- and a caller reading *no citations* adds the duplicate this tool
exists to prevent. **A false negative here is worse than an error**, because only
one of them is visible."""


@mainthread.on_main_thread
def list_citations(gramps_id: str, kind: str = "person") -> reads.Found:
    """What cites this record, and from which source.

    ⭐ **Use-derived, and the trigger has a name: `C0012`.** A 1946 marriage
    citation was attached to **nothing** -- source and citation both present, the
    link absent -- so the record had been effectively uncited for as long as it
    had existed. **It was found by reading an export by hand**, because no tool
    could ask *is this cited?* of anything.

    ⚠️ **The question this answers is not "does a citation exist".** It is
    *does this record carry one*, which is the question whose wrong answer put a
    fact in the tree with nothing standing behind it.
    """
    wanted = reads.require_term(gramps_id)
    asked = str(kind or "person")
    if asked not in CITED_KINDS:
        raise reads.UnknownKind(
            f"{asked!r} is not a kind of record that carries citations. "
            "Use one of: " + ", ".join(CITED_KINDS)
        )
    if _DBSTATE is None:
        return reads.Found()
    database = _DBSTATE.db
    existed, obj = _by_gramps_id(database, asked, wanted)
    if existed and obj is None:
        raise reads.TargetIsPrivate(f"{wanted} is marked private in this tree")
    if obj is None:
        return reads.Found()
    return _citations_of(database, obj)


def _citations_of(database: typing.Any, obj: typing.Any) -> reads.Found:
    """The citations one PUBLIC record carries, each with its source if that is public.

    ⭐ **Moved here unchanged from ``list_citations``**, so ``read_record`` lists
    an event's citations by the same code. The existing ``list_citations`` tests
    are what prove the move changed nothing.
    """
    rows = []
    for handle in obj.get_citation_list():
        raw = database.get_citation_from_handle(handle)
        citation = _public(raw)
        if citation is None:
            continue
        shown = citation.get_page() or "(no page)"
        source_handle = citation.get_reference_handle()
        if source_handle:
            source = _public(database.get_source_from_handle(source_handle))
            if source is not None:
                shown = f"{source.get_title() or '(untitled)'} -- {shown}"
        rows.append((False, reads.Match(citation.get_gramps_id(), shown)))
    return reads.bound(rows)


ORPHAN_KINDS = ("citation", "source", "note", "place", "repository")
"""Kinds ``find_orphans`` will sweep.

⛔ **Events and people are deliberately absent.** A person referenced by nothing
is an ordinary isolated individual, not a defect, and 10,931 events would make
the sweep the most expensive read in the host for the least meaningful answer."""


@mainthread.on_main_thread
def find_orphans(kind: str) -> reads.Found:
    """Records of ``kind`` that nothing in the tree references.

    ⭐ **Use-derived. `C0012` is what a citation orphan looks like** -- it existed,
    it was correct, and it pointed at nothing, so it did no work. Eleven such
    records were found by hand; one of them mattered.

    ⚠️ **``kind`` IS the search term, and that is a deliberate reading of P2.**
    The rule is that there is no *list everybody*, and this cannot list everybody:
    a caller must name what they are looking for, the answer is by construction
    the small set of things nothing points at, private records are excluded, and
    ``RESULT_CAP`` still applies. **A caller cannot browse the tree with this.**

    ⭐ **Backlinks, not a sweep.** ``find_backlink_handles`` reads Gramps' own
    reference table, so this costs one indexed lookup per candidate rather than
    a walk over everything that might point at it.
    """
    asked = reads.require_term(kind)
    if asked not in ORPHAN_KINDS:
        raise reads.UnknownKind(
            f"{asked!r} is not a kind this can sweep for orphans. "
            "Use one of: " + ", ".join(ORPHAN_KINDS)
        )
    if _DBSTATE is None:
        return reads.Found()
    database = _DBSTATE.db

    iterators = {
        "citation": database.iter_citations,
        "source": database.iter_sources,
        "note": database.iter_notes,
        "place": database.iter_places,
        "repository": database.iter_repositories,
    }
    rows = []
    for obj in iterators[asked]():
        visible = _public(obj)
        if visible is None:
            continue
        try:
            if any(True for _ in database.find_backlink_handles(visible.get_handle())):
                continue
        except Exception:
            # ⛔ A backlink lookup that fails must not report an orphan. Saying
            # "nothing points at this" because the question could not be asked
            # would send the owner deleting a record that is in use.
            continue
        rows.append((False, reads.Match(visible.get_gramps_id(), _orphan_display(asked, visible))))
    return reads.bound(rows)


def _orphan_display(kind: str, obj: typing.Any) -> str:
    """Enough to recognise the record, without reaching for a name it may not have."""
    try:
        if kind == "citation":
            return obj.get_page() or "(no page)"
        if kind == "source":
            return obj.get_title() or "(untitled)"
        if kind == "note":
            return " ".join((obj.get() or "").split())[:120] or "(empty)"
        if kind == "place":
            return obj.get_name().get_value() or obj.get_title() or "(unnamed)"
        if kind == "repository":
            return obj.get_name() or "(unnamed)"
    except Exception:
        return "(could not read it)"
    return ""


@mainthread.on_main_thread
def tree_totals() -> dict[str, int]:
    """How many of each kind the tree holds. ⭐ Every count is O(1).

    ⚠️ **``find_people`` requires a search term, so there was no way to ask how
    big the tree is at all** -- and *"did that import land?"* is not a question a
    search can answer.

    ⛔ **These totals INCLUDE private records, deliberately.** P2's arithmetic
    rule is about a listing: private people must be in neither the results nor
    the matched count, because the difference between them would reveal that
    somebody was withheld. **An aggregate over the whole tree reveals nobody** --
    and a total that excluded private records would leak by moving when one was
    marked. ``/health`` already reports the person count on the same reasoning.
    """
    if _DBSTATE is None:
        return {}
    database = _DBSTATE.db
    if database is None or not database.is_open():
        return {}
    return {
        "people": database.get_number_of_people(),
        "families": database.get_number_of_families(),
        "events": database.get_number_of_events(),
        "places": database.get_number_of_places(),
        "sources": database.get_number_of_sources(),
        "citations": database.get_number_of_citations(),
        "notes": database.get_number_of_notes(),
        "repositories": database.get_number_of_repositories(),
        "media": database.get_number_of_media(),
    }


CHANGED_COLLECTIONS = ("people", "families", "events", "places", "sources", "citations", "notes")
"""Which collections ``changed_since`` will walk.

⚠️ **Named COLLECTIONS rather than KINDS deliberately.** ``NOTE_KINDS`` and
``CITED_KINDS`` name things ``_by_gramps_id`` can look up, and a test pins them
against its branches. These are collection names -- *people*, not *person* -- so
that pin does not apply, and calling them kinds made the guard fail on correct
code. **Renaming removes the exception instead of adding one**, which is how the
next such list stays covered rather than carved out."""


@mainthread.on_main_thread
def changed_since(when: str, kind: str = "people") -> reads.Found:
    """Records of one kind whose ``change`` stamp is at or after ``when``.

    ⭐ **Use-derived:** every *"is this already entered?"* conclusion this month
    came from diffing a stale export by hand, because nothing could answer *what
    changed in this tree, and when*.

    ⚠️ **One collection per call, and that is a cost decision.** The tree holds
    17,822 walkable objects against 2,934 people. A call spanning every
    collection would be the most expensive read in the host, inside the GTK main
    thread, for a question usually asked about one kind at a time.

    ``when`` is an ISO date or date-time, and it is also the required search
    term -- so there is still no way to list everybody.
    """
    wanted = reads.require_term(when)
    asked = str(kind or "people")
    if asked not in CHANGED_COLLECTIONS:
        raise reads.UnknownKind(
            f"{asked!r} is not a collection this can walk. Use one of: "
            + ", ".join(CHANGED_COLLECTIONS)
        )
    cutoff = _as_epoch(wanted)
    if cutoff is None:
        raise reads.SearchTermRequired(
            f"{wanted!r} is not a date this can read. Use YYYY-MM-DD, or an ISO date-time."
        )
    if _DBSTATE is None:
        return reads.Found()
    database = _DBSTATE.db

    iterators = {
        "people": database.iter_people,
        "families": database.iter_families,
        "events": database.iter_events,
        "places": database.iter_places,
        "sources": database.iter_sources,
        "citations": database.iter_citations,
        "notes": database.iter_notes,
    }
    rows = []
    readable = 0
    unreadable = 0
    for obj in iterators[asked]():
        # ⛔ GATED FIRST. A private record must not reach the stamp read at all:
        # counting it as unreadable let it change the observable answer from an
        # empty 200 to a refusal, so its existence was detectable through control
        # flow -- private in the results and not in the counts, but leaking
        # through the shape of the response instead.
        visible = _public(obj)
        if visible is None:
            continue
        changed = _change_stamp(visible)
        if changed is None:
            unreadable += 1
            continue
        readable += 1
        if changed < cutoff:
            continue
        rows.append(
            (False, reads.Match(visible.get_gramps_id(), _changed_display(asked, visible, changed)))
        )

    # ⛔ If NOTHING could be read, say so instead of answering "nothing changed".
    #
    # ⚠️ This is the defect the first version shipped past. It wrapped the read in
    # ``except AttributeError: continue``, so using the wrong accessor skipped
    # every object and the route answered an empty result -- **the full walk's
    # cost and none of its answer.** *Nothing changed* is exactly the answer a
    # caller acts on, so a silent wrong one is worse than an error.
    # ⚠️ Keyed on whether any stamp was READABLE, not on whether any row matched.
    # "Nothing changed" is a real answer, and a partially readable collection
    # whose readable records are all older than the cutoff was being refused for
    # giving exactly the right one.
    if unreadable and not readable:
        raise reads.ReadRefused(
            f"none of the {unreadable} {asked} in this tree exposed a change stamp, "
            "so this cannot say what changed. Refusing rather than reporting none."
        )
    return reads.bound(rows)


def _change_stamp(obj: typing.Any) -> int | None:
    """When Gramps last changed this record, or ``None`` if it cannot be read.

    ⛔ **``None`` and zero are different answers.** A record with no stamp is not
    a record that never changed, and collapsing the two is how a walk reports
    *nothing changed* about a tree that changed this morning.
    """
    getter = getattr(obj, "get_change", None)
    if callable(getter):
        try:
            value = getter()
        except Exception:
            value = None
        # ⛔ ``is not None``, NOT truthiness. A stamp of 0 is a real stamp -- the
        # Unix epoch -- and this function's whole point is that zero and None are
        # different answers. Testing truthiness said the opposite of the
        # docstring directly above it, and a collection whose public records all
        # carried 0 would have produced a REFUSAL instead of an empty result.
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return int(value)
    value = getattr(obj, "change", None)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return int(value)
    return None


_TIME_EXTENDED = r"""
    (?: [T\ ]
        (?P<hour>\d{2})
        (?: : (?P<minute>\d{2})
            (?: : (?P<second>\d{2}) (?: [.,] (?P<fraction>\d+) )? )?
        )?
        (?P<offset> [Zz] | [+-]\d{2}:?\d{2} )?
    )?
"""
"""⭐ **Each component is optional only from the RIGHT**, which is what reduced
precision means and is why the nesting is not flat.

⚠️ Making minute and second independently optional would admit ``T12::30`` and
``2026-08-01T12:00.5`` -- the second of which was a real finding: *a fraction
with no seconds*, which canonicalised to half a second past noon. Second lives
inside minute, and fraction inside second, so a lower-order component cannot
appear without the one above it.
"""

_TIME_BASIC = r"""
    (?: T
        (?P<hour>\d{2})
        (?: (?P<minute>\d{2})
            (?: (?P<second>\d{2}) (?: [.,] (?P<fraction>\d+) )? )?
        )?
        (?P<offset> [Zz] | [+-]\d{2}:?\d{2} )?
    )?
"""

ISO_SPELLINGS = (
    re.compile(
        r"^(?P<year>\d{4})-(?P<month>\d{2})-(?P<day>\d{2})" + _TIME_EXTENDED + r"$", re.VERBOSE
    ),
    re.compile(r"^(?P<year>\d{4})(?P<month>\d{2})(?P<day>\d{2})" + _TIME_BASIC + r"$", re.VERBOSE),
)
"""⛔ **Every spelling this project accepts, enumerated in ONE place.**

⭐ This is the bound that replaced four rounds of patching. ``Z`` versus an
explicit offset, fractional WIDTH, the decimal separator, and basic versus
extended notation were each found one review round at a time, and each was fixed
by adding another substitution -- so a fifth spelling invited a sixth finding.
**The set being sampled was "spellings ISO permits that 3.10 will not parse", and
it was being discovered rather than declared.**

⚠️ **Two patterns, not one with optional separators.** A single pattern with each
hyphen independently optional matched hybrids ISO does not permit -- ``2026-0801``
and ``202608-01`` -- and canonicalised them, **turning a typo in a cutoff from a
refusal into a successful query.** Notation is consistent within a value or the
value is not ISO, so the alternation carries that rather than a comment asking a
reader to.

⚠️ **The offset lives INSIDE the time group, and the fraction inside seconds.**
Outside them, ``2026-08-01Z`` and ``2026-08-01T12:00.5`` both matched: the first
became a naive midnight carrying an offset, the second half a second past noon
from an input every interpreter rejects.

⛔ Anything no pattern matches is **refused**, not passed along. See
``_iso_for_any_interpreter``."""


def _iso_for_any_interpreter(raw: str) -> str | None:
    """One canonical ISO string, or ``None`` when the spelling is not accepted.

    ⛔ **``fromisoformat``'s definition comes from the INTERPRETER, not from the
    specification**, and the three supported interpreters disagree. 3.10 accepts
    only extended notation with exactly three or six fractional digits; 3.11 and
    3.12 accept far more. So this parses against a grammar **this project owns**
    and returns a single canonical form every supported interpreter accepts.

    ⛔ **``None`` means REFUSED, and the caller must not fall back to the
    interpreter.** Returning the text unchanged looked harmless and was not:
    ``2026-W31-1`` is a valid ISO week date that 3.11 and 3.12 parse and 3.10
    rejects, so handing an unmatched spelling to ``fromisoformat`` **preserved
    exactly the interpreter-dependent behaviour this grammar exists to remove.**

    ⭐ So the interpreter contributes nothing to WHICH SPELLINGS ARE ACCEPTED,
    which is what "for any interpreter" has to mean to be worth saying. It still
    contributes the calendar -- month 13 is refused downstream, and that is a fact
    about dates rather than about spellings.
    """
    text = str(raw).strip()
    for pattern in ISO_SPELLINGS:
        match = pattern.match(text)
        if match is not None:
            break
    else:
        return None

    parts = match.groupdict()
    canonical = f"{parts['year']}-{parts['month']}-{parts['day']}"

    if parts["hour"] is not None:
        # ⛔ ``or '00'`` on MINUTE as well as second. ISO permits reduced
        # precision and ``datetime.isoformat(timespec="hours")`` emits it, so
        # ``2026-08-01T12`` arrives here with no minute; without this it
        # canonicalised to the string ``T12:None:00``.
        minute = parts["minute"] or "00"
        canonical += f"T{parts['hour']}:{minute}:{parts['second'] or '00'}"
        canonical += _six_digits(parts["fraction"])
        offset = parts["offset"]
        if offset:
            if offset in ("Z", "z"):
                canonical += "+00:00"
            elif ":" in offset:
                canonical += offset
            else:
                canonical += f"{offset[:3]}:{offset[3:]}"
    return canonical


def _six_digits(fraction: str | None) -> str:
    """A fractional second in the ONE width every supported interpreter accepts.

    ⚠️ 3.10 accepts exactly three or six digits and nothing else, which is why a
    width is imposed rather than passed through.

    ⛔ **A discarded non-zero digit must not become no fraction at all.**
    ``.0000001`` truncated to six digits is ``.000000``, so an instant strictly
    AFTER a whole second normalised to exactly that second -- and the ``ceil`` in
    ``_as_epoch`` then had nothing to round up, so a record changed AT that second
    was reported for a cutoff after it. **Truncating to a fixed width is an
    enumeration of precision**, and this is the input that falls outside it.

    ⭐ The smallest representable fraction suffices because the only consumer
    ceils: what must survive is *there was a fraction*, not its value.
    """
    if fraction is None:
        return ""
    kept = (fraction + "000000")[:6]
    if kept == "000000" and fraction.strip("0"):
        kept = "000001"
    return "." + kept


def _as_epoch(text: str) -> int | None:
    """An ISO date or date-time as a unix timestamp, or ``None``.

    ⛔ Local time, not UTC: Gramps writes ``change`` from ``time.time()``, and an
    owner asking *"since yesterday"* means his yesterday.
    """
    import datetime
    import math

    raw = str(text).strip().replace("/", "-")

    # ⛔ ``fromisoformat`` FIRST, because the tool advertises "an ISO date-time"
    # and three hand-written formats are not ISO.
    #
    # ⚠️ A caller passing ``2026-08-01T12:00:00Z``, an offset like ``+02:00``, or
    # fractional seconds was refused with a 400 -- **the documented input
    # rejected by the code that documents it.** The same shape as every other
    # enumeration in this project: a list of spellings standing in for a format.
    try:
        # ⛔ ``None`` is a REFUSAL and must not reach ``fromisoformat`` -- see the
        # note there. An unmatched spelling that the interpreter happens to parse
        # is the divergence this grammar exists to remove.
        canonical = _iso_for_any_interpreter(raw)
        parsed = datetime.datetime.fromisoformat(canonical) if canonical else None
    except ValueError:
        parsed = None
    if parsed is not None:
        # ⭐ A naive input stays LOCAL, which is the promise above: Gramps writes
        # ``change`` from ``time.time()``, and an owner asking "since yesterday"
        # means his yesterday. An input carrying an offset is honoured as given.
        #
        # ⛔ CEIL, not int(). Gramps stamps are whole seconds, so truncating a
        # fractional cutoff moves it BACKWARDS to the start of its second -- and
        # a record changed at 12:00:00 was then reported for a cutoff of
        # 12:00:00.5, which is not "at or after" the requested instant. Ceil and
        # int agree on every whole-second input, so the ordinary case is
        # unchanged.
        return math.ceil(parsed.timestamp())

    # ⛔ **No second acceptance path.** Three hand-written ``strptime`` shapes used
    # to live here as a fallback; every one of them is a spelling ``ISO_SPELLINGS``
    # already matches, so they accepted nothing extra -- and a second list of
    # accepted spellings is exactly what the bound above exists to prevent. If the
    # grammar refused it, it is refused.
    return None


def _changed_display(kind: str, obj: typing.Any, changed: int) -> str:
    """What changed and when, in a form the owner reads rather than decodes."""
    import datetime

    stamp = datetime.datetime.fromtimestamp(changed).strftime("%Y-%m-%d %H:%M")
    database = _DBSTATE.db if _DBSTATE is not None else None
    if kind == "people":
        return f"{_person_display(obj, database)}  [changed {stamp}]"
    if kind == "families":
        return f"{_family_display(database, obj)}  [changed {stamp}]"
    if kind == "events":
        return f"{_event_display(obj)}  [changed {stamp}]"
    # ⛔ An explicit map, not ``kind[:-1]``. Chopping the last letter turns
    # "families" into "familie", which no renderer answers to -- so every family
    # came back as a bare timestamp with nothing to recognise it by. **The same
    # naive singulariser had already been fixed once in ``document.py``**, and it
    # was still here: a spelling rule standing in for a vocabulary.
    singular = {
        "places": "place",
        "sources": "source",
        "citations": "citation",
        "notes": "note",
    }.get(kind, kind)
    return f"{_orphan_display(singular, obj)}  [changed {stamp}]"


def _event_display(event: typing.Any, place: str = "") -> str:
    """An event as the owner recognises it: what it was, when, and where.

    ⛔ **The order is ``document._event_line``'s order, deliberately** --
    ``type date at PLACE -- description``. Both strings land in the SAME approval
    dialog, one for an event being created and one for an event being attached
    to, and a dialog with two grammars is a dialog the owner reads twice.

    ⚠️ A first version appended the place at the call site instead, giving
    ``-- description at PLACE`` against the preview's ``at PLACE -- description``:
    **the preview/writer disagreement class, introduced by the fix that added the
    place.** Passing it in keeps one renderer, so the two cannot drift.
    """
    try:
        shown = str(event.get_type() or "Event")
        date = event.get_date_object()
        if date is not None and not date.is_empty():
            # ⛔ **The whole date, not the year.** ``list_events`` shows the caller
            # ``str(date)``; rendering only ``get_year()`` here meant two events
            # sharing a type, year, place and description -- two Residence rows
            # months apart -- produced the SAME approval line from ids the caller
            # had just been shown as different. **The owner cannot catch a
            # citation landing on the wrong one**, which is the identity check
            # this string exists to be.
            shown += f" {date}"
        if place:
            shown += f" at {place}"
        if event.get_description():
            shown += f" -- {event.get_description()}"
        return shown
    except Exception:
        return "(could not read the event)"


RECORD_KINDS = ("person", "family", "event", "place", "source", "citation", "note", "media")
"""Every kind ``read_record`` will look an ID up under.

⛔ **Pinned against ``_by_gramps_id``'s branches by test**, like ``NOTE_KINDS``
and ``CITED_KINDS``. ⚠️ **The kind is never worked out from the ID's prefix.**
Prefixes are a per-tree preference and imported records keep their imported
IDs, so ``S0036`` is looked up under every kind rather than assumed a source."""


VISIBLE_KINDS = ("person", "family", "event", "place", "source", "citation", "note", "media")
"""Every kind ``visible_ids`` will check an ID under -- one per collection the
writer reports. ⛔ Pinned against ``_by_gramps_id``'s branches by test, like the
other ``*_KINDS``."""


@mainthread.on_main_thread
def visible_ids(tree: str, ids: dict[str, list[str]]) -> dict[str, list[str]] | None:
    """Which of ``ids`` the OPEN tree holds and may show, or ``None`` if it is not ``tree``.

    ⭐ **For ``document_status`` (G1).** The ids come from a journal on disk, and
    since the write a record may have been marked private, deleted, or the
    backup restored. Each id goes through ``_by_gramps_id``, so a private one
    and a missing one are dropped the SAME way and nothing is counted: the
    caller cannot run the difference backwards to learn a private record exists.

    ⛔ **Same tree only.** Unblessed, closed, or a different path after
    ``normcase(realpath)`` answers ``None``, and the caller reports no ids at
    all. ``ids`` is keyed by kind; a kind not in ``VISIBLE_KINDS`` is dropped.
    """
    if _DBSTATE is None:
        return None
    database = _DBSTATE.db
    if database is None or not database.is_open():
        return None
    outcome = document.blessing_of(database.get_save_path())
    if not outcome.blessed:
        return None

    def same(path: str) -> str:
        return os.path.normcase(os.path.realpath(path))

    if same(str(outcome.message)) != same(str(tree)):
        return None
    shown: dict[str, list[str]] = {}
    for kind, wanted in ids.items():
        if kind not in VISIBLE_KINDS:
            continue
        kept: list[str] = []
        for gramps_id in wanted:
            existed, obj = _by_gramps_id(database, kind, str(gramps_id))
            if existed and obj is not None and str(gramps_id) not in kept:
                kept.append(str(gramps_id))
        shown[kind] = kept
    return shown


@mainthread.on_main_thread
def read_record(gramps_id: str, kind: str = "") -> reads.Record:
    """One record by its Gramps ID: that it exists, what it is, and what it carries.

    ⭐ **Use-derived, and the trigger has two names.** A guessed source ID could
    not be checked at all, because every read needed a text term and
    ``find_source`` matches titles. And removing duplicate residence events
    needed, per event, its citations and who else is on it -- one
    ``list_citations`` call per event, and no read at all for the participants.

    ⛔ **Absent, private and ambiguous are three different answers.** No kind
    holds the ID: ``found`` False. The one kind holding it marks it private:
    refused BY NAME, ruling 1's second enforcement point. Two kinds hold it and
    none was named: refused naming both, because answering with the first one
    looked up describes a record the caller may not have meant.

    ⚠️ **Direct lookups only, and nothing walks the tree.** Every fetch is a
    ``get_*_from_gramps_id``, a ``get_*_from_handle`` or one
    ``find_backlink_handles``; a test gives it a database whose ``iter_*``
    methods raise. A person with fifteen events costs a few hundred keyed
    lookups, which is what R8's accepted risk 4 allows one callback.
    """
    wanted = reads.require_term(gramps_id)
    asked = str(kind or "")
    if asked and asked not in RECORD_KINDS:
        # ⛔ Refused rather than ignored. A misspelt kind silently widened to
        # "every kind" is a different question from the one the caller asked.
        raise reads.UnknownKind(
            f"{asked!r} is not a kind of record this can look up. "
            "Use one of: " + ", ".join(RECORD_KINDS) + ", or leave it empty."
        )
    if _DBSTATE is None:
        return reads.Record()
    database = _DBSTATE.db

    held: list[tuple[str, typing.Any]] = []
    for each in (asked,) if asked else RECORD_KINDS:
        existed, obj = _by_gramps_id(database, each, wanted)
        if existed:
            held.append((each, obj))
    if not held:
        return reads.Record()
    if len(held) > 1:
        raise reads.AmbiguousId(
            f"{wanted} is held by more than one kind of record: "
            + ", ".join(each for each, _ in held)
            + ". Pass kind to say which one you mean."
        )
    found_kind, obj = held[0]
    if obj is None:
        raise reads.TargetIsPrivate(f"{found_kind} {wanted} is marked private in this tree")
    return _record_of(database, found_kind, obj)


def _record_of(database: typing.Any, kind: str, obj: typing.Any) -> reads.Record:
    """The answer for one PUBLIC record. A person, an event and a family carry lists.

    The rest do not."""
    gramps_id = str(obj.get_gramps_id())
    display = _display_of(database, kind, obj)
    if kind == "person":
        return reads.Record(
            found=True,
            kind=kind,
            gramps_id=gramps_id,
            display=display,
            sections=(
                ("names", _names_of(obj)),
                ("events", _person_events_of(database, obj)),
                ("families", _families_of(database, obj)),
                # ⭐ BR-2: the exact forms an edit compares against, in a
                # SEPARATE list, so every existing answer is unchanged.
                ("name_details", _name_details_of(obj)),
            ),
        )
    if kind == "event":
        return reads.Record(
            found=True,
            kind=kind,
            gramps_id=gramps_id,
            display=display,
            detail=_event_detail(database, obj),
            sections=(
                ("participants", _participants_of(database, obj)),
                ("citations", _citations_of(database, obj)),
            ),
        )
    if kind == "family":
        return reads.Record(
            found=True,
            kind=kind,
            gramps_id=gramps_id,
            display=display,
            sections=(
                ("parents", _parents_in(database, obj)),
                ("children", _family_children(database, obj)),
            ),
        )
    if kind == "note":
        # ⭐ The digest a ``prepend`` edit's ``was`` must carry (plan C2, OQ-8).
        # It reveals nothing of the text, and the display is unchanged.
        return reads.Record(
            found=True,
            kind=kind,
            gramps_id=gramps_id,
            display=display,
            detail={"text_sha256": _note_digest(obj)},
        )
    if kind == "citation":
        # ⭐ M9: the citation's media, public reference to public media only.
        return reads.Record(
            found=True,
            kind=kind,
            gramps_id=gramps_id,
            display=display,
            sections=(("media", _citation_media_of(database, obj)),),
        )
    if kind == "media":
        # ⭐ M9: path (a full one as its file name only), type, date, digests,
        # and the records linking it (Y3).
        return reads.Record(
            found=True,
            kind=kind,
            gramps_id=gramps_id,
            display=display,
            detail=_media_detail(obj),
            sections=(("referrers", _media_referrers(database, obj)),),
        )
    if kind == "place":
        # ⭐ Plan M8: the enclosing chain, BESIDE the display, which is unchanged
        # because the approval preview's identity check reads it. A place with no
        # public enclosing place carries nothing, so its answer is today's bytes.
        hierarchy, enclosed_by = _keyed_hierarchy(database, obj)
        return reads.Record(
            found=True,
            kind=kind,
            gramps_id=gramps_id,
            display=display,
            detail={"hierarchy": hierarchy, "enclosed_by": enclosed_by} if hierarchy else {},
        )
    return reads.Record(found=True, kind=kind, gramps_id=gramps_id, display=display)


def _text(value: typing.Any) -> str:
    """A Gramps value as plain text, or ``""`` for none.

    ⛔ **Every structured value is converted HERE, before it is put in an
    answer**, never later: ``EventType``, ``NameType`` and ``EventRoleType`` are
    objects, and ``httpd._respond`` hands the answer straight to ``json.dumps``.
    """
    return "" if value is None else str(value)


def _names_of(person: typing.Any) -> reads.Found:
    """A person's names, primary first and then the alternates, each with its type.

    ⛔ **A private name is dropped and not counted**, through ``reads.bound``.
    The record's own display still shows a private primary name as withheld,
    as ``_display_of`` always has.
    """
    rows = []
    first = True
    for name in [person.get_primary_name(), *person.get_alternate_names()]:
        # ⚠️ Set before the privacy check, so a private primary name does not
        # promote the first alternate to "primary".
        is_primary = first
        first = False
        if _public(name) is None:
            continue
        rows.append(
            (
                False,
                reads.Match(
                    "",
                    _name_shown(name),
                    {"type": _text(name.get_type()), "primary": is_primary},
                ),
            )
        )
    return reads.bound(rows)


def _name_details_of(person: typing.Any) -> reads.Found:
    """Each PUBLIC name's exact given name, surname and type key (plan C2, OQ-8, BR-2).

    ⭐ **What ``propose_edit`` compares against, so an agent can copy it.**
    ``names`` shows ``"surname, given"`` and a localised type, from which an exact
    ``was`` cannot be composed. Same order and same privacy rule as ``names``: a
    private name is left out and not counted, through ``_name_fields``.

    ``surname`` is the single surname (``""`` for none), or every component as
    written when there is more than one, and then ``single_surname`` is false: an
    edit changes only a single surname.
    """
    rows = []
    first = True
    for name in [person.get_primary_name(), *person.get_alternate_names()]:
        is_primary = first
        first = False
        fields = _name_fields(name) if name is not None else None
        if fields is None:
            continue
        given, single, written = fields
        # ⚠️ Keyword arguments rather than a dict literal: ``pii_guard``'s P2
        # density scores JSON-shaped "given"/"surname" pairs.
        detail: dict[str, str | int | bool | reads.Found] = dict(
            given=given,
            surname=_shown_surname(fields),
            single_surname=single is not None,
            type_key=_type_key_of(name),
            primary=is_primary,
        )
        rows.append((False, reads.Match("", _name_shown(name), detail)))
    return reads.bound(rows)


def _place_of(database: typing.Any, event: typing.Any) -> typing.Any:
    """The event's place, or ``None`` when it has none or the place is private."""
    handle = event.get_place_handle()
    if not handle:
        return None
    return _public(database.get_place_from_handle(handle))


def _place_name(place: typing.Any) -> str:
    """A place's name as the event lines show it, or ``""`` for no public place."""
    if place is None:
        return ""
    return str(place.get_name().get_value() or place.get_title() or "")


def _place_label(place: typing.Any) -> str:
    """One step of a ``hierarchy``: the stored name, as ``_display_of`` shows a place.

    ⛔ **Stored text only, joined by a literal ``", "``** -- no ``PlaceType``, no
    ``glocale``, no ``config`` and no ``PlaceDisplay``, whose output follows the
    owner's place-format preferences and the UI language (#294).
    """
    return str(place.get_name().get_value() or place.get_title() or "(unnamed place)")


def _first_ref(place: typing.Any) -> str | None:
    """The handle of a place's FIRST enclosing place, or ``None`` (plan M8, R1-1).

    ⚠️ **Only the first ``PlaceRef``, in list order, ignoring its date.** Gramps'
    own displayer takes the first ref that is undated or whose date matches the
    place's latest name; every ref this project writes is undated. A second ref
    is never a fallback: falling back past a hidden step would show a place the
    first link was not to.

    ⛔ **The reference is gated before its ``.ref`` is read.** In Gramps 6.0.8 a
    ``PlaceRef`` carries no privacy flag, so ``_public`` hands it back unchanged
    today. It is kept because it costs nothing, it keeps *every reference
    dereference is gated* true by construction, and a later Gramps that gives the
    ref a flag ends the chain there with no change here.
    """
    refs = place.get_placeref_list()
    if not refs:
        return None
    ref = refs[0]
    if _public(ref) is None:
        return None
    return str(ref.ref) if ref.ref else None


def _chain_text(
    own: str,
    own_handle: str,
    start: str | None,
    step: typing.Callable[[str], tuple[str, str, str | None] | None],
) -> tuple[str, str]:
    """``(hierarchy, enclosed_by)`` for one place, or ``("", "")`` when nothing encloses it.

    ⭐ **The one routine that builds the text**, for both ``read_record`` and
    ``find_place``. ``step(handle)`` answers ``(name, gramps_id, next handle)`` for
    a PUBLIC place, or ``None`` for one that is absent or private -- and ``None``
    ends the chain. It never skips past a hidden step to a public place above it.

    ⛔ **Bounded twice.** A visited set ends a self-loop or a longer loop at the
    repeat, and ``reads.PLACE_CHAIN_MAX`` caps the names; when another public
    place exists past the cap the text ends with ``, ...``.

    ⛔ **No marker for a private enclosing place** (owner's ruling, 4 Dec 2026): a
    place answer must not say a private place is linked, so a place whose only
    parent is private answers exactly like a flat one.
    """
    names = [own]
    enclosed_by = ""
    visited = {own_handle}
    handle = start
    while handle and handle not in visited:
        found = step(handle)
        if found is None:
            break
        if len(names) >= reads.PLACE_CHAIN_MAX:
            names.append("...")
            break
        visited.add(handle)
        name, gramps_id, handle = found
        if not enclosed_by:
            enclosed_by = gramps_id
        names.append(name)
    if len(names) == 1:
        return "", ""
    return ", ".join(names), enclosed_by


def _keyed_hierarchy(database: typing.Any, place: typing.Any) -> tuple[str, str]:
    """``(hierarchy, enclosed_by)`` for one PUBLIC place, by keyed lookups only.

    Each enclosing place is fetched through ``_public``, its handle from the
    gated ``_first_ref``, so a private one ends the chain silently.

    ⚠️ **A missing place ends the chain too, and it does not return ``None``.**
    Gramps 6.0.8's ``get_place_from_handle`` RAISES ``HandleError`` for a handle
    no longer in the tree. Caught around the fetch alone, as ``_by_gramps_id``
    treats a failed keyed read as absent; the reads after it stay outside the
    ``try``, so nothing else is swallowed. ``find_place`` meets the same handle
    as a miss in its index, so the two paths agree.
    """

    def step(handle: str) -> tuple[str, str, str | None] | None:
        try:
            held = database.get_place_from_handle(handle)
        except Exception:  # Gramps raises HandleError for a handle no longer in the tree
            return None
        above = _public(held)
        if above is None:
            return None
        return _place_label(above), str(above.get_gramps_id()), _first_ref(above)

    return _chain_text(_place_label(place), str(place.get_handle()), _first_ref(place), step)


def _event_detail(database: typing.Any, event: typing.Any) -> dict[str, str | int | bool]:
    """An event's own fields, every one already plain text."""
    place = _place_of(database, event)
    # ⭐ ``date`` and ``description`` through the SAME functions an edit compares
    # against, so what an agent copies from here is what ``was`` is checked by.
    return {
        "type": _text(event.get_type()),
        "date": _event_date(event),
        "description": _event_description(event),
        "place_id": str(place.get_gramps_id()) if place is not None else "",
    }


def _person_events_of(database: typing.Any, person: typing.Any) -> reads.Found:
    """A person's events, each with this person's role, its citations and who is on it.

    ⛔ **The reference, the event and the place are each gated**, as
    ``list_events`` does. ⚠️ **One row per event**: a person pointing at one
    event twice reports the first public reference's role.
    """
    rows = []
    seen = set()
    for ref in person.get_event_ref_list():
        if _public(ref) is None:
            continue
        if ref.ref in seen:
            continue
        event = _public(database.get_event_from_handle(ref.ref))
        if event is None:
            continue
        seen.add(ref.ref)
        rows.append(
            (
                False,
                reads.Match(
                    str(event.get_gramps_id()),
                    _event_display(event, _place_name(_place_of(database, event))),
                    {
                        "role": _text(ref.get_role()),
                        "citations": _citations_of(database, event),
                        "participants": _participants_of(database, event),
                    },
                ),
            )
        )
    return reads.bound(rows)


def _participants_of(database: typing.Any, event: typing.Any) -> reads.Found:
    """The people and families on one event, each with their role.

    ⭐ **Backlinks, not a sweep**: one ``find_backlink_handles`` reads Gramps' own
    reference table, the same call ``find_orphans`` makes.

    ⛔ **Dropped in two cases, and the second is the one a backlink hides.** The
    person or family is private; or the ``EventRef`` joining them to the event
    is private -- the same shape as ``_membership_is_public``, because the
    backlink carries no reference and the private flag lives on the record's own
    side. A record with no public reference to this event has no row.

    ⚠️ **A failing backlink lookup raises rather than answering nobody.** An
    empty list reads as *nobody else is on this event*, which is exactly the
    answer a caller deletes a shared event on.
    """
    rows, _hidden = _participant_rows(database, event)
    return reads.bound(rows)


def _participant_rows(
    database: typing.Any, event: typing.Any
) -> tuple[list[tuple[bool, reads.Match]], bool]:
    """``_participants_of``'s rows, and whether any participant was left out as private.

    ⭐ **The second value is for the owner's dialog only** (plan C2, E10, OQ-11):
    an edited event is shared, and "these are the participants" would be false
    if one were private. It says only THAT one exists, never who: a private
    record, or a public one whose only reference to this event is private,
    are both counted the same way and neither is read past its gate.
    """
    handle = event.get_handle()
    rows: list[tuple[bool, reads.Match]] = []
    hidden = False
    seen = set()
    for class_name, other in database.find_backlink_handles(handle):
        if (class_name, other) in seen:
            continue
        seen.add((class_name, other))
        if class_name == "Person":
            record = _public(database.get_person_from_handle(other))
            what = "person"
        elif class_name == "Family":
            record = _public(database.get_family_from_handle(other))
            what = "family"
        else:
            continue
        if record is None:
            hidden = True
            continue
        role = None
        for ref in record.get_event_ref_list():
            if _public(ref) is None:
                continue
            if ref.ref == handle:
                role = _text(ref.get_role())
                break
        if role is None:
            # ⭐ A backlink with no PUBLIC reference behind it: the reference
            # joining this record to the event is private.
            hidden = True
            continue
        shown = (
            _person_display(record, database)
            if what == "person"
            else _family_display(database, record)
        )
        rows.append(
            (False, reads.Match(str(record.get_gramps_id()), shown, {"kind": what, "role": role}))
        )
    return rows, hidden


# ---------------------------------------------------------------------------
# A family's members (M4) and a person's pedigree (M5). Read-only, keyed lookups.
# ---------------------------------------------------------------------------

_CHILD_REF_NONE = 0
"""``ChildRefType.NONE`` in Gramps 6.0.8 (``gen/lib/childreftype.py``): no relationship.

⚠️ **Compared by its integer value, never by its text.** ``str()`` of a
``ChildRefType`` is the TRANSLATED word, so a text comparison would answer
differently under another locale, and a custom type the owner happened to call
"None" would be emptied too."""


def _relation(value: typing.Any) -> str:
    """A child link's type as plain text, or ``""`` when it has none.

    ⭐ **Build note R2-1.** ``_text`` empties only Python's ``None``; Gramps hands
    back a ``ChildRefType`` object whose ``NONE`` value prints as ``"None"``.
    Both mean *no relationship recorded*, so both answer ``""``.
    """
    if value is None:
        return ""
    if getattr(value, "value", None) == _CHILD_REF_NONE:
        return ""
    return str(value)


def _parents_in(database: typing.Any, family: typing.Any) -> reads.Found:
    """A PUBLIC family's father then mother, each with their role.

    ⛔ A private parent is dropped and not counted. ⚠️ The same person in both
    slots gives two rows, which is what makes that data error inspectable.
    """
    rows = []
    for role, handle in (
        ("father", family.get_father_handle()),
        ("mother", family.get_mother_handle()),
    ):
        if not handle:
            continue
        person = _public(database.get_person_from_handle(handle))
        if person is None:
            continue
        rows.append(
            (
                False,
                reads.Match(
                    str(person.get_gramps_id()),
                    _person_display(person, database),
                    {"role": role},
                ),
            )
        )
    return reads.bound(rows)


def _family_children(database: typing.Any, family: typing.Any) -> reads.Found:
    """A PUBLIC family's children in the family's order, each with both link types.

    ⛔ **A private ``ChildRef`` or a private child is dropped and not counted**,
    the rule ``_family_display`` already applies to its child count. Not
    ``_children_of``, which belongs to the write path.

    ``father_relation`` carries Gramps' ``ChildRef.frel`` and ``mother_relation``
    its ``mrel``.
    """
    rows = []
    for ref in family.get_child_ref_list():
        if _public(ref) is None:
            continue
        child = _public(database.get_person_from_handle(ref.ref))
        if child is None:
            continue
        rows.append(
            (
                False,
                reads.Match(
                    str(child.get_gramps_id()),
                    _person_display(child, database),
                    {
                        "father_relation": _relation(ref.get_father_relation()),
                        "mother_relation": _relation(ref.get_mother_relation()),
                    },
                ),
            )
        )
    return reads.bound(rows)


def _step(budget: list[int]) -> bool:
    """Spend one step of the walk's scan budget (build note R1-3), or report it gone.

    ``budget[0]`` is what is left; it goes negative once a step was refused, which
    is how the walk knows it was cut short rather than merely finished.
    """
    if budget[0] <= 0:
        budget[0] = -1
        return False
    budget[0] -= 1
    return True


def _followed_family(
    database: typing.Any, person: typing.Any, budget: list[int]
) -> tuple[list[tuple[typing.Any, typing.Any]], bool]:
    """Every PUBLIC parent family joined to ``person`` by a PUBLIC ``ChildRef``, in order.

    The first is the family the walk follows (A2); the rest are the person's
    ``other_parent_families``. Returns ``(families, complete)``; ``complete`` is
    False when the scan budget ran out, and then the list is empty, because a
    partial list would name a followed family that is not the first.

    ⛔ **The order comes from ``get_parent_family_handle_list()``**, never
    ``get_main_parents_family_handle()``, which the privacy map does not know.
    Whenever it is visible, the first entry IS Gramps' main parents.

    ⛔ **The membership is gated on the family's side**, as in
    ``_membership_is_public``: the first ``ChildRef`` naming the person decides,
    and a family with no ``ChildRef`` for them is not followed, because there is
    no link to report a type for.

    ⚠️ **Every child of each family is inspected, not only up to the person**,
    so that ``_family_display`` on an ``other_parent_families`` row walks a list
    the budget already paid for.
    """
    handle = person.get_handle()
    tried = set()
    joined = []
    for family_handle in person.get_parent_family_handle_list():
        if not _step(budget):
            return [], False
        if family_handle in tried:
            continue
        tried.add(family_handle)
        family = _public(database.get_family_from_handle(family_handle))
        if family is None:
            continue
        link = None
        decided = False
        for ref in family.get_child_ref_list():
            if not _step(budget):
                return [], False
            if not decided and ref.ref == handle:
                decided = True
                link = _public(ref)
        if link is None:
            continue
        joined.append((family, link))
    return joined, True


def _vital(database: typing.Any, ref: typing.Any) -> tuple[str, str]:
    """``(date, place)`` of the event behind a birth or death reference, or ``""`` each.

    ⛔ **The reference, the event and the place are each gated**, as
    ``_person_display`` gates the birth year: a private one empties its field
    and the row stays.
    """
    if ref is None or _public(ref) is None:
        return "", ""
    event = _public(database.get_event_from_handle(ref.ref))
    if event is None:
        return "", ""
    date = event.get_date_object()
    shown = str(date) if date is not None and not date.is_empty() else ""
    return shown, _place_name(_place_of(database, event))


def _ancestor_fields(
    database: typing.Any, person: typing.Any, budget: list[int]
) -> tuple[dict[str, str | reads.Found], tuple[typing.Any, typing.Any] | None]:
    """One PUBLIC ancestor's own fields, and the ``(family, ChildRef)`` the walk follows.

    ⛔ **Person-derived fields only.** ``relation`` belongs to the LINK from the
    child below, not to the person, so it is never here and never memoized
    (review round 1, finding 1): the same ancestor can be reached through a
    Birth link at one number and an Adopted link at another.
    """
    families, _ = _followed_family(database, person, budget)
    birth_date, birth_place = _vital(database, person.get_birth_ref())
    death_date, death_place = _vital(database, person.get_death_ref())
    others = [
        (
            False,
            reads.Match(
                str(family.get_gramps_id()),
                _family_display(database, family),
                {
                    "father_relation": _relation(link.get_father_relation()),
                    "mother_relation": _relation(link.get_mother_relation()),
                },
            ),
        )
        for family, link in families[1:]
    ]
    fields: dict[str, str | reads.Found] = {
        "birth_date": birth_date,
        "birth_place": birth_place,
        "death_date": death_date,
        "death_place": death_place,
        "parent_family": str(families[0][0].get_gramps_id()) if families else "",
        "other_parent_families": reads.bound(others),
    }
    return fields, (families[0] if families else None)


def _a_public_parent(database: typing.Any, family: typing.Any) -> bool:
    """Whether a followed family has a parent that would have produced a row."""
    for handle in (family.get_father_handle(), family.get_mother_handle()):
        if handle and _public(database.get_person_from_handle(handle)) is not None:
            return True
    return False


def _ancestor_row(
    number: int,
    generation: int,
    known: tuple[str, str, dict[str, str | reads.Found]],
    relation: str,
    repeat_of: int,
) -> reads.Match:
    """One row of a pedigree: the memoized person, plus this appearance's own link."""
    gramps_id, display, fields = known
    detail: dict[str, str | int | bool | reads.Found] = {
        "number": number,
        "generation": generation,
        "relation": relation,
    }
    detail.update(fields)
    detail["repeat_of"] = repeat_of
    return reads.Match(gramps_id, display, detail)


@mainthread.on_main_thread
def ancestors(gramps_id: str, generations: str = "") -> reads.Record:
    """A person's ancestors as one flat list in Ahnentafel order (M5).

    ⭐ **Use-derived.** *Everyone alive in a date range* needed every ancestor,
    and with no read for it the answer came from a months-old export that still
    showed an adoptive line as biological.

    ⛔ **Absent and private are different answers**, as in ``read_record``: no
    such person is ``found`` False; a private one is refused BY NAME.

    ⚠️ **Keyed lookups only**: no ``iter_*`` and no backlinks. At most 63 people,
    and the parent-family scan is bounded by ``reads.ANCESTOR_SCAN_BUDGET``.
    """
    wanted = reads.require_term(gramps_id)
    limit = reads.generations_from(generations)
    if _DBSTATE is None:
        return reads.Record()
    database = _DBSTATE.db
    existed, subject = _by_gramps_id(database, "person", wanted)
    if existed and subject is None:
        raise reads.TargetIsPrivate(f"person {wanted} is marked private in this tree")
    if subject is None:
        return reads.Record()
    return _pedigree(database, subject, limit)


def _pedigree(database: typing.Any, subject: typing.Any, limit: int) -> reads.Record:
    """The breadth-first walk behind ``ancestors``. ``subject`` is PUBLIC.

    **A1:** the father of n is 2n and the mother 2n+1; a number whose parent is
    missing or private has no row and is never reused, and ⛔ **nothing is walked
    through a private person**, because a row at 4 under a gap at 2 would show
    that a hidden person sits at 2.

    **A3:** a person reached again gets a row carrying ``repeat_of`` and that
    appearance's own ``relation``, and their parents are not walked again.
    Breadth first, so the first appearance always has the lowest number; this is
    also what ends a data loop.

    **R1-3:** when the scan budget runs out the walk adds no further rows and the
    answer says ``cut_short``.
    """
    budget = [reads.ANCESTOR_SCAN_BUDGET]
    known: dict[typing.Any, tuple[str, str, dict[str, str | reads.Found]]] = {}
    followed: dict[typing.Any, tuple[typing.Any, typing.Any] | None] = {}
    first: dict[typing.Any, int] = {}
    hidden: set[typing.Any] = set()
    rows: list[reads.Match] = []
    more = False

    start = subject.get_handle()
    fields, link = _ancestor_fields(database, subject, budget)
    known[start] = (str(subject.get_gramps_id()), _person_display(subject, database), fields)
    followed[start] = link
    first[start] = 1
    rows.append(_ancestor_row(1, 0, known[start], "", 0))

    level = [(1, start)]
    generation = 0
    while level and budget[0] >= 0:
        below = []
        for number, handle in level:
            if budget[0] < 0:
                break
            link = followed[handle]
            if link is None:
                continue
            family, ref = link
            if generation >= limit:
                more = more or _a_public_parent(database, family)
                continue
            for slot, parent_handle, relation in (
                (2 * number, family.get_father_handle(), ref.get_father_relation()),
                (2 * number + 1, family.get_mother_handle(), ref.get_mother_relation()),
            ):
                if budget[0] < 0:
                    break
                if not parent_handle or parent_handle in hidden:
                    continue
                if parent_handle in first:
                    rows.append(
                        _ancestor_row(
                            slot,
                            generation + 1,
                            known[parent_handle],
                            _relation(relation),
                            first[parent_handle],
                        )
                    )
                    continue
                parent = _public(database.get_person_from_handle(parent_handle))
                if parent is None:
                    hidden.add(parent_handle)
                    continue
                fields, up = _ancestor_fields(database, parent, budget)
                known[parent_handle] = (
                    str(parent.get_gramps_id()),
                    _person_display(parent, database),
                    fields,
                )
                followed[parent_handle] = up
                first[parent_handle] = slot
                rows.append(
                    _ancestor_row(
                        slot, generation + 1, known[parent_handle], _relation(relation), 0
                    )
                )
                below.append((slot, parent_handle))
        level = below
        generation += 1

    rows.sort(key=lambda match: int(typing.cast(int, match.detail["number"])))
    return reads.Record(
        found=True,
        kind="person",
        gramps_id=str(subject.get_gramps_id()),
        display=_person_display(subject, database),
        detail={
            "generations": limit,
            "more_generations": more,
            "cut_short": budget[0] < 0,
        },
        sections=(("ancestors", reads.bound((False, row) for row in rows)),),
    )
