"""A document's findings as a graph, and the text a human reads before it lands.

⭐ **One operation carrying a whole document, with references by LOCAL ID.** Not
nine operation types and not a composite per document kind. A document asserts
things about several people at once -- that this child has these parents, that
this event happened at this place, that this citation supports all of it -- and
those assertions are edges. A shape without edges cannot carry them, so the
caller would have to invent an ordering and a second round trip to supply the
handles, which is the thing local ids exist to avoid.

**Local ids (``p1``, ``e1``) resolve to real Gramps handles inside the
transaction**, which is why they can be invented by something that has never
seen the tree.

⚠️ **Nothing here imports ``gramps`` or ``gi``, and nothing here writes.** This
module validates a graph and renders it as prose. The writing lives in the
plugin, where the Gramps classes are; the split is the same one the rest of the
host uses, and it is what lets every line below run under CI.

⛔ **Everything in a graph is created NEW. Nothing is matched against people the
tree already holds.** That is a real limitation rather than an oversight, and
``preview`` says so at the top in the words the owner will read.
"""

from __future__ import annotations

import json
import os
import re
import string
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from gramps_live_api.core import render_guard
from gramps_live_api.core._child_ref_types import CHILD_REF_ALIASES, CHILD_REF_TYPES
from gramps_live_api.core._name_types import ACCEPTED_NAME_TYPES
from gramps_live_api.core._note_types import ACCEPTED_NOTE_TYPES
from gramps_live_api.core._place_types import ACCEPTED_PLACE_TYPES
from gramps_live_api.host import paths

NOTE_TYPES: frozenset[str] = ACCEPTED_NOTE_TYPES
"""⛔ What a note's ``type`` may be. **The frozen table itself, never a copy.**

Derived from the installed Gramps' own ``NoteType``: the rows of
``_DATAMAPREAL`` less ``CUSTOM`` and ``UNKNOWN``, which is exactly the set a user
is offered wherever a note sits. ⚠️ **The other nineteen are refused BY NAME
rather than passed through**, which is the opposite of what ``_event_type`` does
for events and is deliberate: an event type comes off a document and its
vocabulary is open in practice, while a note's type is a filing decision drawn
from a list Gramps itself publishes.

⚠️ **This is the frozen table itself and not a copy of it**, and a test asserts
the identity rather than the equality.

⚠️ **The paragraph that used to stand here said ``schema.NOTE_TYPES`` was the
same object, and that importing the data module rather than ``schema`` kept this
module's one dependency on the package something with nothing in it to run.**
Both halves are gone: ``core/schema.py`` is deleted, so there is no second name
for this set, and this module now also imports ``core.render_guard``, which is
code. The dependency is stated as it is rather than left reading as a constraint
this module is still keeping.
"""

PLACE_TYPES: frozenset[str] = ACCEPTED_PLACE_TYPES
"""⛔ What a NEW place's ``type`` may be. **The frozen table itself, never a copy.**

Derived from the installed Gramps' own ``PlaceType``: every row of ``_DATAMAP``
less ``CUSTOM`` and ``UNKNOWN``, which is the list Gramps offers wherever a
place's type is edited. An unknown word is refused by name, as for note types,
rather than becoming a custom type nobody was told about. ⚠️ **No default:** a
place with no ``type`` is written exactly as before this key existed, untyped.
"""

NAME_TYPES: frozenset[str] = ACCEPTED_NAME_TYPES
"""⛔ What an added or removed alternate name's ``type`` may be. **The frozen table itself.**

Derived from the installed Gramps' own ``NameType``: the rows of ``_DATAMAP``
less ``CUSTOM`` and ``UNKNOWN``, spelled as the English KEY (``Also Known As``),
which is what ``read_record`` shows as ``type_key`` (plan C2, OQ-10). A test
asserts the identity rather than the equality, as for ``NOTE_TYPES``.
"""

DEFAULT_NOTE_TYPE = "transcript"
"""⛔ What a note with no ``type`` is written as. **Unchanged from today.**

The writer has always written ``TRANSCRIPT`` for every note it created, so every
graph that exists now is written exactly as it is written now. ⚠️ **That promise
is about the WRITE and deliberately not about the RENDER**: the preview now names
this type on an untyped note, which is a visible change to the approval text for
every existing graph, and it is the honest end of the rule that nothing reaches
the tree unshown.
"""

MAX_GRAPH_BYTES = 512 * 1024
"""A document's findings, not a tree import. Large enough for a dense census
page with forty people on it; small enough that a runaway caller cannot hand the
GTK main thread an hour of work in one callback -- R8's accepted risk 4."""

PERSON_ROLES = ("Primary", "Family", "Witness", "Clergy", "Informant", "Unknown")


SENTINEL = ".gramps-live-api-copy"
"""⛔ The file the owner creates by hand, INSIDE the tree directory. Same name and
same reason as ``core/apply``: placed beside a tree it would sit in the shared
parent and bless every tree there, including the live one."""

NAME_FILE = "name.txt"
"""What makes a directory a Gramps family tree at all, per ``gramps.cli.clidbman``."""


@dataclass(frozen=True)
class Blessing:
    """Whether a tree may be written to, and the message if it may not.

    ⚠️ **The message names the tree**, which is tree-derived text on the wire --
    and that is deliberate. A refusal a caller cannot act on is a refusal that
    gets routed around, and this one travels only to loopback, to the owner's own
    client, about the owner's own machine.
    """

    blessed: bool
    message: str


def blessing_of(tree_dir: str | None) -> Blessing:
    """The two-file check, spelled once."""
    if not tree_dir:
        return Blessing(blessed=False, message="the open database reports no save path")
    if not os.path.exists(os.path.join(tree_dir, NAME_FILE)):
        return Blessing(
            blessed=False,
            message=f"{tree_dir} is not a Gramps family tree directory",
        )
    if not os.path.exists(os.path.join(tree_dir, SENTINEL)):
        return Blessing(
            blessed=False,
            message=(
                f"{tree_dir} has not been blessed for writing. Create a file named "
                f"{SENTINEL} inside that directory if this is a copy you are willing "
                "to have written to. Nothing was touched."
            ),
        )
    return Blessing(blessed=True, message=tree_dir)


GROUPS = {
    "people": "person",
    "places": "place",
    "events": "event",
    "source": "source",
    "citations": "citation",
    "families": "family",
    "notes": "note",
}
"""Every node group a document graph can carry, and its singular.

⛔ **``ATTACHABLE`` is a subset of this**, and the kinds that are always created
are the complement -- computed, never listed twice. A group that is neither
attachable nor refused cannot exist, because both sets come from here."""


ATTACHABLE = {
    "people": "person",
    "places": "place",
    "source": "source",
    "families": "family",
    "events": "event",
    "citations": "citation",
}
"""⭐ **The ONE declaration of which node kinds may carry a ``gramps_id``**, mapping
the graph's group name to the singular this project uses in messages.

⛔ **Everything else is driven off this.** ``requested`` walks it rather than
carrying one loop per kind, the refusal for the non-attachable kinds is its
complement, and the tool description is generated from it. **A sixth kind becomes
attachable by being declared here** -- there is no second place to remember, which
is what four hand-written branches had become.

⭐ **Events joined this list, and the exclusion that kept them out has expired.**
The reasoning was: *their handles are invisible in the Gramps UI, so nobody could
supply one.* ⚠️ **That was about HANDLES.** Gramps IDs are visible, and
``list_events`` returns them -- so the premise stopped being true when that route
shipped, and the exclusion has since been enforcing a constraint that no longer
exists.

⛔ **The live consequence, which is why this is a correction rather than a
widening:** a citation belonging on an event that already exists could not be
attached to it, so the only way to record the source was to create a **second copy
of the event** -- the exact duplication this whole feature set exists to prevent.

⭐ **Citations joined this list, and the rule that kept them out was true only
the FIRST time.** *A document asserting a fact is asserting a NEW claim* holds
when a document is entered. On every later link the citation already IS the
claim, and a second one is a copy: entering one household from one certificate
left seven duplicate citation pairs, one per spouse write, because a citation
already in the tree could not be cited again. What survives of the old rule,
each part with its own reason:

* **An attached citation is never edited.** Its page, source, date and
  confidence are the claim; attaching adds references TO it. ``page`` is
  dropped and shown as dropped, and ``source`` is REFUSED, because it would
  point the claim at another document.
* **A new reading of a document is still a new citation** -- leave
  ``gramps_id`` out and one is created, exactly as before.
* **Notes remain always-created.** A note is the text itself, and nothing has
  produced a duplicate-note problem to justify attaching one.

⭐ **Families joined this list, and that is OQ-3 closed.** A family is not a claim
the way a citation is -- it is a record of a couple, and a tree holds one per
couple. Creating a second for a couple who already have one is the duplicate
problem in its most confusing form, because Gramps then shows the children split
across two households. A family Gramps ID is visible in the UI, so it can be
supplied.

⭐ **Sources belong here as much as people do.** The same parish register gets
cited across many documents, and twelve copies of it is the same defect as twelve
copies of a person."""

IGNORED_WHEN_ATTACHING = (
    "given",
    "surname",
    "gender",
    "title",
    "author",
    "pubinfo",
    "parents",
    # ⛔ An attached EVENT is not modified either. Its type, date, place,
    # description and role describe an event that already exists and already has
    # them -- applying the payload's would be **editing a record the owner asked
    # to attach to**, which is the one thing attaching is defined not to do.
    "type",
    "date",
    "place",
    "description",
    # ⛔ An attached CITATION's page is the claim it already makes. Applying the
    # payload's would be editing it; dropped and shown as dropped instead.
    "page",
)
# ⛔ ``source`` is deliberately NOT here either: on an attached citation it is
# REFUSED in ``parse``, because it would point an existing claim at another
# document -- the same treatment as ``role`` on an attached event, and for the
# same reason there is no state in which it needs reporting as dropped.
#
# ⚠️ ``role`` is deliberately NOT here, and the reasoning had to be corrected
# once. It is REFUSED on an attached event rather than dropped -- explicitly, in
# ``parse`` -- so there is no state in which it needs reporting as dropped.
#
# ⛔ **The first version of this note claimed role could never survive, having
# tested only a non-Primary role.** ``role: "Primary"`` took a different path: the
# with-no-carriers check only rejects non-Primary, so it was accepted, silently
# discarded by the writer, and not reported as dropped. **A conclusion generalised
# from one case**, which is why the refusal now names ``role`` outright.
"""Fields that describe an object, and are therefore NOT applied to one that
already exists.

⛔ **An ATTACHED node never modifies its record; its describing fields are
dropped and shown as dropped.** If a graph carries both a ``gramps_id`` and a
name, the name is **dropped and reported in the dialog** rather than written
over what Gramps holds.

⭐ **This drop is what makes an edit explicit (E1).** A change to an existing
record is expressed only in ``edits``, which names the field and carries the
value expected now. Inferring a change from a describing field would overwrite a
recorded birth year with a model's reading of a smudged page. Editing existing
records is not licence to remove this drop: it is what keeps ``edits`` the only
door."""


CITATION_TARGET_KINDS = ("person", "place", "event", "family", "name")
"""⛔ The kinds a citation's ``attach_to`` may name: the ones that can HOLD a citation.

⚠️ **Not every kind in the graph.** In Gramps 6.0.8 ``Citation`` and ``Source``
inherit ``IndirectCitationBase``, which has no ``add_citation``, so an edge onto
either is shown in the dialog and silently never written. ``parse`` refuses it.
A note's ``attach_to`` is a different question and is not constrained by this.

⭐ **``name`` is an ADDED alternate name**: the local id of an
``add_alternate_name`` edit (plan C2, OQ-3). A Gramps ``Name`` holds citations,
measured on 6.0.8. No other edit can be cited, and ``parse`` says so by name."""


# ⚠️ Keyword arguments, never JSON-shaped literals, for the three tables below:
# ``pii_guard``'s P2 density property scores "given"/"surname" key-value pairs,
# and this file sits next to GROUPS, which already carries several.
EDIT_FIELDS: dict[str, str] = dict(
    given="person",
    surname="person",
    add_alternate_name="person",
    remove_alternate_name="person",
    date="event",
    place="event",
    description="event",
    prepend="note",
)
"""⭐ **The ONE declaration of which fields an edit may change**, and the kind of
record each field belongs to (plan C2).

⛔ **The field decides the kind**, so a Gramps ID in an edit can never be
ambiguous between kinds. A field not declared here is refused by name, listing
these. PR 1 declared the person fields; PR 2 added the event and note fields
here and nowhere else."""

SCALAR_EDIT_FIELDS: tuple[str, ...] = (
    "given",
    "surname",
    "date",
    "place",
    "description",
    "prepend",
)
"""The fields that carry ``was`` and ``now``: one value replaced by another.

⚠️ ``prepend`` is one, with two differences ``parse`` names: its ``was`` is the
SHA-256 of the note's current text (so any non-empty ``now`` is a change), and
its ``now`` may hold line breaks between lines (plan C2, rule W)."""

EVENT_EDIT_FIELDS: tuple[str, ...] = ("date", "place", "description")
"""The fields of an EVENT an edit changes (plan C2, PR 2)."""

PREPEND = "prepend"
"""A note's one edit: text put at the top, the existing text kept below it (N1).

⛔ **"Retire" is this** (E13): no note-type change and no deletion."""

PREPEND_JOIN = "\n\n"
"""What the writer puts between the new text and the existing text (E12)."""


def place_not_editable(gramps_id: str) -> str:
    """⛔ The refusal for a place edit on an event whose CURRENT place is private.

    **Generic by ruling** (owner, 4 Dec 2026): no place ID, and no word that the
    place is private or that one is linked, the principle of the earlier ruling
    for private names. The writer's ``_place_not_editable`` is its twin, bound by
    test. A private DESTINATION is still refused by name (BR-1): the agent
    named it.
    """
    return f"place on {gramps_id}: this event's place cannot be edited"


SHARE_EVENT = "share_event"
REMOVE_EVENT = "remove_event"
DELETE_EVENT = "delete_event"
REMOVE_CHILD = "remove_child"
CHILD_RELATION = "child_relation"

LINK_FIELDS: dict[str, str] = dict(
    share_event="person",
    remove_event="person",
    delete_event="event",
    remove_child="family",
    child_relation="family",
)
"""⭐ **The edits that change which records point at which** (plan G4), and the
kind of record each one names by ``gramps_id``.

⛔ **A sibling of ``EDIT_FIELDS``, never a part of it.** The G4 inventory probe
measured four existing assertions that pin ``EDIT_FIELDS`` exactly, so these go
here and every lookup of a field's kind goes through ``field_kind``. They ride
the same ``edits`` list, parse, resolution, journal and dialog (OQ-1), and they
are proposed through ``propose_links`` (``propose_edit`` refuses them)."""

LINK_KEYS: dict[str, frozenset[str]] = dict(
    share_event=frozenset({"id", "gramps_id", "field", "event", "role"}),
    remove_event=frozenset({"id", "gramps_id", "field", "event"}),
    delete_event=frozenset({"id", "gramps_id", "field"}),
    remove_child=frozenset({"id", "gramps_id", "field", "child"}),
    child_relation=frozenset({"id", "gramps_id", "field", "child", "side", "was", "now"}),
)
"""⛔ Exactly the keys each link edit accepts, as the AGENT sends it. A bound
field's ``matched`` is the server's; see ``MATCHED_FIELDS``."""

LINK_LABELS: dict[str, str] = dict(
    share_event="share an event with this person",
    remove_event="remove this person from an event",
    delete_event="delete an unused event",
    remove_child="remove a child from this family",
    child_relation="change a child's relationship type",
)

CHILD_SIDES: tuple[str, ...] = ("father", "mother")
"""A ``child_relation`` edit's ``side``: Gramps' ``ChildRef.frel`` or ``mrel``."""

CHILD_SUFFIX = ":child"
"""The synthetic local id of the child an M6 edit names: ``<edit id>:child``."""

CHILD_REF_CUSTOM: int = dict(CHILD_REF_ALIASES)["_CUSTOM"]
"""``ChildRefType._CUSTOM``'s value, from the frozen table."""

CHILD_RELATION_KEYS: dict[str, int] = {
    ("" if attribute == "NONE" else name): value
    for attribute, value, name in CHILD_REF_TYPES
    if value != CHILD_REF_CUSTOM
}
"""⛔ **The relationship types a ``child_relation`` edit reads and sets** (plan G4
PR 2, G4-8; the owner's ruling of 4 Dec 2026), key to the ``ChildRefType`` VALUE.

Derived from the frozen ``core._child_ref_types`` table, with two rules of this
project's own, never claimed as Gramps':

* **NONE is spelled ``""``**, the way ``read_record`` shows it. Gramps stores it
  as "None" (measured on 6.0.8); ``now`` may be ``""`` to set no relationship.
* **Custom is excluded.** It is not a ``now``, and a side whose current type is
  custom is refused before anything else ("not one this tool changes").

⚠️ **Compared and set by VALUE, never by ``xml_str`` or the translated text**: a
CUSTOM type whose text is "Adopted" has ``xml_str`` "Adopted", and a value
outside Gramps' map has ``xml_str`` "Unknown" (the PR 2 probe)."""

_CHILD_RELATION_NAMES: dict[int, str] = {value: key for key, value in CHILD_RELATION_KEYS.items()}


def child_relation_key(value: Any, custom: bool) -> str | None:
    """A ``ChildRefType``'s key in ``CHILD_RELATION_KEYS``, or ``None`` if no edit changes it.

    ``None`` for a custom type (checked FIRST) and for any value the frozen
    table does not name. ⛔ The value only, never its text.
    """
    if custom or not isinstance(value, int) or isinstance(value, bool):
        return None
    return _CHILD_RELATION_NAMES.get(value)


def child_relation_shown(key: str) -> str:
    """A relationship key as the dialog shows it: ``None`` for ``""``."""
    return key or "None"


def child_link_unchangeable(field_name: str, family_id: str, child_id: str) -> str:
    """⛔ The refusal when the family holds another link to the child (/code-review r1, A).

    Exactly one PUBLIC link and at least one more, which may be private: it names
    nothing of the other link, no ID and no count (OQ-5's form). Two PUBLIC links
    keep the "ambiguous" text, which the agent can already see is true.
    """
    return f"{field_name} on {family_id}: the link to {child_id} cannot be changed by this tool"


REMOVE_CITATION = "remove_citation"
DELETE_CITATION = "delete_citation"

CITATION_FIELDS: dict[str, str] = dict(
    remove_citation="citation",
    delete_citation="citation",
)
"""⭐ **The edits that take a citation off a record or out of the tree** (plan G4
PR 3, T7 and T8), and the kind of record each names by ``gramps_id``.

⛔ **A sibling of ``LINK_FIELDS``, never a part of it** (owner, OQ-A option C):
``propose_links``' description cannot hold them within its budget, so they are
proposed through ``propose_citation_edits``, which refuses every other field.
Every machinery site that handles a link edit asks ``is_link_field``, which reads
both tables; the routing sites (``_wrong_tool``) keep each table apart."""

CITATION_KEYS: dict[str, frozenset[str]] = dict(
    remove_citation=frozenset({"id", "gramps_id", "field", "from", "from_kind"}),
    delete_citation=frozenset({"id", "gramps_id", "field"}),
)
"""⛔ Exactly the keys each citation edit accepts, as the AGENT sends it. Both are
bound: ``matched`` is the server's (``MATCHED_FIELDS``)."""

CITATION_LABELS: dict[str, str] = dict(
    remove_citation="remove a citation from a record",
    delete_citation="delete an unused citation",
)

CITATION_FROM_KINDS: tuple[str, ...] = ("person", "event", "family", "place")
"""A ``remove_citation``'s ``from_kind``: the kinds whose OWN citation list the
writer's citations pass attaches to (``_attach``), and so the kinds it removes from."""

FROM_SUFFIX = ":from"
"""The synthetic local id of the record a ``remove_citation`` names: ``<edit id>:from``."""


ADD_PARENT = "add_parent"

FAMILY_FIELDS: dict[str, str] = dict(
    add_parent="family",
)
"""⭐ **The edits that change a family's own members** (plan M7, PR A: M6 step 1),
and the kind of record each names by ``gramps_id``.

⛔ **A sibling of ``LINK_FIELDS`` and ``CITATION_FIELDS``, never a part of
either** (plan M7, section 2): neither tool's description has room, so these are
proposed through ``propose_family_edits``, which refuses every other field.
Every machinery site asks ``is_link_field``, which reads all three tables; the
routing sites (``_wrong_tool``) keep each table on its own tool."""

FAMILY_KEYS: dict[str, frozenset[str]] = dict(
    add_parent=frozenset({"id", "gramps_id", "field", "person", "side"}),
)
"""⛔ Exactly the keys each family edit accepts, as the AGENT sends it. Bound:
``matched`` is the server's (``MATCHED_FIELDS``)."""

FAMILY_LABELS: dict[str, str] = dict(
    add_parent="add an existing person as a family's missing father or mother",
)

PERSON_SUFFIX = ":person"
"""The synthetic local id of the person an ``add_parent`` names: ``<edit id>:person``."""


def family_edit_hidden(field_name: str, family_id: str) -> str:
    """⛔ The generic refusal when a record the caller did NOT name decides a family edit.

    PR 1 OQ-5's form (filed as #350 so it is not re-derived): it names nothing
    and counts nothing. Used when the side ``add_parent`` fills holds a private
    person, or the person is in the family only through a private child link.
    A private record the caller DID name (the family, the person) is refused by
    name, by ``Resolution.refusal`` (ruling 1).
    """
    return f"{field_name} on {family_id}: this edit involves a record you cannot see"


def is_link_field(field_name: Any) -> bool:
    """⛔ True for a field of ``LINK_FIELDS``, ``CITATION_FIELDS`` or ``FAMILY_FIELDS``.

    The one test every MACHINERY site makes (parse, resolution, the dialog, the
    writer), so the citation and family fields ride the link machinery whole.
    The ROUTING sites keep the tables apart: each tool refuses the others' fields.
    """
    return isinstance(field_name, str) and (
        field_name in LINK_FIELDS or field_name in CITATION_FIELDS or field_name in FAMILY_FIELDS
    )


def field_kind(field_name: Any) -> str | None:
    """⛔ The kind of record an edit's field changes, from ANY of the four tables, or ``None``.

    The one combined accessor (plan G4, OQ-1): ``EDIT_FIELDS`` stays the C2
    declaration, byte-identical, and ``LINK_FIELDS``, ``CITATION_FIELDS`` and
    ``FAMILY_FIELDS`` sit beside it.
    """
    if not isinstance(field_name, str):
        return None
    return (
        EDIT_FIELDS.get(field_name)
        or LINK_FIELDS.get(field_name)
        or CITATION_FIELDS.get(field_name)
        or FAMILY_FIELDS.get(field_name)
    )


ADD_NAME = "add_alternate_name"
REMOVE_NAME = "remove_alternate_name"

_SCALAR_KEYS = frozenset({"id", "gramps_id", "field", "was", "now"})
_NAME_KEYS = frozenset({"id", "gramps_id", "field", "given", "surname", "type"})

EDIT_KEYS: dict[str, frozenset[str]] = dict(
    given=_SCALAR_KEYS,
    surname=_SCALAR_KEYS,
    add_alternate_name=_NAME_KEYS,
    remove_alternate_name=_NAME_KEYS,
    date=_SCALAR_KEYS,
    place=_SCALAR_KEYS,
    description=_SCALAR_KEYS,
    prepend=_SCALAR_KEYS,
)
"""⛔ **Exactly the keys each field's edit accepts, as the AGENT sends it.** The
``NODE_KEYS`` doctrine: anything else is refused by name, and a missing key is
refused rather than read as empty. A removal's ``matched`` is never the agent's;
see ``MATCHED``."""

MATCHED = "matched"
"""⛔ The server's digest of the whole ``Name`` a removal matched at proposal.

Refused by name in the agent's graph (``parse`` unbound) and REQUIRED in the
stored graph (``parse(bound=True)``), so the name removed at approval is the one
the proposal saw (plan C2, review r3 finding 1 and r4 finding 2)."""

MATCHED_FIELDS: frozenset[str] = frozenset(
    {
        "remove_alternate_name",
        REMOVE_EVENT,
        DELETE_EVENT,
        REMOVE_CHILD,
        CHILD_RELATION,
        REMOVE_CITATION,
        DELETE_CITATION,
        ADD_PARENT,
    }
)
"""⛔ **Every field bound to what the tree held at proposal** (plan G4, generalising
C2's removal binding). Unbound ``parse`` refuses ``matched`` on each; bound
``parse`` requires it as 64 lowercase hex characters; the server binds each
from ``/resolve``. ``remove_event`` is bound to the person's one public
``EventRef`` to that event, ``delete_event`` to the whole ``Event``, and
``remove_child`` and ``child_relation`` (PR 2) to the family's one public
``ChildRef`` to that child."""

