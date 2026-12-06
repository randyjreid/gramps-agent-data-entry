"""The Gramps half of the document write: the dialog, and the objects.

⚠️ **This file exists here rather than in ``src/`` because it is the only part
that must name Gramps classes.** The host package never imports ``gramps`` or
``gi`` -- that is what lets it run under CI -- so the graph is validated and
rendered there, and the Gramps API calls happen here, exactly the way
``schedule`` and ``dbstate`` are already injected rather than imported.

⚠️ **Everything in this module runs on the GTK main thread.** It is reached from
a ``GLib.idle_add`` callback, never from the HTTP thread.

⭐ **Measured before it was built on** (``spike/dialogprobe.py``, 2026-08-21): a
modal dialog shown from inside an ``idle_add`` callback spins its own nested main
loop, ``dialog.run()`` returns the answer, and a ``DbTxn`` opened afterwards
commits and reads back. The whole design rests on that and it was proved rather
than assumed.

⛔ **Local ids resolve to handles INSIDE the transaction.** Nothing that
constructs a graph has ever seen the tree, so ``p1`` is the only name it can use
for a person it is also citing and marrying.
"""

import os
import traceback

SENTINEL = ".gramps-live-api-copy"
NAME_FILE = "name.txt"

REFUSED_NOT_GIVEN = object()
"""M9: ``write``'s default for ``media_refused``. A caller that passes no list of
refused folders gets every media entry refused (OQ-6: fail closed)."""


def blessing(tree_dir):
    """(blessed, message) for a tree directory. The message names the tree.

    Inlined rather than imported from ``gramps_live_api.core.apply`` for the
    reason the spike inlined it: the plugin must not depend on the package
    resolving on Gramps' ``sys.path`` for a two-line check.
    """
    if not tree_dir:
        return False, "The open database reports no save path."
    if not os.path.exists(os.path.join(tree_dir, NAME_FILE)):
        return False, tree_dir + " is not a Gramps family tree directory."
    if not os.path.exists(os.path.join(tree_dir, SENTINEL)):
        return False, (
            tree_dir
            + " has not been blessed for writing. Create a file named "
            + SENTINEL
            + " inside that directory if this is a copy you are willing to have"
            " written to. Nothing was touched."
        )
    return True, tree_dir


def confirm(uistate, text):
    """Show the preview and return True only for an explicit OK.

    ⭐ **The text is rendered from the stored record**, upstream of here. This
    function is deliberately incapable of showing anything else: it takes the
    finished string and has no access to whatever an agent sent at approval time.
    """
    from gi.repository import Gtk

    parent = getattr(uistate, "window", None)
    dialog = Gtk.Dialog(title="gramps-live-api -- confirm before writing", transient_for=parent)
    dialog.set_modal(True)
    dialog.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Write it", Gtk.ResponseType.OK)
    dialog.set_default_size(780, 640)

    view = Gtk.TextView()
    view.set_editable(False)
    view.set_cursor_visible(False)
    view.set_left_margin(10)
    view.set_right_margin(10)
    view.set_monospace(True)
    # ⛔ WRAP, never scroll sideways. A line running off the right edge behind a
    # horizontal scrollbar is content approved unseen -- the slice-1 elision
    # defect in a new costume. WORD_CHAR also breaks a single unbroken 400
    # character token rather than letting it push the line off the edge.
    view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
    view.get_buffer().set_text(text)

    scroller = Gtk.ScrolledWindow()
    # ⛔ NEVER horizontal. The renderer wraps and so does the view; a horizontal
    # policy of AUTOMATIC would silently re-enable the thing both of them exist
    # to prevent.
    scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scroller.add(view)
    dialog.get_content_area().pack_start(scroller, True, True, 0)
    dialog.show_all()

    answer = dialog.run()
    dialog.destroy()
    return answer == Gtk.ResponseType.OK


def tell(uistate, title, body):
    """Say what happened, or what refused to happen."""
    from gi.repository import Gtk

    parent = getattr(uistate, "window", None)
    dialog = Gtk.MessageDialog(
        transient_for=parent,
        modal=True,
        message_type=Gtk.MessageType.INFO,
        buttons=Gtk.ButtonsType.OK,
        text=title,
    )
    dialog.format_secondary_text(body)
    dialog.run()
    dialog.destroy()


def _gramps_date(text):
    """Gramps' own parser, or nothing.

    ⛔ **Not a date parser.** Gramps ships one. Where it cannot read what the
    document said, the text is kept on the event instead of a date being guessed.
    """
    if not text:
        return None
    try:
        from gramps.gen.datehandler import parser

        parsed = parser.parse(str(text))
        if parsed is not None and not parsed.is_empty():
            return parsed
    except Exception:
        return None
    return None


def _event_type(name):
    """⚠️ ``getattr`` on the attribute NAME, never a pinned integer.

    Gramps' numbering is an implementation detail; the apply tool uses the same
    discipline for ``NoteType``. Anything unrecognised becomes a CUSTOM type
    carrying the document's own word.
    """
    from gramps.gen.lib import EventType

    key = (name or "").strip().upper().replace(" ", "_")
    if key and hasattr(EventType, key):
        value = getattr(EventType, key)
        if isinstance(value, int):
            return EventType(value)
    return EventType((EventType.CUSTOM, (name or "Event").strip()))


def _event_role(name):
    """The role to write. ⛔ **What the dialog showed is what gets written.**

    ⚠️ **This silently fell back to PRIMARY**, and rendering the role in the
    dialog turned that from invisible into a lie: the owner read *as Godparent*
    and an ``EventRef`` with role PRIMARY was written. A preview that does not
    match the write is the defect the preview exists to prevent, and making the
    role visible is what exposed it.

    An unrecognised role now becomes a **CUSTOM** role carrying the document's
    own word -- the same discipline ``_event_type`` uses -- so the string the
    owner approved is the string Gramps stores.
    """
    from gramps.gen.lib import EventRoleType

    wanted = (name or "").strip()
    if not wanted:
        return EventRoleType(EventRoleType.PRIMARY)
    key = wanted.upper().replace(" ", "_")
    if hasattr(EventRoleType, key):
        value = getattr(EventRoleType, key)
        if isinstance(value, int):
            return EventRoleType(value)
    return EventRoleType((EventRoleType.CUSTOM, wanted))


ACCEPTED_NOTE_TYPES = (
    "analysis",
    "citation",
    "general",
    "html_code",
    "link",
    "report_text",
    "research",
    "source_text",
    "todo",
    "transcript",
)
"""⛔ The note types this writer will write. **A MEMBERSHIP TUPLE, not a filter.**

⚠️ **This is a copy of the package's accepted set, and it is a deliberate one.**
This file must not import the package -- doing so would make it host code and
forbid it the database access it exists for -- so the list cannot be shared at
runtime. ⭐ A copy a test binds to its source is not the thing *"no duplicate that
nothing checks"* forbids; an unchecked copy is, and
``tests/unit/test_note_type_on_the_document_route.py`` is the check.

⛔ **A name is accepted only by MEMBERSHIP here**, never by a list of refusals.
The package's validation is the real gate and this is the second line, because
the writer is reachable with a graph the package did not validate.

⚠️ **The refusal-list approach was tried and it does not close.** Three
consecutive review rounds each found a genuine, different hole in it:
``isinstance(value, int)`` for ``_DATAMAP``, which is a list; ``isinstance(name,
str)`` for a type that arrived as a list or a number; ``hasattr`` for a word that
resolves to nothing at all. That is a universally quantified negative over an
unbounded space -- *no attribute reachable by getattr produces an uncontrolled
result* -- and membership in a ten-element set is bounded and closes.

⭐ **The sharpest of the three is the argument against ever going back.**
``NoteType._DEFAULT`` **is an int**, equal to ``GENERAL``, so ``type: "_default"``
passed ``hasattr``, passed ``isinstance(value, int)``, was neither ``CUSTOM`` nor
``UNKNOWN``, and silently wrote a General note: not a crash, a working
undocumented alias. It is refused here by the same check as any other word,
because it is not in the set.
"""

DEFAULT_NOTE_TYPE = "transcript"
"""⛔ What a note with no ``type`` is written as. **What this file always wrote.**

Every note this writer has ever created was a ``TRANSCRIPT``, hardcoded, so the
default is the existing behaviour named rather than a new decision. Every graph
that exists today omits the key and is written exactly as it is written today.
"""


def _note_type_name(spec):
    """The type one note asks for, or a refusal. ⛔ **Absence is the default.**

    ⚠️ **Never falsiness.** ``spec.get("type") or DEFAULT`` reads ``type: []`` and
    ``type: 0`` as *omitted* and silently writes a transcript, which is a chosen
    value becoming a default without anybody being told. Only an absent key
    defaults; a present one that is not an accepted name is refused.

    ⚠️ ``in`` over a TUPLE rather than a set, deliberately: a set membership test
    hashes, and a ``type`` that arrived as a list or a dict would raise
    ``TypeError`` instead of being refused with a message.
    """
    if "type" not in spec:
        return DEFAULT_NOTE_TYPE
    wanted = spec.get("type")
    if wanted not in ACCEPTED_NOTE_TYPES:
        raise ValueError(
            f"a note asks for the note type {wanted!r}, which is not one this tool "
            f"writes. Nothing has been written. The note types it writes are: "
            + ", ".join(ACCEPTED_NOTE_TYPES)
        )
    return wanted


def _resolved_note_type(spec, note_type_class):
    """⚠️ ``getattr`` on the attribute NAME, never a pinned integer.

    Gramps' numbering is an implementation detail this repository has no business
    pinning, and a renumbering would silently file every note under the wrong
    type. Same discipline as ``_event_type`` and the apply shim.

    ⛔ Unlike ``_event_type``, an unrecognised name does NOT become a CUSTOM type
    carrying the document's own word. The recorded cost of that choice is the
    owner's own -- *"An unrecognised type silently creates a new custom type in
    the tree and nothing tells me it's new"* -- and a note's type is a filing
    decision drawn from a list Gramps itself publishes, not an open vocabulary
    read off a document.
    """
    return note_type_class(getattr(note_type_class, _note_type_name(spec).upper()))


def _note_types_or_refuse(graph, note_type_class):
    """⛔ Refuse the WHOLE document before anything is written, or say nothing.

    ⚠️ **The plugin registers against whichever Gramps is running**, deliberately:
    ``gramps_live_api_host.gpr.py`` derives its ``MODULE_VERSION`` rather than
    pinning one, because a pinned literal stops matching the day Gramps updates
    and the plugin silently stops being registered. So there is no version wall,
    and the frozen table this writer's list copies was derived from one Gramps.

    ⛔ **The failure that follows, named exactly.** A later Gramps that renames or
    removes a built-in note type leaves a name the package validates, that the
    membership check above passes, and that ``getattr`` then finds nothing for --
    **after the owner approved the document**, which is the one moment this route
    exists to make safe. The test that watches for that drift is a test: it can be
    skipped, and it does not run on this machine at the moment it writes.

    ⭐ So the vocabulary is checked against the RUNNING class here, before the
    transaction opens, and the whole document is refused with a message naming the
    drift. Costs one pass over ten names per write. The two alternatives were a
    supported-version wall, which contradicts the registration decision above, and
    accepting it, which is a claim about Gramps' future this project cannot check.

    ⚠️ **Scoped to documents that carry notes**, and that is a judgement worth
    stating: a document with no notes needs no note type, so refusing it because a
    type it will never use has gone would refuse a write that would have worked.
    """
    specs = graph.get("notes") or []
    if not specs:
        return
    drifted = [
        name
        for name in ACCEPTED_NOTE_TYPES
        if not isinstance(getattr(note_type_class, name.upper(), None), int)
        or isinstance(getattr(note_type_class, name.upper(), None), bool)
    ]
    if drifted:
        raise ValueError(
            "this Gramps no longer declares the note types this tool was built "
            "against: "
            + ", ".join(drifted)
            + ". Nothing has been written, and the whole document was refused rather "
            "than half of it, because the rest would have gone in before the missing "
            "one was reached."
        )
    # ⛔ Every note, before the first one. The transaction would roll back, but
    # *refuse before any object is created* must not depend on Gramps' abort
    # behaviour being what this project remembers.
    for spec in specs:
        _note_type_name(spec)


ACCEPTED_PLACE_TYPES = (
    "borough",
    "building",
    "city",
    "country",
    "county",
    "department",
    "district",
    "farm",
    "hamlet",
    "locality",
    "municipality",
    "neighborhood",
    "number",
    "parish",
    "province",
    "region",
    "state",
    "street",
    "town",
    "village",
)
"""⛔ The place types this writer will write. **A MEMBERSHIP TUPLE, not a filter.**

A copy of the package's ``ACCEPTED_PLACE_TYPES``, for the reason
``ACCEPTED_NOTE_TYPES`` is one: this file may not import the package. A copy a
test binds to its source is not an unchecked duplicate, and
``tests/unit/test_place_hierarchy.py`` is the check. Membership in a bounded set,
never ``getattr`` plus refusals, for the reasons recorded on the note-type copy.
"""


def _place_type_name(spec):
    """The type one NEW place asks for, ``None`` for none, or a refusal.

    ⚠️ **Absence is the only "none", never falsiness**, as for notes: ``type: []``
    and ``type: 0`` are refused. ``in`` over a TUPLE so an unhashable value is
    refused with a message rather than raising ``TypeError``.
    """
    if "type" not in spec:
        return None
    wanted = spec.get("type")
    if wanted not in ACCEPTED_PLACE_TYPES:
        raise ValueError(
            f"a place asks for the place type {wanted!r}, which is not one this tool "
            f"writes. Nothing has been written. The place types it writes are: "
            + ", ".join(ACCEPTED_PLACE_TYPES)
        )
    return wanted


def _resolved_place_type(spec, place_type_class):
    """⚠️ ``getattr`` on the attribute NAME, never a pinned integer."""
    return place_type_class(getattr(place_type_class, _place_type_name(spec).upper()))


def _place_types_or_refuse(graph, place_type_class):
    """⛔ Refuse the WHOLE document before anything is written, or say nothing.

    The note-type check's twin, for the same failure: a later Gramps renaming a
    built-in place type would leave a name the package validates and ``getattr``
    finds nothing for, **after the owner approved the document**. So the
    vocabulary is checked against the RUNNING class before the transaction opens.

    ⚠️ **Scoped to documents that create a typed place**: a document that types
    no place needs no place type, and refusing it would refuse a write that would
    have worked.
    """
    specs = [
        spec for spec in graph.get("places") or [] if not spec.get("gramps_id") and "type" in spec
    ]
    if not specs:
        return
    drifted = [
        name
        for name in ACCEPTED_PLACE_TYPES
        if not isinstance(getattr(place_type_class, name.upper(), None), int)
        or isinstance(getattr(place_type_class, name.upper(), None), bool)
    ]
    if drifted:
        raise ValueError(
            "this Gramps no longer declares the place types this tool was built "
            "against: "
            + ", ".join(drifted)
            + ". Nothing has been written, and the whole document was refused rather "
            "than half of it."
        )
    for spec in specs:
        _place_type_name(spec)


# ---------------------------------------------------------------------------
# Edits to records already in the tree (plan C2: person names in PR 1, events and notes in PR 2)
# ---------------------------------------------------------------------------

ADD_NAME = "add_alternate_name"
REMOVE_NAME = "remove_alternate_name"
PREPEND = "prepend"
PREPEND_JOIN = "\n\n"
NAME_SCALAR_FIELDS = ("given", "surname")
EVENT_EDIT_FIELDS = ("date", "place", "description")
SCALAR_EDIT_FIELDS = NAME_SCALAR_FIELDS + EVENT_EDIT_FIELDS + (PREPEND,)
EDIT_FIELDS = ("given", "surname", ADD_NAME, REMOVE_NAME) + EVENT_EDIT_FIELDS + (PREPEND,)
"""The fields this writer applies. A copy of the package's ``EDIT_FIELDS`` keys,
bound by ``tests/unit/test_edit_writer.py``; an edit naming anything else is
refused before the transaction."""

ACCEPTED_NAME_TYPES = (
    ("Also Known As", "AKA"),
    ("Birth Name", "BIRTH"),
    ("Married Name", "MARRIED"),
)
"""⛔ The name types this writer will write: ``(key, NameType attribute)``.

A copy of the package's frozen table, for the reason ``ACCEPTED_NOTE_TYPES`` is
one: this file may not import the package. ``tests/unit/test_name_types_table.py``
binds it to the rows. ⭐ The KEY is the wire spelling (``Also Known As``) and the
attribute is what ``getattr`` resolves on Gramps' own class, never an integer."""