_DIGEST = re.compile(r"[0-9a-f]{64}")

# -- M9: link a file already on disk (plan M9, gap G8) -------------------------

MEDIA = "media"
"""The top-level key ``propose_media`` adds beside the groups, as ``edits`` is."""

MEDIA_KEYS: frozenset[str] = frozenset({"id", "path", "sha256", "attach_to", "description", "date"})
"""⛔ **Exactly the keys one media entry accepts, as the AGENT sends it.** The
``NODE_KEYS`` doctrine: anything else is refused by name. ``matched`` is the
server's (``MATCHED``): refused in the agent's graph, required in the stored one."""

MEDIA_REQUIRED = ("path", "sha256", "attach_to")

MEDIA_TARGET_KINDS: tuple[str, ...] = ("citation", "event", "person")
"""What a media entry may link to (plan M9; out of scope: family, place, source,
note). ⛔ At least one target must be a citation (OQ-9)."""

_SHA256 = re.compile(r"[0-9A-Fa-f]{64}")

EDIT_LABELS: dict[str, str] = dict(
    given="given name",
    surname="surname",
    date="date",
    place="place",
    description="description",
    prepend="note text",
)
"""How a scalar field is named in the dialog and the caller's preview."""

WRITE_WHITESPACE = string.whitespace
"""⛔ Rule W's definition: what ``textwrap`` collapses (plan C2).

A written value with a run of these, or one at either end, would render in the
dialog differently from what is stored, so the dialog would not show the write."""


@dataclass(frozen=True)
class Requested:
    """One node that says it already exists. ``kind`` is person, place or source."""

    local_id: str
    gramps_id: str
    kind: str


@dataclass(frozen=True)
class Resolved:
    """What the TREE says about a requested node.

    ⭐ **``display`` comes from Gramps and never from the graph.** That is the
    whole safety mechanism: if the model picked the wrong ID, the owner reads the
    wrong person's name in the dialog and cancels. Echoing the model's own guess
    back at him would defeat it entirely.
    """

    local_id: str
    gramps_id: str
    kind: str
    found: bool
    display: str = ""
    private: bool = False
    """⛔ The record exists and the tree marks it private.

    ⚠️ **A third state, not a flavour of ``found``.** Reporting a private record
    as absent would leave the caller unable to tell *no such person* from *that
    person is private*, which is ruling 1's second enforcement point; reporting
    it as found would confirm its existence to the agent, which was the leak."""

    children: tuple[str, ...] = ()
    """The Gramps IDs a FAMILY already holds as children. Empty for every other kind.

    ⛔ **What the writer knows and the renderer could not.** ``write`` appends only
    children the family does not already hold::

        known = {ref.ref for ref in family.get_child_ref_list()}
        for child in children:
            if child in known:
                continue

    The preview listed every named child, so it promised additions the write
    skips. **The renderer cannot ask the tree**, and this is the tree's answer
    handed to it as data -- which is what the ``preview(graph, resolution)`` seam
    is for.

    ⚠️ **Gramps IDs only, and the renderer only ever tests membership.** A private
    child is dropped by the same gated fetch every other read goes through, so it
    cannot arrive here and cannot be rendered."""

    prior_events: tuple[str, ...] | None = None
    """What this PERSON already holds, of the types the proposal touches.

    ⛔ **Three states, and the third is the reason this is not a plain tuple.**

    * ``None`` -- not asked, or **the read failed**. The dialog says the prior
      events could not be read.
    * ``()`` -- asked, and the person holds none of those types. The dialog says
      so **in words**.
    * non-empty -- what they hold, rendered by the accessor from the TREE.

    ⚠️ **An absent line reads as "holds nothing", so it may never be the way a
    failure is reported.** That is the plan's criterion 5 and it is why the empty
    case is spelled out rather than skipped.

    ⭐ **Filtered to the types the proposal touches**, per the plan: adding a
    Census shows the person's existing Census events and nothing else. A dialog
    nobody finishes reading is the elision defect in a new form.

    ⛔ **Information, never judgement.** Nothing here or downstream says the word
    duplicate, and a census disagreeing with the tree about a year is two sources
    disagreeing -- the owner's research, not the tool's verdict."""

    purpose: str = "attach"
    """``"attach"`` for a node, ``"edit"`` for the record an edit changes.

    ⛔ **ATTACHING TO EXISTING lists only ``"attach"``.** An edit's target is
    resolved by the same lookup, which is what refuses a private or missing one
    by name, and is shown under EDITING EXISTING instead."""


@dataclass(frozen=True)
class EditState:
    """What the TREE says about one edit, read by the accessor (plan C2).

    ⭐ **``before`` is the tree form, rendered, and the dialog shows it** -- never
    the graph's ``was``, which is the agent's claim about the tree.
    """

    local_id: str
    gramps_id: str
    field: str
    before: str = ""
    problem: str | None = None
    """Why this edit cannot be applied to the tree as it is now, or ``None``.

    ⛔ **Never a value: edit field and Gramps ID only.** It reaches the ended
    record and ``host.log`` through ``Resolution.refusal``, and those hold no
    tree data beyond Gramps IDs (C2 PR 1, /code-review r1)."""

    current: str | None = None
    """For a stale scalar edit: the value the tree holds now, in ``read_record``'s
    form (for ``prepend``, the current text's digest, never the text).

    ⚠️ **For the AGENT only**, through ``Resolution.unappliable_for_agent`` and
    ``/resolve``. The target already passed the privacy gate, so it is a value
    ``read_record`` returns; it is never stored or logged."""

    matched: str = ""
    """For a removal: the digest of the whole ``Name`` it matched."""

    index: int | None = None
    """For a removal: that name's position in the alternate-name list."""

    references: tuple[str, ...] = ()
    """For a removal: its citations and notes, each a public Gramps ID or the
    withheld marker. ⛔ Never a private ID (review r4 finding 3)."""

    after: str = ""
    """For a ``place`` edit: the NEW place as the tree shows it (``P.. display``).

    Read from the tree, never from the graph, the way ``before`` is."""

    stored: str | None = None
    """For a ``date`` edit: the WRITER's stored form of ``now``, ``str(parsed)``.

    ⛔ **Set only by the plugin, from ``writer._gramps_date``** (plan C2, OQ-7):
    ``src/`` cannot parse a date. ``None`` means no verdict was obtained, and the
    plugin refuses a date edit before the dialog in that case (fail closed)."""

    participants: tuple[str, ...] = ()
    """For an EVENT edit: every PUBLIC person and family on the event, with role.

    ⛔ Through ``_participants_of``'s gates, so a private one is never named."""

    hidden_participants: bool = False
    """For an EVENT edit: a private participant or a private reference exists.

    ⛔ **The owner's dialog only** (plan E10, OQ-11). ``/resolve`` sends only
    reasons and digests, so this never reaches an agent-facing wire."""

    # ---- plan G4: link edits (additive; every C2 state leaves these at default)

    role: str = ""
    """For ``share_event``: the role as the writer STORES it (stripped, ``Primary``
    when empty). For ``remove_event``: the removed reference's role as the tree
    holds it."""

    slot: str = ""
    """``"birth"``, ``"death"`` or ``""``. For ``share_event``: the slot the new
    reference fills, by the create path's rule. For ``remove_event``: the slot the
    removed reference holds, which is left empty after the write (G4-5)."""

    left_on_event: tuple[str, ...] = ()
    """For ``remove_event``: who is on the event after every link edit of this
    graph, public only, each ``I..  display (role)`` (G4-2)."""

    left_hidden: bool = False
    """For ``remove_event``: a private record or reference remains on the event.
    ⛔ The owner's dialog only, never on an agent-facing wire."""

    removals_first: bool = False
    """For ``delete_event``: the graph removes references to this event first, so
    "nothing refers to it" holds only after those removals."""

    # ---- plan G4 PR 2 (M6): child links (additive; every other state leaves these)

    relations: tuple[str, ...] = ()
    """For ``remove_child``: the bound PUBLIC ``ChildRef``'s father and mother
    relation as the dialog shows them (``None`` for none; a custom type's own
    text). For ``child_relation``: empty, and ``before`` holds the side's key."""

    family_index: int | None = None
    """For ``remove_child``: the family's position in the child's parent-family
    list, which the writer pops and the restore payload records."""

    # ---- plan M7 PR A (M6 step 1): add_parent (additive; every other state leaves these)

    gender: str = ""
    """For ``add_parent``: the added person's recorded gender, ``female``,
    ``male``, ``unknown`` or ``other`` (OQ-5: shown, never checked)."""

    other_parent: str = ""
    """For ``add_parent``: the family's OTHER side as the tree holds it:
    ``father I..``, ``no father``, or ``a father marked private, not named here``
    (and the same for ``mother``). ⛔ The owner's dialog only."""

    children: tuple[str, ...] = ()
    """For ``add_parent``: each PUBLIC child's link, in the family's order, as
    ``I..  display: relationship to <side> <type>`` (OQ-6: shown, never changed).
    ⛔ A private ``ChildRef`` or child is never named; see ``hidden_children``."""

    hidden_children: bool = False
    """For ``add_parent``: the family holds a child link the gate withholds.
    ⛔ The owner's dialog only, never on an agent-facing wire."""


@dataclass(frozen=True)
class SourceAlreadyCited:
    """A NEW citation whose existing target already cites its source (#328).

    ⭐ Every field is the agent's own local id or a PUBLIC Gramps ID, so this can
    cross ``/resolve`` and reach the agent. No display value is carried.
    """

    citation: str
    """The new citation's local id."""

    source: str
    """The source's Gramps ID (the citation's own, or the graph's by fallback)."""

    kind: str
    """The target's kind: ``person``, ``place``, ``event`` or ``family``."""

    target: str
    """The target's Gramps ID, naming the record."""

    target_local: str
    """The target's LOCAL id, as the citation's ``attach_to`` spells it.

    ⛔ **This is what the drop advice names** (PR #340 review): ``attach_to``
    holds local ids, so telling the agent to drop a Gramps ID asked it to remove
    a value that is not there. No default, so a construction that omits it
    fails rather than rendering an empty instruction."""

    through: tuple[str, ...]
    """The target's PUBLIC citations of that source, by Gramps ID, each once, in
    the target's own order, less any this proposal removes from that target
    (``remove_citation``, G4 PR 3). Never empty."""


@dataclass(frozen=True)
class MediaState:
    """What the TREE and the DISK say about one media entry (plan M9).

    ⛔ **``problem`` is fixed text or a digest, never a path** (Y4): it reaches the
    ended record and ``host.log`` through ``Resolution.refusal``. ``base`` and
    ``full`` are the owner's dialog only; nothing agent-facing sends them.
    """

    local_id: str
    problem: str | None = None
    matched: str = ""
    """The digest of the base path as Gramps resolves it: the binding (Y1)."""
    stored: str = ""
    """The path Gramps will store, relative to the base."""
    base: str = ""
    """⛔ The dialog only: the base path as Gramps resolves it."""
    full: str = ""
    """⛔ The dialog only: the file's full path."""
    size: int = 0
    sha256: str = ""
    """Read from the file when this was resolved; equal to the proposal's or a problem."""
    stored_date: str | None = None
    """The date as Gramps stores it, from the writer's ``edit_date``. ⛔ Set only by
    the plugin (OQ-13); ``None`` means no date or no verdict."""
    mime: str = ""
    """The MIME type, from the writer's ``media_mime``. ⛔ Set only by the plugin."""


def media_message(pairs: Sequence[tuple[str, str]], *, stored: bool = False) -> str:
    """⛔ The refusal for media entries. **ONE copy**, proposal and approval.

    ``media 'm1': <the rule>.`` per entry, then what did not happen. ⛔ Each
    reason is a fixed rule or a digest, never a path (plan Y4).
    """
    named = " ".join(f"media {local!r}: {reason}." for local, reason in pairs)
    return named + (" Nothing was stored." if stored else " Nothing was written.")


@dataclass(frozen=True)
class Resolution:
    """Every requested node, looked up."""

    nodes: tuple[Resolved, ...] = ()

    media: tuple[MediaState, ...] = ()
    """One per media entry, in graph order (plan M9). Empty for a graph with none."""

    edits: tuple[EditState, ...] = ()
    """One per edit, in graph order. Empty for a graph with no ``edits``."""

    unparseable_dates: tuple[str, ...] = ()
    """Local ids of events whose ``date`` **Gramps' own parser cannot read.**

    ⛔ **Not a node lookup, and deliberately not on ``Resolved``.** A created event
    carries no ``gramps_id``, so it is never *requested* and never resolves -- yet
    it is exactly the event whose date the owner is about to approve.

    ⚠️ **The verdict is the WRITER'S, obtained by calling the writer's own
    function.** Nothing here parses a date. Two implementations of *does this
    parse* would be this project's most-recorded defect class, on the one surface
    where the preview and the write must agree.

    ⭐ Empty means *no event has an unreadable date*, which is also the honest
    answer where the verdict could not be obtained: the dialog then renders
    exactly as it did before this field existed."""

    already_cited: tuple[tuple[str, str], ...] = ()
    """``(citation Gramps ID, target Gramps ID)`` for every attached citation whose
    ``attach_to`` names an existing record that ALREADY holds it.

    ⛔ **Refused, never rendered.** Gramps' ``add_citation`` makes no attachment
    when the handle is already present, so a preview listing that edge would
    promise an attachment the write does not make. ``refusal()`` refuses the whole
    proposal instead -- the family-children precedent read the other way: a
    refusal needs no branch at the three citation render sites.

    ⚠️ **The cost taken:** one already-cited target refuses the whole graph, which
    must be resubmitted without it. An agent that followed the description's
    ``list_citations`` advice never meets this."""

    already_sourced: tuple[SourceAlreadyCited, ...] = ()
    """Every NEW citation attached to an existing record that already cites the
    same source through a PUBLIC citation (#328).

    ⛔ **A warning, never a refusal**: it is not in ``refusal()``. A different page
    or image of one source is a real second citation, so only the agent and the
    owner can say whether this one is a duplicate. The agent is told in the
    propose answer's ``warnings``; the dialog states the fact.

    ⚠️ **Private citations are neither named nor counted.** Where every match is
    private there is no entry, because a hint would reveal the record."""

    @property
    def missing(self) -> tuple[Resolved, ...]:
        """Everything that did not resolve, ⛔ **private records included.**

        ⚠️ **Excluding them here re-opened the leak the ``private`` state closed.**
        A private node answers ``found: false``, so leaving it out of ``missing``
        made it the ONE id that is neither found nor missing -- and a caller
        comparing those two fields could read that difference back as *this
        record exists and you may not see it*. **The privacy fix has to hold on
        the wire, not only in the flag.**

        The write path is unaffected because it checks ``refused`` FIRST, so a
        private target is still refused by name there rather than reported
        absent -- ruling 1's two enforcement points, kept apart by ordering
        rather than by making this list lie."""
        return tuple(node for node in self.nodes if not node.found)

    @property
    def refused(self) -> tuple[Resolved, ...]:
        """Nodes naming a record the tree marks private. Refused BY NAME."""
        return tuple(node for node in self.nodes if node.private)

    def refusal(self) -> str | None:
        """The refusal this resolution requires, or ``None``. ⛔ **Order is inside.**

        ⭐ **This exists so no consumer has to remember the order.** ``missing``
        deliberately includes private nodes -- otherwise a caller reads the
        difference between the two lists back as *this record exists* -- which
        means every write-side consumer has to check ``refused`` FIRST or it will
        report a private target as absent.

        ⚠️ **Ordering is a weaker guarantee than a type, and a second consumer
        promptly got it wrong**: the plugin's re-resolve checked only ``missing``,
        so a target that became private between the route's check and the dialog
        reported *absent* rather than being refused by name -- ruling 1's second
        enforcement point, lost to a call-site convention.

        **A method that answers both questions in the right order deletes the
        convention instead of documenting it.**
        """
        if self.refused:
            named = ", ".join(f"{node.gramps_id} ({node.kind})" for node in self.refused)
            return (
                f"these records are marked private in this tree: {named}. "
                "A private record cannot be written to, and it is refused by name "
                "rather than reported absent so you can tell the two apart."
            )
        if self.missing:
            named = ", ".join(f"{node.gramps_id} ({node.kind})" for node in self.missing)
            return (
                f"these Gramps IDs are not in the open tree: {named}. "
                "Nothing was written and no dialog was shown. " + how_to_resolve_them()
            )
        # ⛔ **Edit problems after private and missing, before already-cited**
        # (plan C2): an edit on a record that is not there is reported as
        # missing, never as stale.
        if self.unappliable:
            return unappliable_message(self.unappliable)
        # ⛔ M9: a media entry the tree or the disk refuses, after private and
        # missing (a target that is not there is reported as missing).
        if self.media_problems:
            return media_message(self.media_problems)
        # ⛔ **After private and missing**, so neither is reported as something
        # milder: a citation that does not resolve cannot be "already cited".
        if self.already_cited:
            return already_cited_message(self.already_cited)
        return None

    @property
    def unappliable(self) -> tuple[tuple[str, str], ...]:
        """``(edit id, reason)`` for every edit the tree refuses. ⛔ Value-free.

        This is what ``refusal()`` uses, so the plugin's ended record and log
        carry no tree value.
        """
        return tuple((edit.local_id, edit.problem) for edit in self.edits if edit.problem)

    @property
    def unappliable_for_agent(self) -> tuple[tuple[str, str], ...]:
        """``unappliable`` with the tree's current value named where one applies.

        ⚠️ **Agent-facing only**: ``/resolve`` answers with this, and
        ``propose_edit`` refuses with it, so the agent can correct ``was`` in one
        step (plan E3). Never stored, never logged.
        """
        return tuple(
            (
                edit.local_id,
                edit.problem
                + (f" -- the tree holds {edit.current!r}" if edit.current is not None else ""),
            )
            for edit in self.edits
            if edit.problem
        )

    @property
    def media_problems(self) -> tuple[tuple[str, str], ...]:
        """``(media id, reason)`` for every media entry refused. ⛔ Path-free (Y4)."""
        return tuple((state.local_id, state.problem) for state in self.media if state.problem)

    def media_states(self) -> dict[str, MediaState]:
        return {state.local_id: state for state in self.media}

    def by_local_id(self) -> dict[str, Resolved]:
        return {node.local_id: node for node in self.nodes}

    def edit_states(self) -> dict[str, EditState]:
        return {edit.local_id: edit for edit in self.edits}


def unappliable_message(pairs: Sequence[tuple[str, str]]) -> str:
    """⛔ The refusal for edits the tree refuses. **ONE copy**, proposal and approval."""
    named = "; ".join(f"{local}: {reason}" for local, reason in pairs)
    return (
        f"these edits cannot be applied to the tree as it is now -- {named}. "
        "Nothing was written. Read the record again with read_record and propose "
        "again with the values it shows."
    )


def already_cited_message(pairs: Sequence[tuple[str, str]]) -> str:
    """⛔ The refusal for a citation attached to a record that already holds it. **ONE copy.**

    ⭐ Used at PROPOSAL time (``propose_document``, from ``/resolve``'s answer) and
    at APPROVAL time (``Resolution.refusal``), so the two cannot word it
    differently. Each ``(citation, target)`` pair is named, because the caller has
    to find that one target in one ``attach_to`` to fix it.
    """
    named = ", ".join(f"{citation} on {target}" for citation, target in pairs)
    return (
        f"these citations are already attached to these records: {named}. "
        "Gramps does not attach a citation to a record twice, so the approval "
        "dialog would show an attachment that is never made. Nothing was written. "
        "Drop each of those targets from that citation's 'attach_to' and propose "
        "again; list_citations shows what a record already cites."
    )


def source_already_cited_warning(entry: SourceAlreadyCited) -> str:
    """⛔ The agent's warning for one #328 entry. **ONE copy**, ASCII only.

    A warning, not a refusal: the proposal is stored. It names only the agent's
    own local id and public Gramps IDs.
    """
    target = entry.target
    # ⛔ The value to DROP is the local id ``attach_to`` holds, quoted as a
    # literal; the record is named by its Gramps ID everywhere else.
    return (
        f"{entry.kind} {target} already cites source {entry.source} through "
        f"{', '.join(entry.through)}. Citation {entry.citation} adds another citation "
        f"of that source to it. If it records the same thing, drop "
        f"'{entry.target_local}' from {entry.citation}'s attach_to; list_citations "
        f"shows what {target} already cites. A different page or image can be a real "
        "second citation."
    )


def source_already_cited_fact(entry: SourceAlreadyCited) -> str:
    """The dialog's line for one #328 entry: a fact, never a warning (OQ4)."""
    return f"already cites {entry.source} through: {', '.join(entry.through)}"


def requested(graph: Graph) -> tuple[Requested, ...]:
    """Every node carrying a ``gramps_id``, as (local id, Gramps ID, kind).

    Pure, so the accessor can be handed a list of lookups rather than a graph to
    interpret.
    """
    # ⛔ **Driven off ``ATTACHABLE``, not one branch per kind.**
    #
    # ⚠️ This was four hand-written loops, and a fifth kind would have been a fifth
    # branch -- in a function whose omission is silent, because a kind nobody walks
    # simply never resolves and its ``gramps_id`` is ignored rather than refused.
    # **A sixth kind now inherits this by being declared.**
    out: list[Requested] = []
    for group, one in ATTACHABLE.items():
        for entry in _entries(graph, group):
            if entry.get("gramps_id"):
                out.append(Requested(str(entry.get("id") or one), str(entry["gramps_id"]), one))
    return tuple(out)


def edit_targets(graph: Graph) -> tuple[Requested, ...]:
    """The record every edit changes, as ``Requested(edit id, Gramps ID, kind)``.

    ⭐ **Resolved by the same lookup as a node** (plan C2, ruling 1), so a private
    target is refused by name and a missing one reported missing, for free.
    """
    return tuple(
        Requested(str(edit["id"]), str(edit["gramps_id"]), str(field_kind(edit["field"])))
        for edit in graph.edits
    )


LINKED_SUFFIX = ":event"
"""The synthetic local id of the event a share or a removal names: ``<edit id>:event``."""


def link_targets(graph: Graph) -> tuple[Requested, ...]:
    """The SECOND record each link edit names (plan G4), in graph order.

    The ``event`` of a share or removal, as ``<edit id>:event``; the ``child`` of a
    ``remove_child`` or ``child_relation`` (PR 2), as ``<edit id>:child``; the
    ``from`` record of a ``remove_citation`` (PR 3), of kind ``from_kind``, as
    ``<edit id>:from``; the ``person`` of an ``add_parent`` (M7 PR A), as
    ``<edit id>:person``.

    ⭐ **Resolved by the same lookup as every edit target**, so a private event or
    child the agent named is refused by name and a missing one reported missing
    (ruling 1). Each resolves with ``purpose="edit"`` and never appears under
    ATTACHING TO EXISTING. ``parse`` refuses a graph whose own local ids include
    a synthetic one, so the two can never share a key in ``Resolution.by_local_id``.
    """
    out: list[Requested] = []
    for edit in graph.edits:
        if edit.get("field") in (SHARE_EVENT, REMOVE_EVENT):
            out.append(Requested(str(edit["id"]) + LINKED_SUFFIX, str(edit["event"]), "event"))
        elif edit.get("field") in (REMOVE_CHILD, CHILD_RELATION):
            out.append(Requested(str(edit["id"]) + CHILD_SUFFIX, str(edit["child"]), "person"))
        elif edit.get("field") == REMOVE_CITATION:
            out.append(
                Requested(str(edit["id"]) + FROM_SUFFIX, str(edit["from"]), str(edit["from_kind"]))
            )
        elif edit.get("field") == ADD_PARENT:
            out.append(Requested(str(edit["id"]) + PERSON_SUFFIX, str(edit["person"]), "person"))
    return tuple(out)


def _entries(graph: Graph, group: str) -> tuple[dict[str, Any], ...]:
    """The nodes in one group, as a sequence whatever its shape.

    ⚠️ ``source`` is a single node rather than a list -- the one structural
    exception in the graph -- and it is smoothed over HERE so that everything
    walking ``ATTACHABLE`` does not each have to know it.
    """
    value = getattr(graph, group, None)
    if value is None:
        return ()
    if isinstance(value, dict):
        return (value,)
    return tuple(value)


def dropped_fields(entry: dict[str, Any]) -> tuple[str, ...]:
    """Descriptive fields present on a node that already exists, so not applied."""
    if not entry.get("gramps_id"):
        return ()
    return tuple(field for field in IGNORED_WHEN_ATTACHING if entry.get(field))


class GraphInvalid(ValueError):
    """The graph could not be used as given. The message names the reason."""


@dataclass(frozen=True)
class Graph:
    """A document's findings. Every collection is optional except ``people``."""

    people: tuple[dict[str, Any], ...] = ()
    places: tuple[dict[str, Any], ...] = ()
    events: tuple[dict[str, Any], ...] = ()
    source: dict[str, Any] | None = None
    citations: tuple[dict[str, Any], ...] = ()
    families: tuple[dict[str, Any], ...] = ()
    notes: tuple[dict[str, Any], ...] = ()
    raw: dict[str, Any] = field(default_factory=dict)
    edits: tuple[dict[str, Any], ...] = ()
    """Changes to records already in the tree, one field each (plan C2).

    ⛔ **Operations, not nodes.** They never go through ``requested``,
    ``_claim_the_record`` or ``ATTACHABLE``; ``edit_targets`` names what they
    change."""
    media: tuple[dict[str, Any], ...] = ()
    """Files already on disk, each linked to records in this graph (plan M9).

    ⛔ **Creations, not nodes.** A media entry is never requested, claimed or
    attached to; its ``attach_to`` names citation, event and person nodes."""

    def as_dict(self) -> dict[str, Any]:
        """The graph as it arrived, for storing and for handing to the writer."""
        return dict(self.raw)


def _sequence(body: dict[str, Any], key: str) -> tuple[dict[str, Any], ...]:
    value = body.get(key) or []
    if not isinstance(value, list):
        raise GraphInvalid(f"{key!r} must be a list, not {type(value).__name__}")
    for item in value:
        if not isinstance(item, dict):
            raise GraphInvalid(f"every entry in {key!r} must be an object")
    return tuple(value)


NODE_KEYS = {
    "people": {"id", "given", "surname", "gender"},
    "places": {"id", "title", "type", "parent"},
    "events": {"id", "type", "date", "place", "people", "family", "role", "description"},
    "source": {"id", "title", "author", "pubinfo"},
    "citations": {"id", "source", "page", "attach_to"},
    "families": {"id", "parents", "children"},
    "notes": {"text", "type", "attach_to"},
}
"""⛔ **Exactly what each node group accepts. Anything else is REFUSED, by name.**

⚠️ **Refused rather than ignored, and rather than warned.** An unrecognised key
used to be dropped in silence: ``people[].events`` -- a natural guess, being the
reverse of the supported ``events[].people`` -- created no link, raised nothing,
and appeared nowhere in the approval dialog. The owner then approved a preview
that was **accurate about what would be written and silent about the fact he had
asked for something else.** A warning would be the same silence one indirection
away, because a warning in a log nobody reads is not told to anybody.

⭐ **This is the inverse of R3.** R3 says no byte reaches the tree unrendered;
this says no byte is accepted and then quietly dropped. One slightly wrong key is
the likeliest way a real document loses a fact.

⚠️ ``gramps_id`` is deliberately absent from every set and allowed separately:
the kinds that may not carry one are refused by ``ATTACHABLE``'s complement,
whose message says *why* rather than merely *unknown key*. **A general check must
not shadow a specific refusal.**
"""


def _only_known_keys(group: str, index: int, entry: Any) -> None:
    """⛔ Refuse a key this group does not accept, naming the key AND the node.

    ⚠️ The caller has to find one node in its own graph to fix it, so the message
    carries the group, which entry it was, that entry's ``id`` when it has one,
    and what the group does accept.
    """
    if not isinstance(entry, dict):
        return
    allowed = NODE_KEYS[group] | {"gramps_id"}
    unknown = sorted(key for key in entry if key not in allowed)
    if not unknown:
        return
    named = entry.get("id")
    where = f"{group}[{index}]" + (f" (id {named!r})" if isinstance(named, str) and named else "")
    raise GraphInvalid(
        f"{where} carries "
        + ("keys " if len(unknown) > 1 else "a key ")
        + ", ".join(repr(key) for key in unknown)
        + f", which {group!r} does not accept. It would have been dropped in "
        f"silence and nothing in the approval dialog would have shown that you "
        f"asked for it. {group!r} accepts: "
        + ", ".join(repr(key) for key in sorted(NODE_KEYS[group] | {"gramps_id"}))
        + "."
    )


def note_type_of(note: dict[str, Any], where: str = "a note") -> str:
    """⛔ The type this note WILL BE WRITTEN WITH, or a refusal naming the set.

    ⭐ **One function, used by the parser and by both render sites**, so what the
    approval names and what the writer writes cannot be two answers. The
    preview/writer disagreement is this project's most-recorded defect class and
    it is made by having two of these.

    ⚠️ **The default is the ABSENCE OF THE KEY, never falsiness.** The natural
    spelling -- ``if not value or value in TABLE`` -- is the shape the retired
    ``schema._note_type_unknown`` used, and it was safe there only because that
    module's ``_text`` had already coerced. Copied here without that coercion it reads
    ``type: []`` and ``type: 0`` as *omitted* and silently writes a transcript,
    which is a chosen value becoming a default without anybody being told. ⛔ A
    present ``type`` that is not an accepted string is refused; only an absent one
    defaults.

    ⚠️ **A ``type`` must BE a string, checked before anything is done with it.**
    The graph arrives as JSON, and the parser otherwise checks only that a node is
    an object with known keys, so ``type: []`` and ``type: 42`` are both
    reachable. ``local``, ``source_id`` and ``referenced`` already take exactly
    this check; this is the fourth.
    """
    if "type" not in note:
        return DEFAULT_NOTE_TYPE
    wanted = note["type"]
    if not isinstance(wanted, str):
        raise GraphInvalid(
            f"{where} carries a 'type' of {type(wanted).__name__}, and a note type "
            f"must be a string. Leave 'type' out and the note is written as a "
            f"{DEFAULT_NOTE_TYPE}, which is what every note this route wrote before "
            f"'type' existed."
        )
    if wanted not in NOTE_TYPES:
        raise GraphInvalid(
            f"{where} asks for the note type {wanted!r}, which is not one Gramps "
            f"offers wherever a note can be edited, so you could not correct it by "
            f"hand afterwards. 'notes' accepts a 'type' of: "
            + ", ".join(sorted(NOTE_TYPES))
            + f". Leaving it out writes a {DEFAULT_NOTE_TYPE}."
        )
    return wanted


def place_type_of(place: dict[str, Any], where: str = "a place") -> str | None:
    """⛔ The type this NEW place will be written with, ``None`` for none, or a refusal.

    ⭐ **One function, used by the parser and by every render site**, in the
    ``note_type_of`` shape, so what the approval names and what the writer
    writes cannot be two answers.

    ⚠️ **Absence is the only "none", never falsiness.** ``type: []`` and
    ``type: 0`` are a chosen value, not an omitted one, and are refused. Unlike a
    note there is no default type: an absent ``type`` writes no type, which is
    what every place this route wrote before the key existed.

    ⚠️ An ATTACHED place's ``type`` is not asked about here: it is dropped and
    shown as dropped, like every other descriptive field of an existing record.
    """
    if "type" not in place:
        return None
    wanted = place["type"]
    if not isinstance(wanted, str):
        raise GraphInvalid(
            f"{where} carries a 'type' of {type(wanted).__name__}, and a place type "
            "must be a string. Leave 'type' out to write the place with no type."
        )
    if wanted not in PLACE_TYPES:
        raise GraphInvalid(
            f"{where} asks for the place type {wanted!r}, which is not one Gramps "
            "offers. 'places' accepts a 'type' of: "
            + ", ".join(sorted(PLACE_TYPES))
            + ". Leave it out to write the place with no type."
        )
    return wanted


LOOKUP_TOOLS = {
    "person": "find_people",
    "place": "find_place",
    "source": "find_source",
    "family": "find_families",
    "event": (
        "list_events for a person's own events, or find_families then "
        "list_family_events for a couple's -- a marriage is owned by the family, "
        "not by either spouse"
    ),
    "citation": "find_citation",
}
"""Which tool finds a record of each kind. ⛔ **One entry per ``ATTACHABLE`` kind.**

⚠️ The refusal used to name ``find_people / find_place / find_source`` only, so a
caller with an unresolvable event or family id was told to use tools that cannot
find one. Events and families became attachable without this sentence moving.
"""


def how_to_resolve_them() -> str:
    """⛔ What to do about a ``gramps_id`` that did not resolve. **ONE copy.**

    ⚠️ **Two messages said this, and one of them was wrong.** The MCP tool and
    ``Resolution.refusal()`` carried the same sentence by duplication rather than
    by sharing it, which is the drift shape: the advice had to change when events
    became attachable and only the tool description was updated.

    ⛔ **The second half was not merely under-specified, it was harmful.** It said
    *"leave gramps_id out to create a new record"*, and following that literally
    on an event being cited produces a second copy of that event -- the exact
    duplication this whole feature exists to prevent, recommended by the feature's
    own refusal text.

    ⭐ **The rule is ONE property, not a branch per kind:** *dropping the
    ``gramps_id`` creates a new record, and that is right only when the node also
    DESCRIBES one.* Measured, rather than assumed -- a node carrying nothing but a
    ``gramps_id`` renders as ``Person (no name given)``, ``Place ?``, ``Source
    Untitled document`` or ``Event  Event`` once the id is dropped. Only a family
    refuses, because it requires parents, children or an id to be written at all.

    ⚠️ So events are **not** the sole exception, though they are the sharpest one:
    an attached event cannot carry content by construction, since its type, date,
    place and description are read from the tree and dropped from the payload.
    Stating the property this way means a sixth attachable kind inherits the
    correct half by its nature rather than by someone remembering it.
    """
    named = "; ".join(f"{kind} -> {tool}" for kind, tool in sorted(LOOKUP_TOOLS.items()))
    return (
        "Look it up again -- an id that does not resolve is usually stale or "
        f"mistyped, and these are the tools that find one: {named}. "
        "Do NOT simply leave the gramps_id out. That creates a NEW record, which "
        "is right only when the node also describes one -- a person with a name, "
        "a place with a title. A node whose only content was the gramps_id "
        "becomes an empty placeholder; and an attached event carries no content "
        "at all, because its type, date and place are read from the tree -- so "
        "dropping its id writes a second copy of the very event you were citing."
    )


def _writes_anything(
    groups: tuple[tuple[str, Sequence[dict[str, Any]]], ...],
    source: dict[str, Any] | None,
) -> bool:
    """⛔ Does this graph produce **at least one committed change**?

    ⭐ **The rule that replaces ``people`` non-empty**, which was a PROXY for it.
    The proxy answered its own question correctly and then answered a different
    one once events became attachable: a graph naming a source, a citation and an
    existing event has plenty to write and no person in it, and was refused as
    having *"nothing to write"*. Third proxy of its kind on this project.

    A committed change is either:

    * a **created** node -- any node in any group with no ``gramps_id``. Notes
      never carry one, so any note is a creation; or
    * an **attachment edge** that lands on something -- a citation's
      ``attach_to``, or children joining a family. (A note's ``attach_to`` is
      already covered: the note itself is created.)

    ⚠️ ``events[].people`` and ``events[].family`` are deliberately NOT listed.
    They exist only on a *created* event -- ``parse`` refuses them on an attached
    one -- so the created event already made this true, and listing them would be
    a second reason for a fact already covered.

    ⛔ **This does NOT ask whether created objects are REACHABLE.** A source
    nobody cites is created and reachable in Gramps' own lists; a note attached to
    nothing is an orphan, and orphans are real enough here that ``find_orphans``
    exists. Those two want opposite answers, so reachability is not a uniform
    property and does not belong bolted onto this one -- it is filed separately.
    """
    for _group, items in groups:
        for item in items:
            if not item.get("gramps_id"):
                return True
    if source is not None and not source.get("gramps_id"):
        return True
    # ⛔ ``attach_to`` is BACK, and its premise is the reverse of the one that
    # removed it. It was dead code while no node carrying ``attach_to`` could
    # carry a ``gramps_id`` -- any such node was already counted as created above.
    # **Citations are now attachable**, so an existing citation attached to an
    # existing person is a committed change with nothing created anywhere in the
    # graph -- the motivating shape -- and without this it was refused as
    # *"would not change the tree"*.
    #
    # ⭐ ``children`` IS reachable for the same kind of reason: an existing family
    # gaining existing people is a committed change with nothing created.
    for _group, items in groups:
        for item in items:
            if item.get("children") or item.get("attach_to"):
                return True
    return False


def _claim_the_record(
    claimed: dict[tuple[str, str], str],
    group: str,
    kind: str,
    local: str,
    entry: dict[str, Any],
) -> None:
    """⛔ One local id per resolved record. Refuses the second claim, naming both.

    ⭐ **Driven off ``ATTACHABLE``**, so a sixth attachable kind inherits the rule
    rather than needing a branch here. A group that cannot carry a ``gramps_id``
    is refused earlier and never reaches this.

    ⚠️ The message names **both local ids and the ``gramps_id`` they share**,
    because the caller has to find two nodes in its own graph to fix it and
    "duplicate gramps_id" alone does not say which two.
    """
    if group not in ATTACHABLE:
        return
    gramps_id = entry.get("gramps_id")
    if not gramps_id:
        return
    key = (kind, str(gramps_id))
    first = claimed.get(key)
    if first is not None:
        raise GraphInvalid(
            f"the local ids {first!r} and {local!r} both name {kind} "
            f"{str(gramps_id)!r}. One local id per record: give the {kind} a "
            f"single id and point everything at it, because two ids for one "
            f"record make the approval dialog and the write disagree about how "
            f"many times something is attached."
        )
    claimed[key] = local