class StaleEdit(ValueError):
    """An edit's expectation about the tree no longer holds. Nothing was written."""


SHARE_EVENT = "share_event"
REMOVE_EVENT = "remove_event"
DELETE_EVENT = "delete_event"
REMOVE_CHILD = "remove_child"
CHILD_RELATION = "child_relation"
LINK_FIELDS = (SHARE_EVENT, REMOVE_EVENT, DELETE_EVENT, REMOVE_CHILD, CHILD_RELATION)
"""The link fields this writer applies (plan G4, PR 1 and PR 2). A copy of the
package's ``LINK_FIELDS`` keys, bound by ``tests/unit/test_link_writer.py``."""

REMOVE_CITATION = "remove_citation"
DELETE_CITATION = "delete_citation"
CITATION_FIELDS = (REMOVE_CITATION, DELETE_CITATION)
"""The citation fields this writer applies (plan G4 PR 3). A copy of the package's
``CITATION_FIELDS`` keys, bound by ``tests/unit/test_link_writer.py``.
``LINK_FIELDS`` above is unchanged: its own binding test asserts tuple equality."""

_ALL_LINK_FIELDS = LINK_FIELDS + CITATION_FIELDS
"""The link and citation fields (G4). Its own binding test asserts it is exactly
those two tables; every field the link pass handles is ``_LINK_PASS_FIELDS``."""

ADD_PARENT = "add_parent"
FAMILY_FIELDS = (ADD_PARENT,)
"""The family fields this writer applies (plan M7 PR A). A copy of the package's
``FAMILY_FIELDS`` keys, bound by ``tests/unit/test_link_writer.py``. ``LINK_FIELDS``,
``CITATION_FIELDS`` and ``_ALL_LINK_FIELDS`` above are unchanged: their binding
tests assert tuple equality."""

_LINK_PASS_FIELDS = _ALL_LINK_FIELDS + FAMILY_FIELDS
"""Every field the link pass and its pre-flight handle: the machinery sites' test."""


def _edits_of(graph):
    return list(graph.get("edits") or [])


def _given_of(name):
    """A name's given name, exactly as the tree holds it. The accessor's twin."""
    return str(name.get_first_name() or "")


def _surname_of(name):
    """The single surname, ``""`` for none, ``None`` for more than one. The accessor's twin."""
    surnames = list(name.get_surname_list() or [])
    if not surnames:
        return ""
    if len(surnames) > 1:
        return None
    return str(surnames[0].get_surname() or "")


def _type_key_of(name):
    """The type as the frozen English key, ``""`` for custom or unknown. The accessor's twin."""
    try:
        kind = name.get_type()
        if kind.is_custom():
            return ""
        key = str(kind.xml_str())
    except Exception:
        return ""
    return key if key in [key for key, _attribute in ACCEPTED_NAME_TYPES] else ""


def _state_of(obj):
    """Gramps 6's JSON object form. The accessor's twin of ``json_utils.object_to_dict``."""
    if obj is None or isinstance(obj, (float, int, str)):
        return obj
    if isinstance(obj, (list, tuple)):
        return [_state_of(item) for item in obj]
    return {key: _state_of(value) for key, value in obj.get_object_state().items()}