def parse(body: Any, *, writes: bool = True, bound: bool = False) -> Graph:
    """Validate a graph, or refuse it saying which part is wrong.

    ⚠️ **Every reference is checked here, before the transaction opens.** A local
    id that resolves to nothing is a caller error, and finding it half way
    through a write means an aborted transaction and a message from Gramps rather
    than a message from us.

    ⛔ **``bound`` names which of the two edit shapes this is** (plan C2, review r4
    finding 2). Unbound, the default, is the AGENT's graph: a removal carrying
    ``matched`` is refused, because only the server sets it. Bound is the STORED
    graph: every removal must carry ``matched``. A graph with no removal parses
    the same either way.
    """
    if isinstance(body, (bytes, bytearray)):
        if len(body) > MAX_GRAPH_BYTES:
            raise GraphInvalid(f"the graph is larger than {MAX_GRAPH_BYTES} bytes")
        try:
            body = json.loads(body.decode("utf-8"))
        except Exception as failure:
            raise GraphInvalid(f"the body is not JSON: {failure}") from failure

    if not isinstance(body, dict):
        raise GraphInvalid("the graph must be a JSON object")

    # ⛔ **An unknown top-level key drops a WHOLE GROUP in silence**, which is the
    # worst version of this: ``peple`` or ``event`` costs every node in it, and
    # the preview is entirely consistent about the nodes that survived.
    # ⭐ ``edits`` is the one top-level key that is not a node group (plan C2):
    # operations on records already in the tree, with their own key table.
    # ⭐ ``media`` likewise (plan M9): files already on disk, with their own keys.
    unknown_groups = sorted(
        key for key in body if key not in GROUPS and key != "edits" and key != MEDIA
    )
    if unknown_groups:
        raise GraphInvalid(
            "the graph carries "
            + ("keys " if len(unknown_groups) > 1 else "a key ")
            + ", ".join(repr(key) for key in unknown_groups)
            + ", which is not a node group. Everything in it would have been "
            "dropped in silence. The groups are: "
            + ", ".join(repr(group) for group in GROUPS)
            + "."
        )

    people = _sequence(body, "people")
    places = _sequence(body, "places")
    events = _sequence(body, "events")
    citations = _sequence(body, "citations")
    families = _sequence(body, "families")
    notes = _sequence(body, "notes")
    edits = _sequence(body, "edits")
    media = _sequence(body, MEDIA)
    # ⛔ **One tool's operations per graph** (plan M9): ``propose_media`` refuses
    # ``edits`` and every edit tool refuses ``media``, so a graph carrying both
    # reached here only around them, and is refused rather than written half
    # under each tool's rules.
    if edits and media:
        raise GraphInvalid(
            "the graph carries both 'edits' and 'media'. Link files with propose_media "
            "and change records with the edit tools, in separate proposals."
        )

    source = body.get("source")
    if source is not None and not isinstance(source, dict):
        raise GraphInvalid("'source' must be an object")
    if source is not None:
        # ⛔ The source is a single node rather than a list -- the one structural
        # exception in the graph -- so it needs its own call. Index 0 because
        # there is only ever one.
        _only_known_keys("source", 0, source)

    # ⛔ **Notes too.** They are the one group with no ``id``, so a caller giving
    # them one -- which is the natural habit, every other node has one -- was
    # having it silently dropped. Refused now, and the message says what a note
    # accepts.
    for index, one_note in enumerate(notes):
        _only_known_keys("notes", index, one_note)
        # ⛔ **Validated here, so the preview can render it without asking again.**
        # A note has no ``id``, so its index is the only thing that can name it.
        note_type_of(one_note, f"notes[{index}]")

    known: set[str] = set()
    # ⛔ **ONE local id per resolved record.** ``(kind, gramps_id) -> the local id
    # that claimed it first``, so a second claim can name both in the refusal.
    #
    # ⚠️ **Refused at the door rather than tolerated and deduplicated downstream,
    # because the alias is a TWO-SIDED description and every consumer has to
    # defend against it separately.** It produced two defects on one branch: the
    # writer attached a citation twice (fixed by routing the attach path through
    # ``_unique``), and then the preview rendered it twice while the writer wrote
    # once -- the preview/writer disagreement class, created *by* the first fix,
    # because correcting one side of a two-sided description is what makes that
    # class. Refusing removes the two-sidedness: neither renderer nor writer can
    # disagree about an input the parser never accepted.
    #
    # ⭐ The alias is reachable, and it is the ordinary census shape: a document
    # naming one person twice -- as head of household, then again in a
    # relationship column -- gives an agent building from two places in the page
    # two locals carrying one ``gramps_id``.
    seen_gramps: dict[tuple[str, str], str] = {}
    kind_of: dict[str, str] = {}
    """Which kind each local id names, so an edge can be checked for TYPE and not
    merely for existence."""
    for group, items in (
        ("people", people),
        ("places", places),
        ("events", events),
        ("citations", citations),
        ("families", families),
    ):
        for index, item in enumerate(items):
            _only_known_keys(group, index, item)
            local = item.get("id")
            if not local:
                raise GraphInvalid(f"every entry in {group!r} needs an 'id'")
            if not isinstance(local, str):
                raise GraphInvalid(f"the id {local!r} in {group!r} must be a string")
            if local in known:
                raise GraphInvalid(f"the local id {local!r} is used more than once")
            known.add(local)
            # ⚠️ ``group[:-1]`` is a naive singulariser and it was wrong for
            # families -- it produced "familie". Nothing referenced a family
            # until events gained one, so the bug sat here unreachable: a rule
            # whose definition comes from the SPELLING rather than from the
            # vocabulary, right up until a new spelling arrives.
            kind_of[local] = {"people": "person", "places": "place", "families": "family"}.get(
                group, group[:-1]
            )
            _claim_the_record(seen_gramps, group, kind_of[local], local, item)
    if source is not None:
        # ⛔ Held to the SAME rule as every other node group. A source carrying a
        # ``gramps_id`` but no ``id`` used to be accepted, and a non-string id
        # too: ``requested`` then invented or stringified a local id while
        # ``preview`` kept the original, so the same source was rendered under
        # BOTH headings -- attaching to one that exists and creating a new one --
        # while the writer only ever attached. A preview that describes two
        # operations when one will run is the defect A1 exists to prevent.
        source_id = source.get("id")
        if not source_id:
            raise GraphInvalid("the source needs an 'id', like every other node")
        if not isinstance(source_id, str):
            raise GraphInvalid(f"the source id {source_id!r} must be a string")
        if source_id in known:
            raise GraphInvalid(f"the local id {source_id!r} is used more than once")
        known.add(source_id)
        kind_of[source_id] = "source"
        # ⛔ The source goes through the same claim, though it is a single node
        # and cannot collide with itself today. Driving it off ``ATTACHABLE``
        # rather than exempting it means a second source node -- if the graph
        # ever grows one -- inherits the rule instead of needing to be
        # remembered.
        _claim_the_record(seen_gramps, "source", "source", source_id, source)

    # ⭐ **An edit's id lives in the graph's ONE local-id namespace** (plan C2),
    # so a citation can name an added alternate name and a collision with a node
    # is refused like any other. Registered here, before any edge is checked;
    # the edit's own fields are checked after the structural refusals below.
    for index, edit in enumerate(edits):
        local = edit.get("id")
        if not local:
            raise GraphInvalid(f"edits[{index}] needs an 'id', like every other entry")
        if not isinstance(local, str):
            raise GraphInvalid(f"the id {local!r} in 'edits' must be a string")
        if local in known:
            raise GraphInvalid(f"the local id {local!r} is used more than once")
        known.add(local)
        kind_of[local] = "name" if edit.get("field") == ADD_NAME else "edit"

    # ⭐ **A media entry's id lives in the same namespace** (plan M9), so a
    # collision with a node or an edit is refused like any other.
    for index, entry in enumerate(media):
        local = entry.get("id")
        if not local:
            raise GraphInvalid(f"media[{index}] needs an 'id', like every other entry")
        if not isinstance(local, str):
            raise GraphInvalid(f"the id {local!r} in 'media' must be a string")
        if local in known:
            raise GraphInvalid(f"the local id {local!r} is used more than once")
        known.add(local)
        kind_of[local] = MEDIA

    def check(where: str, referenced: Any, *, must_be: str | None = None) -> None:
        """A reference must exist, and where the writer needs one kind, BE it.

        ⛔ **Existence alone is not enough**, and the gap was not theoretical: an
        event naming a PERSON id as its ``place`` passed validation, and the
        writer then stored that person's handle in ``Event.place_handle``. Gramps
        would hold an event pointing at a person as though it were a place --
        silent structural corruption that no dialog could show, because the
        preview renders the graph's intent rather than the writer's mistake.
        """
        if referenced is None:
            return
        if not isinstance(referenced, str) or referenced not in known:
            raise GraphInvalid(f"{where} refers to {referenced!r}, which is not in this graph")
        if must_be is not None and kind_of.get(referenced) != must_be:
            raise GraphInvalid(
                f"{where} refers to {referenced!r}, which is a "
                f"{kind_of.get(referenced)} and not a {must_be}"
            )

    # ⛔ A family that names nobody and no gramps_id is never written -- the
    # writer skips it at ``if not parents and not children`` -- while the preview
    # promises to create it. **That divergence produced an ORPHAN EVENT**: the
    # marriage was created, the family was not, and the approved text said
    # otherwise. Refusing here is the honest end of it, and it also closes the
    # older case where an empty family node silently wrote nothing at all.
    for family in families:
        # ⛔ Members that are USABLE, not merely present.
        #
        # ⚠️ Testing the lists for truthiness left the refusal bypassable by a
        # single JSON null: ``parents: [null]`` is a non-empty list, so the check
        # passed -- and the writer then drops the null, skips the now-empty
        # family, and any event targeting it orphans, with the preview having
        # promised both. **A guard defeated by a value the writer silently
        # discards.**
        members = [
            member
            for member in list(family.get("parents") or []) + list(family.get("children") or [])
            if str(member or "").strip()
        ]
        if family.get("gramps_id") or members:
            continue
        raise GraphInvalid(
            f"family {family.get('id')!r} names no parents, no children and no "
            "gramps_id, so nothing would be written for it. Give it somebody, or "
            "leave it out."
        )

    # ⛔ A null or blank entry is refused in EVERY list of local ids, not just
    # the one a reviewer last pointed at.
    #
    # ⚠️ **Fixing this per-list did not fix it.** ``parents``/``children`` were
    # hardened first; the very next round found the identical bypass in an
    # event's ``people`` -- ``[null]`` is a non-empty list, ``check`` treats a
    # null as absent, and the writer drops it at ``handles.get(None)``.
    # **Anything the writer discards without saying so is something the preview
    # can promise and the write can skip**, which is the whole of #106, so the
    # rule is applied to the vocabulary rather than to the instance.
    for holder, slots, what in (
        (families, ("parents", "children"), "family"),
        (events, ("people",), "event"),
        (citations, ("attach_to",), "citation"),
        (notes, ("attach_to",), "note"),
    ):
        for entry in holder:
            for slot in slots:
                for member in entry.get(slot) or []:
                    if not str(member or "").strip():
                        raise GraphInvalid(
                            f"{what} {entry.get('id')!r} lists an empty entry in "
                            f"{slot!r}, which would be silently dropped. Name "
                            "something, or shorten the list."
                        )

    for event in events:
        # ⛔ **An ATTACHED event may not also name participants.**
        #
        # ⚠️ Without this the graph parsed, the preview rendered a ``+`` for the
        # event under each named person, and the writer's attach path skipped both
        # the person ``EventRef`` loop and the deferred family attachment
        # entirely -- **so the owner approved a relationship that was never
        # written.** That is the preview and the writer disagreeing, which is the
        # class this project has six recorded instances of, in code added for the
        # feature above.
        #
        # ⭐ **Refused rather than dropped-and-reported.** Dropping would leave the
        # caller believing it can express participation on an existing event and
        # leave the rendering to suppress separately; refusing makes the
        # disagreement impossible rather than merely announced, and the message
        # says what to do instead.
        if event.get("gramps_id") and (
            event.get("people") or event.get("family") or event.get("role")
        ):
            raise GraphInvalid(
                f"event {event.get('id')!r} names an existing event by gramps_id and "
                "also names 'people', 'family' or 'role'. An event already in the "
                "tree keeps the participants it has -- attach a citation or a note "
                "to it instead, and drop those fields. To add or remove a person on "
                "an existing event, use propose_links."
            )
        check(f"event {event.get('id')!r}'s place", event.get("place"), must_be="place")
        for person in event.get("people") or []:
            check(f"event {event.get('id')!r}", person, must_be="person")
        # ⭐ A marriage belongs to a FAMILY, and until now nothing could say so.
        check(f"event {event.get('id')!r}'s family", event.get("family"), must_be="family")
        # ⛔ A role with nobody to carry it is a role that gets discarded.
        #
        # ⚠️ The FAMILY reference's role is fixed at ``FAMILY`` -- it must be, or
        # two inputs render identically and write differently -- so a role on an
        # event with no ``people`` reaches nothing at all. The preview promised
        # "as Witness" and the writer applied it nowhere: **the approved account
        # and the write disagreeing for the third time on this branch**, which is
        # what #106 is filed about.
        role = str(event.get("role") or "").strip()
        carriers = [who for who in (event.get("people") or []) if str(who or "").strip()]
        if role and role.casefold() != "primary" and not carriers:
            raise GraphInvalid(
                f"event {event.get('id')!r} gives the role {role!r} but names no "
                "people, so nothing would carry it -- a family's own reference "
                "always uses the family role. Name the people it applies to, or "
                "leave the role out."
            )
    for citation in citations:
        # ⛔ **An ATTACHED citation may not name a ``source``.** Its source is
        # part of the claim it already makes; sending one would point that claim
        # at another document. Refused rather than dropped, for the reason
        # ``role`` on an attached event is: a dropped field leaves the caller
        # believing it can express the thing.
        if citation.get("gramps_id") and citation.get("source") is not None:
            raise GraphInvalid(
                f"citation {citation.get('id')!r} names an existing citation by "
                "gramps_id and also names a 'source'. A citation already in the tree "
                "keeps the source it cites -- drop 'source', or leave gramps_id out "
                "to create a new citation of that source."
            )
        check(
            f"citation {citation.get('id')!r}'s source",
            citation.get("source"),
            must_be="source",
        )
        for target in citation.get("attach_to") or []:
            check(f"citation {citation.get('id')!r}", target)
            # ⛔ **Only a person, place, event or family can HOLD a citation.**
            #
            # ⚠️ This was "unconstrained on purpose", and the purpose was wrong for
            # two kinds. In Gramps 6.0.8 ``Citation`` and ``Source`` inherit
            # ``IndirectCitationBase``, which has no ``add_citation``: the writer's
            # ``_attach`` raises inside its ``try/except: traceback.print_exc()``,
            # so an edge the preview showed is never written. Refused here so the
            # dialog cannot promise it.
            target_kind = kind_of.get(target)
            # ⛔ **An edit other than an added alternate name holds nothing to
            # cite** (plan C2, OQ-3): a changed given name or surname belongs to
            # the primary name, and a removed name is leaving the record.
            if target_kind == "edit":
                raise GraphInvalid(
                    f"citation {citation.get('id')!r} attaches to {target!r}, which is "
                    "an edit to an existing record. Only an 'add_alternate_name' edit "
                    "can be cited, by putting its id in 'attach_to'; to cite the "
                    "person, name the person."
                )
            if target_kind not in CITATION_TARGET_KINDS:
                raise GraphInvalid(
                    f"citation {citation.get('id')!r} attaches to {target!r}, which "
                    f"is a {target_kind}. A citation can be attached only to a "
                    + ", ".join(CITATION_TARGET_KINDS)
                    + f" -- Gramps gives a {target_kind} nowhere to hold one, so the "
                    "approval dialog would show an attachment that is never written."
                )
    # ⛔ **A place's ``parent`` is ONE local id naming a place, on a NEW place.**
    #
    # The writer gives a new place one ``PlaceRef`` to its parent, creating the
    # parent first when it is new too. An ATTACHED place is never modified, so it
    # cannot gain a parent: refused rather than dropped, for the reason ``source``
    # on an attached citation is -- a dropped field leaves the caller believing it
    # can express the thing.
    new_place_parent: dict[str, str] = {}
    for place in places:
        named = place.get("id")
        if place.get("gramps_id"):
            if "parent" in place:
                raise GraphInvalid(
                    f"place {named!r} names an existing place by gramps_id and also "
                    "names a 'parent'. A place already in the tree keeps where it "
                    "sits -- drop 'parent', or leave gramps_id out to create a new "
                    "place inside that parent."
                )
            continue
        place_type_of(place, f"place {named!r}")
        if "parent" not in place:
            continue
        parent = place["parent"]
        # ⛔ **The SHAPE first, the way ``place_type_of`` checks a ``type``.**
        # ``check`` treats ``None`` as absent and returns, so ``parent: null``
        # parsed, both previews rendered "inside None", and the writer refused
        # the document inside the transaction -- after the owner approved it.
        if not isinstance(parent, str) or not parent.strip():
            raise GraphInvalid(
                f"place {named!r}'s 'parent' is {parent!r}, which is not in this graph "
                "as a place id. A 'parent' is ONE local id naming a place. Leave "
                "'parent' out to create the place with no enclosing place."
            )
        check(f"place {named!r}'s parent", parent, must_be="place")
        if parent == named:
            raise GraphInvalid(
                f"place {named!r} names itself as its own 'parent'. A place sits "
                "inside a different place."
            )
        new_place_parent[str(named)] = str(parent)
    # ⛔ **No cycle among new places.** The writer creates a parent before its
    # child, which has no order to follow around a loop. Only NEW places can be in
    # one: an attached place may not carry a ``parent`` at all (refused above).
    for start in new_place_parent:
        walked = [start]
        here = new_place_parent.get(start)
        while here is not None:
            if here in walked:
                loop = walked[walked.index(here) :] + [here]
                raise GraphInvalid(
                    "these places name each other as 'parent' in a loop: "
                    + " -> ".join(repr(one) for one in loop)
                    + ". A place cannot sit inside itself, however many steps away."
                )
            walked.append(here)
            here = new_place_parent.get(here)
    for family in families:
        for parent in family.get("parents") or []:
            check(f"family {family.get('id')!r}'s parent", parent, must_be="person")
        for child in family.get("children") or []:
            check(f"family {family.get('id')!r}'s child", child, must_be="person")
    for note in notes:
        for target in note.get("attach_to") or []:
            check("a note", target)
            # ⛔ A note on an edit has no record to land on that the dialog
            # could name (plan C2): refused by name rather than dropped.
            if kind_of.get(target) in ("edit", "name"):
                raise GraphInvalid(
                    f"a note attaches to {target!r}, which is an edit to an existing "
                    "record. A note cannot be attached to an edit; attach it to the "
                    "person instead."
                )
            # ⛔ M9: nor to a media entry, which the writer gives no note.
            if kind_of.get(target) == MEDIA:
                raise GraphInvalid(
                    f"a note attaches to {target!r}, which is a media entry. A note "
                    "cannot be attached to a linked file; attach it to the citation."
                )

    # ⛔ A ``gramps_id`` on a kind that is always created would be silently
    # ignored, and a field that is silently ignored is a field somebody relies
    # on. Refuse it instead, naming the kind.
    # ⛔ **The COMPLEMENT of ``ATTACHABLE``, computed rather than listed.**
    #
    # ⚠️ Two lists that must stay opposite is two things to keep in step, and this
    # file has already paid for that shape. **Declaring a kind attachable stops it
    # being refused here in the same edit**, and a kind that is neither declared
    # nor refused cannot exist because the set is derived from ``GROUPS``.
    # ⛔ Built HERE, from the parsed values, so every group in ``GROUPS`` is
    # reachable by name rather than by a local variable happening to match.
    #
    # ⚠️ This used ``locals()``, and the failure was silent and immediate: the
    # refusal fired for notes and citations and **not for events**, so a kind
    # removed from ``ATTACHABLE`` was neither resolved nor refused — its
    # ``gramps_id`` simply ignored. Caught by a control that did not fire when it
    # should have, which is the only reason it was found.
    by_group: dict[str, tuple[dict[str, Any], ...]] = {
        "people": people,
        "places": places,
        "events": events,
        "citations": citations,
        "families": families,
        "notes": notes,
        "source": (source,) if isinstance(source, dict) else (),
    }
    missing = set(GROUPS) - set(by_group)
    if missing:  # pragma: no cover -- the consistency test pins this
        raise GraphInvalid(f"internal: no entries mapped for {sorted(missing)}")

    for group, one in GROUPS.items():
        if group in ATTACHABLE:
            continue
        for item in by_group[group]:
            if item.get("gramps_id"):
                raise GraphInvalid(
                    f"{one} {item.get('id')!r} carries a 'gramps_id', but "
                    f"{group} are always created. Only {', '.join(ATTACHABLE)} may "
                    "name something that already exists."
                )

    # ⛔ **AFTER the structural validations, for the same reason the no-write
    # guard is.** Placed before them, a citation that was BOTH sourceless and
    # misspelled reported only the missing source -- so the caller added one,
    # resubmitted, and met the unknown key on the next attempt. **A specific
    # refusal shadowed by a general one**, which is the defect this rule
    # already produced once and which moving the no-write guard was meant to
    # end. Reintroduced here by the fix for the sourceless citation, and
    # caught by review rather than by me.

    # ⛔ **A citation must be able to reach a source, or it writes nothing.**
    #
    # ⚠️ The writer resolves ``handles.get(spec["source"]) or source_handle`` and
    # ``continue``s when both are empty -- so a citation naming no source, in a
    # graph with no top-level ``source``, is silently skipped. The preview
    # meanwhile rendered ``Citation -> None`` and the dialog promised it.
    #
    # ⛔ **A promise the write does not keep, on the surface the whole safety
    # argument rests on.** Refused here so the state cannot occur, rather than
    # taught to one consumer at a time.
    #
    # ⭐ The general shape it came from: the committed-change rule asked whether a
    # node was of a creatable KIND, not whether it could actually be created.
    # A citation never carries a ``gramps_id``, so it counted unconditionally.
    #
    # ⭐ **Skipped for an ATTACHED citation**, which already has its source in the
    # tree and may not name one (refused above). The writer never reaches the
    # source fallback for it.
    for one_citation in citations:
        if one_citation.get("gramps_id"):
            continue
        if not one_citation.get("source") and source is None:
            named = one_citation.get("id")
            raise GraphInvalid(
                f"citation {named!r} names no 'source' and the graph has no "
                "top-level 'source' for it to fall back on, so nothing would be "
                "written for it and the approval dialog would promise a citation "
                "that never happens. Give it a 'source', or add the source node."
            )

    # ⛔ **An ATTACHED citation must reach something: an edge of its own, or a
    # note.** Gated on ``writes`` exactly as the committed-change rule below is.
    #
    # ⚠️ ``_writes_anything`` judges the WHOLE graph, not each attached citation,
    # so one unrelated created node let an edge-less attached citation through --
    # listed as attached, with nothing written for it. A created citation with no
    # edges is still written (it is a new record); an attached one is not.
    #
    # ⭐ **Skipped for a READ.** ``/resolve`` and ``resolve_nodes`` ask what ids
    # point at, and an edge-less attached citation is a valid lookup there.
    #
    # ⛔ M9: the media entries' shape FIRST, so the set below only ever reads a
    # checked ``attach_to``.
    _check_media(media, kind_of, bound=bound)
    if writes:
        noted = {target for one_note in notes for target in (one_note.get("attach_to") or [])}
        # ⭐ M9: an existing citation a media entry links to reaches something.
        noted |= {target for entry in media for target in (entry.get("attach_to") or [])}
        for one_citation in citations:
            if not one_citation.get("gramps_id") or one_citation.get("attach_to"):
                continue
            named = one_citation.get("id")
            if named in noted:
                continue
            raise GraphInvalid(
                f"citation {named!r} names an existing citation by gramps_id and "
                "attaches it to nothing, and no note is attached to it, so nothing "
                "would be written for it while the approval dialog listed it. Give "
                "it an 'attach_to', or leave it out."
            )

    # ⛔ **The edits, after the structural refusals and before the
    # committed-change rule** (plan C2): specific before general.
    _check_edits(edits, bound=bound)
    _check_links(edits, known, events)
    _check_removed_children_not_attached(edits, families, people)
    _check_citation_edits(
        edits,
        known,
        dict(people=people, events=events, families=families, places=places, citations=citations),
    )
    _check_family_edits(edits, known, families)
    _check_name_targets(citations, people, edits, kind_of)

    # ⛔ **LAST, so a specific refusal is never shadowed by this one.**
    #
    # ⚠️ Checked first, it reported *nothing to write* for a graph whose real
    # problem was a refused ``role`` or an unknown key -- true, and useless,
    # because the caller needed the specific fault named. Same rule as
    # ``gramps_id`` passing the unknown-key check so its own refusal survives.

    # ⛔ **At least one committed change** -- skipped only for a READ.
    #
    # ⚠️ ``resolve_nodes`` and the ``/resolve`` route ask *what do these ids point
    # at?* and write nothing, so requiring a committed change of them is a
    # category error. **The old proxy had the same error and simply did not bite**,
    # because a resolution usually names people; replacing it with the honest rule
    # is what exposed it.
    #
    # ⭐ The polarity is deliberate: ``parse`` stays STRICT by default and a
    # reader opts out by name, so a write path added later that forgets gets the
    # strict answer rather than the permissive one.
    #
    # ⚠️ This replaces ``people`` non-empty, which was a proxy for it: a graph of
    # a source, a citation and an existing event writes plenty and names nobody,
    # and was refused as having "nothing to write". A caller's only escape was to
    # bolt on an unrelated person -- who then appeared in the approval dialog,
    # putting a record in front of the owner that had nothing to do with the
    # proposal.
    # ⭐ A non-empty ``edits`` is a committed change by itself (plan C2).
    # ⭐ M9: a non-empty ``media`` is one too: every entry creates a Media.
    if (
        writes
        and not edits
        and not media
        and not _writes_anything(
            (
                ("people", people),
                ("places", places),
                ("events", events),
                ("citations", citations),
                ("families", families),
                ("notes", notes),
            ),
            source if isinstance(source, dict) else None,
        )
    ):
        raise GraphInvalid(
            "this graph would not change the tree. Every node it names already "
            "exists and nothing is attached to any of them, so approving it would "
            "write nothing. Name something to create -- a person, an event, a "
            "source -- or attach a citation or a note to something with "
            "'attach_to'."
        )

    return Graph(
        people=people,
        places=places,
        events=events,
        source=source,
        citations=citations,
        families=families,
        notes=notes,
        raw=body,
        edits=edits,
        media=media,
    )


def media_lexical_key(path: str) -> str:
    """One path's key for the in-graph duplicate check: the text EXACTLY as given.

    ⛔ **No case-folding and no splitting on either separator** (M9 fix round 1):
    ``parse`` does not know the host's path flavour, and under posix ``A.jpg`` and
    ``a.jpg`` are two files and a backslash is part of a name. So the refusal
    "name one path" is made only when it is literally true. Two spellings of ONE
    file are still refused: here by the one-``sha256`` check (one file has one
    digest), and at ``/resolve``, the re-resolve and the writer by the resolved,
    flavoured identity (``media.full_identity``, the writer's ``media_identity``).
    """
    return path


def _check_media(media: Sequence[dict[str, Any]], kind_of: dict[str, str], *, bound: bool) -> None:
    """⛔ Every media entry's shape (plan M9, M1). Specific before general.

    Exactly ``MEDIA_KEYS`` (``matched`` only when bound, and then required);
    ``path`` a non-empty string, ``sha256`` 64 hex digits, ``attach_to`` local
    ids of citation, event or person nodes with at least one citation (OQ-9);
    ``description`` and ``date`` non-empty strings when present. Two entries
    with one path or one ``sha256`` are refused, naming both.
    """
    by_path: dict[str, str] = {}
    by_digest: dict[str, str] = {}
    for index, entry in enumerate(media):
        local = str(entry.get("id"))
        where = f"media[{index}] (id {local!r})"
        if MATCHED in entry and not bound:
            raise GraphInvalid(
                f"{where} carries 'matched', which only the server sets. Leave it out."
            )
        allowed = MEDIA_KEYS | ({MATCHED} if bound else frozenset())
        unknown = sorted(key for key in entry if key not in allowed)
        if unknown:
            raise GraphInvalid(
                f"{where} carries "
                + ("keys " if len(unknown) > 1 else "a key ")
                + ", ".join(repr(key) for key in unknown)
                + ", which 'media' does not accept. 'media' accepts: "
                + ", ".join(repr(key) for key in sorted(MEDIA_KEYS))
                + "."
            )
        missing = [key for key in MEDIA_REQUIRED if key not in entry]
        if missing:
            raise GraphInvalid(f"{where} needs " + ", ".join(repr(key) for key in missing) + ".")
        path = entry["path"]
        if not isinstance(path, str) or not path.strip():
            raise GraphInvalid(f"{where}'s 'path' must be a non-empty string.")
        digest = entry["sha256"]
        if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
            raise GraphInvalid(f"{where}'s 'sha256' must be the file's SHA-256, 64 hex digits.")
        for optional in ("description", "date"):
            if optional in entry and (
                not isinstance(entry[optional], str) or not entry[optional].strip()
            ):
                raise GraphInvalid(
                    f"{where}'s {optional!r} must be a non-empty string; leave it out for none."
                )
        if bound:
            matched = entry.get(MATCHED)
            if not isinstance(matched, str) or not _DIGEST.fullmatch(matched):
                raise GraphInvalid(f"{where} has no server binding ('matched'). Propose it again.")
        targets = entry["attach_to"]
        if not isinstance(targets, list) or not targets:
            raise GraphInvalid(
                f"{where}'s 'attach_to' must be a non-empty list of local ids, at least "
                "one of them a citation."
            )
        for target in targets:
            if not isinstance(target, str) or target not in kind_of:
                raise GraphInvalid(f"{where} refers to {target!r}, which is not in this graph")
            if kind_of[target] not in MEDIA_TARGET_KINDS:
                raise GraphInvalid(
                    f"{where} links to {target!r}, which is a {kind_of[target]}. A file "
                    "can be linked only to a " + ", ".join(MEDIA_TARGET_KINDS) + "."
                )
        if not any(kind_of[target] == "citation" for target in targets):
            raise GraphInvalid(
                f"{where} names no citation in 'attach_to'. A linked file is evidence, "
                "so at least one target must be the citation it supports."
            )
        key = media_lexical_key(path)
        if key in by_path:
            raise GraphInvalid(
                f"media {by_path[key]!r} and {local!r} name one path. One entry per file."
            )
        by_path[key] = local
        lowered = digest.lower()
        if lowered in by_digest:
            raise GraphInvalid(
                f"media {by_digest[lowered]!r} and {local!r} give one sha256. One entry per file."
            )
        by_digest[lowered] = local


def _edit_where(index: int, edit: dict[str, Any]) -> str:
    named = edit.get("id")
    return f"edits[{index}]" + (f" (id {named!r})" if isinstance(named, str) and named else "")


def _written_whitespace(value: str) -> str | None:
    """⛔ Rule W: why ``value`` would not render as written, or ``None``.

    A run of ``string.whitespace``, or one at either end, is what ``textwrap``
    collapses or strips, so the dialog would show a value the tree does not get.
    """
    for character in WRITE_WHITESPACE:
        if character != " " and character in value:
            return f"contains the control whitespace {character!r}"
    if value != value.strip(" "):
        return "begins or ends with a space"
    if "  " in value:
        return "contains two spaces in a row"
    return None


def _prepended_whitespace(value: str) -> str | None:
    """⛔ Rule W for ``prepend``: line breaks BETWEEN lines, and each line obeys W.

    A note's text has lines, so ``\\n`` is allowed between them (plan C2); a
    break at either end would put a blank line the owner cannot see as such.
    """
    if value.startswith("\n") or value.endswith("\n"):
        return "begins or ends with a line break"
    for line in value.split("\n"):
        problem = _written_whitespace(line)
        if problem is not None:
            return "has a line that " + problem
    return None


def _check_edits(edits: Sequence[dict[str, Any]], *, bound: bool) -> None:
    """⛔ Every parse rule for ``edits`` (plan C2), each a refusal naming the edit.

    The fields table is the one declaration; the key table is exact; a missing
    key is refused rather than read as empty; every value is a string.
    """
    scalars: dict[tuple[str, str], str] = {}
    added: dict[tuple[str, str, str, str], str] = {}
    removed: dict[tuple[str, str, str, str], str] = {}
    for index, edit in enumerate(edits):
        where = _edit_where(index, edit)
        if "field" not in edit:
            raise GraphInvalid(
                f"{where} carries no 'field'. An edit names the one field it changes: "
                + ", ".join(repr(name) for name in EDIT_FIELDS)
                + "."
            )
        field_name = edit["field"]
        if not isinstance(field_name, str) or field_kind(field_name) is None:
            raise GraphInvalid(
                f"{where} asks to change the field {field_name!r}, which is not one an "
                "edit can change. The fields are: "
                + ", ".join(repr(name) for name in EDIT_FIELDS)
                + ", and, through propose_links: "
                + ", ".join(repr(name) for name in LINK_FIELDS)
                + ", and, through propose_citation_edits: "
                + ", ".join(repr(name) for name in CITATION_FIELDS)
                + ", and, through propose_family_edits: "
                + ", ".join(repr(name) for name in FAMILY_FIELDS)
                + "."
            )
        allowed = set(
            EDIT_KEYS.get(field_name)
            or LINK_KEYS.get(field_name)
            or CITATION_KEYS.get(field_name)
            or FAMILY_KEYS[field_name]
        )
        if is_link_field(field_name) and field_name in MATCHED_FIELDS:
            if bound:
                allowed.add(MATCHED)
            elif MATCHED in edit:
                raise GraphInvalid(
                    f"{where} carries 'matched', which is set by the server when the "
                    "proposal is stored, never by the caller. Leave it out: the server "
                    "binds the edit to what it matches in the tree."
                )
        if field_name == REMOVE_NAME:
            if bound:
                allowed.add(MATCHED)
            elif MATCHED in edit:
                raise GraphInvalid(
                    f"{where} carries 'matched', which is set by the server when the "
                    "proposal is stored, never by the caller. Leave it out: the server "
                    "binds the removal to the name it matches in the tree."
                )
        unknown = sorted(key for key in edit if key not in allowed)
        if unknown:
            raise GraphInvalid(
                f"{where} carries "
                + ("keys " if len(unknown) > 1 else "a key ")
                + ", ".join(repr(key) for key in unknown)
                + f", which a {field_name!r} edit does not accept. It accepts exactly: "
                + ", ".join(repr(key) for key in sorted(allowed))
                + "."
            )
        absent = sorted(key for key in allowed if key not in edit)
        if absent:
            raise GraphInvalid(
                f"{where} is missing "
                + ", ".join(repr(key) for key in absent)
                + f". A {field_name!r} edit carries exactly: "
                + ", ".join(repr(key) for key in sorted(allowed))
                + '. A missing key is never read as empty; send "" if you mean empty.'
            )
        for key in sorted(allowed):
            if not isinstance(edit[key], str):
                raise GraphInvalid(
                    f"{where} carries a {key!r} of {type(edit[key]).__name__}; every "
                    "value in an edit is a string."
                )
        gramps_id = edit["gramps_id"]
        if not gramps_id:
            raise GraphInvalid(f"{where} names no record: its 'gramps_id' is empty.")
        if is_link_field(field_name):
            # ⭐ The edits doctrine, and nothing more (plan G4): exact keys,
            # presence, every value a string. ⛔ **Rule W does not apply to
            # ``role``**: share accepts every string the create path accepts and
            # stores it through the create path's own ``_event_role``.
            if "event" in allowed and not edit["event"]:
                raise GraphInvalid(f"{where} names no event: its 'event' is empty.")
            if "child" in allowed and not edit["child"]:
                raise GraphInvalid(f"{where} names no child: its 'child' is empty.")
            # ⭐ G4 PR 3: the record a ``remove_citation`` takes the citation off.
            if "from" in allowed and not edit["from"]:
                raise GraphInvalid(f"{where} names no record: its 'from' is empty.")
            if "from_kind" in allowed and edit["from_kind"] not in CITATION_FROM_KINDS:
                raise GraphInvalid(
                    f"{where}'s 'from_kind' is not a kind of record this edit removes a "
                    "citation from. It is one of: "
                    + ", ".join(repr(kind) for kind in CITATION_FROM_KINDS)
                    + "."
                )
            if field_name == CHILD_RELATION:
                _check_child_relation(where, edit)
            # ⭐ M7 PR A: the person an ``add_parent`` adds, and the side.
            if field_name == ADD_PARENT:
                if not edit["person"]:
                    raise GraphInvalid(f"{where} names no person: its 'person' is empty.")
                if edit["side"] not in CHILD_SIDES:
                    raise GraphInvalid(
                        f"{where} names a side that is neither 'father' nor 'mother'."
                    )
            if field_name in MATCHED_FIELDS and bound and not _DIGEST.fullmatch(edit[MATCHED]):
                raise GraphInvalid(
                    f"{where}'s 'matched' is not a digest of 64 lowercase hex characters, "
                    "so the edit is bound to nothing in the tree. Propose it again."
                )
            continue
        if field_name in SCALAR_EDIT_FIELDS:
            was, now = edit["was"], edit["now"]
            if not now:
                raise GraphInvalid(
                    f"{where} sets {field_name!r} to nothing. Clearing a field is not "
                    "something an edit does; 'now' must hold the new value."
                )
            # ⭐ ``prepend``'s ``was`` is a digest, so any non-empty ``now`` is a
            # change (plan C2, review r2 finding 5).
            if field_name != PREPEND and now == was:
                raise GraphInvalid(
                    f"{where} would not change {field_name!r}: 'now' equals 'was'. "
                    "Leave the edit out."
                )
            problem = (
                _prepended_whitespace(now) if field_name == PREPEND else _written_whitespace(now)
            )
            if problem is not None:
                raise GraphInvalid(
                    f"{where}'s 'now' {problem}, so the approval dialog would show "
                    "it differently from what is written. Send the value exactly as "
                    "it should be stored."
                )
            scalar_key = (gramps_id, field_name)
            if scalar_key in scalars:
                raise GraphInvalid(
                    f"the edits {scalars[scalar_key]!r} and {edit['id']!r} both change "
                    f"{field_name!r} on {gramps_id}. One edit per field per record."
                )
            scalars[scalar_key] = str(edit["id"])
            continue
        given, surname, kind = edit["given"], edit["surname"], edit["type"]
        if not given and not surname:
            raise GraphInvalid(
                f"{where} names a name with neither 'given' nor 'surname'. At least "
                "one of them must be given."
            )
        if kind not in NAME_TYPES:
            raise GraphInvalid(
                f"{where} gives the name type {kind!r}, which is not one Gramps offers. "
                "'type' is one of: " + ", ".join(sorted(NAME_TYPES)) + "."
            )
        if field_name == REMOVE_NAME and bound and not _DIGEST.fullmatch(edit[MATCHED]):
            raise GraphInvalid(
                f"{where}'s 'matched' is not a digest of 64 lowercase hex characters, "
                "so the removal is bound to no name. Propose it again."
            )
        if field_name == ADD_NAME:
            for part in ("given", "surname"):
                problem = _written_whitespace(edit[part])
                if problem is not None:
                    raise GraphInvalid(
                        f"{where}'s {part!r} {problem}, so the approval dialog would "
                        "show it differently from what is written."
                    )
        triple = (gramps_id, given, surname, kind)
        mine, other = (added, removed) if field_name == ADD_NAME else (removed, added)
        if triple in mine:
            raise GraphInvalid(
                f"the edits {mine[triple]!r} and {edit['id']!r} both "
                + ("add" if field_name == ADD_NAME else "remove")
                + f" the same {kind} name on {gramps_id}. Name it once."
            )
        if triple in other:
            raise GraphInvalid(
                f"the edits {other[triple]!r} and {edit['id']!r} add and remove the "
                f"same {kind} name on {gramps_id}, which changes nothing. Leave both out."
            )
        mine[triple] = str(edit["id"])


def _check_child_relation(where: str, edit: dict[str, Any]) -> None:
    """⛔ A ``child_relation``'s ``side``, ``was`` and ``now`` (plan G4 PR 2, G4-8).

    ``side`` is ``father`` or ``mother``; ``was`` and ``now`` are keys of
    ``CHILD_RELATION_KEYS`` (``""`` for None; Custom is none of them); and the
    edit must change something. A ``was`` that is not a key could never match
    the tree, so it is refused here rather than read as stale later.
    """
    keys = ", ".join(repr(key) for key in CHILD_RELATION_KEYS)
    if edit["side"] not in CHILD_SIDES:
        raise GraphInvalid(f"{where} names a side that is neither 'father' nor 'mother'.")
    for part in ("was", "now"):
        if edit[part] not in CHILD_RELATION_KEYS:
            raise GraphInvalid(
                f"{where}'s {part!r} is not a relationship type this edit reads or "
                f"sets. It is one of: {keys} ('' is None)."
            )
    if edit["was"] == edit["now"]:
        raise GraphInvalid(
            f"{where} would not change the {edit['side']} relation: 'now' equals 'was'. "
            "Leave the edit out."
        )


def _check_links(
    edits: Sequence[dict[str, Any]],
    known: set[str],
    events: Sequence[dict[str, Any]] = (),
) -> None:
    """⛔ The refusals between link edits (plan G4), each naming the edit ids.

    Runs after ``_check_edits``, so every link edit here already has its exact
    keys, all strings. Refused: the same (person, event) twice; a share and a
    removal of the same pair; a delete of an event a share in this graph
    targets, or that a C2 edit changes; the same event deleted twice; and a
    graph whose own local ids include a link's synthetic ``<id>:event``.

    ⛔ **And an ``events`` node naming an event this graph deletes** (G4 PR 1,
    Codex r1). The link pass deletes before the citations and notes passes, so
    an attachment to that node was shown and reported and never made. Probed:
    that node is the ONE channel by which a graph reaches an existing event --
    a citation or note reaches a record only through a local id, and an edit id
    is refused as a target -- so refusing it closes the class.
    """
    pairs: dict[tuple[str, str], tuple[str, str]] = {}
    shared: dict[str, str] = {}
    deleted: dict[str, str] = {}
    changed: dict[str, str] = {}
    children_removed: dict[tuple[str, str], str] = {}
    relations: dict[tuple[str, str, str], str] = {}
    for edit in edits:
        field_name, local = edit.get("field"), str(edit.get("id"))
        gramps_id = str(edit.get("gramps_id"))
        if field_name in EVENT_EDIT_FIELDS:
            changed.setdefault(gramps_id, local)
        if field_name in (SHARE_EVENT, REMOVE_EVENT):
            synthetic = local + LINKED_SUFFIX
            if synthetic in known:
                raise GraphInvalid(
                    f"the local id {synthetic!r} is used in this graph, and it is the name "
                    f"the server gives the event edit {local!r} names. Rename that id."
                )
            pair = (gramps_id, str(edit["event"]))
            first = pairs.get(pair)
            if first is not None:
                verb = (
                    "share and remove"
                    if first[1] != field_name
                    else ("both share" if field_name == SHARE_EVENT else "both remove")
                )
                raise GraphInvalid(
                    f"the edits {first[0]!r} and {local!r} {verb} the event {pair[1]} on "
                    f"{pair[0]}. One link edit per person and event."
                )
            pairs[pair] = (local, str(field_name))
            if field_name == SHARE_EVENT:
                shared.setdefault(pair[1], local)
        if field_name in (REMOVE_CHILD, CHILD_RELATION):
            _check_child_pair(edit, local, gramps_id, known, children_removed, relations)
        if field_name == DELETE_EVENT:
            if gramps_id in deleted:
                raise GraphInvalid(
                    f"the edits {deleted[gramps_id]!r} and {local!r} both delete {gramps_id}. "
                    "Delete it once."
                )
            deleted[gramps_id] = local
    for gramps_id, local in deleted.items():
        if gramps_id in shared:
            raise GraphInvalid(
                f"the edit {local!r} deletes {gramps_id}, which the edit "
                f"{shared[gramps_id]!r} shares with a person. Leave one of them out."
            )
        if gramps_id in changed:
            raise GraphInvalid(
                f"the edit {local!r} deletes {gramps_id}, which the edit "
                f"{changed[gramps_id]!r} changes. Leave one of them out."
            )
    # ⛔ **The writer's own key** (G4 PR 1, Codex r2): ``_existing`` looks a node
    # up by ``str(gramps_id)`` when it is truthy, and creates the node when it is
    # not. ``parse`` accepts a non-string ``gramps_id`` on a node, so comparing
    # only strings let an int 8001 reach a deleted "8001". The writer's twin
    # uses the same rule, bound by test.
    for event in events:
        named = event.get("gramps_id")
        if named and str(named) in deleted:
            raise GraphInvalid(
                f"event {event.get('id')!r} names {named}, which the edit "
                f"{deleted[str(named)]!r} deletes. A record being deleted cannot also be "
                "attached to; leave one of them out."
            )


def _check_removed_children_not_attached(
    edits: Sequence[dict[str, Any]],
    families: Sequence[dict[str, Any]],
    people: Sequence[dict[str, Any]],
) -> None:
    """⛔ A ``families`` node may not list a child this graph removes from that family.

    G4 PR 2, /code-review r1 finding B, PR 1's precedent (Codex r1: an ``events``
    node naming an event the graph deletes). The dialog would list the child
    under ATTACHING TO EXISTING and also as removed, and the outcome would report
    the family attached. Refused when a ``families`` node's ``gramps_id`` is a
    ``remove_child``'s family and its ``children`` include a ``people`` node whose
    ``gramps_id`` is that edit's child.

    ⭐ **The writer's own key** (PR 1, Codex r2): ``_existing`` looks a node up by
    ``str(gramps_id)`` when it is truthy, for the family node and the people node
    alike, so a numeric ``gramps_id`` is compared as its string. The writer's
    twin, ``_removed_children_not_attached_or_refuse``, uses the same rule. A
    node's ``children`` is the ONLY channel by which the writer adds a child link.

    ⭐ **``child_relation`` beside such a node is accepted, on purpose.** The child
    stays a child: the writer skips a child the family already holds, so the
    ATTACHING section's "already in this family" stays true, and the EDITING line
    shows the change from the tree's before-value. Nothing the dialog says is false.
    """
    removed: dict[tuple[str, str], str] = {
        (str(edit.get("gramps_id")), str(edit.get("child"))): str(edit.get("id"))
        for edit in edits
        if edit.get("field") == REMOVE_CHILD
    }
    if not removed:
        return
    person_ids = {
        str(node.get("id")): str(node["gramps_id"]) for node in people if node.get("gramps_id")
    }
    for family in families:
        named = family.get("gramps_id")
        if not named:
            continue
        for child in family.get("children") or []:
            child_id = person_ids.get(str(child))
            if child_id is None:
                continue
            local = removed.get((str(named), child_id))
            if local is not None:
                raise GraphInvalid(
                    f"family {family.get('id')!r} names {named} and lists {child_id} as a "
                    f"child, which the edit {local!r} removes from it. Leave one of them out."
                )


def family_edit_with_families_node(edit_id: str, node_id: str) -> str:
    """⛔ The Y4 refusal's text (plan M7, OQ-9). ``parse`` and the writer's twin both use it.

    The writer cannot import this module, so its ``_family_edits_without_families_or_refuse``
    carries a copy, bound by test.
    """
    return (
        f"the family edit {edit_id!r} cannot share a proposal with a families node "
        f"({node_id!r}); propose them separately"
    )


def _check_family_edits(
    edits: Sequence[dict[str, Any]],
    known: set[str],
    families: Sequence[dict[str, Any]],
) -> None:
    """⛔ The refusals for family edits (plan M7 PR A), each naming the edit or node.

    Runs after ``_check_edits``, so every family edit has its exact keys, all
    strings, a non-empty ``person`` and a ``side`` of ``CHILD_SIDES``. Refused:

    * a graph whose own local ids include ``<id>:person``;
    * two family edits on one family (``str(gramps_id)``, the writer's key);
    * **Y4: any ``families`` node, new or existing, beside a family edit** (OQ-9).
      A ``families`` node is the only graph content the writer applies before
      the link pass that changes a family or a member's lists (children at the
      families pass, family events after it, both through a ``families`` node),
      and the pre-flight binds the tree as it was before the transaction. So a
      families node beside a family edit could change what the edit was bound
      to, unseen by the binding and the dialog. PR 2's
      ``_check_removed_children_not_attached`` is the precedent; this is wider
      because PR B's merge cannot know its members at parse.

    The writer's twin is ``_family_edits_without_families_or_refuse``.
    """
    seen: dict[str, str] = {}
    first: str | None = None
    for edit in edits:
        if edit.get("field") not in FAMILY_FIELDS:
            continue
        local, family = str(edit.get("id")), str(edit.get("gramps_id"))
        first = first if first is not None else local
        synthetic = local + PERSON_SUFFIX
        if synthetic in known:
            raise GraphInvalid(
                f"the local id {synthetic!r} is used in this graph, and it is the name "
                f"the server gives the person the edit {local!r} names. Rename that id."
            )
        if family in seen:
            raise GraphInvalid(
                f"the edits {seen[family]!r} and {local!r} both change the family {family}. "
                "One family edit per family."
            )
        seen[family] = local
    if first is None:
        return
    for node in families:
        raise GraphInvalid(family_edit_with_families_node(first, str(node.get("id"))) + ".")


_NODE_GROUP_KINDS: tuple[tuple[str, str], ...] = (
    ("people", "person"),
    ("events", "event"),
    ("families", "family"),
    ("places", "place"),
)
"""The node groups a citation can be attached to that a ``remove_citation`` names."""


def _check_citation_edits(
    edits: Sequence[dict[str, Any]],
    known: set[str],
    nodes: dict[str, Sequence[dict[str, Any]]],
) -> None:
    """⛔ The refusals for citation edits (plan G4 PR 3), each naming the edit or node.

    Runs after ``_check_edits``, so every citation edit has its exact keys, all
    strings, and a ``from_kind`` of ``CITATION_FROM_KINDS``. Refused:

    * a graph whose own local ids include ``<id>:from``;
    * the same citation removed from the same record (``from_kind``, ``from``)
      twice, and the same citation deleted twice;
    * a ``remove_citation`` from an EVENT this graph ``delete_event``s. Unreachable
      through the tools, since ``propose_citation_edits`` refuses ``delete_event``;
      kept as a second line, because the deleted event's dialog line says its
      citations "stay in the tree", and a removal inside the same graph would
      make the two lines disagree if the routing were ever relaxed;
    * a ``citations`` node whose ``gramps_id`` is a citation this graph deletes
      (PR 1's events-node precedent): the citations pass would attach a citation
      the link pass already removed from the tree;
    * a ``citations`` node attaching citation X to a record this graph removes X
      from: the dialog would show it both attached and removed.

    ⭐ **The writer's own key** (G4 PR 1, Codex r2): ``_existing`` looks a node up
    by ``str(gramps_id)`` when it is truthy, so a node's numeric ``gramps_id`` is
    compared as its string. The writer's twin is
    ``_citation_nodes_not_contradicted_or_refuse``.
    """
    removed: dict[tuple[str, str, str], str] = {}
    deleted: dict[str, str] = {}
    events_deleted = {
        str(edit.get("gramps_id")): str(edit.get("id"))
        for edit in edits
        if edit.get("field") == DELETE_EVENT
    }
    for edit in edits:
        field_name, local = edit.get("field"), str(edit.get("id"))
        citation = str(edit.get("gramps_id"))
        if field_name == REMOVE_CITATION:
            synthetic = local + FROM_SUFFIX
            if synthetic in known:
                raise GraphInvalid(
                    f"the local id {synthetic!r} is used in this graph, and it is the name "
                    f"the server gives the record the edit {local!r} names. Rename that id."
                )
            key = (citation, str(edit["from_kind"]), str(edit["from"]))
            if key in removed:
                raise GraphInvalid(
                    f"the edits {removed[key]!r} and {local!r} both remove {citation} from "
                    f"{key[2]}. Remove it once."
                )
            removed[key] = local
            if key[1] == "event" and key[2] in events_deleted:
                raise GraphInvalid(
                    f"the edit {local!r} removes {citation} from {key[2]}, which the edit "
                    f"{events_deleted[key[2]]!r} deletes. Leave one of them out."
                )
        elif field_name == DELETE_CITATION:
            if citation in deleted:
                raise GraphInvalid(
                    f"the edits {deleted[citation]!r} and {local!r} both delete {citation}. "
                    "Delete it once."
                )
            deleted[citation] = local
    if not removed and not deleted:
        return
    record_of: dict[str, tuple[str, str]] = {}
    for group, kind in _NODE_GROUP_KINDS:
        for node in nodes.get(group) or ():
            named = node.get("gramps_id")
            if named:
                record_of[str(node.get("id"))] = (kind, str(named))
    for node in nodes.get("citations") or ():
        named = node.get("gramps_id")
        if not named:
            continue
        if str(named) in deleted:
            raise GraphInvalid(
                f"citation {node.get('id')!r} names {named}, which the edit "
                f"{deleted[str(named)]!r} deletes. A record being deleted cannot also be "
                "attached; leave one of them out."
            )
        for target in node.get("attach_to") or []:
            record = record_of.get(str(target))
            if record is None:
                continue
            remover = removed.get((str(named), record[0], record[1]))
            if remover is not None:
                raise GraphInvalid(
                    f"citation {node.get('id')!r} attaches {named} to {record[1]}, which the "
                    f"edit {remover!r} removes it from. Leave one of them out."
                )


def _check_child_pair(
    edit: dict[str, Any],
    local: str,
    family: str,
    known: set[str],
    children_removed: dict[tuple[str, str], str],
    relations: dict[tuple[str, str, str], str],
) -> None:
    """⛔ The refusals between M6 edits (plan G4 PR 2), each naming the edit ids.

    Refused: a graph whose own local ids include ``<id>:child``; the same child
    removed from one family twice; a ``remove_child`` and a ``child_relation`` on
    the same (family, child); two ``child_relation`` edits on the same (family,
    child, side). A father and a mother edit on one link are allowed: the writer
    applies both to the one bound ``ChildRef``.
    """
    synthetic = local + CHILD_SUFFIX
    if synthetic in known:
        raise GraphInvalid(
            f"the local id {synthetic!r} is used in this graph, and it is the name "
            f"the server gives the child edit {local!r} names. Rename that id."
        )
    child = str(edit["child"])
    pair = (family, child)
    changing = sorted(
        (other for (fam, kid, _side), other in relations.items() if (fam, kid) == pair),
    )
    if edit["field"] == REMOVE_CHILD:
        if pair in children_removed:
            raise GraphInvalid(
                f"the edits {children_removed[pair]!r} and {local!r} both remove {child} "
                f"from {family}. Remove it once."
            )
        if changing:
            raise GraphInvalid(
                f"the edits {changing[0]!r} and {local!r} change and remove the link of "
                f"{child} to {family}. Leave one of them out."
            )
        children_removed[pair] = local
        return
    if pair in children_removed:
        raise GraphInvalid(
            f"the edits {children_removed[pair]!r} and {local!r} remove and change the link "
            f"of {child} to {family}. Leave one of them out."
        )
    key = (family, child, str(edit["side"]))
    if key in relations:
        raise GraphInvalid(
            f"the edits {relations[key]!r} and {local!r} both change the {key[2]} relation "
            f"of {child} in {family}. One edit per side."
        )
    relations[key] = local


def _check_name_targets(
    citations: Sequence[dict[str, Any]],
    people: Sequence[dict[str, Any]],
    edits: Sequence[dict[str, Any]],
    kind_of: dict[str, str],
) -> None:
    """⛔ One citation reaches a person through at most one target, when one is an added name.

    The writer collapses targets by HANDLE (``_attachment_targets``), and an added
    name, a second added name of the same person, and that person's own node all
    resolve to the person's handle -- so the dialog would show two edges while
    one is written (plan C2, review r2 finding 2). Complete here, because an
    added name always names its person by ``gramps_id``, and so does the only
    other node that can resolve to that person.
    """
    person_of = {
        str(edit["id"]): str(edit["gramps_id"]) for edit in edits if edit.get("field") == ADD_NAME
    }
    node_person = {
        str(person["id"]): str(person["gramps_id"]) for person in people if person.get("gramps_id")
    }
    for citation in citations:
        targets = list(dict.fromkeys(citation.get("attach_to") or []))
        named = [target for target in targets if kind_of.get(target) == "name"]
        if not named:
            continue
        reached: dict[str, list[str]] = {}
        for target in targets:
            if target in person_of:
                reached.setdefault(person_of[target], []).append(str(target))
            elif target in node_person:
                reached.setdefault(node_person[target], []).append(str(target))
        for gramps_id, through in reached.items():
            if len(through) > 1 and any(target in person_of for target in through):
                raise GraphInvalid(
                    f"citation {citation.get('id')!r} reaches {gramps_id} through "
                    + ", ".join(repr(target) for target in through)
                    + ". Every one of those lands on the same person, so the dialog would "
                    "show more attachments than are written. Keep one target."
                )


def _named(entry: dict[str, Any]) -> str:
    name = " ".join(
        str(part) for part in (entry.get("given"), entry.get("surname")) if part
    ).strip()
    return name or "(no name given)"


WRAP_AT = 78
"""Where the rendered text wraps itself.

⛔ **Wrapped, never truncated, and never left to a horizontal scrollbar.** R3's
ruled criterion is *"no byte reaches the tree that was not rendered in full to
the human in the approval dialog"*, and a line running off the right edge behind
a scrollbar is content approved unseen -- the slice-1 elision defect in a new
costume, where approval compared sentences cut at 60 characters.

78 rather than the dialog's full width so that a long word cannot push a line
past the edge even at the deepest indent this renderer uses.
"""


def _wrap(text: str, indent: str) -> list[str]:
    """``text`` as lines that fit, at ``indent``. Never drops anything.

    ⚠️ **``textwrap`` alone would eat a blank line between paragraphs**, so
    paragraphs are wrapped one at a time and the blanks put back. A transcription
    is the thing most likely to have them and the thing most worth reading.
    """
    import textwrap

    out: list[str] = []
    for paragraph in str(text).split("\n"):
        if not paragraph.strip():
            out.append(indent.rstrip())
            continue
        out.extend(
            textwrap.wrap(
                paragraph,
                width=max(20, WRAP_AT - len(indent)),
                initial_indent=indent,
                subsequent_indent=indent,
                break_long_words=True,
                break_on_hyphens=False,
            )
            or [indent.rstrip()]
        )
    return out