def _name_digest(name):
    """SHA-256 of one whole ``Name`` in that form, JSON with sorted keys. The accessor's twin."""
    import hashlib
    import json

    text = json.dumps(_state_of(name), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _shown_surname_of(name):
    """The surname ``read_record`` shows. The accessor's ``_shown_surname`` twin.

    The single surname when there is one component (or none), else every
    component as written: prefix, surname, connector, joined by single spaces.
    ⭐ Compared for ALTERNATE names (C2 PR 1, Codex r1); a ``surname`` edit on
    the primary name keeps ``_surname_of``.
    """
    single = _surname_of(name)
    if single is not None:
        return single
    return " ".join(
        piece
        for surname in name.get_surname_list() or []
        for piece in (
            str(getattr(surname, "get_prefix", lambda: "")() or ""),
            str(surname.get_surname() or ""),
            str(getattr(surname, "get_connector", lambda: "")() or ""),
        )
        if piece
    )


def _triple(name):
    """An ALTERNATE name as a removal names it: given, shown surname, type key."""
    return (_given_of(name), _shown_surname_of(name), _type_key_of(name))


def _wanted(edit):
    return (str(edit.get("given")), str(edit.get("surname")), str(edit.get("type")))


def _bound_index(names, edit):
    """The ONE alternate name a removal is bound to, by triple AND digest, or raise."""
    matched = edit.get("matched")
    if not isinstance(matched, str) or not matched:
        raise StaleEdit(
            f"edit {edit.get('id')!r} removes a name but carries no 'matched', so it is "
            "bound to nothing. Nothing was written."
        )
    hits = [
        index
        for index, name in enumerate(names)
        if _triple(name) == _wanted(edit) and _name_digest(name) == matched
    ]
    if len(hits) != 1:
        raise StaleEdit(
            f"edit {edit.get('id')!r} (remove_alternate_name on {edit.get('gramps_id')}): "
            "the name this proposal matched has changed or is gone. Nothing was written."
        )
    return hits[0]


def edit_befores(dbstate, graph):
    """Every edit's before-value, re-checking each ``was``. ⛔ Raises ``StaleEdit``.

    ⭐ Called after the dialog (a second line behind the re-resolve) and again by
    ``write`` before the transaction opens. ⚠️ **Deliberately narrow** (plan C2,
    review r1 finding 2): it re-checks the values the proposal expected, and
    binds each removal to its digest; it does not re-resolve privacy.

    ⚠️ **One exception, by a later ruling: a place edit's DESTINATION.** BR-1
    (the owner's gate on plan round 5) requires the new place's Gramps ID to be
    resolved to a handle, and refused if it cannot be or is private, before the
    transaction. That resolution lives in ``_record_edit_before``. A date edit's
    verdict (fail closed, and "would not change") is re-checked there too.
    """
    database = dbstate.db
    out = []
    for edit in _edits_of(graph):
        local, gramps_id, field = edit.get("id"), str(edit.get("gramps_id")), edit.get("field")
        if field not in EDIT_FIELDS + _LINK_PASS_FIELDS:
            raise StaleEdit(
                f"edit {local!r} names the field {field!r}, which this writer does not apply"
            )
        if field in _LINK_PASS_FIELDS:
            out.append(_link_edit_before(database, edit, _edits_of(graph)))
            continue
        if field in EVENT_EDIT_FIELDS or field == PREPEND:
            out.append(_record_edit_before(database, edit))
            continue
        person = database.get_person_from_gramps_id(gramps_id)
        if person is None:
            raise StaleEdit(
                f"edit {local!r}: {gramps_id} is not in this tree. Nothing was written."
            )
        entry = {"id": local, "gramps_id": gramps_id, "field": field}
        if field in NAME_SCALAR_FIELDS:
            primary = person.get_primary_name()
            current = _given_of(primary) if field == "given" else _surname_of(primary)
            if current is None:
                raise StaleEdit(
                    f"edit {local!r} (surname on {gramps_id}): the primary name now holds "
                    "more than one surname component. Nothing was written."
                )
            if current != edit.get("was"):
                # ⛔ No value, the tree's or the proposal's: this text reaches the
                # ended record and host.log (C2 PR 1, /code-review r1).
                raise StaleEdit(
                    f"edit {local!r} ({field} on {gramps_id}): the tree no longer holds "
                    "the value this edit expects. Nothing was written."
                )
            entry["before"] = current
        elif field == REMOVE_NAME:
            names = list(person.get_alternate_names() or [])
            index = _bound_index(names, edit)
            entry["before"] = {"index": index, "name": _state_of(names[index])}
        else:
            entry["before"] = ""
        out.append(entry)
    return out


# ---------------------------------------------------------------------------
# Events and notes (plan C2, PR 2). The comparators are the accessor's twins,
# bound by ``tests/unit/test_edit_events_notes.py``.
# ---------------------------------------------------------------------------


def _date_of(event):
    """An event's date as ``read_record`` shows it, ``""`` for none. The accessor's twin."""
    date = event.get_date_object()
    return str(date) if date is not None and not date.is_empty() else ""


def _description_of(event):
    """An event's description as ``read_record`` shows it. The accessor's twin."""
    return str(event.get_description() or "")


def _place_id_of(database, event):
    """The Gramps ID of an event's place, ``""`` for none. The accessor's comparator's twin.

    ⚠️ Not gated here: ``_record_edit_before`` refuses a private current place
    first, generically (owner's ruling, 4 Dec 2026).
    """
    handle = event.get_place_handle()
    if not handle:
        return "", ""
    place = database.get_place_from_handle(handle)
    return handle, (str(place.get_gramps_id()) if place is not None else "")


def _place_not_editable(gramps_id):
    """The accessor's ``document.place_not_editable`` twin, bound by test.

    ⛔ No place ID and no mention of privacy: it must not reveal that a private
    place is linked to the event (owner's ruling, 4 Dec 2026).
    """
    return f"place on {gramps_id}: this event's place cannot be edited"


def _current_place_is_private(database, event):
    handle = event.get_place_handle()
    if not handle:
        return False
    place = database.get_place_from_handle(handle)
    return place is not None and bool(place.get_privacy())


def _note_digest(note):
    """SHA-256 hex of a note's whole text. The accessor's ``_note_digest`` twin."""
    import hashlib

    return hashlib.sha256(str(note.get() or "").encode("utf-8")).hexdigest()


def edit_date(text):
    """⛔ The date an EDIT writes, or ``None``: the writer's verdict, failing CLOSED.

    ⭐ **``_gramps_date`` decides** (plan C2, step 2). ⚠️ Measured on Gramps
    6.0.8 (PR 2 probe): its parser does not return nothing for text it cannot
    read, it returns a TEXT-ONLY ``Date`` holding that text, and
    ``_gramps_date`` passes it on because it is not empty. A created event
    tolerates that; an edit may not, because it would replace a real date with
    text that only looks like one. So a text-only verdict is unreadable here.
    """
    parsed = _gramps_date(text)
    if parsed is None:
        return None
    try:
        if parsed.get_modifier() == parsed.MOD_TEXTONLY:
            return None
    except Exception:
        return None
    return parsed


def _record_edit_before(database, edit):
    """One event or note edit's before-value, re-checked. ⛔ Raises ``StaleEdit``.

    Also refuses, still before any transaction: a new date the writer cannot
    read, or one whose stored form is the date already there (plan C2, step 2);
    and a new place that does not resolve to a handle or is private (BR-1).
    ⛔ No value in any message: they reach the ended record and host.log.
    """
    local, gramps_id, field = edit.get("id"), str(edit.get("gramps_id")), edit.get("field")
    entry = {"id": local, "gramps_id": gramps_id, "field": field}
    where = f"edit {local!r} ({field} on {gramps_id})"
    stale = StaleEdit(
        f"{where}: the tree no longer holds the value this edit expects. Nothing was written."
    )
    if field == PREPEND:
        note = database.get_note_from_gramps_id(gramps_id)
        if note is None:
            raise StaleEdit(
                f"edit {local!r}: {gramps_id} is not in this tree. Nothing was written."
            )
        if _note_digest(note) != edit.get("was"):
            raise stale
        entry["before"] = _note_digest(note)
        entry["restore"] = {
            "styledtext": _state_of(note.get_styledtext()),
            "type": _state_of(note.get_type()),
        }
        return entry
    event = database.get_event_from_gramps_id(gramps_id)
    if event is None:
        raise StaleEdit(f"edit {local!r}: {gramps_id} is not in this tree. Nothing was written.")
    if field == "date":
        current = _date_of(event)
        if current != edit.get("was"):
            raise stale
        parsed = edit_date(edit.get("now"))
        if parsed is None:
            raise StaleEdit(
                f"{where}: Gramps cannot read the new date as a date, so it is refused "
                "rather than stored as text. Nothing was written."
            )
        if str(parsed) == current:
            raise StaleEdit(
                f"{where}: Gramps stores the new date in the form the event already "
                "holds, so it would not change. Nothing was written."
            )
        entry["before"] = current
        entry["restore"] = {"date": _state_of(event.get_date_object())}
        return entry
    if field == "place":
        # ⛔ Never applied over a private current place, and refused GENERICALLY
        # (owner's ruling, 4 Dec 2026), before the ``was`` check, so the answer
        # does not differ by what that place is.
        if _current_place_is_private(database, event):
            raise StaleEdit(_place_not_editable(gramps_id) + ". Nothing was written.")
        handle, current = _place_id_of(database, event)
        if current != edit.get("was"):
            raise stale
        destination = database.get_place_from_gramps_id(str(edit.get("now")))
        # ⛔ BR-1: a Gramps ID is never written as a handle. It resolves to a
        # handle here, or the edit is refused before the transaction.
        if destination is None:
            raise StaleEdit(f"{where}: the new place is not in this tree. Nothing was written.")
        if destination.get_privacy():
            raise StaleEdit(
                f"{where}: the new place is marked private, and a private record cannot "
                "be written to. Nothing was written."
            )
        entry["before"] = current
        entry["restore"] = {"handle": handle or "", "gramps_id": current}
        return entry
    current = _description_of(event)
    if current != edit.get("was"):
        raise stale
    entry["before"] = current
    entry["restore"] = {"before": current}
    return entry


def _apply_record_edits(database, trans, edits, styled_text_class):
    """⭐ The event and note edits: each record fetched once, every edit applied, one commit.

    ⛔ **Fixed apply order within one event**: date, place, description. Each
    edit's ``restore`` is read BEFORE it is applied, so undo, in reverse apply
    order, puts back exactly what was there (E5).

    Returns ``(applied, edited events, edited notes)``.
    """
    applied = []
    events = []
    notes = []
    targets = list(
        dict.fromkeys(
            (str(edit.get("gramps_id")), edit.get("field") == PREPEND)
            for edit in edits
            if edit.get("field") in EVENT_EDIT_FIELDS or edit.get("field") == PREPEND
        )
    )
    for gramps_id, is_note in targets:
        # ⛔ **Keyed by (Gramps ID, kind), never by the ID alone** (C2 PR 2,
        # /code-review r1): a person, an event and a note can share a Gramps ID,
        # so a target takes only the edits of its own kind.
        fields = (PREPEND,) if is_note else EVENT_EDIT_FIELDS
        mine = [
            e for e in edits if str(e.get("gramps_id")) == gramps_id and e.get("field") in fields
        ]
        if is_note:
            for edit in (e for e in mine if e.get("field") == PREPEND):
                checked = _record_edit_before(database, edit)
                note = database.get_note_from_gramps_id(gramps_id)
                # ⚠️ ``StyledText.__add__`` shifts the RIGHT operand's tags IN
                # PLACE (PR 2 probe), so the restore payload above was read first.
                composed = styled_text_class(str(edit.get("now")) + PREPEND_JOIN) + (
                    note.get_styledtext()
                )
                note.set_styledtext(composed)
                database.commit_note(note, trans)
                applied.append(
                    {
                        "id": edit.get("id"),
                        "gramps_id": gramps_id,
                        "field": PREPEND,
                        "before": checked["before"],
                        "after": _note_digest(note),
                        "restore": checked["restore"],
                    }
                )
            notes.append(gramps_id)
            continue
        event = database.get_event_from_gramps_id(gramps_id)
        for field in EVENT_EDIT_FIELDS:
            for edit in (e for e in mine if e.get("field") == field):
                checked = _record_edit_before(database, edit)
                now = str(edit.get("now"))
                if field == "date":
                    parsed = edit_date(now)
                    event.set_date_object(parsed)
                    after = str(parsed)
                elif field == "place":
                    destination = database.get_place_from_gramps_id(now)
                    event.set_place_handle(destination.get_handle())
                    after = now
                else:
                    event.set_description(now)
                    after = now
                applied.append(
                    {
                        "id": edit.get("id"),
                        "gramps_id": gramps_id,
                        "field": field,
                        "before": checked["before"],
                        "after": after,
                        "restore": checked["restore"],
                    }
                )
        database.commit_event(event, trans)
        events.append(gramps_id)
    return applied, events, notes


# ---------------------------------------------------------------------------
# Link edits (plan G4, PR 1): share an event, remove a person's reference to
# one, delete an event nothing refers to. ⛔ Every precondition is re-checked
# here, BEFORE the transaction, and every message is value-free: it reaches
# the ended record and host.log.
# ---------------------------------------------------------------------------


def _digest(obj):
    """SHA-256 of any Gramps object in its JSON object form, sorted keys. The accessor's twin."""
    import hashlib
    import json

    text = json.dumps(_state_of(obj), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _slot_index(person, slot):
    """``birth_ref_index`` or ``death_ref_index``: an attribute in Gramps 6.0.8, no getter."""
    value = getattr(person, slot + "_ref_index", -1)
    return value if isinstance(value, int) and not isinstance(value, bool) else -1


def _still_in_use(gramps_id):
    """The accessor's ``_still_in_use`` twin, bound by test. ⛔ Names no referrer (OQ-5)."""
    return f"delete_event on {gramps_id}: this event is still in use and cannot be deleted"


def _references_left(database, event_handle, event_gramps_id, edits):
    """How many references to an event remain after this graph's removals. ⛔ Ungated.

    ⭐ **Every Family backlink, and every ``EventRef`` to the event on every
    Person backlink, private ones included**, less one for each person this
    graph removes from it (plan G4, r1 finding 1). The writer reads the tree
    whole, so nothing here is rendered: the only thing that leaves is a count.
    """
    removed = {
        str(edit.get("gramps_id"))
        for edit in edits
        if edit.get("field") == REMOVE_EVENT and str(edit.get("event")) == event_gramps_id
    }
    left = 0
    seen = set()
    for class_name, other in database.find_backlink_handles(event_handle):
        if (class_name, other) in seen:
            continue
        seen.add((class_name, other))
        if class_name == "Family":
            left += 1
        elif class_name == "Person":
            person = database.get_person_from_handle(other)
            held = sum(1 for ref in person.get_event_ref_list() if ref.ref == event_handle)
            if str(person.get_gramps_id()) in removed:
                held -= 1
            left += max(held, 0)
        else:
            # ⛔ Any other backlink remains (G4 PR 1, /code-review r1): a Note
            # whose text links to the event is one, measured on Gramps 6.0.8.
            left += 1
    return left


def _bound_ref_index(refs, event_handle, edit, where):
    """The ONE reference a removal is bound to, by event AND digest, or raise."""
    matched = edit.get("matched")
    if not isinstance(matched, str) or not matched:
        raise StaleEdit(
            f"{where}: it carries no 'matched', so it is bound to nothing. Nothing was written."
        )
    hits = [
        index
        for index, ref in enumerate(refs)
        if ref.ref == event_handle and _digest(ref) == matched
    ]
    if len(hits) != 1:
        raise StaleEdit(
            f"{where}: the event reference this proposal matched has changed or is gone. "
            "Nothing was written."
        )
    return hits[0]


def _link_edit_before(database, edit, edits):
    """One link edit's before-value, every precondition re-checked. ⛔ Raises ``StaleEdit``.

    * ``share_event``: the person and event are there, and the person holds no
      PUBLIC reference to the event (a private one is the accepted OQ-8 case);
    * ``remove_event``: the bound digest matches exactly one reference;
    * ``delete_event``: no reference remains, net of this graph's removals,
      recounted from the tree (always the generic refusal), and the event's
      digest is the one bound.

    The child, citation and family edits (G4 PR 2, PR 3, M7 PR A) are handed
    to their own functions, first.
    """
    local, gramps_id, field = edit.get("id"), str(edit.get("gramps_id")), edit.get("field")
    where = f"edit {local!r} ({field} on {gramps_id})"
    entry = {"id": local, "gramps_id": gramps_id, "field": field}
    if field in (REMOVE_CHILD, CHILD_RELATION):
        return _child_edit_before(database, edit, entry, where)
    if field in CITATION_FIELDS:
        return _citation_edit_before(database, edit, edits, entry, where)
    if field in FAMILY_FIELDS:
        return _family_edit_before(database, edit, entry, where)
    if field == DELETE_EVENT:
        event = database.get_event_from_gramps_id(gramps_id)
        if event is None:
            raise StaleEdit(
                f"edit {local!r}: {gramps_id} is not in this tree. Nothing was written."
            )
        matched = edit.get("matched")
        if not isinstance(matched, str) or not matched:
            raise StaleEdit(
                f"{where}: it carries no 'matched', so it is bound to nothing. Nothing was written."
            )
        if _references_left(database, event.get_handle(), gramps_id, edits) > 0:
            raise StaleEdit(_still_in_use(gramps_id) + ". Nothing was written.")
        if _digest(event) != matched:
            raise StaleEdit(
                f"{where}: the event this proposal matched has changed. Nothing was written."
            )
        entry["before"] = {"event": _state_of(event)}
        return entry
    person = database.get_person_from_gramps_id(gramps_id)
    if person is None:
        raise StaleEdit(f"edit {local!r}: {gramps_id} is not in this tree. Nothing was written.")
    event = database.get_event_from_gramps_id(str(edit.get("event")))
    if event is None:
        raise StaleEdit(f"{where}: the event it names is not in this tree. Nothing was written.")
    handle = event.get_handle()
    refs = list(person.get_event_ref_list())
    if field == SHARE_EVENT:
        if any(ref.ref == handle and not ref.get_privacy() for ref in refs):
            raise StaleEdit(f"{where}: this person is already on that event. Nothing was written.")
        entry["before"] = ""
        return entry
    index = _bound_ref_index(refs, handle, edit, where)
    entry["before"] = {
        "index": index,
        "ref": _state_of(refs[index]),
        "birth_ref_index": _slot_index(person, "birth"),
        "death_ref_index": _slot_index(person, "death"),
    }
    return entry


# ---------------------------------------------------------------------------
# Citation edits (plan G4 PR 3): take a citation off a record's OWN list, and
# delete a citation nothing cites. ⛔ Every message is value-free, as above.
# ---------------------------------------------------------------------------

_CITING_CLASSES = {"Person": "person", "Event": "event", "Family": "family", "Place": "place"}
"""The accessor's ``_CITING_CLASSES`` twin: the backlink classes counted part by part."""

_HOLDER_BY_GRAMPS_ID = {
    "person": "get_person_from_gramps_id",
    "event": "get_event_from_gramps_id",
    "family": "get_family_from_gramps_id",
    "place": "get_place_from_gramps_id",
}

_HOLDER_BY_HANDLE = {
    "person": "get_person_from_handle",
    "event": "get_event_from_handle",
    "family": "get_family_from_handle",
    "place": "get_place_from_handle",
}

_HOLDER_COMMIT = {
    "person": "commit_person",
    "event": "commit_event",
    "family": "commit_family",
    "place": "commit_place",
}

_EDITED_KIND = {"person": "people", "event": "events", "family": "families", "place": "places"}
"""A holder's kind, to the ``edited`` key the result reports it under."""


def _citation_still_in_use(gramps_id):
    """The accessor's ``_citation_still_in_use`` twin, bound by test. ⛔ Names no holder."""
    return f"delete_citation on {gramps_id}: this citation is still in use and cannot be deleted"


def _citations_in_parts(obj, handle):
    """How often ``handle`` is in ``obj``'s parts, every level, private ones included.

    ⛔ Walks ``get_citation_child_list`` itself, never ``get_all_citation_lists``,
    which mutates the record's own list (measured, PR 3 probe).
    """
    held = 0
    for part in obj.get_citation_child_list() or []:
        held += sum(1 for cited in part.get_citation_list() or [] if cited == handle)
        held += _citations_in_parts(part, handle)
    return held


def _citation_references_left(database, citation_handle, citation_gramps_id, edits):
    """How many references to a citation remain after this graph's removals. ⛔ Ungated.

    ⭐ For each Person, Event, Family or Place backlink: its own list plus every
    part, recursively, private ones included, less one for this graph's
    ``remove_citation`` from that record when its own list holds the citation.
    Any other backlink (Media, Source, Citation, Repository, Note) counts one.
    The only thing that leaves is a count.
    """
    removed = {
        (str(edit.get("from_kind")), str(edit.get("from")))
        for edit in edits
        if edit.get("field") == REMOVE_CITATION and str(edit.get("gramps_id")) == citation_gramps_id
    }
    left = 0
    seen = set()
    for class_name, other in database.find_backlink_handles(citation_handle):
        if (class_name, other) in seen:
            continue
        seen.add((class_name, other))
        kind = _CITING_CLASSES.get(class_name)
        if kind is None:
            left += 1
            continue
        record = getattr(database, _HOLDER_BY_HANDLE[kind])(other)
        own = sum(1 for cited in record.get_citation_list() or [] if cited == citation_handle)
        if own and (kind, str(record.get_gramps_id())) in removed:
            own -= 1
        left += own + _citations_in_parts(record, citation_handle)
    return left


def _citation_edit_before(database, edit, edits, entry, where):
    """One citation edit's before-value, every precondition re-checked. ⛔ Raises ``StaleEdit``.

    * ``remove_citation``: the citation and the holder (by ``from_kind`` and
      ``from``) are there, the citation's digest is the one bound, and the
      holder's OWN list holds it exactly once;
    * ``delete_citation``: no reference remains, net of this graph's removals,
      recounted from the tree (always the generic refusal), and the digest is
      the one bound.
    """
    gramps_id, field = entry["gramps_id"], entry["field"]
    citation = database.get_citation_from_gramps_id(gramps_id)
    if citation is None:
        raise StaleEdit(
            f"edit {entry['id']!r}: {gramps_id} is not in this tree. Nothing was written."
        )
    matched = edit.get("matched")
    if not isinstance(matched, str) or not matched:
        raise StaleEdit(
            f"{where}: it carries no 'matched', so it is bound to nothing. Nothing was written."
        )
    handle = citation.get_handle()
    if field == DELETE_CITATION:
        if _citation_references_left(database, handle, gramps_id, edits) > 0:
            raise StaleEdit(_citation_still_in_use(gramps_id) + ". Nothing was written.")
        if _digest(citation) != matched:
            raise StaleEdit(
                f"{where}: the citation this proposal matched has changed. Nothing was written."
            )
        entry["before"] = {"citation": _state_of(citation)}
        return entry
    kind, from_id = str(edit.get("from_kind")), str(edit.get("from"))
    getter = _HOLDER_BY_GRAMPS_ID.get(kind)
    holder = getattr(database, getter)(from_id) if getter else None
    if holder is None:
        raise StaleEdit(f"{where}: the record it names is not in this tree. Nothing was written.")
    index = _bound_citation_index(holder, handle, citation, matched, where)
    entry["before"] = {"kind": kind, "from": from_id, "index": index, "citation": handle}
    return entry


def _bound_citation_index(holder, handle, citation, matched, where):
    """The ONE own-list position a removal is bound to, or raise ``StaleEdit``."""
    positions = [
        index for index, cited in enumerate(holder.get_citation_list() or []) if cited == handle
    ]
    if len(positions) != 1 or _digest(citation) != matched:
        raise StaleEdit(
            f"{where}: the citation this proposal matched, or its one reference on that "
            "record, has changed or is gone. Nothing was written."
        )
    return positions[0]


def _apply_citation_removals(database, trans, links):
    """The ``remove_citation`` step of the link pass (PR 3). Each holder committed once.

    Per holder (first appearance), every removal from it is re-bound, then popped
    by its recorded index in DESCENDING order, so an earlier pop never moves a
    later one; ``set_citation_list`` and one ``commit_*``. Never
    ``remove_citation_references``, which recurses into the record's parts and
    removes only the first of two own occurrences (PR 3 probe).

    Returns ``(applied, edited ids by result key)``.
    """
    applied = []
    edited = {}
    removals = [edit for edit in links if edit.get("field") == REMOVE_CITATION]
    holders = dict.fromkeys(
        (str(edit.get("from_kind")), str(edit.get("from"))) for edit in removals
    )
    for kind, from_id in holders:
        holder = getattr(database, _HOLDER_BY_GRAMPS_ID[kind])(from_id)
        mine = []
        for edit in removals:
            if (str(edit.get("from_kind")), str(edit.get("from"))) != (kind, from_id):
                continue
            citation_id = str(edit.get("gramps_id"))
            citation = database.get_citation_from_gramps_id(citation_id)
            where = f"edit {edit.get('id')!r} (remove_citation on {citation_id})"
            index = _bound_citation_index(
                holder, citation.get_handle(), citation, edit.get("matched"), where
            )
            mine.append((index, edit, citation_id, citation.get_handle()))
        cited = list(holder.get_citation_list())
        for index, edit, citation_id, handle in sorted(
            mine, key=lambda item: item[0], reverse=True
        ):
            cited.pop(index)
            applied.append(
                {
                    "id": edit.get("id"),
                    "gramps_id": citation_id,
                    "field": REMOVE_CITATION,
                    "before": f"{kind} {from_id}",
                    "after": "",
                    "restore": {
                        "kind": kind,
                        "from": from_id,
                        "index": index,
                        "citation": handle,
                        "citation_id": citation_id,
                    },
                }
            )
        holder.set_citation_list(cited)
        getattr(database, _HOLDER_COMMIT[kind])(holder, trans)
        edited.setdefault(_EDITED_KIND[kind], []).append(from_id)
    return applied, edited


def _apply_citation_deletes(database, trans, links):
    """The ``delete_citation`` step (PR 3), after every removal and every event delete."""
    applied = []
    deleted = []
    for edit in (e for e in links if e.get("field") == DELETE_CITATION):
        gramps_id = str(edit.get("gramps_id"))
        citation = database.get_citation_from_gramps_id(gramps_id)
        state = _state_of(citation)
        database.remove_citation(citation.get_handle(), trans)
        applied.append(
            {
                "id": edit.get("id"),
                "gramps_id": gramps_id,
                "field": DELETE_CITATION,
                "before": gramps_id,
                "after": "",
                "restore": {"citation": state},
            }
        )
        deleted.append(gramps_id)
    return applied, deleted


def _citation_nodes_not_contradicted_or_refuse(graph, edits):
    """⛔ ``parse``'s ``_check_citation_edits`` node rules, the writer's line. Before ``DbTxn``.

    A ``citations`` node naming a citation this graph deletes (the citations pass
    would attach a citation already gone: PR 1's events-node precedent), or
    attaching citation X to a record this graph removes X from. Keyed the way
    ``_existing`` looks nodes up, ``str(gramps_id)`` when truthy, and refused
    again here because the writer is reachable with a graph the package did not
    validate.
    """
    deleted = {
        str(edit.get("gramps_id")): edit.get("id")
        for edit in edits
        if edit.get("field") == DELETE_CITATION
    }
    removed = {
        (str(edit.get("gramps_id")), str(edit.get("from_kind")), str(edit.get("from"))): edit.get(
            "id"
        )
        for edit in edits
        if edit.get("field") == REMOVE_CITATION
    }
    if not deleted and not removed:
        return
    record_of = {}
    for group, kind in (
        ("people", "person"),
        ("events", "event"),
        ("families", "family"),
        ("places", "place"),
    ):
        for spec in graph.get(group) or []:
            if spec.get("gramps_id"):
                record_of[str(spec.get("id"))] = (kind, str(spec.get("gramps_id")))
    for spec in graph.get("citations") or []:
        named = spec.get("gramps_id")
        if not named:
            continue
        if str(named) in deleted:
            raise ValueError(
                f"citation {spec.get('id')!r} names {named}, which the edit "
                f"{deleted[str(named)]!r} deletes. Nothing has been written."
            )
        for target in spec.get("attach_to") or []:
            record = record_of.get(str(target))
            if record is None:
                continue
            local = removed.get((str(named),) + record)
            if local is not None:
                raise ValueError(
                    f"citation {spec.get('id')!r} attaches {named} to {record[1]}, which the "
                    f"edit {local!r} removes it from. Nothing has been written."
                )


# ---------------------------------------------------------------------------
# Family edits (plan M7 PR A): add an existing person as a family's missing
# father or mother. ⛔ Every message is value-free, as above.
# ---------------------------------------------------------------------------


def _bound_empty_side(family, person, edit, where):
    """The side an ``add_parent`` fills, re-checked against its binding, or raise ``StaleEdit``.

    ⛔ **The whole family is bound** (its digest is ``matched``), and on top of it
    the side must be empty, the person on neither side nor a child (any link,
    private ones included, read for its target handle only), and the person's
    own family list must not hold the family. The person's list is NOT bound:
    the writer appends, so a reorder of their other families changes nothing
    the edit claims (plan M7 item 3). One value-free text for every failure.
    """
    matched = edit.get("matched")
    if not isinstance(matched, str) or not matched:
        raise StaleEdit(
            f"{where}: it carries no 'matched', so it is bound to nothing. Nothing was written."
        )
    side = edit.get("side")
    if side not in ("father", "mother"):
        raise StaleEdit(f"{where}: it names no side this writer sets. Nothing was written.")
    handle = person.get_handle()
    father, mother = family.get_father_handle(), family.get_mother_handle()
    held = father if side == "father" else mother
    if (
        _digest(family) != matched
        or held
        or handle in (father, mother)
        or any(ref.ref == handle for ref in family.get_child_ref_list())
        or family.get_handle() in (person.get_family_handle_list() or [])
    ):
        raise StaleEdit(
            f"{where}: the family this proposal matched has changed, or the person is "
            "already in it. Nothing was written."
        )
    return side


def _family_edit_before(database, edit, entry, where):
    """``add_parent``'s before-value, every precondition re-checked. ⛔ Raises ``StaleEdit``.

    The family and the person are there, and ``_bound_empty_side`` holds. The
    before-value is the empty side: what is recorded about the person's list is
    the index the write appends at, in the ``restore`` payload.
    """
    gramps_id = entry["gramps_id"]
    family = database.get_family_from_gramps_id(gramps_id)
    if family is None:
        raise StaleEdit(
            f"edit {entry['id']!r}: {gramps_id} is not in this tree. Nothing was written."
        )
    person = database.get_person_from_gramps_id(str(edit.get("person")))
    if person is None:
        raise StaleEdit(f"{where}: the person it names is not in this tree. Nothing was written.")
    side = _bound_empty_side(family, person, edit, where)
    entry["before"] = {"side": side, "held": None, "person": str(edit.get("person"))}
    return entry


def _apply_family_edits(database, trans, edits):
    """The family step of the link pass (M7 PR A), after the citation removals, before deletes.

    ⛔ **The family and the person change together or not at all** (the G4
    ledger): per ``add_parent``, in graph order, the family is fetched, the
    binding re-checked INSIDE the transaction (an earlier pass that changed this
    family fails it, and the raise aborts the whole write), the side set with
    ``set_<side>_handle``, then the family appended to the person's own family
    list with ``add_family_handle`` (it appends: measured, step 0), and each is
    committed once. ``parse`` allows one family edit per family; a person named
    by two edits is fetched again, and the later fetch reads what the earlier
    commit wrote.

    The ``restore`` payload is ``{"family", "side", "person", "index"}``: to
    undo, clear the side and pop ``index`` from the person's family list.

    Returns ``(applied, edited families, edited people)``.
    """
    applied = []
    families = []
    people = []
    for edit in (e for e in edits if e.get("field") == ADD_PARENT):
        family_id, person_id = str(edit.get("gramps_id")), str(edit.get("person"))
        where = f"edit {edit.get('id')!r} (add_parent on {family_id})"
        family = database.get_family_from_gramps_id(family_id)
        person = database.get_person_from_gramps_id(person_id)
        side = _bound_empty_side(family, person, edit, where)
        if side == "father":
            family.set_father_handle(person.get_handle())
        else:
            family.set_mother_handle(person.get_handle())
        person.add_family_handle(family.get_handle())
        held = list(person.get_family_handle_list())
        if held.count(family.get_handle()) != 1 or held[-1] != family.get_handle():
            # ⛔ Inside the transaction, so this aborts it whole.
            raise StaleEdit(f"{where}: Gramps did not append the family. Nothing was written.")
        index = len(held) - 1
        database.commit_family(family, trans)
        database.commit_person(person, trans)
        applied.append(
            {
                "id": edit.get("id"),
                "gramps_id": family_id,
                "field": ADD_PARENT,
                "before": "",
                "after": f"{side} {person_id}",
                "restore": {"family": family_id, "side": side, "person": person_id, "index": index},
            }
        )
        families.append(family_id)
        people.append(person_id)
    return applied, families, people


def _family_edit_with_families_node(edit_id, node_id):
    """``document.family_edit_with_families_node``'s twin, bound by test."""
    return (
        f"the family edit {edit_id!r} cannot share a proposal with a families node "
        f"({node_id!r}); propose them separately"
    )


def _family_edits_without_families_or_refuse(graph, edits):
    """⛔ ``parse``'s ``_check_family_edits``, the writer's line. Before ``DbTxn``.

    Y4 (plan M7, OQ-9): a graph with a family edit may hold no ``families``
    node, new or existing, because the families pass runs before the link pass
    and the pre-flight bound the family as it was before the transaction. And
    one family edit per family (``str(gramps_id)``, ``_existing``'s key), because
    two would both pass the pre-flight against the same empty side. Refused again
    here because the writer is reachable with a graph the package did not
    validate (the delete-attachment precedent above).
    """
    family_edits = [edit for edit in edits if edit.get("field") in FAMILY_FIELDS]
    if not family_edits:
        return
    seen = {}
    for edit in family_edits:
        family = str(edit.get("gramps_id"))
        if family in seen:
            raise ValueError(
                f"the edits {seen[family]!r} and {edit.get('id')!r} both change the family "
                f"{family}. Nothing has been written."
            )
        seen[family] = edit.get("id")
    for spec in graph.get("families") or []:
        raise ValueError(
            _family_edit_with_families_node(str(family_edits[0].get("id")), str(spec.get("id")))
            + ". Nothing has been written."
        )


# ---------------------------------------------------------------------------
# Child links (plan G4, PR 2): remove a child from a family, change one side of
# a child's relationship type. ⛔ Every message is value-free, as above.
# ---------------------------------------------------------------------------

CHILD_REF_TYPES = (
    ("NONE", 0, "None"),
    ("BIRTH", 1, "Birth"),
    ("ADOPTED", 2, "Adopted"),
    ("STEPCHILD", 3, "Stepchild"),
    ("SPONSORED", 4, "Sponsored"),
    ("FOSTER", 5, "Foster"),
    ("UNKNOWN", 6, "Unknown"),
    ("CUSTOM", 7, "Custom"),
)
CHILD_REF_ALIASES = (("_CUSTOM", 7), ("_DEFAULT", 1))
"""A copy of the package's frozen ``_child_ref_types`` table, bound by
``tests/unit/test_child_ref_types_table.py``, because this file may not import the
package. The running ``ChildRefType`` is checked against it before the
transaction of any graph with a ``child_relation``."""


def _child_relation_attributes():
    """Key (``""`` for NONE) to ``(attribute, value)``, Custom excluded: ``document``'s twin."""
    custom = dict(CHILD_REF_ALIASES)["_CUSTOM"]
    return {
        ("" if attribute == "NONE" else name): (attribute, value)
        for attribute, value, name in CHILD_REF_TYPES
        if value != custom
    }


def _relation_key(relation):
    """A ``ChildRefType``'s key by its VALUE, or ``None`` (custom first, then unknown values)."""
    try:
        if relation.is_custom():
            return None
        value = relation.value
    except Exception:
        return None
    for key, (_attribute, held) in _child_relation_attributes().items():
        if held == value and not isinstance(value, bool):
            return key
    return None


def _bound_child_index(refs, child_handle, edit, where):
    """The ONE ``ChildRef`` an M6 edit is bound to, by child AND digest, public, or raise.

    ⚠️ **The privacy re-check is a deliberate, bounded exception** to "edit_befores
    does not re-resolve privacy" (plan G4, r1 finding 2): only the one bound
    ``ChildRef`` of ``remove_child`` and ``child_relation``.
    """
    matched = edit.get("matched")
    if not isinstance(matched, str) or not matched:
        raise StaleEdit(
            f"{where}: it carries no 'matched', so it is bound to nothing. Nothing was written."
        )
    hits = [
        index
        for index, ref in enumerate(refs)
        if ref.ref == child_handle and _digest(ref) == matched
    ]
    if len(hits) != 1 or refs[hits[0]].get_privacy():
        raise StaleEdit(
            f"{where}: the child link this proposal matched has changed or is gone. "
            "Nothing was written."
        )
    # ⛔ **Exactly one link to the child, any privacy** (/code-review r1, finding A):
    # a second one -- private, or public with a different type -- would be left
    # behind by a removal while the child stops listing the family, and Gramps'
    # Check and Repair keeps only the FIRST of two. The accessor refuses the same
    # case; this message names nothing of the other link.
    if sum(1 for ref in refs if ref.ref == child_handle) != 1:
        raise StaleEdit(
            f"{where}: the link to this child cannot be changed by this tool. Nothing was written."
        )
    return hits[0]


def _family_position(child, family_handle, where):
    """The family's ONE position in the child's parent-family list, or raise."""
    positions = [
        at
        for at, held in enumerate(child.get_parent_family_handle_list() or [])
        if held == family_handle
    ]
    if len(positions) != 1:
        raise StaleEdit(
            f"{where}: the child no longer lists this family once among its parent families. "
            "Nothing was written."
        )
    return positions[0]


def _child_edit_before(database, edit, entry, where):
    """``remove_child`` / ``child_relation``'s before-value, every precondition re-checked."""
    gramps_id = entry["gramps_id"]
    family = database.get_family_from_gramps_id(gramps_id)
    if family is None:
        raise StaleEdit(
            f"edit {entry['id']!r}: {gramps_id} is not in this tree. Nothing was written."
        )
    child = database.get_person_from_gramps_id(str(edit.get("child")))
    if child is None:
        raise StaleEdit(f"{where}: the child it names is not in this tree. Nothing was written.")
    refs = list(family.get_child_ref_list())
    index = _bound_child_index(refs, child.get_handle(), edit, where)
    if entry["field"] == CHILD_RELATION:
        side = edit.get("side")
        keys = _child_relation_attributes()
        if side not in ("father", "mother") or edit.get("now") not in keys:
            raise StaleEdit(
                f"{where}: it names no side or type this writer sets. Nothing was written."
            )
        ref = refs[index]
        relation = ref.get_father_relation() if side == "father" else ref.get_mother_relation()
        if _relation_key(relation) != edit.get("was"):
            raise StaleEdit(
                f"{where}: the tree no longer holds the relation this edit expects. "
                "Nothing was written."
            )
        entry["before"] = {"index": index, "side": side, "relation": _state_of(relation)}
        return entry
    entry["before"] = {
        "index": index,
        "ref": _state_of(refs[index]),
        "family_index": _family_position(child, family.get_handle(), where),
    }
    return entry


def _child_ref_types_or_refuse(graph, child_ref_type_class):
    """⛔ The slot-name check's twin for child link types (G4-8). Before ``DbTxn``.

    Scoped to a graph with a ``child_relation``: the writer sets a side through
    ``getattr(ChildRefType, attribute)`` from the frozen copy, and compares the
    current side by value through it. So the RUNNING class's upper-case integer
    names (aliases included) must be exactly the frozen ones, and each built-in
    value must still carry its untranslated name.
    """
    if not any(edit.get("field") == CHILD_RELATION for edit in _edits_of(graph)):
        return
    custom = dict(CHILD_REF_ALIASES)["_CUSTOM"]
    try:
        running = set()
        for name in dir(child_ref_type_class):
            value = getattr(child_ref_type_class, name, None)
            if name != name.upper() or isinstance(value, bool) or not isinstance(value, int):
                continue
            running.add((name, value))
        frozen = {(attribute, value) for attribute, value, _name in CHILD_REF_TYPES}
        frozen |= set(CHILD_REF_ALIASES)
        same = running == frozen and all(
            child_ref_type_class(value).xml_str() == name
            for _attribute, value, name in CHILD_REF_TYPES
            if value != custom
        )
    except Exception:
        same = False
    if not same:
        raise ValueError(
            "this Gramps no longer declares the child relationship types the way this tool "
            "was built against. Nothing has been written, and the whole document was refused."
        )


def _apply_child_edits(database, trans, links):
    """⭐ The M6 part of the link pass (plan G4 PR 2): per family, relations, then removals.

    ⛔ Per family (first appearance): every ``child_relation`` first, grouped by
    child, the bound ``ChildRef`` located ONCE against the initial digest and both
    sides applied to it; then every ``remove_child`` in DESCENDING index, each
    popping the ``ChildRef`` and the family from the child's parent-family list
    (G4-7: both, in this one transaction, or neither). Each family is committed
    once; each child person once, at the end. Never ``remove_person`` or
    ``remove_family`` (G4-9).

    Returns ``(applied, edited families, edited people)``.
    """
    from gramps.gen.lib import ChildRefType

    applied = []
    families = []
    kids_by_id = {}
    attributes = _child_relation_attributes()
    m6 = [edit for edit in links if edit.get("field") in (REMOVE_CHILD, CHILD_RELATION)]
    for family_id in dict.fromkeys(str(edit.get("gramps_id")) for edit in m6):
        family = database.get_family_from_gramps_id(family_id)
        mine = [edit for edit in m6 if str(edit.get("gramps_id")) == family_id]
        relation_edits = [edit for edit in mine if edit.get("field") == CHILD_RELATION]
        for child_id in dict.fromkeys(str(edit.get("child")) for edit in relation_edits):
            child = database.get_person_from_gramps_id(child_id)
            group = [edit for edit in relation_edits if str(edit.get("child")) == child_id]
            where = f"edit {group[0].get('id')!r} (child_relation on {family_id})"
            refs = list(family.get_child_ref_list())
            index = _bound_child_index(refs, child.get_handle(), group[0], where)
            if any(edit.get("matched") != group[0].get("matched") for edit in group):
                raise StaleEdit(
                    f"{where}: two edits of one child link are bound to different links. "
                    "Nothing was written."
                )
            ref = refs[index]
            for edit in group:
                side = edit.get("side")
                before = (
                    ref.get_father_relation() if side == "father" else ref.get_mother_relation()
                )
                restore = {"index": index, "side": side, "relation": _state_of(before)}
                new = ChildRefType(getattr(ChildRefType, attributes[edit.get("now")][0]))
                if side == "father":
                    ref.set_father_relation(new)
                else:
                    ref.set_mother_relation(new)
                applied.append(
                    {
                        "id": edit.get("id"),
                        "gramps_id": family_id,
                        "field": CHILD_RELATION,
                        "before": f"{child_id} {side} {edit.get('was') or 'None'}",
                        "after": f"{child_id} {side} {edit.get('now') or 'None'}",
                        "restore": restore,
                    }
                )
        removals = []
        for edit in (e for e in mine if e.get("field") == REMOVE_CHILD):
            child_id = str(edit.get("child"))
            if child_id not in kids_by_id:
                kids_by_id[child_id] = database.get_person_from_gramps_id(child_id)
            child = kids_by_id[child_id]
            where = f"edit {edit.get('id')!r} (remove_child on {family_id})"
            index = _bound_child_index(
                list(family.get_child_ref_list()), child.get_handle(), edit, where
            )
            removals.append((index, edit, child_id, where))
        for index, edit, child_id, where in sorted(
            removals, key=lambda item: item[0], reverse=True
        ):
            child = kids_by_id[child_id]
            position = _family_position(child, family.get_handle(), where)
            refs = list(family.get_child_ref_list())
            gone = refs.pop(index)
            family.set_child_ref_list(refs)
            held = list(child.get_parent_family_handle_list())
            held.pop(position)
            child.set_parent_family_handle_list(held)
            applied.append(
                {
                    "id": edit.get("id"),
                    "gramps_id": family_id,
                    "field": REMOVE_CHILD,
                    "before": child_id,
                    "after": "",
                    "restore": {"index": index, "ref": _state_of(gone), "family_index": position},
                }
            )
        database.commit_family(family, trans)
        families.append(family_id)
    for child in kids_by_id.values():
        database.commit_person(child, trans)
    return applied, families, list(kids_by_id)


def _deleted_events_not_attached_or_refuse(graph, edits):
    """⛔ ``parse``'s refusal, the writer's own line (G4 PR 1, Codex r1). Before ``DbTxn``.

    An ``events`` node naming an event this graph deletes would be attached to
    after the link pass deleted it, so its attachments would be reported and
    never made. ``parse`` refuses that graph; this refuses it again because the
    writer is reachable with a graph the package did not validate (the place
    revisit guard's precedent). Only a graph with link edits can reach it.
    """
    deleted = {
        str(edit.get("gramps_id")): edit.get("id")
        for edit in edits
        if edit.get("field") == DELETE_EVENT
    }
    if not deleted:
        return
    # ⛔ ``_existing``'s own key (Codex r2): ``str(gramps_id)`` when truthy,
    # because that is the record ``_existing`` would attach to.
    for spec in graph.get("events") or []:
        gramps_id = spec.get("gramps_id")
        if gramps_id and str(gramps_id) in deleted:
            raise ValueError(
                f"event {spec.get('id')!r} names {gramps_id}, which the edit "
                f"{deleted[str(gramps_id)]!r} deletes. Nothing has been written."
            )


def _removed_children_not_attached_or_refuse(graph, edits):
    """⛔ ``parse``'s ``_check_removed_children_not_attached``, the writer's line. Before ``DbTxn``.

    G4 PR 2, /code-review r1 finding B: a ``families`` node naming a family and
    listing a child that a ``remove_child`` in this graph removes from it. Keyed
    the way ``_existing`` looks nodes up, ``str(gramps_id)`` when truthy, and
    refused again here because the writer is reachable with a graph the package
    did not validate (the delete-attachment precedent above).
    """
    removed = {
        (str(edit.get("gramps_id")), str(edit.get("child"))): edit.get("id")
        for edit in edits
        if edit.get("field") == REMOVE_CHILD
    }
    if not removed:
        return
    person_ids = {
        str(spec.get("id")): str(spec.get("gramps_id"))
        for spec in graph.get("people") or []
        if spec.get("gramps_id")
    }
    for spec in graph.get("families") or []:
        named = spec.get("gramps_id")
        if not named:
            continue
        for child in spec.get("children") or []:
            child_id = person_ids.get(str(child))
            if child_id is not None and (str(named), child_id) in removed:
                raise ValueError(
                    f"family {spec.get('id')!r} names {named} and lists {child_id} as a child, "
                    f"which the edit {removed[(str(named), child_id)]!r} removes from it. "
                    "Nothing has been written."
                )


VITAL_SLOT_NAMES = (("BIRTH", "birth"), ("DEATH", "death"), ("_DEFAULT", "birth"))
"""The ``EventType`` names that fill a birth or death slot: a copy of the package's
frozen ``_event_slot_names`` table, bound by ``tests/unit/test_link_writer.py``,
because this file may not import the package."""


def _slot_names_or_refuse(graph, event_type_class):
    """⛔ The name-type check's twin for slots (G4 PR 1, /code-review r2). Before ``DbTxn``.

    Scoped to a graph with a ``share_event``: the dialog's slot claim for a share
    rests on the frozen names, so the RUNNING ``EventType``'s upper-case integer
    names equal to ``BIRTH`` or ``DEATH`` must be exactly them.
    """
    if not any(edit.get("field") == SHARE_EVENT for edit in _edits_of(graph)):
        return
    slots = {}
    try:
        slots[event_type_class.BIRTH] = "birth"
        slots[event_type_class.DEATH] = "death"
        running = set()
        for name in dir(event_type_class):
            value = getattr(event_type_class, name, None)
            if name != name.upper() or isinstance(value, bool) or not isinstance(value, int):
                continue
            if value in slots:
                running.add((name, slots[value]))
    except Exception:
        running = None
    if running != set(VITAL_SLOT_NAMES):
        raise ValueError(
            "this Gramps no longer declares the event types that fill a birth or death "
            "slot the way this tool was built against. Nothing has been written, and the "
            "whole document was refused."
        )


def _shared_role_shown(role):
    """``document.share_role_shown``'s twin: what the dialog showed, for the journal."""
    return str(role or "").strip() or "Primary"


def _apply_link_edits(database, trans, edits):
    """⭐ The link pass (plan G4): after the C2 edits, before citations, in the same transaction.

    ⛔ **Fixed apply order**: per person (first appearance), its shares in graph
    order, then its removals in DESCENDING index; then the child links (PR 2,
    ``_apply_child_edits``: per family, relations, then removals); then the
    citation removals (PR 3, ``_apply_citation_removals``: per holder, descending
    index); then the family edits (M7 PR A, ``_apply_family_edits``: per edit,
    in graph order); then every delete, last, events before citations, so a
    delete runs only after this graph's removals of its referrers. The event
    pass commits each person it changes once; the child pass
    (``_apply_child_edits``) commits each family once and each removed child
    once; the citation step commits each holder once; the family step commits
    each edit's family and person once. A record may be fetched more than once,
    and a later pass's fetch reads what an earlier pass committed.

    Undo is the journal's ``restore`` payloads in REVERSE apply order.

    Returns ``(applied, edited people, deleted events, edited families, citation
    holders edited by result key, deleted citations)``; a ``remove_child``'s
    child is an edited person (the owner's ruling, PR 2), and an
    ``add_parent``'s family and person are an edited family and person.
    """
    from gramps.gen.lib import EventRef, EventType

    applied = []
    people = []
    deleted = []
    links = [edit for edit in edits if edit.get("field") in LINK_FIELDS]
    order = list(
        dict.fromkeys(
            str(edit.get("gramps_id"))
            for edit in links
            if edit.get("field") in (SHARE_EVENT, REMOVE_EVENT)
        )
    )
    for gramps_id in order:
        mine = [
            edit
            for edit in links
            if str(edit.get("gramps_id")) == gramps_id
            and edit.get("field") in (SHARE_EVENT, REMOVE_EVENT)
        ]
        person = database.get_person_from_gramps_id(gramps_id)
        for edit in (e for e in mine if e.get("field") == SHARE_EVENT):
            event_id = str(edit.get("event"))
            event = database.get_event_from_gramps_id(event_id)
            ref = EventRef()
            ref.ref = event.get_handle()
            # ⛔ The create path's own role function (r1 finding 4).
            ref.set_role(_event_role(edit.get("role")))
            kind = event.get_type()
            # ⭐ The create path's slot rule, copied exactly (events loop above).
            slot = ""
            if kind == EventType.BIRTH and person.get_birth_ref() is None:
                person.set_birth_ref(ref)
                slot = "birth"
            elif kind == EventType.DEATH and person.get_death_ref() is None:
                person.set_death_ref(ref)
                slot = "death"
            else:
                person.add_event_ref(ref)
            index = next(
                (i for i, held in enumerate(person.get_event_ref_list()) if held is ref), None
            )
            if index is None:
                # ⛔ Inside the transaction, so this aborts it whole.
                raise StaleEdit(
                    f"edit {edit.get('id')!r} (share_event on {gramps_id}): Gramps did not add "
                    "the reference. Nothing was written."
                )
            applied.append(
                {
                    "id": edit.get("id"),
                    "gramps_id": gramps_id,
                    "field": SHARE_EVENT,
                    "before": "",
                    "after": f"{event_id} as {_shared_role_shown(edit.get('role'))}",
                    "restore": {"index": index, "ref": _state_of(ref), "slot": slot},
                }
            )
        removals = []
        for edit in (e for e in mine if e.get("field") == REMOVE_EVENT):
            event_id = str(edit.get("event"))
            handle = database.get_event_from_gramps_id(event_id).get_handle()
            where = f"edit {edit.get('id')!r} (remove_event on {gramps_id})"
            index = _bound_ref_index(list(person.get_event_ref_list()), handle, edit, where)
            removals.append((index, edit, event_id))
        for index, edit, event_id in sorted(removals, key=lambda item: item[0], reverse=True):
            refs = list(person.get_event_ref_list())
            birth = person.get_birth_ref()
            death = person.get_death_ref()
            restore = {
                "index": index,
                "ref": None,
                "birth_ref_index": _slot_index(person, "birth"),
                "death_ref_index": _slot_index(person, "death"),
            }
            gone = refs.pop(index)
            restore["ref"] = _state_of(gone)
            # ⭐ What Gramps' own ``_remove_handle_references`` does, measured
            # equal at every index by the PR 1 probe: keep the birth and death
            # refs, rebuild the list, re-set both slots; a removed slot is -1.
            person.set_event_ref_list(refs)
            person.set_birth_ref(None if birth is None or birth is gone else birth)
            person.set_death_ref(None if death is None or death is gone else death)
            applied.append(
                {
                    "id": edit.get("id"),
                    "gramps_id": gramps_id,
                    "field": REMOVE_EVENT,
                    "before": event_id,
                    "after": "",
                    "restore": restore,
                }
            )
        database.commit_person(person, trans)
        people.append(gramps_id)
    # ⭐ PR 2 (M6): child links, after the event references and before deletes.
    families = []
    if any(edit.get("field") in (REMOVE_CHILD, CHILD_RELATION) for edit in links):
        more, families, removed_kids = _apply_child_edits(database, trans, links)
        applied.extend(more)
        people.extend(removed_kids)
    # ⭐ PR 3: citation removals, after the child links and before every delete.
    cited = [edit for edit in edits if edit.get("field") in CITATION_FIELDS]
    citation_edited = {}
    if any(edit.get("field") == REMOVE_CITATION for edit in cited):
        more, citation_edited = _apply_citation_removals(database, trans, cited)
        applied.extend(more)
    # ⭐ M7 PR A: family edits, after the citation removals and before every delete.
    if any(edit.get("field") in FAMILY_FIELDS for edit in edits):
        more, parented, parents = _apply_family_edits(database, trans, edits)
        applied.extend(more)
        families.extend(parented)
        people.extend(parents)
    for edit in (e for e in links if e.get("field") == DELETE_EVENT):
        gramps_id = str(edit.get("gramps_id"))
        event = database.get_event_from_gramps_id(gramps_id)
        state = _state_of(event)
        database.remove_event(event.get_handle(), trans)
        applied.append(
            {
                "id": edit.get("id"),
                "gramps_id": gramps_id,
                "field": DELETE_EVENT,
                "before": gramps_id,
                "after": "",
                "restore": {"event": state},
            }
        )
        deleted.append(gramps_id)
    # ⭐ PR 3: citation deletes, last of all, after the event deletes.
    deleted_citations = []
    if any(edit.get("field") == DELETE_CITATION for edit in cited):
        more, deleted_citations = _apply_citation_deletes(database, trans, cited)
        applied.extend(more)
    return applied, people, deleted, families, citation_edited, deleted_citations


def _name_types_or_refuse(graph, name_type_class):
    """⛔ The note-type check's twin: refuse before the transaction if this Gramps drifted.

    Scoped to a document that adds or removes an alternate name. Each accepted
    key's attribute must still be an integer on the RUNNING class, and that
    value must still be Gramps' type for that key.
    """
    named = [edit for edit in _edits_of(graph) if edit.get("field") in (ADD_NAME, REMOVE_NAME)]
    if not named:
        return
    drifted = []
    for key, attribute in ACCEPTED_NAME_TYPES:
        value = getattr(name_type_class, attribute, None)
        if not isinstance(value, int) or isinstance(value, bool):
            drifted.append(key)
            continue
        try:
            if name_type_class(value).xml_str() != key:
                drifted.append(key)
        except Exception:
            drifted.append(key)
    if drifted:
        raise ValueError(
            "this Gramps no longer declares the name types this tool was built against: "
            + ", ".join(drifted)
            + ". Nothing has been written, and the whole document was refused."
        )
    keys = [key for key, _attribute in ACCEPTED_NAME_TYPES]
    for edit in named:
        if edit.get("type") not in keys:
            raise ValueError(
                f"edit {edit.get('id')!r} asks for the name type {edit.get('type')!r}, which "
                "is not one this tool writes. Nothing has been written."
            )


def _attribute_of(key):
    for accepted, attribute in ACCEPTED_NAME_TYPES:
        if accepted == key:
            return attribute
    raise ValueError(f"{key!r} is not a name type this tool writes")


def _shown(given, surname, key):
    return " ".join(part for part in (given, surname) if part) + f" ({key})"


def _apply_edits(database, trans, edits, handles, kinds, name_class, surname_class, type_class):
    """⭐ The edits pass: each person fetched once, all its edits applied, committed once.

    ⛔ **Fixed apply order within one person**, so the recorded positions are
    unambiguous: removals first, in descending original index; then additions,
    appended in graph order; then ``given`` and ``surname``.

    Returns ``(applied, pending)``: the journal entries in apply order, and the
    additions whose restore payload is read after the citations pass, because a
    citation attached to an added name in this same write is part of that name.
    """
    applied = []
    pending = []
    order = list(dict.fromkeys(str(edit.get("gramps_id")) for edit in edits))
    for gramps_id in order:
        mine = [edit for edit in edits if str(edit.get("gramps_id")) == gramps_id]
        person = database.get_person_from_gramps_id(gramps_id)
        if person is None:
            raise StaleEdit(f"{gramps_id} is not in this tree. Nothing was written.")
        handle = person.get_handle()
        names = list(person.get_alternate_names() or [])
        changed_names = False
        removals = sorted(
            (
                (_bound_index(names, edit), edit)
                for edit in mine
                if edit.get("field") == REMOVE_NAME
            ),
            key=lambda pair: pair[0],
            reverse=True,
        )
        for index, edit in removals:
            gone = names.pop(index)
            changed_names = True
            applied.append(
                {
                    "id": edit.get("id"),
                    "gramps_id": gramps_id,
                    "field": REMOVE_NAME,
                    "before": _shown(_given_of(gone), _shown_surname_of(gone), _type_key_of(gone)),
                    "after": "",
                    "restore": {"index": index, "name": _state_of(gone)},
                }
            )
        for edit in mine:
            if edit.get("field") != ADD_NAME:
                continue
            name = name_class()
            if edit.get("given"):
                name.set_first_name(str(edit["given"]))
            if edit.get("surname"):
                surname = surname_class()
                surname.set_surname(str(edit["surname"]))
                name.add_surname(surname)
            name.set_type(type_class(getattr(type_class, _attribute_of(edit.get("type")))))
            names.append(name)
            index = len(names) - 1
            changed_names = True
            entry = {
                "id": edit.get("id"),
                "gramps_id": gramps_id,
                "field": ADD_NAME,
                "before": "",
                "after": _shown(str(edit.get("given")), str(edit.get("surname")), edit.get("type")),
                "restore": {"index": index, "name": None},
            }
            applied.append(entry)
            pending.append((entry, handle, index))
            # ⭐ A citation names this edit to cite the added name: the target is
            # the person's handle AND the name's position, so ``_attach`` can
            # reach the name (plan C2, OQ-3).
            handles[edit["id"]] = (handle, index)
            kinds[edit["id"]] = "name"
        if changed_names:
            person.set_alternate_names(names)
        primary = person.get_primary_name()
        for field in NAME_SCALAR_FIELDS:
            for edit in mine:
                if edit.get("field") != field:
                    continue
                now = str(edit.get("now"))
                if field == "given":
                    before = _given_of(primary)
                    if before != edit.get("was"):
                        raise StaleEdit(
                            f"edit {edit.get('id')!r} ({field} on {gramps_id}): the tree no longer "
                            "holds the value this edit expects"
                        )
                    primary.set_first_name(now)
                    restore = {"before": before}
                else:
                    surnames = list(primary.get_surname_list() or [])
                    before = _surname_of(primary)
                    if before is None or before != edit.get("was"):
                        raise StaleEdit(
                            f"edit {edit.get('id')!r} ({field} on {gramps_id}): the tree no longer "
                            "holds the value this edit expects"
                        )
                    if surnames:
                        surnames[0].set_surname(now)
                        restore = {"before": before, "surname_created": False}
                    else:
                        surname = surname_class()
                        surname.set_surname(now)
                        primary.add_surname(surname)
                        restore = {"before": before, "surname_created": True}
                applied.append(
                    {
                        "id": edit.get("id"),
                        "gramps_id": gramps_id,
                        "field": field,
                        "before": before,
                        "after": now,
                        "restore": restore,
                    }
                )
        database.commit_person(person, trans)
    return applied, pending, order


_BY_GRAMPS_ID = {
    "person": "get_person_from_gramps_id",
    "place": "get_place_from_gramps_id",
    "source": "get_source_from_gramps_id",
    "family": "get_family_from_gramps_id",
    # ⛔ Events are attachable. Their handles are invisible in the UI, which is
    # why they were excluded -- but a Gramps ID is visible and ``list_events``
    # returns one, so the exclusion was enforcing a premise that had expired.
    "event": "get_event_from_gramps_id",
    # ⛔ Citations are attachable: a citation already in the tree is cited again
    # by adding its handle to more records, never by writing a second copy.
    "citation": "get_citation_from_gramps_id",
}


def _existing(database, kind, spec):
    """The handle a node's ``gramps_id`` names, or ``None`` if it has none.

    ⛔ **Raises if an id was supplied and does not resolve.** Falling back to
    creating would produce exactly the duplicate the id was there to prevent,
    and it would do it silently. The route resolves every id before the dialog
    opens, so reaching this raise means the tree changed underneath -- rare,
    and still not a reason to guess.
    """
    gramps_id = spec.get("gramps_id")
    if not gramps_id:
        return None
    getter = _BY_GRAMPS_ID.get(kind)
    obj = getattr(database, getter)(str(gramps_id)) if getter else None
    if obj is None:
        raise ValueError(f"the graph names {kind} {gramps_id!r}, which is not in this tree")
    return obj.get_handle()


def _unique(handles):
    """The same handles, first occurrence order kept, duplicates dropped.

    Order matters and a set does not keep it. Children are written in the
    order the document listed them, which is usually the order they were
    recorded on the page.
    """
    seen = set()
    out = []
    for handle in handles:
        if handle in seen:
            continue
        seen.add(handle)
        out.append(handle)
    return out


def write(dbstate, graph, media_refused=REFUSED_NOT_GIVEN):
    """Write the whole graph in ONE transaction. Returns a one-line summary.

    Order is forced by the references: everything that can be pointed AT is
    created first, then the pointers are attached. A citation cannot be put on a
    person who does not exist yet, and a family cannot hold a handle that has not
    been minted.

    ⭐ ``media_refused`` is the owner's ``media_refused_folders`` setting (M9,
    OQ-6), passed by the host, ``None`` for none. Left out, every media entry is
    refused: a caller that did not read the setting cannot vouch for it. A graph
    with no ``media`` never reads it.
    """
    from gramps.gen.db import DbTxn
    from gramps.gen.lib import (
        ChildRef,
        Citation,
        Event,
        EventRef,
        Family,
        Name,
        Note,
        NoteType,
        Person,
        Place,
        PlaceName,
        Source,
        Surname,
    )

    database = dbstate.db
    handles = {}
    kinds = {}
    # ⭐ What was created, by Gramps ID -- which is what somebody types into
    # Gramps to find it again, and therefore what a journal record is for.
    created = {
        k: [] for k in ("people", "events", "places", "families", "citations", "notes", "sources")
    }
    # ⭐ M9: ``media`` only for a graph that links files, so every other result
    # is exactly what it was.
    if graph.get("media"):
        created["media"] = []
    attached = {k: [] for k in ("people", "places", "sources", "families", "events", "citations")}
    # ⛔ Family event attachments are DEFERRED. The events loop runs before
    # families exist, so the handle to attach to is not minted yet -- the same
    # reason everything pointable is created before any pointer is written.
    pending_family_events = []

    def note_created(kind, handle_, getter):
        try:
            created[kind].append(getattr(database, getter)(handle_).get_gramps_id())
        except Exception:
            created[kind].append(handle_)

    genders = {"male": Person.MALE, "female": Person.FEMALE}
    source_spec = graph.get("source") or None
    title = (source_spec or {}).get("title") or "Document"

    # ⛔ **BEFORE the transaction opens, so a refusal creates nothing.** Both
    # halves are here: the vocabulary against the Gramps actually running, and
    # every note's own requested type. See ``_note_types_or_refuse``.
    _note_types_or_refuse(graph, NoteType)

    # ⛔ **Only a NEW place carrying ``type`` or ``parent`` needs Gramps'
    # ``PlaceType`` or ``PlaceRef``**, so they are imported only then, and a graph
    # whose places carry neither key is written by exactly the calls it always
    # was. Checked BEFORE the transaction opens, like the note types.
    place_specs = list(graph.get("places") or [])
    PlaceRef = PlaceType = None
    if any(
        not spec.get("gramps_id") and ("type" in spec or "parent" in spec) for spec in place_specs
    ):
        from gramps.gen.lib import PlaceRef, PlaceType

        _place_types_or_refuse(graph, PlaceType)

    # ⛔ **Edits are pre-flighted BEFORE the transaction opens** (plan C2): the
    # name types against the RUNNING Gramps, then every ``was`` and every
    # removal's digest, so a stale edit refuses the whole document with nothing
    # created. ``NameType`` is imported only for a graph with edits, so every
    # other graph is written by exactly the calls it always was.
    edits = _edits_of(graph)
    NameType = None
    if edits:
        from gramps.gen.lib import NameType

        _name_types_or_refuse(graph, NameType)
        edit_befores(dbstate, graph)
        _deleted_events_not_attached_or_refuse(graph, edits)
        _removed_children_not_attached_or_refuse(graph, edits)
        _citation_nodes_not_contradicted_or_refuse(graph, edits)
        _family_edits_without_families_or_refuse(graph, edits)
        if any(edit.get("field") == SHARE_EVENT for edit in edits):
            from gramps.gen.lib import EventType

            _slot_names_or_refuse(graph, EventType)
        if any(edit.get("field") == CHILD_RELATION for edit in edits):
            from gramps.gen.lib import ChildRefType

            _child_ref_types_or_refuse(graph, ChildRefType)
    # ⛔ **M9: every media entry re-checked BEFORE the transaction opens** (plan
    # Q1, point 3): the base path's digest, every path and file rule, the
    # SHA-256, and the duplicate scan. A refusal creates nothing. Imported only
    # for a graph with media, so every other graph is written by exactly the
    # calls it always was.
    media_entries = _media_of(graph)
    media_checked = []
    if media_entries:
        from gramps.gen.lib import Attribute, AttributeType, Media

        media_checked = media_befores(dbstate, graph, media_refused)
        _media_stored_as_shown(Media, media_checked, _media_flavour())
        media_dates = {}
        for entry in media_entries:
            if entry.get("date"):
                stored_date = edit_date(entry.get("date"))
                if stored_date is None:
                    raise StaleMedia(
                        media_problem(entry.get("id"), "Gramps cannot read the date as a date")
                    )
                media_dates[entry.get("id")] = stored_date
    applied = []
    pending_names = []
    edited_people = []
    edited_events = []
    edited_notes = []
    deleted_events = []
    edited_families = []
    edited_places = []
    deleted_citations = []

    with DbTxn(("Document: " + str(title))[:80], database) as trans:
        # --- the source ------------------------------------------------------
        source_handle = None
        if source_spec:
            source_handle = _existing(database, "source", source_spec)
        if source_spec and source_handle is None:
            source = Source()
            source.set_title(str(source_spec.get("title") or "Untitled document"))
            if source_spec.get("author"):
                source.set_author(str(source_spec["author"]))
            if source_spec.get("pubinfo"):
                source.set_publication_info(str(source_spec["pubinfo"]))
            source_handle = database.add_source(source, trans)
            note_created("sources", source_handle, "get_source_from_handle")
        elif source_spec:
            attached["sources"].append(str(source_spec.get("gramps_id")))
        if source_spec and source_spec.get("id"):
            handles[source_spec["id"]] = source_handle
            kinds[source_spec["id"]] = "source"

        # --- places ----------------------------------------------------------
        # ⛔ **A parent is created before its child**, whatever order the graph
        # lists them in: a child's ``PlaceRef`` needs its parent's handle. A
        # graph with no ``parent`` anywhere is walked in its own order, exactly
        # as before.
        places_by_local = {spec.get("id"): spec for spec in place_specs}
        placing = set()

        def place_handle(spec):
            local = spec["id"]
            if kinds.get(local) == "place":
                return handles[local]
            # ⛔ **The revisit guard.** ``parse`` refuses a cycle among new
            # places; this is the writer's own line, because the writer is
            # reachable with a graph the package did not validate.
            if local in placing:
                raise ValueError(
                    f"place {local!r} is reached again while its parents are being "
                    "created, so its 'parent' entries form a loop. Nothing has been "
                    "written."
                )
            existing = _existing(database, "place", spec)
            if existing is not None:
                handles[local] = existing
                kinds[local] = "place"
                attached["places"].append(str(spec.get("gramps_id")))
                return existing
            placing.add(local)
            parent_handle = None
            if "parent" in spec:
                parent_spec = places_by_local.get(spec["parent"])
                if parent_spec is None:
                    raise ValueError(
                        f"place {local!r} names {spec['parent']!r} as its parent, which "
                        "is not a place in this graph. Nothing has been written."
                    )
                parent_handle = place_handle(parent_spec)
            place = Place()
            place.set_title(str(spec.get("title") or ""))
            place_name = PlaceName()
            place_name.set_value(str(spec.get("title") or ""))
            place.set_name(place_name)
            if "type" in spec:
                place.set_type(_resolved_place_type(spec, PlaceType))
            if parent_handle is not None:
                # ⭐ ONE ``PlaceRef``, carrying only the parent's handle. A date
                # range on it is out of scope.
                enclosed_by = PlaceRef()
                enclosed_by.set_reference_handle(parent_handle)
                place.add_placeref(enclosed_by)
            handle = database.add_place(place, trans)
            note_created("places", handle, "get_place_from_handle")
            handles[local] = handle
            kinds[local] = "place"
            placing.discard(local)
            return handle

        for spec in place_specs:
            place_handle(spec)

        # --- people ----------------------------------------------------------
        for spec in graph.get("people") or []:
            existing = _existing(database, "person", spec)
            if existing is not None:
                # ⛔ Attached to, never altered. The graph's given/surname/gender
                # are deliberately NOT applied -- see IGNORED_WHEN_ATTACHING.
                handles[spec["id"]] = existing
                kinds[spec["id"]] = "person"
                attached["people"].append(str(spec.get("gramps_id")))
                continue
            person = Person()
            name = Name()
            if spec.get("given"):
                name.set_first_name(str(spec["given"]))
            if spec.get("surname"):
                surname = Surname()
                surname.set_surname(str(spec["surname"]))
                name.add_surname(surname)
            person.set_primary_name(name)
            person.set_gender(genders.get(str(spec.get("gender") or "").lower(), Person.UNKNOWN))
            handle = database.add_person(person, trans)
            note_created("people", handle, "get_person_from_handle")
            handles[spec["id"]] = handle
            kinds[spec["id"]] = "person"

        # --- events, and the people they happened to -------------------------
        for spec in graph.get("events") or []:
            existing = _existing(database, "event", spec)
            if existing is not None:
                # ⛔ **Attached to, never altered.** The graph's type, date, place,
                # description and role are deliberately NOT applied -- see
                # ``IGNORED_WHEN_ATTACHING``, and the preview names them as
                # dropped so the owner approves the write that actually happens.
                #
                # ⚠️ No ``add_event`` and no ``commit_event`` on this path: an
                # existing event is a record the owner asked to attach TO, and
                # editing it is the one thing attaching is defined not to do.
                handles[spec["id"]] = existing
                kinds[spec["id"]] = "event"
                attached["events"].append(str(spec.get("gramps_id")))
                continue
            event = Event()
            event.set_type(_event_type(spec.get("type")))
            parsed = _gramps_date(spec.get("date"))
            if parsed is not None:
                event.set_date_object(parsed)
            # ⛔ **The description, and the unparsed-date fallback, share one
            # field.** Gramps' Event has one description, and this file already
            # used it to preserve a date it could not parse. Writing both would
            # have had the later call silently discard the earlier -- so they are
            # JOINED, and the owner sees in the preview whichever parts exist.
            described = [str(spec["description"]).strip()] if spec.get("description") else []
            if parsed is None and spec.get("date"):
                described.append("date as written: " + str(spec["date"]))
            if described:
                event.set_description("; ".join(described))
            place_local = spec.get("place")
            if place_local and place_local in handles:
                event.set_place_handle(handles[place_local])
            event_handle = database.add_event(event, trans)
            note_created("events", event_handle, "get_event_from_handle")
            handles[spec["id"]] = event_handle
            kinds[spec["id"]] = "event"

            # ⛔ A family event cannot be attached HERE. Families are created in
            # the loop below, so the handle does not exist yet -- the same reason
            # this file creates everything pointable before attaching pointers.
            # The intent is recorded and honoured in a third pass.
            if spec.get("family"):
                pending_family_events.append((event_handle, spec["family"]))

            role = _event_role(spec.get("role"))
            for person_local in spec.get("people") or []:
                person_handle = handles.get(person_local)
                if not person_handle:
                    continue
                ref = EventRef()
                ref.ref = event_handle
                ref.set_role(role)
                person = database.get_person_from_handle(person_handle)
                kind = event.get_type()
                # Birth and death are not ordinary event references in Gramps --
                # a person has one of each and the views read those slots.
                from gramps.gen.lib import EventType

                if kind == EventType.BIRTH and person.get_birth_ref() is None:
                    person.set_birth_ref(ref)
                elif kind == EventType.DEATH and person.get_death_ref() is None:
                    person.set_death_ref(ref)
                else:
                    person.add_event_ref(ref)
                database.commit_person(person, trans)

        # --- families --------------------------------------------------------
        for spec in graph.get("families") or []:
            parents = _unique([handles[p] for p in (spec.get("parents") or []) if p in handles])
            # ⛔ De-duplicated HERE, once, so both branches below get it. A graph
            # may name the same child twice -- ``children: ["p1", "p1"]`` is a
            # valid proposal, and two local ids can resolve to one handle -- and
            # every loop below appends per entry. Left alone that writes two
            # ChildRefs and two parent-family handles for one child, which is a
            # malformed record Gramps' own Check and Repair has to clean up.
            children = _unique([handles[c] for c in (spec.get("children") or []) if c in handles])

            # ⭐ An EXISTING family is added to, never rebuilt. Its recorded
            # parents are left exactly as they are -- nothing already in the tree
            # is modified -- and only children the graph names that it does not
            # already hold are appended.
            existing = _existing(database, "family", spec)
            if existing is not None:
                handles[spec["id"]] = existing
                kinds[spec["id"]] = "family"
                attached["families"].append(str(spec.get("gramps_id")))
                family = database.get_family_from_handle(existing)
                known = {ref.ref for ref in family.get_child_ref_list()}
                added = 0
                for child in children:
                    if child in known:
                        continue
                    child_ref = ChildRef()
                    child_ref.ref = child
                    family.add_child_ref(child_ref)
                    added += 1
                if added:
                    database.commit_family(family, trans)
                    for child in children:
                        if child in known:
                            continue
                        person = database.get_person_from_handle(child)
                        person.add_parent_family_handle(existing)
                        database.commit_person(person, trans)
                continue

            if not parents and not children:
                continue
            family = Family()
            # Whoever is named first and is male becomes the father; Gramps has
            # two slots and the graph has a list, so the mapping is stated rather
            # than guessed at read time.
            father = mother = None
            for handle in parents:
                person = database.get_person_from_handle(handle)
                if person.get_gender() == Person.MALE and father is None:
                    father = handle
                elif mother is None:
                    mother = handle
                elif father is None:
                    father = handle
            if father:
                family.set_father_handle(father)
            if mother:
                family.set_mother_handle(mother)
            for child in children:
                child_ref = ChildRef()
                child_ref.ref = child
                family.add_child_ref(child_ref)
            family_handle = database.add_family(family, trans)
            note_created("families", family_handle, "get_family_from_handle")
            handles[spec["id"]] = family_handle
            kinds[spec["id"]] = "family"

            # Both sides of every link are written explicitly. A family holding
            # handles that do not point back fails Gramps' own Check and Repair.
            for handle in (father, mother):
                if handle:
                    person = database.get_person_from_handle(handle)
                    person.add_family_handle(family_handle)
                    database.commit_person(person, trans)
            for child in children:
                person = database.get_person_from_handle(child)
                person.add_parent_family_handle(family_handle)
                database.commit_person(person, trans)

        # --- family events, now that the families exist ----------------------
        #
        # ⭐ This is what closes the loop `list_family_events` opened. Before it,
        # a marriage could only be written onto the two spouses -- so the lookup
        # reported no marriage, one was proposed, it landed on the people, and
        # the lookup still reported none. Forever.
        for event_handle, family_local in pending_family_events:
            family_handle = handles.get(family_local)
            if not family_handle:
                continue
            from gramps.gen.lib import EventRoleType

            ref = EventRef()
            ref.ref = event_handle
            # ⛔ FAMILY, ALWAYS -- the supplied role governs PERSON refs only.
            #
            # ⚠️ Honouring it here made two inputs indistinguishable in the
            # dialog and different in the tree: ``_event_line`` suppresses an
            # explicit "Primary", so role:"Primary" and no role at all render
            # identically while writing a PRIMARY ref and a FAMILY ref
            # respectively. **The approved text and the write disagreeing, on a
            # difference the owner could not have seen.**
            ref.set_role(EventRoleType(EventRoleType.FAMILY))
            family = database.get_family_from_handle(family_handle)
            family.add_event_ref(ref)
            database.commit_family(family, trans)

        # --- edits to records already in the tree (plan C2) ------------------
        #
        # ⭐ After families and BEFORE citations, so a citation in this same
        # graph can be attached to a name added here. Each person is fetched
        # once, every edit on it applied, and it is committed once.
        # ⭐ People first, exactly as PR 1 applies them; then events and notes
        # (PR 2), each record fetched once and committed once.
        # ⛔ Link edits are excluded here and applied by their own pass below
        # (plan G4), so a graph with none takes exactly the path it always did.
        person_edits = [
            edit
            for edit in edits
            if edit.get("field") not in EVENT_EDIT_FIELDS
            and edit.get("field") != PREPEND
            and edit.get("field") not in _LINK_PASS_FIELDS
        ]
        if person_edits:
            applied, pending_names, edited_people = _apply_edits(
                database, trans, person_edits, handles, kinds, Name, Surname, NameType
            )
        if any(
            edit.get("field") in EVENT_EDIT_FIELDS or edit.get("field") == PREPEND for edit in edits
        ):
            StyledText = None
            if any(edit.get("field") == PREPEND for edit in edits):
                from gramps.gen.lib import StyledText
            more, edited_events, edited_notes = _apply_record_edits(
                database, trans, edits, StyledText
            )
            applied = list(applied) + more

        # --- link edits (plan G4): after the field edits, before citations ---
        if any(edit.get("field") in _LINK_PASS_FIELDS for edit in edits):
            (
                linked,
                linked_people,
                deleted_events,
                edited_families,
                citation_edited,
                deleted_citations,
            ) = _apply_link_edits(database, trans, edits)
            applied = list(applied) + linked
            edited_people = list(
                dict.fromkeys(
                    list(edited_people) + linked_people + citation_edited.get("people", [])
                )
            )
            # ⭐ PR 3: a citation removal's holder is an edited record of its kind.
            edited_events = list(
                dict.fromkeys(list(edited_events) + citation_edited.get("events", []))
            )
            edited_families = list(
                dict.fromkeys(list(edited_families) + citation_edited.get("families", []))
            )
            edited_places = list(citation_edited.get("places", []))

        # --- citations, attached to whatever they support --------------------
        for spec in graph.get("citations") or []:
            existing = _existing(database, "citation", spec)
            if existing is not None:
                # ⛔ **Attached to, never altered.** No ``add_citation`` on the
                # database, no ``set_page`` and no ``commit_citation``: the page,
                # source, date and confidence ARE the claim, and attaching adds
                # references to it. Only the targets are committed, by ``_attach``.
                handles[spec["id"]] = existing
                kinds[spec["id"]] = "citation"
                attached["citations"].append(str(spec.get("gramps_id")))
                for target, kind in _attachment_targets(handles, kinds, spec.get("attach_to")):
                    _attach(database, trans, target, kind, "citation", existing)
                continue
            target_source = handles.get(spec.get("source")) or source_handle
            if not target_source:
                continue
            citation = Citation()
            citation.set_reference_handle(target_source)
            citation.set_page(str(spec.get("page") or ""))
            citation_handle = database.add_citation(citation, trans)
            note_created("citations", citation_handle, "get_citation_from_handle")
            handles[spec["id"]] = citation_handle
            kinds[spec["id"]] = "citation"
            for target, kind in _attachment_targets(handles, kinds, spec.get("attach_to")):
                _attach(database, trans, target, kind, "citation", citation_handle)

        # --- notes -----------------------------------------------------------
        for spec in graph.get("notes") or []:
            note = Note()
            note.set(str(spec.get("text") or ""))
            # ⛔ Was ``NoteType(NoteType.TRANSCRIPT)``, hardcoded for every note.
            # An omitted ``type`` still resolves to exactly that.
            note.set_type(_resolved_note_type(spec, NoteType))
            note_handle = database.add_note(note, trans)
            note_created("notes", note_handle, "get_note_from_handle")
            for target, kind in _attachment_targets(handles, kinds, spec.get("attach_to")):
                _attach(database, trans, target, kind, "note", note_handle)

        # --- M9: media, linked in place (nothing on disk is touched) ----------
        #
        # ⭐ After citations and notes, so a citation created in this graph has a
        # handle. Each Media is created in graph order; then each TARGET gets its
        # ``MediaRef``s in graph order and ONE commit, through a helper that
        # raises rather than ``_attach``, which swallows (plan M6).
        if media_entries:
            media_handles = {}
            for entry, checked in zip(media_entries, media_checked, strict=True):
                media = Media()
                media.set_path(checked["stored"])
                media.set_mime_type(media_mime(checked["stored"]))
                media.set_description(
                    str(entry.get("description") or checked["stored"].split("/")[-1])
                )
                # ⭐ OQ-3: ``checksum`` is the MD5, the way Gramps' editor sets it;
                # the SHA-256 lives in a custom attribute Check & Repair leaves.
                media.set_checksum(checked["md5"])
                attribute = Attribute()
                attribute.set_type(AttributeType(SHA256_ATTRIBUTE))
                attribute.set_value(checked["sha256"])
                media.add_attribute(attribute)
                if entry.get("id") in media_dates:
                    media.set_date_object(media_dates[entry.get("id")])
                media_handle = database.add_media(media, trans)
                note_created("media", media_handle, "get_media_from_handle")
                media_handles[entry.get("id")] = media_handle
            linked = {}
            for entry in media_entries:
                for target, kind in _attachment_targets(handles, kinds, entry.get("attach_to")):
                    if kind not in MEDIA_TARGET_KINDS:
                        raise ValueError("a media entry links to a record that cannot hold one")
                    held = linked.setdefault(target, (kind, []))
                    held[1].append(media_handles[entry.get("id")])
            for target, (kind, held) in linked.items():
                _add_media_references(database, trans, target, kind, held)

        # ⭐ An added name's restore payload is read LAST, so a citation attached
        # to it in this same write is part of the recorded name and undo's
        # "is this still the name that was added?" check holds (plan C2, E5).
        for entry, person_handle, index in pending_names:
            entry["restore"]["name"] = _state_of(
                database.get_person_from_handle(person_handle).get_alternate_names()[index]
            )

        # ⭐ How many commits this transaction holds, read as the LAST statement
        # inside the block, before it commits. Gramps 6.0.8's ``DbTxn.add`` runs
        # on every commit and ``__len__`` is "the number of commits associated
        # with the Transaction", so a document the tree already held entirely --
        # an existing family given a child it already has -- counts 0. That is
        # what lets the status say *unchanged* rather than *written* (G1).
        #
        # ⛔ **It may not raise.** A raise here is INSIDE the transaction, so it
        # would abort a write that has done all its work -- a status count
        # changing whether the tree is written. A count that cannot be read is
        # ``None``, which the status reads as *unknown*, never as *unchanged*.
        try:
            commits = len(trans)
        except Exception:
            commits = None

    # ⛔ No summary is computed here, and that is not an omission.
    #
    # ⚠️ Summarising meant importing the package, and a plugin file that reaches
    # into it IS host code by the rule in ``tests/fixtures/host_sources.py`` --
    # at which point this file may not touch ``.db`` at all, which is its entire
    # job. The boundary test caught it immediately.
    #
    # ⚠️ **And that rule is a SUBSTRING SEARCH of the file's text**, so the first
    # wording of this very comment -- which named the package in full --
    # classified this file as host code and failed the boundary test on a
    # comment. Named obliquely here on purpose.
    #
    # So the caller summarises. It already imports ``document``, it is already
    # host code, and it never touches the database.
    result = {"created": created, "attached": attached, "commits": commits}
    # ⭐ Only for a graph with edits, so every other result is exactly as before.
    if edits:
        # ⭐ Only the kinds edited, so a person-only write reads as it did in PR 1.
        result["edited"] = {
            kind: list(ids)
            for kind, ids in (
                ("people", edited_people),
                ("events", edited_events),
                ("notes", edited_notes),
                ("families", edited_families),
                ("places", edited_places),
            )
            if ids
        }
        result["edits"] = applied
        # ⭐ Only when an event or a citation was deleted (plan G4, BR-3's rule),
        # and only the kinds deleted.
        deleted = {
            kind: list(ids)
            for kind, ids in (("events", deleted_events), ("citations", deleted_citations))
            if ids
        }
        if deleted:
            result["deleted"] = deleted
    return result


_COMMIT = {
    "person": ("get_person_from_handle", "commit_person"),
    "event": ("get_event_from_handle", "commit_event"),
    "place": ("get_place_from_handle", "commit_place"),
    "family": ("get_family_from_handle", "commit_family"),
    "source": ("get_source_from_handle", "commit_source"),
    "citation": ("get_citation_from_handle", "commit_citation"),
}


def _attachment_targets(handles, kinds, locals_):
    """The records some ``attach_to`` list points at, **deduplicated by HANDLE.**

    ⛔ **By the resolved handle, not by the local id.** ``parse`` explicitly
    permits two local ids to carry the same ``gramps_id``, so ``e1`` and ``e2``
    can name one record -- and a citation listing both then had ``_attach`` run
    twice on that record and ``add_citation`` the same handle twice. A supported
    input, not an edge case: every citation, note and future attachment type
    reaches this.

    ⭐ **Through ``_unique``, which is this file's ONE deduplication.** The
    family-child path already deduplicates resolved handles that way; the attach
    path simply was not going through it. A second implementation here is the
    thing being prevented, not a shortcut around it.

    ⛔ **``parse`` now REFUSES two local ids naming one record, so this dedup is
    currently unreachable for that input. It stays anyway -- do not "simplify" it
    away.** Its justification is no longer *"aliases happen"* but *"if the parse
    rule is ever relaxed, this is what stops the relaxation from silently
    attaching twice."* A guard left without its reason stated reads as dead code
    to the next reader, which is how a defence gets deleted one change before the
    rule it depended on moves.

    ⚠️ It is still reachable by the *other* duplicate: one local id listed twice
    in a single ``attach_to``. ``parse`` permits that -- it is one node, named
    twice -- and this is what collapses it.

    ⭐ ``tests/unit/test_attachable_bound.py`` asserts the belt and the braces
    agree, so the two cannot drift apart unnoticed.

    ⚠️ ``_unique`` keeps first-occurrence order, which matters for the same
    reason it does for children: the document's order is usually the page's.
    """
    resolved = [(handles[local], kinds.get(local)) for local in (locals_ or []) if local in handles]
    kind_of = dict(resolved)
    return [(target, kind_of[target]) for target in _unique([target for target, _ in resolved])]


def _attach(database, trans, target, kind, what, handle):
    """Put a citation or a note onto whatever the graph pointed at.

    ⚠️ **Fetch, modify, commit.** Gramps derives the backlink from the reference
    when the OWNING object is committed -- the same reason the apply tool commits
    the person to attach a note rather than committing the note.

    ⛔ Takes an already-RESOLVED target, so the caller must have gone through
    ``_attachment_targets`` -- which is where the deduplication lives. Resolving
    here per local id is what allowed one record to be attached to twice.
    """
    # ⭐ An ADDED alternate name (plan C2, OQ-3). Its target is ``(person
    # handle, position)``: fetch the person, take that name, cite it, commit the
    # person. Every other kind takes the path below, unchanged.
    if kind == "name":
        try:
            person_handle, index = target
            person = database.get_person_from_handle(person_handle)
            name = person.get_alternate_names()[index]
            if what != "citation" or name.add_citation(handle) is False:
                return
            database.commit_person(person, trans)
        except Exception:
            traceback.print_exc()
        return
    if not target or kind not in _COMMIT:
        return
    getter, committer = _COMMIT[kind]
    try:
        obj = getattr(database, getter)(target)
        if what == "citation":
            # ⛔ **Commit only when Gramps did not say "already here".** Gramps
            # 6.0.8 ``CitationBase.add_citation`` returns False when the handle
            # is already present; committing anyway moved the target's change
            # time for nothing. ``is not False`` rather than truthiness, so a
            # Gramps whose ``add_citation`` returns None still commits.
            #
            # ⭐ The second line of defence behind ``Resolution.already_cited``,
            # because the tree can change between resolution and this write.
            if obj.add_citation(handle) is False:
                return
        else:
            obj.add_note(handle)
        getattr(database, committer)(obj, trans)
    except Exception:
        # One unattachable reference must not cost the whole document. The
        # objects are already written; what is lost is one edge.
        traceback.print_exc()


# ---------------------------------------------------------------------------
# M9: link a file already on disk (plan M9). ⛔ A TWIN of the package's
# ``host/media`` rules, because this file may not import the package;
# ``tests/unit/test_media_paths.py`` runs both copies over one generated table
# and asserts they agree. Nothing here copies, moves or renames a file. The
# bounded read may make a sync client download a file kept online only.
# ---------------------------------------------------------------------------

MEDIA_MAX_BYTES = 100 * 1024 * 1024
SHA256_ATTRIBUTE = "SHA-256"
NAME_SURROGATE = 0x20000000
CLOUD_ATTRIBUTES = 0x1000 | 0x40000 | 0x400000
FILE_SUPPORTS_HARD_LINKS = 0x00400000
MEDIA_CHUNK = 1024 * 1024
MEDIA_TARGET_KINDS = ("citation", "event", "person")

BASE_UNSET = (
    "the tree has no media base path set (Gramps Preferences, 'Base path for relative media paths')"
)
BASE_NOT_FULL = "the tree's media base path is not a plain full path"
BASE_CHANGED = "the tree's media base path changed after this was proposed"
PATH_EMPTY = "the path is empty"
PATH_URL = "the path is a web address, not a file on this computer"
PATH_DRIVE_RELATIVE = "the path is relative to a drive rather than to the media base path"
PATH_UNC = "the path is a network path"
PATH_DOTDOT = "the path has a '..' part"
PATH_BAD_NAME = "the path has a part that is not a plain file or folder name"
PATH_OUTSIDE = "the path is outside the tree's media base path"
PATH_IS_BASE = "the path names the media base folder itself, not a file"
REFUSED_FOLDER = "the path goes through a folder the owner has refused"
REFUSED_UNREADABLE = "the owner's list of refused folders could not be read"
REFUSED_NOT_A_NAME = (
    "the owner's list of refused folders holds an entry that is not one folder name"
)
REDIRECTED = "a folder or the file below the media base path is a junction or symbolic link"
NOT_OWN_NAME = "a part of the path is not that folder's or file's own name"
MISSING = "the file cannot be found or read"
NOT_A_FILE = "the path is a folder, not a file"
SECOND_NAME = "the file has a second name (a hard link)"
LINKS_UNREPORTED = "the file's drive does not report how many names the file has"
CLOUD_ONLY = "the file is not stored on this computer (cloud-only)"
EMPTY = "the file is empty"
TOO_BIG = "the file is over 100 MB"
UNSTABLE = "the file changed while it was being read"
NOT_CHECKED = "the file could not be checked"
ALREADY_HELD = "the file is already in the tree"
SAME_FILE = "two entries name one file"
NOT_STORED_AS_SHOWN = "Gramps would store the path differently from how it is shown"

_NT_SEPARATORS = "\\/"
_NT_FORBIDDEN = frozenset('<>:"|?*')


class MediaRefused(Exception):
    """One media rule is broken. ``rule`` is a fixed text naming no path."""

    def __init__(self, rule):
        super().__init__(rule)
        self.rule = rule


class StaleMedia(ValueError):
    """A media entry cannot be written to the tree and disk as they are now.

    ⛔ **The message names the entry's local id and the rule, never a path**
    (plan Y4): it reaches the ended record and ``host.log``."""


def _media_normcase(text, flavour):
    return text.lower() if flavour == "nt" else text


def _media_split(text, flavour):
    parts = [text]
    for separator in _NT_SEPARATORS if flavour == "nt" else "/":
        parts = [piece for part in parts for piece in part.split(separator)]
    return parts


def _media_plain_name(name, flavour):
    if any(ord(character) < 32 or ord(character) == 127 for character in name):
        return False
    if flavour == "nt":
        if any(character in _NT_FORBIDDEN for character in name):
            return False
        if name.endswith((".", " ")):
            return False
    return True


def _media_components(text, flavour):
    names = [part for part in _media_split(text, flavour) if part not in ("", ".")]
    if ".." in names:
        raise MediaRefused(PATH_DOTDOT)
    for name in names:
        if not _media_plain_name(name, flavour):
            raise MediaRefused(PATH_BAD_NAME)
    return names


def _media_is_drive(text):
    return len(text) >= 2 and text[0].isascii() and text[0].isalpha() and text[1] == ":"


def _media_is_url(text):
    """The twin of ``media.is_web_address``: Gramps 6.0.8's own rule, ``http://``
    or ``https://`` at the start, case-sensitive (M9 fix round 3)."""
    return text.startswith(("http://", "https://"))


def _media_nt_root(text):
    if len(text) >= 3 and _media_is_drive(text) and text[2] in _NT_SEPARATORS:
        return text[:2], text[3:]
    if len(text) >= 2 and text[0] in _NT_SEPARATORS and text[1] in _NT_SEPARATORS:
        pieces = _media_split(text[2:], "nt")
        if len(pieces) >= 2 and pieces[0] and pieces[1]:
            return "//" + pieces[0] + "/" + pieces[1], "/".join(pieces[2:])
    return None


def media_base(raw, flavour):
    """``(root, parts, resolved, digest)`` for the tree's base path. The twin of
    ``media.resolve_base``; raises ``MediaRefused``."""
    import hashlib

    if raw is None or not isinstance(raw, str) or not raw.strip():
        raise MediaRefused(BASE_UNSET)
    if "{" in raw or "}" in raw:
        raise MediaRefused(BASE_NOT_FULL)
    if flavour == "nt":
        split = _media_nt_root(raw)
        if split is None:
            raise MediaRefused(BASE_NOT_FULL)
        root, rest = split
    else:
        if not raw.startswith("/"):
            raise MediaRefused(BASE_NOT_FULL)
        root, rest = "", raw
    try:
        parts = tuple(_media_components(rest, flavour))
    except MediaRefused:
        raise MediaRefused(BASE_NOT_FULL) from None
    resolved = _media_normcase(root + "/" + "/".join(parts), flavour)
    if flavour == "nt" and not parts:
        resolved = _media_normcase(root + "/", flavour)
    return root, parts, resolved, hashlib.sha256(resolved.encode("utf-8")).hexdigest()


def media_relative_parts(path, base, flavour):
    """The twin of ``media.relative_parts``; ``base`` is ``media_base``'s tuple."""
    root_of_base, base_parts = base[0], base[1]
    if not isinstance(path, str) or not path.strip():
        raise MediaRefused(PATH_EMPTY)
    if _media_is_url(path):
        raise MediaRefused(PATH_URL)
    if flavour == "nt":
        if len(path) >= 2 and path[0] in _NT_SEPARATORS and path[1] in _NT_SEPARATORS:
            raise MediaRefused(PATH_UNC)
        split = _media_nt_root(path)
        if split is None and (_media_is_drive(path) or path[0] in _NT_SEPARATORS):
            raise MediaRefused(PATH_DRIVE_RELATIVE)
        if split is None:
            return _media_below(_media_components(path, flavour))
        root, rest = split
    else:
        if not path.startswith("/"):
            return _media_below(_media_components(path, flavour))
        root, rest = "", path
    names = _media_components(rest, flavour)
    if _media_normcase(root, flavour) != _media_normcase(root_of_base, flavour):
        raise MediaRefused(PATH_OUTSIDE)
    head = names[: len(base_parts)]
    if len(head) < len(base_parts) or [_media_normcase(n, flavour) for n in head] != [
        _media_normcase(n, flavour) for n in base_parts
    ]:
        raise MediaRefused(PATH_OUTSIDE)
    return _media_below(names[len(base_parts) :])


def _media_below(names):
    if not names:
        raise MediaRefused(PATH_IS_BASE)
    return tuple(names)


def media_stored_path(parts):
    return "/".join(parts)


def media_identity(parts, flavour):
    return "/".join(_media_normcase(name, flavour) for name in parts)


def media_refused_names(raw, flavour):
    if raw is None:
        return frozenset()
    if raw is REFUSED_NOT_GIVEN or not isinstance(raw, str):
        raise MediaRefused(REFUSED_UNREADABLE)
    names = [name.strip() for name in raw.split(";") if name.strip()]
    separators = _NT_SEPARATORS if flavour == "nt" else "/"
    for name in names:
        # ⛔ The twin of ``media.refused_names`` (M9 fix round 3): one plain
        # folder name per entry, or every media entry is refused.
        if (
            any(separator in name for separator in separators)
            or name in (".", "..")
            or not _media_plain_name(name, flavour)
        ):
            raise MediaRefused(REFUSED_NOT_A_NAME)
    return frozenset(_media_normcase(name, flavour) for name in names)


def media_check_refused(parts, refused, flavour):
    for name in parts:
        if _media_normcase(name, flavour) in refused:
            raise MediaRefused(REFUSED_FOLDER)


def _media_os_path(base, parts, flavour):
    root, base_parts = base[0], base[1]
    if flavour == "nt":
        names = [*base_parts, *parts]
        # ⛔ The twin of ``media._os_path`` (M9 fix round 4): a drive letter and
        # colon alone is that drive's current folder, so a root with no names
        # keeps its separator.
        if not names:
            return root.replace("/", "\\") + "\\"
        return "\\".join([root.replace("/", "\\"), *names])
    return "/" + "/".join([*base_parts, *parts])


def _media_redirected(status, flavour):
    import stat

    if flavour == "nt":
        return bool(int(getattr(status, "st_reparse_tag", 0) or 0) & NAME_SURROGATE)
    return stat.S_ISLNK(status.st_mode)


def media_check_file(base, parts, flavour, files, refused, max_bytes=MEDIA_MAX_BYTES):
    """The twin of ``media.check_file``: ``(size, sha256, md5)`` or ``MediaRefused``.

    ``files`` is ``(lstat, listdir, open)``, or ``(lstat, listdir, open,
    hard_links)`` (#364); with no fourth item a link count of 0 is refused.
    """
    import hashlib
    import stat

    lstat, listdir, opener = files[:3]
    hard_links = files[3] if len(files) > 3 else None
    media_check_refused(parts, refused, flavour)
    try:
        folder = _media_os_path(base, (), flavour)
        status = None
        for depth, name in enumerate(parts):
            here = _media_os_path(base, parts[: depth + 1], flavour)
            status = lstat(here)
            if _media_redirected(status, flavour):
                raise MediaRefused(REDIRECTED)
            listed = {_media_normcase(entry, flavour) for entry in listdir(folder)}
            if _media_normcase(name, flavour) not in listed:
                raise MediaRefused(NOT_OWN_NAME)
            if depth < len(parts) - 1 and not stat.S_ISDIR(status.st_mode):
                raise MediaRefused(MISSING)
            folder = here
        if stat.S_ISDIR(status.st_mode):
            raise MediaRefused(NOT_A_FILE)
        if not stat.S_ISREG(status.st_mode):
            raise MediaRefused(MISSING)
        links = int(status.st_nlink)
        if links == 0:
            # ⭐ The twin of ``media.check_file`` (#364): a 0 is accepted only
            # where the drive says it cannot hold hard links.
            if not (flavour == "nt" and _media_no_hard_links(hard_links, folder)):
                raise MediaRefused(LINKS_UNREPORTED)
        elif links != 1:
            raise MediaRefused(SECOND_NAME)
        if flavour == "nt" and int(getattr(status, "st_file_attributes", 0) or 0) & (
            CLOUD_ATTRIBUTES
        ):
            raise MediaRefused(CLOUD_ONLY)
        size = int(status.st_size)
        if size == 0:
            raise MediaRefused(EMPTY)
        if size > max_bytes:
            raise MediaRefused(TOO_BIG)
        sha256 = hashlib.sha256()
        md5 = hashlib.md5()
        total = 0
        handle = opener(folder)
        try:
            while total <= max_bytes:
                chunk = handle.read(MEDIA_CHUNK)
                if not chunk:
                    break
                total += len(chunk)
                sha256.update(chunk)
                md5.update(chunk)
        finally:
            handle.close()
        if total > max_bytes:
            raise MediaRefused(TOO_BIG)
        if total != size:
            raise MediaRefused(UNSTABLE)
        return size, sha256.hexdigest(), md5.hexdigest()
    except MediaRefused:
        raise
    except Exception:
        # ⛔ Y4: an OS error's text carries the full path; it is never read.
        raise MediaRefused(MISSING) from None


def _media_flavour():
    return "nt" if os.name == "nt" else "posix"


def _media_files():
    return (os.lstat, os.listdir, lambda path: open(path, "rb"), _media_volume_has_hard_links)


def _media_no_hard_links(ask, path):
    """True only on a definite "no" from the drive. The twin of ``media._no_hard_links``."""
    if ask is None:
        return False
    try:
        return ask(path) is False
    except Exception:
        # ⛔ Y4: an OS error's text carries the full path; it is never read.
        return False


def _media_volume_has_hard_links(path):
    """The twin of ``media.volume_has_hard_links``: ``True``, ``False`` or ``None``.

    ⭐ Opened with the access ``os.lstat`` uses, so nothing is downloaded. Any
    failure, and every platform but Windows, is ``None``, which refuses.
    """
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = getattr(ctypes, "WinDLL")("kernel32", use_last_error=True)  # noqa: B009
        create = kernel32.CreateFileW
        create.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.LPVOID,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        ]
        create.restype = wintypes.HANDLE
        volume = kernel32.GetVolumeInformationByHandleW
        volume.argtypes = [
            wintypes.HANDLE,
            wintypes.LPWSTR,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD),
            wintypes.LPWSTR,
            wintypes.DWORD,
        ]
        volume.restype = wintypes.BOOL
        close = kernel32.CloseHandle
        close.argtypes = [wintypes.HANDLE]
        close.restype = wintypes.BOOL
        # FILE_READ_ATTRIBUTES; share read, write and delete; OPEN_EXISTING;
        # backup semantics and the reparse point itself, as ``os.lstat`` opens.
        handle = create(path, 0x80, 0x7, None, 3, 0x02000000 | 0x00200000, None)
        if handle is None or handle == ctypes.c_void_p(-1).value:
            return None
        try:
            flags = wintypes.DWORD(0)
            if not volume(handle, None, 0, None, None, ctypes.byref(flags), None, 0):
                return None
            return bool(flags.value & FILE_SUPPORTS_HARD_LINKS)
        finally:
            close(handle)
    except Exception:
        return None