def types_the_proposal_touches(parsed: Graph) -> dict[str, tuple[str, ...]]:
    """For each person the proposal ADDS AN EVENT TO, the types it adds.

    ⛔ **Created events only.** ``parse`` refuses participants on an event named
    by ``gramps_id`` -- an existing event keeps the people it has -- so an
    attached event adds nothing to anybody and asks no question.

    ⭐ **This is what scopes the prior-events line.** Adding a Census shows the
    person's existing Census events and nothing else: the comparison the owner
    needs, without the rest of a life. A dialog nobody finishes reading is the
    elision defect in a new form.
    """
    touched: dict[str, list[str]] = {}
    for event in parsed.events:
        if event.get("gramps_id"):
            continue
        # ⛔ **``Event`` when none is given, because that is what gets WRITTEN.**
        #
        # ⚠️ Skipping an untyped event excluded its people from ``touched``, so
        # nothing read their prior events and the dialog omitted the line -- while
        # the writer stored the event anyway: ``_event_type`` falls back to
        # ``EventType((CUSTOM, "Event"))``. **A person could receive another
        # Event with the comparison silently withheld.**
        #
        # ⭐ The same fallback ``_event_line`` already uses two functions away,
        # which is where it should have been read from in the first place.
        kind = str(event.get("type") or "").strip() or "Event"
        for person in event.get("people") or []:
            names = touched.setdefault(str(person), [])
            if kind not in names:
                names.append(kind)
    return {person: tuple(kinds) for person, kinds in touched.items()}


def _event_line(event: dict[str, Any], named: Any, date_unreadable: bool = False) -> str:
    """One event as the dialog shows it. ⛔ **Including its role.**

    ⚠️ **``role`` is an input the writer APPLIES** -- ``set_role`` puts it on
    every ``EventRef`` the event produces -- so leaving it out of the preview let
    the owner approve a value that would be written without seeing it. That is
    R3's ruled criterion broken in exactly the way A1 exists to catch, and it was
    missed because the role is invisible in the summary and only appears deep in
    the writer.

    The default is not shown, because a preview that repeats *Primary* on every
    line teaches the reader to skip the field that matters.
    """
    bits = [str(event.get("type") or "Event")]
    # ⛔ **A date Gramps cannot read is NOT stored as a date**, so it must not be
    # shown as one. The writer folds it into the description instead::
    #
    #     if parsed is None and spec.get("date"):
    #         described.append("date as written: " + str(spec["date"]))
    #
    # ⚠️ The preview drew it as a date field regardless, so the owner approved
    # *"Census, 12 Brumaire An VII"* and the record received **no date at all**.
    # ⭐ The verdict is the writer's own, carried in ``Resolution``; this renderer
    # never parses anything.
    if event.get("date") and not date_unreadable:
        bits.append(str(event["date"]))
    if event.get("place"):
        bits.append("at " + named(event["place"]))
    role = str(event.get("role") or "").strip()
    if role and role.casefold() != "primary":
        bits.append(f"as {role}")
    # ⛔ **Rendered, because the writer applies it.** A census line's occupation,
    # relationship to head or marital status has nowhere else structured to go,
    # and the tree's own events already carry such strings. **A description
    # written and not shown is the preview/writer class**, which this file has six
    # recorded instances of.
    # ⛔ **Built as a LIST and joined, because that is what the writer does**::
    #
    #     described = [str(spec["description"]).strip()] if spec.get("description") else []
    #     if parsed is None and spec.get("date"):
    #         described.append("date as written: " + str(spec["date"]))
    #     event.set_description("; ".join(described))
    #
    # ⚠️ **The list membership is decided on the RAW value and the strip happens
    # after**, so a whitespace-only description contributes an empty element and
    # the stored string begins ``"; "``. Deciding it on the stripped value here
    # dropped that separator, and the dialog showed a description one character
    # different from the one written. ⭐ **Mirrored rather than tidied: the
    # preview's job is to show what will be stored, quirk included.**
    parts = [str(event["description"]).strip()] if event.get("description") else []
    if date_unreadable and event.get("date"):
        parts.append("date as written: " + str(event["date"]))
    described = "; ".join(parts)
    # ⛔ The household the event JOINS, named. R3's criterion is that no byte
    # reaches the tree unrendered, and a marriage attaching to a family the owner
    # never saw named is that criterion failing -- the write is small, this line
    # is the reason the slice exists.
    if event.get("family"):
        bits.append("on the family " + named(event["family"]))
    line = ", ".join(bits)
    # ⛔ Appended after the join, not as another comma-separated bit: a
    # description is prose and reads as a trailing clause, not as another field.
    return f"{line} -- {described}" if described else line


def _place_where(place: dict[str, Any], name_of: Any) -> str:
    """``  [<type>]  inside <parent>`` for a NEW place, each part only when given.

    ⭐ **One copy, used by both previews**, so the dialog and the caller's preview
    cannot describe a new place's type or enclosing place differently. The type
    comes from ``place_type_of``, the function the parser validated it with, and
    the parent is named by the caller's own ``name_of``: the tree's display in the
    approval dialog, never a looked-up name in the caller's preview.

    ⚠️ **Empty for a place with neither key**, so such a place renders exactly as
    it did before either key existed.
    """
    out = ""
    kind = place_type_of(place)
    if kind is not None:
        out += f"  [{kind}]"
    if "parent" in place:
        out += "  inside " + name_of(place["parent"])
    return out


EDITING_HEADING = "EDITING EXISTING: these records are CHANGED"

EDITED_FOOTER = (
    "The records under EDITING EXISTING are changed exactly as shown; nothing else "
    "already in your tree is modified."
)
"""⛔ The footer when a proposal edits (E4). ``"Nothing already in your tree is
modified."`` is false then, so it is replaced rather than kept."""

NOT_READ = "(could not be read from the tree)"


def _empty_shown(value: str) -> str:
    return value if value else "(empty)"


def _added_name(edit: dict[str, Any]) -> str:
    """An added name's given name and surname, as the edit gives them."""
    parts = (str(edit.get("given") or ""), str(edit.get("surname") or ""))
    return " ".join(part for part in parts if part)


def _references_line(references: Sequence[str]) -> str:
    """``its citations C1, C2; notes N1 stay in the tree; ...`` from the accessor's list."""
    citations = [ref.split(" ", 1)[1] for ref in references if ref.startswith("citation ")]
    notes = [ref.split(" ", 1)[1] for ref in references if ref.startswith("note ")]
    held = []
    if citations:
        held.append(("citation " if len(citations) == 1 else "citations ") + ", ".join(citations))
    if notes:
        held.append(("note " if len(notes) == 1 else "notes ") + ", ".join(notes))
    return (
        "its "
        + "; ".join(held)
        + " stay in the tree; this name no longer refers to "
        + ("it" if len(citations) + len(notes) == 1 else "them")
    )


SHOWN_AS_SPACE = "\t\r\x0b\x0c"
"""Whitespace a note may hold that the dialog cannot print: each is a ``Cc``
character the render guard refuses. Shown as one space each, and SAID so."""

SPACING_NOTICE = (
    "(this text holds tabs or other control spacing; each is shown here as one "
    "space, and the tree keeps them exactly as they are)"
)


def _wrap_exact(text: str, indent: str) -> tuple[list[str], bool]:
    """``text`` as lines that fit, **without collapsing any whitespace** (plan C2, r3 note).

    ⭐ Runs of spaces, leading spaces and blank lines are kept: a line too long
    is cut after a space (the space stays at the end of the earlier line) or,
    with no space to cut at, at the width. Removing ``indent`` and joining a
    line's pieces gives the line back exactly. ⚠️ ``_wrap`` drops the space at
    every break, which is fine for prose the tool composed and wrong for a note
    the owner is agreeing to keep unchanged.

    Returns the lines and whether any character was shown as a space (a tab or
    other control spacing, which the render guard would refuse).
    """
    width = max(20, WRAP_AT - len(indent))
    replaced = any(character in text for character in SHOWN_AS_SPACE)
    for character in SHOWN_AS_SPACE:
        text = text.replace(character, " ")
    out: list[str] = []
    for line in text.split("\n"):
        if not line:
            out.append(indent.rstrip())
            continue
        rest = line
        while len(rest) > width:
            cut = rest.rfind(" ", 0, width)
            cut = width if cut <= 0 else cut + 1
            out.append(indent + rest[:cut])
            rest = rest[cut:]
        out.append(indent + rest)
    return out, replaced


def _prepend_lines(edit: dict[str, Any], state: EditState | None) -> list[str]:
    """A ``prepend``: the label line, the new text in full, the existing text in full.

    ⛔ **Both texts render without collapsing whitespace** (plan C2, review r3
    finding 2), so the owner reads what the tree will hold: the new text, a
    blank line, then the existing text unchanged.
    """
    out = _wrap("note text: existing -> added + blank line + existing", "      ")
    out.append("      adding at the top:")
    added, _ = _wrap_exact(str(edit.get("now") or ""), "          ")
    out.extend(added)
    out.append("      the existing text, kept below it unchanged:")
    if state is None:
        out.append("          " + NOT_READ)
        return out
    kept, replaced = _wrap_exact(state.before, "          ")
    out.extend(kept)
    if replaced:
        out.extend(_wrap(SPACING_NOTICE, "      "))
    return out


def _participant_lines(state: EditState | None) -> list[str]:
    """Who is on an edited EVENT: it is shared, so the owner sees every public participant.

    ⛔ **A private participant is never named**; when one exists the dialog says
    so, because "these are the participants" would otherwise be false (OQ-11).
    """
    if state is None:
        return []
    out: list[str] = []
    if state.participants:
        out.extend(_wrap("on this event: " + ", ".join(state.participants), "      "))
    elif not state.hidden_participants:
        out.extend(_wrap("on this event: no one", "      "))
    if state.hidden_participants:
        out.extend(_wrap("also on this event: a record marked private, not named here", "      "))
    return out


EDITED_AND_DELETED_FOOTER = (
    "The records under EDITING EXISTING are changed exactly as shown, and the events "
    "marked DELETE are removed from the tree; nothing else already in your tree is "
    "modified."
)
"""⛔ The footer when a proposal deletes an event (plan G4): the edited footer
would say nothing is removed, so a delete gets its own sentence."""

EDITED_AND_DELETED_CITATIONS_FOOTER = (
    "The records under EDITING EXISTING are changed exactly as shown, and the events "
    "and citations marked DELETE are removed from the tree; nothing else already in "
    "your tree is modified."
)
"""⛔ The footer when a proposal deletes a citation (plan G4 PR 3): the event
delete sentence, with "events" widened to "events and citations". Every other
footer is byte-identical."""


def share_role_shown(role: Any) -> str:
    """⛔ A shared event's role as the dialog shows it: stripped, ``Primary`` when empty.

    The writer stores it through the create path's own ``_event_role``, which
    strips it and writes PRIMARY for an empty one (plan G4, r1 finding 4). Unlike
    the create line, ``Primary`` is not suppressed: a share line with no role
    would leave the owner guessing.
    """
    return str(role or "").strip() or "Primary"


def _linked_event(edit: dict[str, Any], resolved: dict[str, Resolved]) -> str:
    """The event a share or removal names, as the TREE shows it, else its Gramps ID."""
    node = resolved.get(str(edit.get("id")) + LINKED_SUFFIX)
    if node is not None and node.found:
        return f"{node.gramps_id}  {node.display}"
    return str(edit.get("event"))


def _held_line(references: Sequence[str], tail: str) -> str:
    """``citations C1, C2; notes N1; place P1`` followed by ``tail``."""
    groups: list[str] = []
    for kind, plural in (("citation", "citations"), ("note", "notes"), ("place", "place")):
        ids = [ref.split(" ", 1)[1] for ref in references if ref.startswith(kind + " ")]
        if ids:
            groups.append((kind if len(ids) == 1 else plural) + " " + ", ".join(ids))
    return "; ".join(groups) + tail


def _link_lines(
    edit: dict[str, Any],
    state: EditState | None,
    resolved: dict[str, Resolved],
    deleting: frozenset[str] = frozenset(),
    deleting_citations: frozenset[str] = frozenset(),
) -> list[str]:
    """One LINK, CITATION or FAMILY edit's dialog lines (plan G4). ⛔ Every field renders one.

    ⭐ Everything after the first line is the TREE's, from ``EditState``: who is
    on the event, the slot, the reference's own citations and notes, and who is
    left on it. Never the graph's claim about the tree. ``deleting`` is the
    events this graph deletes and ``deleting_citations`` the citations (PR 3),
    each by Gramps ID, kept apart because an ID is unique only within a kind.
    """
    field_name = str(edit.get("field"))
    indent, deeper = "      ", "          "
    if field_name == SHARE_EVENT:
        role = (
            state.role if state is not None and state.role else share_role_shown(edit.get("role"))
        )
        out = _wrap(f"+ event: {_linked_event(edit, resolved)} as {role}", indent)
        for line in _participant_lines(state):
            out.append("    " + line)
        if state is not None and state.slot:
            out.extend(_wrap(f"this becomes this person's {state.slot} event", deeper))
        return out
    if field_name == REMOVE_EVENT:
        role = state.role if state is not None else NOT_READ
        out = _wrap(f"- event: {_linked_event(edit, resolved)} (role {role})", indent)
        if state is None:
            return out
        if state.slot:
            out.extend(
                _wrap(
                    f"this is this person's {state.slot.upper()} reference: after this they "
                    f"have no {state.slot} event",
                    deeper,
                )
            )
        if state.references:
            out.extend(
                _wrap("the reference's own " + _held_line(state.references, " go with it"), deeper)
            )
        if state.left_on_event:
            out.extend(_wrap("left on this event: " + ", ".join(state.left_on_event), deeper))
        if state.left_hidden:
            out.extend(
                _wrap("also left on this event: a record marked private, not named here", deeper)
            )
        if not state.left_on_event and not state.left_hidden and str(edit.get("event")) in deleting:
            # ⛔ The same graph deletes it: "is NOT deleted" would be false.
            out.extend(
                _wrap(
                    "nobody will be on this event: it is DELETED, as shown under it in this "
                    "section",
                    deeper,
                )
            )
        elif not state.left_on_event and not state.left_hidden:
            out.extend(
                _wrap(
                    "nobody will be on this event: it stays in the tree, unreferenced, and is "
                    "NOT deleted",
                    deeper,
                )
            )
        return out
    if field_name == DELETE_EVENT:
        out = _wrap("x DELETE this event from the tree", indent)
        if state is not None and state.removals_first:
            out.extend(
                _wrap(
                    "nothing else refers to it once the removals in this proposal are made",
                    deeper,
                )
            )
        else:
            out.extend(_wrap("nothing else refers to it", deeper))
        if state is not None and state.references:
            out.extend(
                _wrap(
                    "its "
                    + _held_line(
                        state.references,
                        " stay in the tree, and may become unreferenced (find_orphans shows them)",
                    ),
                    deeper,
                )
            )
        return out
    if field_name == REMOVE_CHILD:
        # ⭐ PR 2 (G4-7, G4-9). The relations are the bound PUBLIC ChildRef's,
        # from ``EditState``; a private ChildRef is never a candidate.
        relations = (
            f"father: {state.relations[0]}, mother: {state.relations[1]}"
            if state is not None and len(state.relations) == 2
            else NOT_READ
        )
        child_id, family_id = str(edit.get("child")), str(edit.get("gramps_id"))
        out = _wrap(f"- child: {_linked_child(edit, resolved)} ({relations})", indent)
        out.extend(_wrap(f"and {family_id} is removed from {child_id}'s parent families", deeper))
        if state is not None and state.references:
            out.extend(
                _wrap("the link's own " + _held_line(state.references, " go with it"), deeper)
            )
        out.extend(_wrap("the person and the family both stay in the tree", deeper))
        return out
    if field_name == CHILD_RELATION:
        # ⭐ The before-value is the TREE's (``EditState.before``, set only with
        # ``matched``), never the graph's ``was``.
        before = (
            child_relation_shown(state.before) if state is not None and state.matched else NOT_READ
        )
        after = child_relation_shown(str(edit.get("now")))
        return _wrap(
            f"child {_linked_child(edit, resolved)}: {edit.get('side')} relation: "
            f"{before} -> {after}",
            indent,
        )
    if field_name == REMOVE_CITATION:
        # ⭐ PR 3. "directly": the record may still cite it inside a part (a
        # name, an event reference), which this edit never touches.
        out = _wrap(f"- no longer cited directly by: {_citing_record(edit, resolved)}", indent)
        if str(edit.get("gramps_id")) in deleting_citations:
            out.extend(_wrap("it is DELETED, as shown under it in this section", deeper))
        else:
            out.extend(
                _wrap(
                    "the citation stays in the tree; if nothing else cites it, find_orphans "
                    "shows it",
                    deeper,
                )
            )
        return out
    if field_name == DELETE_CITATION:
        out = _wrap("x DELETE this citation from the tree", indent)
        if state is not None and state.removals_first:
            out.extend(
                _wrap("nothing else cites it once the removals in this proposal are made", deeper)
            )
        else:
            out.extend(_wrap("nothing else cites it", deeper))
        if state is not None and state.references:
            out.extend(_wrap("its " + _cited_line(state.references) + " stay in the tree", deeper))
            out.extend(
                _wrap(
                    "find_orphans shows its source and notes if they are left unreferenced", deeper
                )
            )
        return out
    if field_name == ADD_PARENT:
        return _add_parent_lines(edit, state, resolved, indent, deeper)
    raise GraphInvalid(f"internal: no dialog line for the link field {field_name!r}")


def _add_parent_lines(
    edit: dict[str, Any],
    state: EditState | None,
    resolved: dict[str, Resolved],
    indent: str,
    deeper: str,
) -> list[str]:
    """An ``add_parent``'s lines (plan M7 PR A), in the writer's order.

    ⭐ **The writer's order**: the family's side is set, then the family is
    appended to the person's own family list (``add_family_handle``), so the
    second line says "at the end". Everything but the first line's side is the
    TREE's, from ``EditState`` (read only when ``matched`` is set): the person's
    recorded gender (OQ-5), the other side, and each child's relationship to
    the side added, shown and unchanged (OQ-6). ⛔ A private child link is never
    named, only said to exist.
    """
    side, family_id = str(edit.get("side")), str(edit.get("gramps_id"))
    person_id = str(edit.get("person"))
    node = resolved.get(str(edit.get("id")) + PERSON_SUFFIX)
    person = f"{node.gramps_id}  {node.display}" if node is not None and node.found else person_id
    read = state is not None and bool(state.matched)
    gender = state.gender if read and state is not None else NOT_READ
    other = state.other_parent if read and state is not None else NOT_READ
    out = _wrap(
        f"+ {side}: {person} (recorded gender: {gender})  joins family {family_id} ({other})",
        indent,
    )
    out.extend(_wrap(f"and {family_id} is added at the end of {person_id}'s own families", deeper))
    if not read or state is None:
        out.extend(_wrap(f"the children's relationships to the {side}: {NOT_READ}", deeper))
        return out
    for child in state.children:
        out.extend(_wrap(f"child {child} (unchanged)", deeper))
    if state.hidden_children:
        out.extend(
            _wrap("also a child link marked private, not named here; it is unchanged", deeper)
        )
    if not state.children and not state.hidden_children:
        out.extend(_wrap("this family has no children", deeper))
    return out


def _citing_record(edit: dict[str, Any], resolved: dict[str, Resolved]) -> str:
    """The record a ``remove_citation`` names, as the TREE shows it, else its kind and ID."""
    kind = str(edit.get("from_kind"))
    node = resolved.get(str(edit.get("id")) + FROM_SUFFIX)
    if node is not None and node.found:
        return f"{kind} {node.gramps_id}  {node.display}"
    return f"{kind} {edit.get('from')}"


def _cited_line(references: Sequence[str]) -> str:
    """``source S1; notes N1, N2; media O1``: a deleted citation's own references."""
    groups: list[str] = []
    for kind, plural in (("source", "source"), ("note", "notes"), ("media", "media")):
        ids = [ref.split(" ", 1)[1] for ref in references if ref.startswith(kind + " ")]
        if ids:
            groups.append((kind if len(ids) == 1 else plural) + " " + ", ".join(ids))
    return "; ".join(groups)


def _linked_child(edit: dict[str, Any], resolved: dict[str, Resolved]) -> str:
    """The child an M6 edit names, as the TREE shows it, else its Gramps ID (PR 2)."""
    node = resolved.get(str(edit.get("id")) + CHILD_SUFFIX)
    if node is not None and node.found:
        return f"{node.gramps_id}  {node.display}"
    return str(edit.get("child"))


def _edit_lines(edit: dict[str, Any], state: EditState | None, attached_to: Any) -> list[str]:
    """One edit's lines in the dialog. ⛔ **Every declared field renders one** (E4a).

    ⭐ **The before-value is the TREE's** (``EditState.before``), never the graph's
    ``was``: the agent's claim about the tree is not what the owner checks.
    """
    field_name = str(edit.get("field"))
    if field_name == PREPEND:
        return _prepend_lines(edit, state)
    if field_name == "date":
        before = state.before if state is not None else NOT_READ
        stored = state.stored if state is not None else None
        # ⭐ The WRITER's stored form, from the plugin (plan C2, step 2): what
        # the tree will hold, which is not always what was asked for.
        return _wrap(
            f"date: {_empty_shown(before)} -> {edit.get('now')} "
            + (f"(stored as {stored})" if stored is not None else "(stored form not read)"),
            "      ",
        )
    if field_name == "place":
        before = state.before if state is not None else NOT_READ
        # ⭐ The new place as the TREE shows it; its Gramps ID alone only when
        # there is no resolution to read it from.
        after = state.after if state is not None and state.after else str(edit.get("now"))
        return _wrap(f"place: {_empty_shown(before)} -> {after}", "      ")
    if field_name in SCALAR_EDIT_FIELDS:
        before = state.before if state is not None else NOT_READ
        return _wrap(
            f"{EDIT_LABELS[field_name]}: {_empty_shown(before)} -> "
            f"{_empty_shown(str(edit.get('now') or ''))}",
            "      ",
        )
    if field_name == ADD_NAME:
        out = _wrap(f"+ alternate name ({edit.get('type')}): {_added_name(edit)}", "      ")
        # ⭐ Its citations render under it, so the completeness backstop marks
        # them shown and ALSO WRITTEN does not repeat them.
        out.extend(attached_to(edit.get("id"), "          "))
        return out
    if field_name == REMOVE_NAME:
        parts = state.before if state is not None else NOT_READ
        out = _wrap(f"- alternate name ({edit.get('type')}): {parts}", "      ")
        if state is not None and state.references:
            out.extend(_wrap(_references_line(state.references), "          "))
        return out
    raise GraphInvalid(f"internal: no dialog line for the edit field {field_name!r}")


MEDIA_HEADING = "LINKING FILES ALREADY ON THIS COMPUTER (nothing is copied, moved or changed)"
MEDIA_NOT_READ = "(not read from the file: no check was made)"


def media_targets(entry: dict[str, Any]) -> list[str]:
    """An entry's ``attach_to``, each local id once, first occurrence first.

    ⛔ **The writer's order and dedup** (``_attachment_targets`` through
    ``_unique``), so the dialog names each link the write makes, once."""
    return list(dict.fromkeys(str(target) for target in entry.get("attach_to") or []))


def _size_shown(size: int) -> str:
    return f"{size:,} bytes"


def _media_lines(
    graph: Graph, states: dict[str, MediaState], named_node: Callable[[Any], str]
) -> list[str]:
    """The dialog's LINKING FILES section (plan M9, M7). ⛔ Every entry and every edge.

    The digest line appears only when the file was read and matched; a state
    the dialog was built without says so rather than implying a check.
    """
    out = [MEDIA_HEADING]
    base = next((state.base for state in states.values() if state.base), "")
    out.extend(_wrap("media folder: " + (base or "(not read from the tree)"), "  "))
    out.append("")
    for entry in graph.media:
        local = str(entry.get("id"))
        state = states.get(local)
        stored = state.stored if state is not None and state.stored else str(entry.get("path"))
        out.extend(_wrap(f"+ Media (new)  {stored}", "  "))
        if state is not None and state.full:
            out.extend(_wrap("full path: " + state.full, "        "))
        facts = []
        if state is not None and state.mime:
            facts.append("type " + state.mime)
        if state is not None and state.size:
            facts.append(_size_shown(state.size))
        if entry.get("date"):
            if state is not None and state.stored_date is not None:
                facts.append(f"date {state.stored_date} (as Gramps stores it)")
            else:
                facts.append(f'date "{entry.get("date")}" (not yet read by Gramps)')
        if facts:
            out.extend(_wrap("; ".join(facts), "        "))
        # ⛔ Split on "/" only, as the writer's default description does: a stored
        # path joins its names with "/", and under posix a backslash is part of a name.
        title = str(entry.get("description") or stored.split("/")[-1])
        out.extend(_wrap("title: " + title, "        "))
        if state is not None and state.sha256 and not state.problem:
            # ⭐ The digest on a line of its own, never wrapped: 64 hex digits
            # broken across two lines cannot be compared at a glance.
            out.extend(
                _wrap(
                    "SHA-256, read from the file when this dialog was built and "
                    "matching the proposal; read again before writing:",
                    "        ",
                )
            )
            out.append("          " + state.sha256)
        else:
            out.extend(_wrap(MEDIA_NOT_READ, "        "))
        out.extend(
            _wrap(
                "linked to: " + "; ".join(named_node(target) for target in media_targets(entry)),
                "        ",
            )
        )
        out.append("")
    return out