def _media_of(graph):
    return [entry for entry in (graph.get("media") or []) if isinstance(entry, dict)]


def media_problem(local, rule):
    """``media <id>: <rule>. Nothing was written.`` ⛔ The id and a fixed rule only."""
    return f"media {local!r}: {rule}. Nothing was written."


def media_changed(local, now, proposed):
    """The digest-mismatch refusal at the re-resolve and the writer (plan Q1)."""
    return (
        f"media {local!r}: the file changed after it was proposed (SHA-256 now {now}, "
        f"proposed {proposed}). Nothing was written."
    )


def media_held_identity(stored, base, flavour):
    """The full identity of a path Gramps already holds, or ``None`` when it has none.

    A relative stored path resolves against the CURRENT base, as Gramps'
    ``media_path_full`` does. The twin of ``media.held_identity``.
    """
    if not isinstance(stored, str) or not stored or _media_is_url(stored):
        return None
    try:
        if flavour == "nt":
            split = _media_nt_root(stored)
            if split is None and (_media_is_drive(stored) or stored[0] in _NT_SEPARATORS):
                return None
            if split is not None:
                root, rest = split
                return (
                    _media_normcase(root, flavour)
                    + "/"
                    + media_identity(_media_components(rest, flavour), flavour)
                )
        elif stored.startswith("/"):
            return "/" + media_identity(_media_components(stored, flavour), flavour)
        return (
            base[2].rstrip("/") + "/" + media_identity(_media_components(stored, flavour), flavour)
        )
    except MediaRefused:
        return None