def preview(graph: Graph, resolution: Resolution | None = None) -> str:
    """Everything that would be written, in plain readable text.

    ⭐ **Two sections, and the split is the point.** *Attaching to existing* names
    what Gramps already holds, **with the name read from the TREE**; *creating
    new* names what does not exist yet. A reader who sees the wrong person under
    the first heading cancels, and that is the whole safety mechanism.

    ⭐ **Rendered from the STORED record and from the tree** -- never from
    anything an agent passes at approval time.

    ⛔ **Every node in the graph appears, with its content.** That is enforced
    structurally rather than hoped for: nodes are rendered under whatever they
    attach to, the ones that got rendered are recorded, and anything left over
    gets its own section at the end. A note whose ``attach_to`` names something
    this renderer did not walk used to render **nowhere at all**; now it cannot.
    """
    resolved = (resolution or Resolution()).by_local_id()
    unreadable_dates = frozenset((resolution or Resolution()).unparseable_dates)
    touched = types_the_proposal_touches(graph)
    people_by_id = {p.get("id"): p for p in graph.people}
    places_by_id = {p.get("id"): p for p in graph.places}
    events_by_id = {str(e.get("id")): e for e in graph.events if e.get("id")}
    families_by_id = {f.get("id"): f for f in graph.families}
    # ⛔ An attached CITATION is looked up too, so ``dropped_fields`` can name its
    # ``page`` under ATTACHING TO EXISTING. Without it the dropped page was
    # dropped in silence.
    citations_by_id = {c.get("id"): c for c in graph.citations}
    source_id = graph.source.get("id") if graph.source else None
    edits_by_id = {e.get("id"): e for e in graph.edits if e.get("field") == ADD_NAME}
    edit_states = (resolution or Resolution()).edit_states()

    shown_events: set[int] = set()
    # ⛔ **EDGES, not nodes, and that distinction is the whole of #167.**
    #
    # ⚠️ These were ``set[int]`` -- the citation's index -- so a citation was
    # marked shown once it had been drawn ANYWHERE. **The writer applies one
    # attachment per id in ``attach_to``**, so a citation naming twelve targets is
    # twelve edges; rendering it under one of them satisfied a node-level backstop
    # while eleven attachments went unmentioned. **Measured live: five of twelve
    # rendered, twelve written.**
    #
    # ⭐ A node-level backstop cannot detect a missing edge. Keyed on
    # ``(index, target)``, ``ALSO WRITTEN`` can fire for the targets that were
    # never drawn, and it now names them.
    shown_citations: set[tuple[int, Any]] = set()
    shown_notes: set[tuple[int, Any]] = set()

    def named_node(local_id: Any) -> str:
        """A node's name -- from the tree if it exists there, else from the graph."""
        # ⭐ An added alternate name is named as itself, on the person read from
        # the TREE, so an edge onto it reads as what it is (plan C2).
        added = edits_by_id.get(local_id)
        if added is not None:
            person = resolved.get(local_id)
            on = (
                f"{person.gramps_id}  {person.display}"
                if person is not None and person.found
                else str(added.get("gramps_id"))
            )
            return f"the alternate name {_added_name(added)} ({added.get('type')}) of {on}"
        node = resolved.get(local_id)
        if node is not None and node.found:
            return f"{node.gramps_id}  {node.display}"
        # ⭐ A family the graph is CREATING has no name of its own and no
        # gramps_id to look up, so it is named by the couple it joins -- "the
        # household on the line above", which is how the owner will read it.
        # ⚠️ Without this a marriage rendered as "on the family f1", and a local
        # id is not something anybody can recognise or refuse.
        family = families_by_id.get(local_id)
        if family is not None:
            parents = [named_node(x) for x in (family.get("parents") or [])]
            return " + ".join(parents) if parents else "the family being created"

        entry = people_by_id.get(local_id) or places_by_id.get(local_id) or {}
        if entry.get("title"):
            return str(entry["title"])
        if entry:
            return _named(entry)
        if local_id == source_id and graph.source:
            return str(graph.source.get("title") or "the source")
        # ⭐ **An EVENT and a CITATION can both be attachment targets**, and until
        # the backstop started naming targets neither had ever needed a name.
        #
        # ⚠️ Falling through to ``str(local_id)`` printed the graph's internal
        # handle -- *"attached to c1"* -- which tells the owner an attachment
        # exists and nothing he can recognise or refuse. **A target he cannot
        # read is not a target he was shown.**
        event = events_by_id.get(str(local_id))
        if event is not None:
            return _event_line(event, named_node, str(local_id) in unreadable_dates)
        for citation in graph.citations:
            if citation.get("id") != local_id:
                continue
            if citation.get("gramps_id"):
                return "the citation " + citation_text(citation)
            return "the citation of " + citation_text(citation)
        return str(local_id)

    def citation_text(citation: dict[str, Any]) -> str:
        """⛔ What a citation IS, as all three citation render sites show it. **ONE copy.**

        ⭐ **An ATTACHED citation renders the tree's display, never the graph's
        page.** Its page, source and date are the claim the tree already holds;
        the graph's ``page`` is dropped (and shown as dropped under ATTACHING TO
        EXISTING), so rendering it here would show the owner a claim the write
        does not make. Unresolved -- no resolution, or not found -- it is named by
        its Gramps ID alone; ``Resolution.refusal`` refuses that case before any
        dialog opens.
        """
        gramps_id = citation.get("gramps_id")
        if gramps_id:
            node = resolved.get(str(citation.get("id")))
            if node is not None and node.found:
                return f"{node.gramps_id}  {node.display}"
            return str(gramps_id)
        page = citation.get("page")
        # ⛔ ``or source_id`` -- **the writer's own fallback, mirrored.**
        #
        # ⚠️ ``parse`` accepts a citation with no ``source`` when the graph
        # supplies a top-level one, and the writer then uses that
        # (``handles.get(spec.get("source")) or source_handle``). Without the
        # fallback the preview named the source **"None"** -- and it did so at
        # all three citation-rendering sites, so an ordinary sourceless citation
        # rendered as ``+ Citation -> None``.
        return named_node(citation.get("source") or source_id) + (f"  p.{page}" if page else "")

    def attached_to(local_id: Any, indent: str) -> list[str]:
        """Every event, citation and note that names ``local_id``, in full."""
        out: list[str] = []
        for index, event in enumerate(graph.events):
            # ⭐ An event reaches a node through its PEOPLE or through its FAMILY.
            # Matching only people left a marriage rendered in the leftovers
            # section rather than under the household it joins -- present, which
            # is what R3 requires, but not where the owner is looking for it.
            if local_id not in (event.get("people") or []) and event.get("family") != local_id:
                continue
            # ⛔ **Whether this is the FIRST record to reach this event**, captured
            # before the event is marked shown.
            first_reach = index not in shown_events
            shown_events.add(index)
            out.extend(
                _wrap(
                    "+ " + _event_line(event, named_node, str(event.get("id")) in unreadable_dates),
                    indent,
                )
            )
            # ⛔ **The event's OWN attachments, under the event, ONCE.**
            #
            # ⚠️ This is the omission #167 reported. A created event is drawn here
            # as a line beneath a person, and nothing then asked what is attached
            # to the event itself -- so a citation supporting it was never
            # rendered, while the writer attached it. **An event reached the
            # walk as CONTENT and never as a node.**
            #
            # ⛔ **Once, because the writer attaches once.** A marriage naming two
            # people is drawn under both -- correctly, both take part -- but its
            # citation is ONE edge, and drawing it under each of them said the
            # write makes two attachments where it makes one. **That is the same
            # over-reporting this change exists to remove, reintroduced by the
            # repair**, and the event line repeating is not the same thing: the
            # event genuinely involves both people.
            #
            # ⭐ One level, and it cannot recurse: ``parse`` requires an event's
            # ``people`` to be persons and its ``family`` to be a family, so no
            # event can match another event's id and the loop above cannot re-enter.
            event_id = event.get("id")
            if first_reach and event_id is not None:
                out.extend(attached_to(event_id, indent + "    "))
        for index, citation in enumerate(graph.citations):
            if local_id not in (citation.get("attach_to") or []):
                continue
            shown_citations.add((index, local_id))
            out.extend(_wrap("+ Citation -> " + citation_text(citation), indent))
        for index, note in enumerate(graph.notes):
            if local_id not in (note.get("attach_to") or []):
                continue
            shown_notes.add((index, local_id))
            # ⛔ **The TYPE is named, for a typed and an untyped note alike.** A
            # type written and not rendered is a byte reaching the tree that the
            # approval did not show. ⚠️ Naming it only when the key is present
            # passes every typed case and leaves the commonest note in the tree,
            # a transcript, showing no type at all.
            out.extend(_wrap(f"+ Note ({note_type_of(note)}):", indent))
            out.extend(_wrap(note.get("text") or "(empty)", indent + "    "))
        return out

    def undrawn(index: int, entry: dict[str, Any], drawn: set[tuple[int, Any]]) -> list[Any]:
        """The ``attach_to`` targets of ``entry`` that no section has rendered.

        ⛔ **The writer applies one attachment per id**, so the question the
        backstop must ask is *which of this node's edges went unmentioned* — not
        *was this node mentioned*.

        ⚠️ An empty ``attach_to`` yields one pseudo-target, ``None``, so a
        **created** citation or note attached to nothing still reaches ``ALSO
        WRITTEN`` rather than being silently satisfied by having no edges to miss
        -- it is written, so it must be shown.

        ⛔ **Only for an entry with no ``gramps_id``.** An ATTACHED citation with
        an empty ``attach_to`` writes nothing about itself: it appears under
        ATTACHING TO EXISTING, and a note on it renders there. The pseudo-target
        would add a false *"... on: nothing"* line. (``parse`` refuses such a
        citation when no note targets it.) Notes never carry a ``gramps_id``, so
        their behaviour is unchanged.

        ⛔ **De-duplicated, because the WRITER de-duplicates.** ``parse``
        deliberately accepts one local id listed twice in a single ``attach_to`` --
        it is one node, named twice -- and ``_attachment_targets`` collapses it
        through ``_unique`` so exactly one edge is written. Naming it twice here
        would state two attachments where the write makes one.

        ⚠️ **First-occurrence order is kept**, for the same reason the writer keeps
        it and the family-child path keeps it: the document's order is usually the
        page's, and criterion A6 requires one graph to render one way.
        """
        seen: list[Any] = []
        targets = list(entry.get("attach_to") or [])
        if not targets and not entry.get("gramps_id"):
            targets = [None]
        for target in targets:
            if target not in seen:
                seen.append(target)
        return [target for target in seen if (index, target) not in drawn]

    out: list[str] = []
    out.append("THIS IS WHAT WOULD BE WRITTEN TO YOUR TREE")
    out.append("=" * 62)
    out.append("")

    # ⭐ M9: the files FIRST, one block per entry in graph order, each naming
    # every record it is linked to once, in the order the writer links them.
    # A graph with no media renders nothing here.
    if graph.media:
        out.extend(_media_lines(graph, (resolution or Resolution()).media_states(), named_node))

    # ⛔ **EDITING EXISTING renders FIRST** (plan C2, E4): a change to a record
    # already in the tree is the part of a proposal most worth reading. Each
    # record is headed by its display read from the TREE, then one line per
    # field, before -> after, with the before-value from the tree (never the
    # graph's ``was``). A graph with no edits renders nothing here.
    if graph.edits:
        out.append(EDITING_HEADING)
        out.append("")

        # ⛔ **Grouped by (kind, Gramps ID), never by the ID alone** (C2 PR 2,
        # /code-review r1). Gramps IDs are unique only WITHIN a kind, so a
        # person and an event can share one; grouped by the ID they rendered
        # under one heading, the person's, and the owner approved what read as
        # a person edit while the writer changed the event.
        def record_of(edit: dict[str, Any]) -> tuple[str, str]:
            return field_kind(edit.get("field")) or "", str(edit.get("gramps_id"))

        order = list(dict.fromkeys(record_of(edit) for edit in graph.edits))
        # ⭐ The events this graph deletes, so a removal from one says so (plan G4).
        deleting = frozenset(
            str(edit.get("gramps_id")) for edit in graph.edits if edit.get("field") == DELETE_EVENT
        )
        # ⭐ And the citations it deletes (PR 3), so a removal of one says so.
        deleting_citations = frozenset(
            str(edit.get("gramps_id"))
            for edit in graph.edits
            if edit.get("field") == DELETE_CITATION
        )
        shared_ids = {
            gramps_id
            for _kind, gramps_id in order
            if sum(1 for _other, other_id in order if other_id == gramps_id) > 1
        }
        for kind, gramps_id in order:
            mine = [edit for edit in graph.edits if record_of(edit) == (kind, gramps_id)]
            heading = resolved.get(str(mine[0].get("id")))
            # ⭐ The kind is named only where two records share this ID: the
            # tree's display already tells kinds apart everywhere else, and
            # every heading without a collision is exactly what it was.
            label = f"{kind}{' ' * max(1, 8 - len(kind))}" if gramps_id in shared_ids else ""
            out.append(
                f"  {label}{heading.gramps_id}  {heading.display}"
                if heading is not None and heading.found
                else f"  {label}{gramps_id}"
            )
            # ⭐ An edited EVENT is shared: who is on it comes first (plan C2, E9).
            if EDIT_FIELDS.get(str(mine[0].get("field"))) == "event":
                out.extend(_participant_lines(edit_states.get(str(mine[0].get("id")))))
            for edit in mine:
                if is_link_field(edit.get("field")):
                    out.extend(
                        _link_lines(
                            edit,
                            edit_states.get(str(edit.get("id"))),
                            resolved,
                            deleting,
                            deleting_citations,
                        )
                    )
                    continue
                out.extend(_edit_lines(edit, edit_states.get(str(edit.get("id"))), attached_to))
            out.append("")

    # ⛔ ``purpose == "attach"`` only: a record an edit changes is shown under
    # EDITING EXISTING, never as something being attached to (plan C2).
    attaching = [n for n in (resolution or Resolution()).nodes if n.found and n.purpose == "attach"]
    already_sourced = (resolution or Resolution()).already_sourced
    if attaching:
        out.append("ATTACHING TO EXISTING")
        out.append("")
        for node in attaching:
            out.append(f"  {node.gramps_id}  {node.display}")
            # ⛔ **What this record ALREADY holds, before what is being added.**
            #
            # ⚠️ The dialog showed what would be written and never what was there,
            # so a second Census rendered exactly like a first and catching it
            # meant knowing that person's events from memory -- for four or five
            # people at a time, at the moment the tool is meant to help.
            #
            # ⛔ **Information, not judgement.** No warning, no highlight, no
            # reordering, and the word *duplicate* appears nowhere. A census
            # saying one year against a tree saying another is two sources
            # disagreeing, which is the owner's research and not a verdict this
            # can reach.
            #
            # ⚠️ **The "could not be read" case is SAID, never omitted.** An
            # absent line reads as *holds nothing*, so silence would be a claim
            # about the tree rather than an admission about the read.
            # ⛔ **Only where the proposal ADDS an event to this person.**
            #
            # ⚠️ A person the proposal merely CITES has nothing to compare
            # against, and a line there is volume without signal -- the plan says
            # so. It also decides a correctness question: ``None`` means *not
            # asked* as well as *the read failed*, so without this test a
            # cited-only person would be reported as unreadable, which is false.
            #
            # ⭐ ``touched`` comes from the same pure function the accessor used
            # to decide what to read, so the two cannot disagree about who was
            # asked about.
            if node.local_id in touched:
                if node.prior_events is None:
                    out.extend(_wrap("already has: (could not be read)", "        "))
                else:
                    out.extend(
                        _wrap(
                            "already has: " + " · ".join(node.prior_events)
                            if node.prior_events
                            else "already has: none of these",
                            "        ",
                        )
                    )
            # ⛔ **#328: a source this record ALREADY cites, stated as a fact.**
            # Same convention as ``already has:`` above: information, not
            # judgement, and no warning. Public citations only; the accessor never
            # puts a private one in an entry. Keyed on (kind, Gramps ID), because
            # IDs are unique only within a kind. Two new citations of one source
            # on this record give two entries with one fact, so the line is
            # stated once.
            facts: list[str] = []
            for sourced in already_sourced:
                fact = source_already_cited_fact(sourced)
                if (sourced.kind, sourced.target) == (node.kind, node.gramps_id) and (
                    fact not in facts
                ):
                    facts.append(fact)
            for fact in facts:
                out.extend(_wrap(fact, "        "))
            # ⛔ An attached EVENT is recorded as rendered here.
            #
            # ⚠️ Without this it rendered under ATTACHING TO EXISTING **and again
            # under ALSO WRITTEN**, with its citation counted twice -- the
            # preview asserting two additions where the writer makes one. Caught
            # by the completeness backstop before this shipped, which is that
            # backstop doing exactly what it is for.
            for index, event in enumerate(graph.events):
                if event.get("id") == node.local_id:
                    shown_events.add(index)
            entry = (
                people_by_id.get(node.local_id)
                or places_by_id.get(node.local_id)
                or families_by_id.get(node.local_id)
                or events_by_id.get(node.local_id)
                or citations_by_id.get(node.local_id)
                or (graph.source if graph.source and source_id == node.local_id else {})
                or {}
            )
            # ⭐ An existing family is ADDED TO, and this is the line that says
            # what the addition is. Without it the owner approved "attach to this
            # household" with no statement of what would be put in it.
            if node.local_id in families_by_id:
                # ⛔ De-duplicated, because the WRITER de-duplicates. A graph may
                # name the same child twice, and two local ids may name the same
                # gramps_id -- the writer passes the resolved handles through
                # ``_unique`` and adds one ChildRef, so rendering the person
                # twice makes the owner approve, and the journal record, an
                # addition that never happens.
                #
                # ⚠️ Keyed on the resolved gramps_id where there is one, which is
                # as close to the writer's handle-level identity as a renderer
                # that never touches the database can get. Two distinct NEW
                # people become two distinct records anyway, so the local id is
                # the right key for them.
                #
                # ⛔ **And SPLIT, because the writer skips children the family
                # already holds.** ``node.children`` carries those Gramps IDs,
                # read from the tree by the accessor.
                #
                # ⚠️ **Already-there children are shown, never omitted.** Dropping
                # them silently loses the distinction between *the agent did not
                # propose this person* and *the agent proposed them and they were
                # already here* -- and that difference is what tells the owner
                # whether the agent's lookups worked at all.
                already_there = set(node.children)
                seen_children: set[Any] = set()
                joining: list[str] = []
                present: list[str] = []
                for child in entry.get("children") or []:
                    resolved_child = resolved.get(child)
                    key = (
                        resolved_child.gramps_id
                        if resolved_child is not None and resolved_child.found
                        else child
                    )
                    if key in seen_children:
                        continue
                    seen_children.add(key)
                    # ⭐ A child being CREATED cannot already be in the family: it
                    # has no Gramps ID, so ``key`` is its local id and can never
                    # match. The membership test is safe for both kinds.
                    (present if key in already_there else joining).append(named_node(child))
                # ⛔ This line speaks about CHILDREN and nothing else. Saying
                # "nothing would be added to this family" was a claim about the
                # whole operation, and it was false: a citation or a note whose
                # attach_to names the family IS committed onto it -- ``family``
                # is in the writer's commit table -- and ``attached_to`` renders
                # exactly that, three lines below, contradicting it.
                # ⛔ **The bullet goes in the TEXT; the indent is spaces.**
                #
                # ⚠️ Passing ``"      + "`` as the indent put it on the
                # CONTINUATION lines too -- ``_wrap`` uses one string for both --
                # so a child list long enough to wrap rendered as two bullets and
                # **a surname on its own read as an extra child**:
                #
                #     + adding as children: I0001  Beta Testcase, I0002  Gamma
                #     + Testcase
                #
                # ⭐ Three children named, four apparently added, at the moment the
                # owner is counting them. **The dialog asserting a person who does
                # not exist is the preview/write class reached by formatting** --
                # and this was the only call site passing a bullet as an indent;
                # every other puts it in the text exactly like this.
                # ⛔ Three cases, not two, and the middle one is the ORIGINAL
                # sentence kept intact: a graph naming no children at all still
                # says exactly what it always said. The third case only exists
                # because a graph CAN name children and add none of them.
                if joining:
                    children_line = "+ adding as children: " + ", ".join(joining)
                elif not (entry.get("children") or []):
                    children_line = "+ no children named for this family"
                else:
                    children_line = (
                        "+ no children would be added -- every one named is already here"
                    )
                out.extend(_wrap(children_line, "      "))
                # ⛔ A SEPARATE line, and only when there is something to say.
                #
                # ⚠️ It is not a warning and must not read as one. The agent
                # naming somebody already recorded is the ordinary result of a
                # correct lookup; the owner needs to see it happened, not to be
                # told it was wrong.
                if present:
                    out.extend(
                        _wrap(
                            "+ already in this family, so not added again: " + ", ".join(present),
                            "      ",
                        )
                    )
            dropped = dropped_fields(entry)
            if dropped:
                # ⛔ BR-4: with edits, "nothing already in your tree is changed"
                # is false. The replacement says only what is true of a mixed
                # proposal: this field is not applied, the only existing records
                # changed are the named fields under EDITING EXISTING, and the
                # creations and attachments shown elsewhere still go ahead.
                # Without edits the sentence is byte-identical to before.
                tail = (
                    " -- NOT applied; of the records already in your tree only the "
                    "fields named under EDITING EXISTING change, and the creations and "
                    "attachments shown here still go ahead)"
                    if graph.edits
                    else " -- NOT applied; nothing already in your tree is changed)"
                )
                out.extend(
                    _wrap(
                        "(the document also gave " + ", ".join(dropped) + tail,
                        "      ",
                    )
                )
            out.extend(attached_to(node.local_id, "      "))
            out.append("")

    creating_people = [p for p in graph.people if p.get("id") not in resolved]
    creating_places = [p for p in graph.places if p.get("id") not in resolved]
    creating_source = graph.source if graph.source and source_id not in resolved else None
    # ⛔ Families split like everything else. Rendering ALL of them here said
    # "creating a new household" for a family the writer was going to APPEND
    # CHILDREN TO -- and the same family was listed under ATTACHING TO EXISTING
    # at the same time, so the dialog described two different operations at once
    # and neither was the one that would run.
    creating_families = [f for f in graph.families if f.get("id") not in resolved]

    if creating_people or creating_places or creating_source or creating_families:
        out.append("CREATING NEW")
        out.append("")
        if creating_source:
            out.append("  Source  " + str(creating_source.get("title") or "Untitled document"))
            if creating_source.get("author"):
                out.extend(_wrap("author: " + str(creating_source["author"]), "            "))
            if creating_source.get("pubinfo"):
                out.extend(_wrap("detail: " + str(creating_source["pubinfo"]), "            "))
            out.extend(attached_to(source_id, "      "))
            out.append("")
        for person in creating_people:
            gender = str(person.get("gender") or "unknown")
            out.append(f"  Person  {_named(person)}   [{gender}]")
            out.extend(attached_to(person.get("id"), "      "))
            out.append("")
        for place in creating_places:
            # ⛔ **The type and the enclosing place are written, so they are shown.**
            # The parent is named the way every other target is: from the tree
            # when it exists there, from the graph when it is being created.
            out.append(
                "  Place   " + str(place.get("title") or "?") + _place_where(place, named_node)
            )
            out.extend(attached_to(place.get("id"), "      "))
        for family in creating_families:
            parents = " + ".join(named_node(x) for x in (family.get("parents") or []))
            children = ", ".join(named_node(c) for c in (family.get("children") or []))
            out.append("  Family  " + (parents or "(no parents named)"))
            if children:
                out.extend(_wrap("children: " + children, "            "))
            out.extend(attached_to(family.get("id"), "      "))
        out.append("")

    # ⛔ The completeness backstop. Anything the walk above did not reach is
    # rendered here rather than silently omitted -- an event with no people, a
    # note attached to an event, a citation attached to nothing.
    leftovers: list[str] = []
    for index, event in enumerate(graph.events):
        if index in shown_events:
            continue
        leftovers.extend(
            _wrap(
                "Event     "
                + _event_line(event, named_node, str(event.get("id")) in unreadable_dates),
                "  ",
            )
        )
        leftovers.extend(attached_to(event.get("id"), "      "))
    # ⛔ **Per EDGE, and the target is NAMED.**
    #
    # ⚠️ *"Citation -> Parish register p.7"* with no target told the owner an
    # attachment exists and not what it lands on, which is the half of the
    # statement he needs in order to refuse it.
    for index, citation in enumerate(graph.citations):
        missing = undrawn(index, citation, shown_citations)
        if not missing:
            continue
        where = ", ".join(
            named_node(target) if target is not None else "nothing" for target in missing
        )
        leftovers.extend(_wrap("Citation  -> " + citation_text(citation) + "  on: " + where, "  "))
    for index, note in enumerate(graph.notes):
        missing = undrawn(index, note, shown_notes)
        if not missing:
            continue
        target = ", ".join(named_node(one) if one is not None else "nothing" for one in missing)
        # ⛔ **The SECOND render site, and there is no single one.** A typed note
        # whose edge is undrawn, attached to nothing or to a node the walk never
        # reached, renders here and nowhere else -- so a type shown only at the
        # other site is a type the owner never saw for exactly these notes.
        leftovers.extend(_wrap(f"Note      ({note_type_of(note)}, attached to {target}):", "  "))
        leftovers.extend(_wrap(note.get("text") or "(empty)", "      "))
    if leftovers:
        out.append("ALSO WRITTEN")
        out.append("")
        out.extend(leftovers)
        out.append("")

    out.append("-" * 62)
    out.append("")
    if creating_people:
        out.extend(
            _wrap(
                "The people under CREATING NEW are made fresh. Nothing is matched by "
                "name -- if one of them is already in your tree, you get a second copy.",
                "  ",
            )
        )
        out.append("")
    if any(edit.get("field") == DELETE_CITATION for edit in graph.edits):
        # ⛔ PR 3: a deleted citation is a removed record too.
        out.extend(_wrap(EDITED_AND_DELETED_CITATIONS_FOOTER, ""))
    elif any(edit.get("field") == DELETE_EVENT for edit in graph.edits):
        # ⛔ Plan G4: a delete removes a record, which the edited footer denies.
        out.extend(_wrap(EDITED_AND_DELETED_FOOTER, ""))
    elif graph.edits:
        # ⛔ E4: the old sentence is false once a record is edited, so it is
        # replaced, never kept beside a contradiction.
        out.extend(_wrap(EDITED_FOOTER, ""))
    else:
        out.append("Nothing already in your tree is modified. Existing objects are only")
        out.append("added to.")
    out.append("")
    out.append("Write it writes all of the above, in ONE transaction.")
    out.append("Cancel writes nothing at all.")
    # ⛔ **The render guard, and it is the LAST thing this function does.**
    #
    # ⭐ **One seam covers both approval-time call sites**, because both go
    # through here: the dialog the owner reads, and the approved text the
    # journal records. A field added to this renderer later is covered without
    # the guard being edited, which is the doctrine the guard's own comment
    # block states -- it is over what this function EMITS, not over what any
    # field may hold.
    #
    # ⚠️ **Over the LINES, before the join, and that ordering is the mechanism
    # rather than a detail.** Every append above is a single line and ``_wrap``
    # splits multiline note text into separate lines first, so no element of
    # ``out`` legitimately carries U+000A. Scanning the joined string instead
    # would have to permit U+000A everywhere -- and a payload newline smuggled
    # through a field this renderer interpolates raw, such as a person's
    # ``given``, forges a whole line in the approval dialog reading as a record
    # the graph never named. Here it is refused as the ``Cc`` it is.
    #
    # ⚠️ **It raises rather than returning a marker, and the caller must not
    # catch it narrowly.** In the plugin it lands in the approval path's
    # catch-all: fail closed, nothing written, the owner told the write failed.
    render_guard.refuse_unrenderable(out)
    return "\n".join(out)