def _media_duplicate(database, base, flavour, identity, sha256, md5):
    """``(found, public Gramps ID or "")`` for media the tree already holds of this file.

    ⛔ **One pass over the media table** (OQ-4): there is no index by path or
    checksum. A public duplicate is named; a private one is not, and not counted.
    """
    public = ""
    found = False
    # ⛔ No per-record ``except`` (M9 fix round 3): a media object that cannot be
    # read raises to ``media_befores``, which refuses as "could not be checked",
    # failing closed as the package's ``_media_held`` does.
    for media in database.iter_media():
        by_record = media_held_identity(media.get_path(), base, flavour) == identity or (
            bool(md5) and str(media.get_checksum() or "").lower() == md5
        )
        by_attribute = [
            _media_visible(attribute)
            for attribute in media.get_attribute_list() or []
            if str(attribute.get_type()) == SHA256_ATTRIBUTE
            and str(attribute.get_value() or "").lower() == sha256
        ]
        if not (by_record or by_attribute):
            continue
        found = True
        # ⛔ The package's privacy rule: a public object is named for a match by
        # path or MD5; for a match through the SHA-256 attribute only when that
        # attribute is public too. A private one is never named, nor counted.
        nameable = _media_visible(media) and (by_record or any(by_attribute))
        if not public and nameable:
            public = str(media.get_gramps_id())
    return found, public


def _media_visible(obj):
    """The package's ``_public`` test: not marked private (no flag means public)."""
    try:
        return not obj.get_privacy()
    except AttributeError:
        return True


def media_befores(dbstate, graph, refused_raw, files=None, flavour=None):
    """Every media entry re-checked against the tree and the disk. ⛔ Raises ``StaleMedia``.

    ⭐ The writer's own last read (plan Q1, point 3): called by the host after
    the dialog, before the intent record, and again by ``write`` before the
    transaction opens. Returns one ``{"id", "stored", "sha256", "md5"}`` per
    entry, in graph order.
    """
    entries = _media_of(graph)
    if not entries:
        return []
    flavour = flavour or _media_flavour()
    files = files or _media_files()
    database = dbstate.db
    first = entries[0].get("id")
    try:
        refused = media_refused_names(refused_raw, flavour)
        base = media_base(database.get_mediapath(), flavour)
    except MediaRefused as refusal:
        raise StaleMedia(media_problem(first, refusal.rule)) from None
    except Exception:
        raise StaleMedia(media_problem(first, NOT_CHECKED)) from None
    out = []
    seen = {}
    for entry in entries:
        local = entry.get("id")
        wanted = str(entry.get("sha256") or "").lower()
        try:
            if entry.get("matched") != base[3]:
                raise MediaRefused(BASE_CHANGED)
            parts = media_relative_parts(entry.get("path"), base, flavour)
            _size, sha256, md5 = media_check_file(base, parts, flavour, files, refused)
        except MediaRefused as refusal:
            raise StaleMedia(media_problem(local, refusal.rule)) from None
        except Exception:
            raise StaleMedia(media_problem(local, NOT_CHECKED)) from None
        if sha256 != wanted:
            raise StaleMedia(media_changed(local, sha256, wanted))
        identity = base[2].rstrip("/") + "/" + media_identity(parts, flavour)
        if identity in seen or sha256 in seen.values():
            raise StaleMedia(media_problem(local, SAME_FILE))
        seen[identity] = sha256
        try:
            found, public = _media_duplicate(database, base, flavour, identity, sha256, md5)
        except Exception:
            raise StaleMedia(media_problem(local, NOT_CHECKED)) from None
        if found:
            raise StaleMedia(
                media_problem(local, f"{ALREADY_HELD} as {public}" if public else ALREADY_HELD)
            )
        out.append({"id": local, "stored": media_stored_path(parts), "sha256": sha256, "md5": md5})
    return out