UNDO_DIRECTORY = ".gramps-live-api-undo"
"""⚠️ **The same directory ``core/apply`` journals into**, deliberately.

Slice 1 journals every write it makes; ``/document`` did not, so a six-object
write was unrecoverable the moment Gramps closed and discarded its in-memory undo
stack. **That has already cost something** -- a document was written that turned
out to be already entered, and removing the duplicates became a manual job.

One directory rather than two: somebody undoing a mistake should not have to know
which path wrote it."""

JOURNAL_FORMAT = "gramps-live-api/document/1"


def journal_record(
    graph: Graph,
    created: dict[str, list[str]],
    attached: dict[str, list[str]],
    *,
    tree_dir: str,
    written_utc: str,
    approved_preview: str,
    backup_path: str = "",
    backup_utc: str = "",
    totals_before: dict[str, int] | None = None,
    edited: dict[str, list[str]] | None = None,
    edits: list[dict[str, Any]] | None = None,
    deleted: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    """What was written, in enough detail to reverse it by hand.

    ⭐ **``deleted`` for a proposal that deleted events** (plan G4): written as
    ``deleted_existing`` only when non-empty. Each deleted event's whole state is
    in that edit's ``restore`` payload, which is what undoing it needs.

    ⭐ **``edited`` and ``edits`` for a proposal that changed existing records**
    (plan C2, E5). ``edited`` names the records changed; ``edits`` carries, in
    apply order, each field's ``before``, ``after`` and exact ``restore``
    payload (the intent journal carries ``edits`` with ``before`` only). Both
    keys are written only when non-empty, so every other record is unchanged.

    ⭐ **Every object created is named by its Gramps ID**, which is what somebody
    types into Gramps to find it again. The graph goes in beside it so the record
    also says what was *asked for*, not only what resulted.

    ``attached`` records the existing objects that gained something -- reversing
    those means removing a reference rather than deleting a record, and the two
    are different jobs.

    ⭐ **The backup is named HERE, and that is R4's precondition 4** -- *the
    backup's age relative to the write is visible without archaeology*. Asking
    *which copy predates this write* is then reading one field, rather than
    comparing file times and hoping.

    ⛔ **``totals_before`` exists because the restore procedure asks for it.** The
    owner is told to reopen Gramps after replacing the file and check the counts;
    without the counts recorded at backup time there is nothing to check against,
    and that step could not be performed. ``accessor.tree_totals()`` produces them
    in O(1), so this is a field to store rather than a walk to add.
    """
    record: dict[str, Any] = {
        "record": JOURNAL_FORMAT,
        "written_utc": written_utc,
        "tree": tree_dir,
        "created": {kind: list(ids) for kind, ids in created.items() if ids},
        "attached_to_existing": {kind: list(ids) for kind, ids in attached.items() if ids},
        "graph": graph.as_dict(),
        "approved_preview": approved_preview,
        "backup": {
            "path": backup_path,
            "taken_utc": backup_utc,
            "totals_before": totals_before or {},
        },
    }
    changed = {kind: list(ids) for kind, ids in (edited or {}).items() if ids}
    if changed:
        record["edited_existing"] = changed
    if edits:
        record["edits"] = [dict(entry) for entry in edits]
    gone = {kind: list(ids) for kind, ids in (deleted or {}).items() if ids}
    if gone:
        record["deleted_existing"] = gone
    return record


def write_journal(tree_dir: str, record: dict[str, Any], *, stem: str) -> tuple[str, str]:
    """Put the record in the tree's own undo directory and return where it landed.

    ⚠️ **``fsync`` before returning**, for the reason ``core/apply`` gives: "the
    record was written" must not mean "the record is in a buffer" while the
    database change reaches the disk.

    ⛔ **And the DIRECTORY is synced too, where the platform allows it.** Syncing
    only the file leaves the directory entry itself unflushed on POSIX, so a
    power loss after the database commit can preserve the tree change and lose
    the record naming its backup -- *the file was durable and its name was not.*
    ⚠️ Windows cannot open a directory for ``fsync``; ``directory_synced`` in the
    returned record says which happened rather than letting a platform silently
    stand in for a guarantee.
    """
    directory = os.path.join(tree_dir, UNDO_DIRECTORY)
    # ⛔ Creating and flushing are one decision -- see ``paths.create_directory``.
    created_levels = paths.create_directory(directory)
    path = os.path.join(directory, stem + ".json")

    # ⛔ **Written beside the target and MOVED into place, never opened over it.**
    #
    # ⚠️ Completion re-uses the intent's stem deliberately -- the completed record
    # must replace the intent, not sit beside it as a second file. But ``open(...,
    # "w")`` TRUNCATES FIRST: for the whole span between that truncation and the
    # fsync below, the only durable link between the committed database change and
    # its backup was a zero-length file. A crash there loses the mapping A4 exists
    # to keep, and loses it *after* the write has already landed.
    #
    # ⭐ ``os.replace`` is atomic on both POSIX and Windows, so at every instant the
    # name holds either the intact intent or the intact completion -- the same bound
    # the backup's own publication uses, for the same reason.
    partial = path + ".partial"
    # ⛔ Owner-only, for the same reason the backup copy is. ⚠️ The bot named the
    # backup; this file is the SAME exposure in a second place -- it carries the
    # approved preview, which is the names and dates the owner just read on
    # screen. Fixing only the site that was named is the enumeration this project
    # keeps paying for, so the rule is *anything this code creates that holds
    # tree data is owner-only*.
    paths.create_file_owner_only(partial)
    with open(partial, "w", encoding="utf-8") as handle:
        json.dump(record, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(partial, path)
    # ⛔ The result is RETURNED, not discarded. An earlier version called this
    # and threw the answer away, so ``write_journal`` reported a durable record
    # on every Windows write -- a check performed and then ignored, which is
    # exactly the same defect as not performing it.
    return path, paths.durable_directory(created_levels)


def caller_preview(graph: Graph) -> str:
    """What the AGENT is shown after proposing. ⛔ Not the approval surface.

    ⭐ **This renders no name it looked up.** It names the Gramps IDs the graph
    carries and says the dialog will show who they are. The hazard is precisely
    the caller echoing back names it resolved itself: a preview that says
    *"attaching to Standlake, Peregrine"* reads as confirmation, when the only
    thing that can confirm it is the tree, in the dialog, in front of the owner.

    ⚠️ **So the split here is ids versus descriptions**, not names versus names.
    """
    attaching_people = [p for p in graph.people if p.get("gramps_id")]
    attaching_places = [p for p in graph.places if p.get("gramps_id")]
    attaching_source = graph.source if graph.source and graph.source.get("gramps_id") else None
    # ⛔ Events are attachable, so this preview has to say so too.
    #
    # ⚠️ It reported EVERY event as created new. For a proposal that correctly
    # named an existing event, the agent's immediate answer contradicted both the
    # approval dialog and the writer -- so a caller could abandon or "fix" a
    # proposal that was already right, and produce the duplicate by fixing it.
    attaching_events = [e for e in graph.events if e.get("gramps_id")]
    # ⛔ Citations are attachable too, and split the way events and families are.
    # Calling an attached citation "always created new" is a false statement to
    # the caller about its own proposal, and the caller "fixing" it by dropping
    # the gramps_id produces the duplicate.
    attaching_citations = [c for c in graph.citations if c.get("gramps_id")]
    creating_people = [p for p in graph.people if not p.get("gramps_id")]
    creating_places = [p for p in graph.places if not p.get("gramps_id")]
    creating_source = graph.source if graph.source and not graph.source.get("gramps_id") else None

    out: list[str] = []
    # ⭐ M9: the files FIRST, from the graph alone: the caller's own path and
    # digest, and each target by Gramps ID or local id. ⛔ No base path, which
    # is never sent to the caller.
    if graph.media:
        targets_of = _caller_media_targets(graph)
        out.append("LINKING FILES (nothing is copied, moved or changed on disk)")
        for entry in graph.media:
            out.append(
                f"  {entry.get('id')}  {entry.get('path')}  sha256 "
                f"{str(entry.get('sha256')).lower()}"
            )
            out.append(f"      -> {targets_of(entry)}")
            if entry.get("date"):
                # ⛔ Provisional, and it says so (OQ-13), as an edit's date does.
                out.append(
                    f'      date: requested "{entry.get("date")}" (NOT the stored form: '
                    "Gramps reads it at approval; a date it cannot read is refused)"
                )
        out.append(
            "  (the dialog shows each record and the file's full path, and reads the file again)"
        )
        out.append("")
    # ⭐ The edits FIRST, from the graph alone: Gramps ID, field, was -> now, and
    # no name looked up (plan C2). The dialog shows who each record is.
    if graph.edits:
        out.append("EDITING EXISTING RECORDS")
        for edit in graph.edits:
            kind = field_kind(edit.get("field")) or "record"
            line = _caller_edit_line(edit)
            if edit.get("field") == PREPEND:
                # ⭐ The new text, one line per line: the agent sent it, so it is
                # not a looked-up value.
                out.append(f"  {kind}    {edit.get('gramps_id')}  {line}")
                out.extend("      " + part for part in str(edit.get("now") or "").split("\n"))
                continue
            out.append(f"  {kind}{' ' * max(1, 8 - len(kind))}{edit.get('gramps_id')}  {line}")
        out.append(
            "  (the dialog will show each record and its current values, read from the tree)"
        )
        out.append("")
    if (
        attaching_people
        or attaching_places
        or attaching_source
        or attaching_events
        or attaching_citations
    ):
        out.append("ATTACHING TO EXISTING RECORDS")
        for entry in attaching_people:
            out.append(f"  person  {entry['gramps_id']}")
        for entry in attaching_events:
            out.append(f"  event   {entry['gramps_id']}")
        for entry in attaching_citations:
            out.append(f"  citation {entry['gramps_id']}")
        for entry in attaching_places:
            out.append(f"  place   {entry['gramps_id']}")
        if attaching_source:
            out.append(f"  source  {attaching_source['gramps_id']}")
        out.append("  (the dialog will show who these are, read from the tree)")
        out.append("")

    if creating_people or creating_places or creating_source:
        out.append("CREATING NEW RECORDS")
        for entry in creating_people:
            out.append(f"  person  {_named(entry)}")
        for entry in creating_places:
            out.append(
                f"  place   {entry.get('title') or '?'}"
                + _place_where(entry, lambda local: _caller_place_name(graph, local))
            )
        if creating_source:
            out.append(f"  source  {creating_source.get('title') or 'Untitled'}")
        out.append("")
        # ⚠️ Scoped to a NON-EMPTY creating section. Warning about duplicates
        # when nothing is being created is noise that teaches the reader to skip
        # the warning that matters.
        if creating_people:
            out.append(
                "  WARNING: the people above are created fresh. Nothing is matched by "
                "name. If any of them is already in the tree, use find_people to get "
                "their Gramps ID and pass it as gramps_id instead."
            )
            out.append("")

    # ⛔ Events are no longer always created new, so the count is split the same
    # way families' already is. **Saying "always created new" about a node the
    # caller correctly attached is a false statement about its own proposal**, and
    # the caller acting on it produces the duplicate.
    new_events = [e for e in graph.events if not e.get("gramps_id")]
    if new_events:
        out.append(f"  {len(new_events)} events (created new)")
    if attaching_events:
        out.append(
            f"  {len(attaching_events)} events (attaching to an event already in the "
            "tree; its type, date and place are left exactly as they are)"
        )
    new_citations = [c for c in graph.citations if not c.get("gramps_id")]
    if new_citations:
        out.append(f"  {len(new_citations)} citations (created new)")
        # ⛔ **#330: where each new citation goes**, one line per citation, from
        # the graph alone. The count said a citation was made and never where,
        # so a citation on the wrong record read exactly like a right one.
        targets_of = _caller_citation_targets(graph)
        for citation in new_citations:
            out.append(f"      {citation.get('id')} -> {targets_of(citation)}")
    # ⭐ Notes alone keep the shared line: they are still always created.
    if graph.notes:
        out.append(f"  {len(graph.notes)} notes (always created new)")
    # ⛔ Families are NOT always created new any more, and saying so here was a
    # false statement to the caller about what its own proposal would do. One
    # carrying a gramps_id is added to instead.
    existing_families = [f for f in graph.families if f.get("gramps_id")]
    new_families = [f for f in graph.families if not f.get("gramps_id")]
    if new_families:
        out.append(f"  {len(new_families)} families (created new)")
    # ⛔ **#329: "adding children" only where children are named.** An existing
    # family that is only cited, noted or given an event gains no child, and
    # the sentence said it would. Split, so a family naming children keeps the
    # original sentence exactly.
    joining = [f for f in existing_families if f.get("children")]
    childless = [f for f in existing_families if not f.get("children")]
    if joining:
        out.append(
            f"  {len(joining)} families (adding children to a family already in the tree; "
            "its recorded parents are not changed)"
        )
    if childless:
        out.append(
            f"  {len(childless)} families already in the tree, no children named, its "
            "recorded parents not changed: " + ", ".join(str(f["gramps_id"]) for f in childless)
        )
    return "\n".join(out).rstrip()


def _caller_citation_targets(graph: Graph) -> Callable[[dict[str, Any]], str]:
    """A function naming one new citation's ``attach_to`` targets (#330).

    ⭐ **From the graph alone**, like the rest of the caller preview: an existing
    target is ``<kind> <gramps_id>``, a new one ``<kind> <local id> (new)``, and
    an added alternate name ``alternate name <edit id> on <gramps_id>``. The kind
    is always named, because Gramps IDs are unique only within a kind.

    ⛔ **Each target once, in first-occurrence order, because the WRITER
    de-duplicates** (``_unique``, as ``undrawn`` in ``preview`` does).
    """
    named: dict[Any, str] = {}
    for group in ("people", "places", "events", "families"):
        kind = ATTACHABLE[group]
        for entry in _entries(graph, group):
            local = entry.get("id")
            named[local] = (
                f"{kind} {entry['gramps_id']}"
                if entry.get("gramps_id")
                else f"{kind} {local} (new)"
            )
    for edit in graph.edits:
        if edit.get("field") == ADD_NAME:
            named[edit.get("id")] = f"alternate name {edit.get('id')} on {edit.get('gramps_id')}"

    def targets_of(citation: dict[str, Any]) -> str:
        targets = list(dict.fromkeys(citation.get("attach_to") or []))
        if not targets:
            return "attached to nothing"
        return ", ".join(named.get(target, str(target)) for target in targets)

    return targets_of


def _caller_media_targets(graph: Graph) -> Callable[[dict[str, Any]], str]:
    """A function naming one media entry's targets from the graph alone (plan M9).

    ``<kind> <gramps_id>`` for an existing record, ``<kind> <local id> (new)``
    for one this graph creates; each once, in the writer's order."""
    named: dict[Any, str] = {}
    for group in ("people", "events", "citations"):
        kind = ATTACHABLE[group]
        for entry in _entries(graph, group):
            local = entry.get("id")
            named[local] = (
                f"{kind} {entry['gramps_id']}"
                if entry.get("gramps_id")
                else f"{kind} {local} (new)"
            )

    def targets_of(entry: dict[str, Any]) -> str:
        return ", ".join(named.get(target, str(target)) for target in media_targets(entry))

    return targets_of


def _caller_edit_line(edit: dict[str, Any]) -> str:
    """One edit as the CALLER's preview names it, from the graph alone."""
    field_name = str(edit.get("field"))
    # ⭐ Link edits (plan G4), from the graph alone: no event looked up.
    if field_name == SHARE_EVENT:
        return f"+ event {edit.get('event')} as {share_role_shown(edit.get('role'))}"
    if field_name == REMOVE_EVENT:
        return f"- event {edit.get('event')} (this person's reference to it is removed)"
    if field_name == DELETE_EVENT:
        return "x DELETE this event from the tree (refused if anything still refers to it)"
    if field_name == REMOVE_CHILD:
        return (
            f"- child {edit.get('child')} (this family's link to the child is removed; "
            "both stay in the tree)"
        )
    if field_name == CHILD_RELATION:
        return (
            f"child {edit.get('child')}: {edit.get('side')} relation: "
            f"{child_relation_shown(str(edit.get('was')))} -> "
            f"{child_relation_shown(str(edit.get('now')))}"
        )
    # ⭐ Citation edits (PR 3), from the graph alone: no record looked up.
    if field_name == REMOVE_CITATION:
        return (
            f"- cited by {edit.get('from_kind')} {edit.get('from')} (that record's own "
            "reference to this citation is removed)"
        )
    if field_name == DELETE_CITATION:
        return "x DELETE this citation from the tree (refused if anything still cites it)"
    # ⭐ Family edits (M7 PR A), from the graph alone: no record looked up.
    if field_name == ADD_PARENT:
        return (
            f"+ {edit.get('side')}: person {edit.get('person')} (refused unless that side is "
            "empty; the children's relationships are not changed)"
        )
    if field_name == PREPEND:
        return "note text: adding at the top, the existing text kept below it:"
    if field_name == "date":
        # ⛔ **Provisional, and it says so** (plan C2, review r1 finding 3, E4b):
        # only the plugin's ``_gramps_date`` knows the stored form, at approval.
        return (
            f"date: {_empty_shown(str(edit.get('was') or ''))} -> requested "
            f'"{edit.get("now")}" (NOT the stored form: Gramps reads it at approval; '
            "the dialog shows the stored form, and a date it cannot read is refused, "
            "reported by document_status)"
        )
    if field_name in SCALAR_EDIT_FIELDS:
        return (
            f"{EDIT_LABELS[field_name]}: {_empty_shown(str(edit.get('was') or ''))} -> "
            f"{_empty_shown(str(edit.get('now') or ''))}"
        )
    sign = "+" if field_name == ADD_NAME else "-"
    return f"{sign} alternate name ({edit.get('type')}): {_added_name(edit)}"


def _caller_place_name(graph: Graph, local: Any) -> str:
    """A parent place as the CALLER's preview names it: by Gramps ID, or by title.

    ⛔ **No name it looked up**, the rule this preview is built on: an existing
    parent is named by the ``gramps_id`` the graph carries, and the dialog shows
    what that id is. A new parent is named by the title the graph gives it.
    """
    for place in graph.places:
        if place.get("id") != local:
            continue
        if place.get("gramps_id"):
            return str(place["gramps_id"])
        return str(place.get("title") or "?")
    return str(local)


CREATABLE = ("people", "events", "places", "families", "citations", "notes", "sources", "media")
"""Every kind ``writer.write`` can create. ⛔ **One list, and the summary derives
from it**, because two tallies drift and one cannot."""


def summarise_created(created: dict[str, list[str]]) -> str:
    """What a write actually made, from the record of what it made.

    ⛔ **Derived, never hand-maintained.** The writer used to keep a second
    ``counts`` dict beside the record of created objects -- and that dict had six
    keys where the record had seven. **A source was written and the log line said
    zero sources**, which is worse than cosmetic: that line had already been used
    as evidence for what a write did.

    ⚠️ **A diagnostic that under-reports reads as evidence of absence.** So the
    second tally is deleted rather than corrected: a kind that is created is a
    kind that is counted, by construction.
    """
    parts = [f"{len(created.get(kind) or ())} {kind}" for kind in CREATABLE if created.get(kind)]
    return ", ".join(parts) or "nothing"


def summary(graph: Graph) -> str:
    """One line, for the agent. ⛔ No names -- the agent supplied them already."""
    parts = [f"{len(graph.people)} people"]
    for label, items in (
        ("events", graph.events),
        ("places", graph.places),
        ("families", graph.families),
        ("citations", graph.citations),
        ("notes", graph.notes),
    ):
        if items:
            parts.append(f"{len(items)} {label}")
    if graph.source:
        parts.append("1 source")
    if graph.edits:
        parts.append(f"{len(graph.edits)} edits")
    # ⭐ M9: only for a graph that links files, so every other summary is unchanged.
    if graph.media:
        parts.append(f"{len(graph.media)} media")
    return ", ".join(parts)


def summarise_edited(edited: dict[str, list[str]]) -> str:
    """The records a write changed, by kind, or ``""`` when it changed none (plan C2)."""
    parts = [f"{len(ids)} {kind}" for kind, ids in edited.items() if ids]
    return ("edited " + ", ".join(parts)) if parts else ""


def summarise_deleted(deleted: dict[str, list[str]]) -> str:
    """The records a write deleted, by kind, or ``""`` when it deleted none (plan G4)."""
    parts = [f"{len(ids)} {kind}" for kind, ids in deleted.items() if ids]
    return ("deleted " + ", ".join(parts)) if parts else ""