def media_mime(stored):
    """The MIME type Gramps gives this path (by extension), ``unknown`` for none.

    ⭐ **The writer's verdict, asked for by the host** for the dialog, so what the
    owner reads is what is stored (the ``edit_date`` precedent)."""
    from gramps.gen.mime import get_type

    return str(get_type(stored))


def _media_stored_as_shown(media_class, checked, flavour):
    """⛔ Gramps' ``set_path`` normalises; refuse if it would store another path."""
    for entry in checked:
        probe = media_class()
        probe.set_path(entry["stored"])
        if media_identity(_media_split(str(probe.get_path()), flavour), flavour) != (
            media_identity(_media_split(entry["stored"], flavour), flavour)
        ):
            raise StaleMedia(media_problem(entry["id"], NOT_STORED_AS_SHOWN))


def _add_media_references(database, trans, target, kind, media_handles):
    """One ``MediaRef`` per handle on ONE record, in order, then ONE commit.

    ⛔ **Raises on failure** -- unlike ``_attach``, which swallows: a link the
    dialog showed and the write dropped would be the preview/writer class. A raise
    here is inside the transaction, so nothing is written.
    """
    from gramps.gen.lib import MediaRef

    getter, committer = _COMMIT[kind]
    obj = getattr(database, getter)(target)
    if obj is None:
        raise ValueError(f"a {kind} a media entry links to is not in this tree")
    for media_handle in media_handles:
        ref = MediaRef()
        ref.set_reference_handle(media_handle)
        obj.add_media_reference(ref)
    getattr(database, committer)(obj, trans)
