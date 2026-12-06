"""The live reads, the document write path and its proposal store, and nothing else on the wire.

⚠️ **Two things an agent may not do, and they are the whole design.**

1. **It may not supply what is written.** ``propose_document`` parses the graph
   here, checks every Gramps ID against the open tree here, and stores it here.
   What comes back is an id and a preview. ``approve_document`` takes an id and
   **has no graph parameter**, so the agent can only name a stored proposal --
   and name it wrongly, which every refusal in ``core.proposals`` is about.
2. **It may not say yes.** ``approve_document`` puts the stored graph in front of
   the owner in a modal dialog **inside Gramps**, rendered from the stored record.
   The agent owns the transcript; it does not own that dialog.

⭐ **It learns what the dialog decided only AFTERWARDS, and only by asking.**
``approve_document`` answers *shown*, not *written*: it returns as soon as the
dialog is scheduled, because holding a connection while a human reads would time
out mid-decision. ``document_status`` reads what happened from what was recorded
(G1, due-out M1; the owner accepted the agent learning the outcome at the plan
gate, OQ-5). Approval itself still happens only in the dialog.

Binding and approval are different questions and both are needed. Binding --
*is the thing written the thing that was approved?* -- is answered by the graph
never travelling through the agent at approval time. Approval -- *did a human say
yes?* -- is answered by the dialog. Binding alone would leave the human's yes as
something the agent asserts, which is the auto-approving path the brief forbids.

⛔ **The note flow is gone, and with it the console.** ``propose_note``,
``approve``, ``list_people`` and the export they read are retired by R9. The
dialog inside Gramps is now the only approval surface there is: it is a weaker
trust argument than a console this process held no handle on, and that cost is
recorded rather than glossed. See ``docs/slice2-mcp.md``.

⚠️ **What this does NOT defend against.** The agent can misrepresent the proposal
in its transcript, propose repeatedly hoping for a tired click, and nothing
authenticates the caller at all -- the agent host launches this as the owner, so
it is one trust domain by construction. **A human who approves without reading
the dialog is not protected by any of it.**

⚠️ **The adapter stays thin, deliberately.** The reads go to the host over
loopback, the graph is parsed by ``host.document``, the store is
``core.proposals``, and the blessing is ``core.apply``'s. Everything below is
unit-tested on a runner that has never seen Gramps or an MCP client.
"""

from __future__ import annotations

import contextlib
import datetime
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from typing import Any, Literal, Protocol

from mcp.server import MCPServer

from gramps_live_api import config
from gramps_live_api.core import apply, proposals
from gramps_live_api.host import document, outcomes, paths, reads

TOOL_NAMES = frozenset(
    {
        "propose_document",
        "propose_edit",
        "propose_links",
        "propose_citation_edits",
        "propose_family_edits",
        "propose_media",
        "approve_document",
        "find_people",
        "find_place",
        "find_source",
        "find_citation",
        "list_events",
        "find_families",
        "list_family_events",
        "list_notes",
        "list_associations",
        "list_citations",
        "find_orphans",
        "tree_totals",
        "tree_name",
        "changed_since",
        "read_record",
        "ancestors",
        "document_status",
        "withdraw_document",
        "pending_documents",
    }
)
"""The whole surface, and the tests assert the server's own answer equals this.

⚠️ **It has been three, then five, then sixteen, then seventeen, then eighteen,
then twenty, then twenty-one, then twenty-two, then twenty-three, then
twenty-four, then twenty-five, and it is now twenty-six**, and the
number was never the invariant.
What criterion 1 is actually about survives the note flow's retirement
unchanged: the surface is asserted against what the server exposes rather than against a comment.
⛔ **``approve_document`` still answers *shown*, not *written*.** What the owner
decided is read afterwards, by ``document_status``, from what was recorded."""

SERVER_NAME = "gramps-live-api"

GETTING_STARTED_PROMPT = "getting_started"
"""The name of the prompt below, used by the test that asserts it is listed."""

GETTING_STARTED = """Read this before proposing anything into a Gramps tree through this server.

SAY WHICH TREE YOU ARE IN, FIRST. Call tree_name before anything else and say
the name back to the person you are working with. More than one tree on a
machine can be writable, so counts alone never identified one, and a proposal
aimed at the wrong tree is a write somebody has to undo. If the name is not the
tree you were told to work in, STOP AND ASK.

*** LOOK IT UP BEFORE YOU CREATE. An id you did not look up is a duplicate you
will make. person -> find_people. place -> find_place. source -> find_source.
family -> find_families. A person's OWN events (birth, death, census) ->
list_events. A COUPLE's events (MARRIAGE, divorce) sit on the FAMILY, on neither
spouse -> find_families then list_family_events. list_events never returns
one. ***

A CITATION ALREADY IN THE TREE IS CITED AGAIN, NEVER COPIED. Before proposing a
document whose source already exists, call find_citation with the source and the
page. If that page is already cited on that source, the document is already in
the tree: do not create a second citation of it. To make that citation support
more records, give it its "gramps_id" and name the new records in "attach_to". Its
page, source and date are left exactly as they are, and sending "source" on it
is REFUSED. A record that already holds the citation refuses the whole proposal;
list_citations shows what a record already cites. Leave "gramps_id" out only
for a new reading of a document, which is a new citation.

AN EMPTY RESULT IS NOT PROOF OF ABSENCE. A search that returns nothing may mean
the spelling differs, or the record is marked private and deliberately out of
reach. Say what you searched for and what came back; do not conclude the person
is not there.

*** ONE LOCAL ID PER RECORD. Two local ids carrying one "gramps_id" are REFUSED.
A document naming one person twice -- head of household, then a relationship
column -- is ONE person, one local id. Listing one local id twice in a list is
fine. ***

ONE CENSUS EVENT PER PERSON. A census page lists a household; each person in it
gets their own Census event, not one event shared between them.

BEFORE PROPOSING AN EVENT, CALL list_events ON THAT PERSON. Almost everyone
already has a Birth event, and a second one is not a correction -- attach the
citation to the one that is there. Create a Birth event only for a person who
has none.

EVERY LOOKUP THAT RETURNS ROWS IS CAPPED AT 25, WITH NO PAGING. list_events,
find_people, find_source and find_citation all answer with "capped" and
"withheld", and list_events has no type filter either. IF "capped" IS TRUE, WHAT
YOU ARE LOOKING FOR MAY BE AMONG THE WITHHELD ROWS, AND AN ANSWER THAT DOES NOT
CONTAIN IT PROVES NOTHING. Narrow the search and look again, or stop and ask.
Never conclude a record is absent from a capped answer.

Two places that bites hardest. The Birth you did not see may be withheld, so a
capped list_events is not a reason to create a second one. And find_citation
matches a page by TERM rather than exactly -- a page of "1" can fill all 25 rows
with other pages while the exact one is withheld -- so a capped find_citation is
not evidence the document has not been entered before.

The approval dialog also shows what each attached person already
holds, on an "already has:" line, but that is the reader's last check and not
your first: they are reading a whole household at once, and you are looking at
one person before the proposal exists.

IF THE DOCUMENT DISAGREES WITH WHAT THE TREE RECORDS, that is two sources
disagreeing. Say so and stop. It is research, not a fix, and a second event is
not how it gets resolved.

ASK BEFORE USING AN EVENT TYPE YOU HAVE NOT SEEN IN THIS TREE. An unrecognised
type does not fail -- it silently creates a NEW CUSTOM TYPE carrying whatever
word you sent, and nothing reports that it is new. Use the types the tree
already uses, and ask about anything else.

ALWAYS SUPPLY A SOURCE. A fact with no citation is a fact nobody can check
later. The graph takes one "source" object and citations that attach to what it
supports.

A MARRIAGE GOES ON THE FAMILY: give the event "family", and give it a LOCAL id
-- the id you invented in this graph, not a Gramps ID. An event with only
"people" lands on them, which is wrong for a marriage.

DATES: write "abt 1877" for an approximate year. Do NOT write "1877?" -- "?" is
not in Gramps' vocabulary and the date will not parse.

The graph's groups are exactly: people, places, events, source, citations,
families, notes. Any other top-level key is refused by name.
propose_edit also takes "edits", to change records already in the tree.
propose_links takes "edits" that share, remove or delete events (and remove
children or change their relationship type), to change which records point at
which.
propose_citation_edits takes "edits" that remove a citation from a record or
delete one, to merge a duplicate citation.
propose_family_edits takes "edits" that add an existing person as a family's
missing father or mother.
propose_media takes "media", to link files already on this computer to a
citation as Gramps media; nothing on disk is copied or moved.
"""


class ToolRefusal(Exception):
    """This call is refused. Nothing has been written."""


class TargetIsPrivate(ToolRefusal):
    """The person carries Gramps' own ``priv`` flag, so they cannot be a target.

    ⚠️ **Refused BY NAME rather than reported absent, which is ruling 1's own
    wording.** Silence would leave the caller unable to tell *no such person*
    from *that person is private* -- the same defect class as a lock refusal
    that names no remedy. A test asserts the two messages differ.
    """


class OperationNotWellFormed(ToolRefusal):
    """``schema.validate`` refuses the operation these arguments describe."""


# ---------------------------------------------------------------------------
# The descriptions, generated from the frozensets
#
# ⚠️ **In a server the description is the ONLY documentation the caller ever
# sees.** Today the only way to learn that ``note_type`` is closed is to guess
# wrong and read ``NOTE_TYPE_UNKNOWN``, which is issue #64's second half. A set
# spelled out beside the frozenset goes stale the first time somebody adds a
# member, silently, so these are interpolated from the frozensets themselves and
# asserted to agree with them in both directions.
# ---------------------------------------------------------------------------

DESCRIPTION_BUDGET = 2048
"""⛔ **How much of a tool description actually reaches the model.** MEASURED.

⚠️ A description longer than this is **delivered cut, mid-sentence**, and the
model is never told anything past the cut. ``propose_document`` ran to 5618
characters and arrived at 2048 -- **63% lost**, and what fell past the cut was
every *look it up before you create it* rule. A model received the exact shape of
a graph and no instruction to look anything up, so it would duplicate a person or
an event and hit no refusal doing it, because creating is the default and is
legitimate.

⭐ **Per tool, not shared across the schema.** Established by loading
``propose_document`` alone: it was still cut at 2048, where a shared budget would
have given it the whole allowance. A second tool at 1190 characters arrived
complete. **So shortening one description is a real fix, not a proxy** -- which
was the open question, and the answer decided the shape of the repair.

⚠️ **Characters, and bytes are indistinguishable on this evidence**, because every
description is pure ASCII (5618 characters == 5618 bytes). If one ever gains a
non-ASCII character the two stop agreeing, and this constant should be re-measured
rather than trusted.

⛔ **Enforced by test, not by reading.** Judging a docstring short enough by eye is
the check class that has failed repeatedly here -- the answer comes from the
reader instead of from the thing being checked.
"""


FIND_PEOPLE_DESCRIPTION = (
    "Search people in the OPEN Gramps tree by name, and get their Gramps IDs. "
    "Searches alternate name spellings as well as the primary name, and ignores "
    "accents. USE THIS BEFORE PROPOSING ANYBODY, so you attach to the person who "
    "is already there instead of creating a duplicate. A search term is required. "
    "Private people are never returned and are not counted in any total."
)

FIND_PLACE_DESCRIPTION = (
    "Search places in the OPEN tree and get their Gramps IDs. Matches a place's "
    "own name and the names in its hierarchy. A row may carry hierarchy: its name "
    "then each enclosing place's name, as far as they can be shown; a row without "
    "it may still sit inside another place. Use it before naming a place: a tree "
    "often holds several spellings of one village, and picking blind makes "
    "another. A search term is required."
)

FIND_SOURCE_DESCRIPTION = (
    "Search sources in the OPEN tree by title or author, and get their Gramps "
    "IDs. Use it before proposing a source: the same parish register should be "
    "cited across many documents, not copied per document. A term is required."
)

FIND_CITATION_DESCRIPTION = (
    "ASK THIS FIRST: has this document already been entered? Lists the citations "
    "of one source, optionally narrowed by page. If a citation already names the "
    "page you are about to enter, the document is probably already in the tree -- "
    "say so to the owner instead of proposing it again."
)

LIST_EVENTS_DESCRIPTION = (
    "The events already recorded on one person, by Gramps ID. Use it before "
    "proposing an event, so citing what is already there stops meaning "
    "duplicating it. Refused by name if that person is marked private."
)

FIND_FAMILIES_DESCRIPTION = (
    "The families one person belongs to, as spouse or as child, with their "
    "Gramps IDs. ASK THIS BEFORE PROPOSING A FAMILY: a tree holds one family per "
    "couple, and creating a second splits their children across two households. "
    "Pass the family Gramps ID as gramps_id on a families node to add to the one "
    "that already exists."
)

LIST_FAMILY_EVENTS_DESCRIPTION = (
    "The events recorded on a FAMILY rather than on a person -- a marriage is "
    "one of these. Asking a person for their events and concluding there is no "
    "marriage is how a second marriage record gets entered for a couple who "
    "already have one. Use find_families first to get the family Gramps ID. "
    "If it shows no marriage and a document says there was one, you can now "
    "propose it: put the family local id in the event's family field and it is "
    "written onto the family, so this lookup reports it afterwards."
)

LIST_NOTES_DESCRIPTION = (
    "The notes attached to one record, with their Gramps IDs, so they can be "
    "named for a manual cleanup. kind is person, place, source or family."
)

LIST_ASSOCIATIONS_DESCRIPTION = (
    "A person's recorded associations -- godparents and similar -- with the "
    "relationship as the tree spells it. READ ONLY: associations cannot be "
    "proposed. Use it to avoid proposing somebody who is already recorded."
)

LIST_CITATIONS_DESCRIPTION = (
    "What cites one record, and from which source. ASK THIS BEFORE ADDING A "
    "CITATION: a record already carrying one does not need a second copy of "
    "the same claim. It also answers the opposite question -- a record with "
    "NO citation is a fact in the tree with nothing standing behind it. kind "
    "is person, event, family, place or citation."
)

FIND_ORPHANS_DESCRIPTION = (
    "Records of one kind that nothing in the tree references. A citation "
    "attached to nothing still exists and still looks correct, and does no "
    "work -- it cites nothing. Use it to find cleanup the owner should do by "
    "hand. kind is citation, source, note, place or repository. READ ONLY: it "
    "reports, it never deletes, and deletion is the owner's."
)

TREE_TOTALS_DESCRIPTION = (
    "How many people, families, events, places, sources, citations, notes, "
    "repositories and media the open tree holds. Every other read needs a "
    "search term, so this is the only way to ask how big the tree is -- "
    "useful for confirming an import landed. Counts include private records, "
    "because an aggregate over the whole tree names nobody."
)

TREE_NAME_DESCRIPTION = (
    "Which tree is open, by name, plus how many people it holds. ASK THIS "
    "FIRST, BEFORE ANY PROPOSAL, AND SAY THE NAME BACK: more than one tree on "
    "this machine can be writable, so counts alone do not tell you which one "
    "you are looking at, and a proposal aimed at the wrong tree is a write the "
    "owner has to undo. If the name is not the tree you were told to work in, "
    "STOP AND ASK. A closed tree answers open false and nothing else, which is "
    "the ordinary state before a tree is loaded, not an error."
)

CHANGED_SINCE_DESCRIPTION = (
    "What changed in the tree on or after a date, one collection at a time. "
    "ASK THIS BEFORE CONCLUDING SOMETHING IS ALREADY ENTERED: the alternative "
    "is diffing a stale export by hand, which is how a record gets entered "
    "twice. since is a date like 2026-08-01; kind is people, families, "
    "events, places, sources, citations or notes. One collection per call, "
    "because a single sweep of all of them costs about three quarters of a "
    "second inside the Gramps main loop."
)

READ_RECORD_DESCRIPTION = (
    "One record by its Gramps ID. A person: their names (primary and alternate, "
    "with type), each of their events with their role, the event's citations and "
    "the people and families on it, and their families. An event: type, date, "
    "place, description, its participants with role, and its citations. A "
    "family: its father and mother, and its children, each child with their "
    "relationship to the father and to the mother (Birth, Adopted, Stepchild and "
    "so on, as the tree records it). Any other ID (place, source, citation, "
    "note): that it exists, its kind, and how the tree shows it. A place may also "
    "carry hierarchy, its name then each enclosing place's name in order, as far "
    "as they can be shown, and enclosed_by, the Gramps ID of the place enclosing "
    "it. Both are left out when no enclosing place can be shown, so their absence "
    "does not prove a place has no parent. A citation also carries media: each "
    "file it links, with path, description and sha256. A media object: path, "
    "mime, date, sha256, checksum_md5 and referrers, the records linking it; a "
    "full stored path shows only its file name, with absolute true. Private names, "
    "events, citations, participants, families, parents, children, media and "
    "referrers are left out of these lists and not counted. Not returned: a "
    "person's own citations, notes and associations; use list_citations, "
    "list_notes and list_associations. Use it to check an ID you were given or "
    "guessed before relying on it. kind is optional; pass it (person, family, "
    "event, place, source, citation, note or media) only if told the ID is held by two "
    "kinds. An ID not in the tree answers found false. A private record is "
    "refused by name. Every list is capped at 25 and says when it is. A person "
    "also carries name_details: each public name's exact given, surname and "
    "type_key, which propose_edit compares against. A note also carries "
    "text_sha256, the digest of its whole text, which a propose_edit prepend "
    "carries as was."
)

ANCESTORS_DESCRIPTION = (
    "A person's ancestors by Gramps ID, as one flat list in Ahnentafel order: the "
    "person is 1, the father of n is 2n and the mother 2n+1. Each row: number, "
    "generation, Gramps ID, name, birth and death (date and place; empty when not "
    "recorded or private), and relation: how the child below is linked to this "
    "parent (Birth, Adopted, Stepchild and so on) as the tree records it. Birth is "
    "Gramps' default for a link nobody typed, so it is not proof of a biological "
    "link. Each person's parents come from their first parent family, in the "
    "tree's order, that is public and joined to them by a public child link: "
    "parent_family names it, and other_parent_families lists any other such "
    "families with their relation, so a birth and an adoptive family are both "
    "visible; read_record a family to see its parents. A number with no row is a "
    "parent not recorded, private, or in no such family; numbers are never "
    "reused. An ancestor reached twice appears under each number, with repeat_of "
    "naming the first and relation giving that link's own type; their own "
    "ancestors are listed once, under the first. generations counts generations "
    f"above the person: 1 is parents; default {reads.GENERATIONS_DEFAULT}, at most "
    f"{reads.GENERATIONS_MAX}. more_generations says ancestors exist beyond that; "
    "call again on an ancestor to go further (numbering restarts at 1). "
    "cut_short true means the walk hit its scan limit and stopped early, so the "
    "list is incomplete. Capped at 25 rows and says when it is. Private people, "
    "families and links are left out and not counted, and nothing is listed "
    "through a private person. A private person is refused by name; an ID not in "
    "the tree answers found false."
)

PROPOSE_DOCUMENT_DESCRIPTION = """\
One document's findings as ONE graph. Writes nothing; returns a proposal id and a
preview. Then approve_document.

*** LOOK IT UP BEFORE YOU CREATE. An id you did not look up is a duplicate you
will make. person -> find_people. place -> find_place. source -> find_source.
citation -> find_citation. family -> find_families. A person's OWN events (birth,
death, census) -> list_events. A COUPLE's events (MARRIAGE, divorce) sit on the
FAMILY, on neither spouse -> find_families then list_family_events. list_events
never returns one. ***

*** A MARRIAGE GOES ON THE FAMILY: give the event "family". An event with only
"people" lands on them -- wrong for a marriage. A family with gramps_id
is ADDED TO: children join it, its parents are left alone. ***

*** THE SHAPE BELOW IS EXACT. Any other key, or a top-level key that is not a
group, is REFUSED by name. "events" belongs on an event, not a person: write
events[].people, never people[].events. A note has no "id". ***

*** ONE LOCAL ID PER RECORD. Two local ids carrying one "gramps_id" are REFUSED.
Listing one local id twice in a list is fine. ***

A node with "gramps_id" is ATTACHED TO, never modified; its other fields are
dropped and shown as dropped -- except a family's "children" and a citation's
"attach_to", which JOIN it. REFUSED when attached: EVENT "people", "family", "role";
CITATION "source"; PLACE "parent". A gramps_id NOT IN THE TREE refuses the batch;
omitting it is how you create a new record.

"source" is one object; other groups are lists. "id" is yours to invent.

 people: "id","gramps_id?","given","surname","gender"
 places: "id","gramps_id?","title","type","parent"(1 id)
 events: "id","gramps_id?","type","date","role","place"(1 id),"people"(ids),
         "family"(1 id),"description"(free text: occupation, relation to head)
 source: "id","gramps_id?","title","author","pubinfo"
 citations: "id","gramps_id?","source"(1 id),"page","attach_to"(ids)
 families: "id","gramps_id?","parents"(ids),"children"(ids)
 notes: "text","type","attach_to"(ids)
"""

APPROVE_DOCUMENT_DESCRIPTION = (
    "Put a proposed document in front of the owner in Gramps. Loads the stored "
    "proposal -- nothing you pass here reaches the dialog except which proposal "
    "to show. Returns as soon as the dialog is up; it does NOT report what the "
    "owner decided. document_status reports it afterwards. Gramps must be open. "
    "Ask the owner to look at Gramps. A withdrawn proposal is refused."
)

DOCUMENT_STATUS_DESCRIPTION = (
    "What happened to one proposal, by proposal_id, without asking the owner. "
    "Call it after approve_document; it never waits. state: pending (stored, not "
    "sent); withdrawn (withdraw_document was called; it can never be approved); "
    "dispatched (Gramps has it, dialog not yet open); shown (dialog open); "
    "written, with the Gramps IDs created and attached, edited when existing "
    "records were changed, and deleted when events were deleted (citations too); unchanged "
    "(approved, but "
    "the tree already held everything); cancelled; refused (reason says why); "
    "failed (an error before writing, nothing written); unknown (nothing recorded "
    "says how it ended, e.g. Gramps closed or is still finishing: check the tree "
    "before proposing again). IDs are listed only while Gramps has the same tree "
    "open, and a record since marked private or removed is not listed."
)

WITHDRAW_DOCUMENT_DESCRIPTION = (
    "Withdraw a stored proposal, by proposal_id, so it can never be approved. Use "
    "it on a draft that was dropped or replaced, so a later approve_document cannot "
    "put it in front of the owner. Writes nothing to the tree and works with Gramps "
    "closed. Only a pending proposal can be withdrawn: one already sent to Gramps is "
    "refused, naming its state, because withdrawing cannot undo a dialog or a write. "
    "Withdrawing twice answers already_withdrawn."
)

PENDING_DOCUMENTS_DESCRIPTION = (
    "The stored proposals nothing has approved or withdrawn, oldest first: "
    "proposal_id, created (null for older proposals), and the summary and preview "
    "propose_document returned. Use it to find dropped drafts and withdraw them. It "
    "reads the store only; withdraw_document checks fully before it acts."
)


PROPOSE_EDIT_DESCRIPTION = """\
Change named fields of records already in the tree, as ONE graph. Writes
nothing; returns a proposal id and a preview. Then approve_document: the owner sees every change
as before -> after.

*** READ THE RECORD FIRST with read_record and copy what it shows. A value that
does not match the tree as it is now REFUSES the whole proposal, at proposal and
again at approval. ***

The graph is the propose_document graph plus "edits", a list. Each edit has
"id" (yours), "gramps_id" and "field"; the field decides the kind of record.
Every value is a string.

PERSON (copy read_record's "name_details"):
 given:   "was" (the given name now), "now" (the new one)
 surname: "was" (the single surname now, "" for none), "now"
 add_alternate_name:    "given", "surname", "type"
 remove_alternate_name: "given", "surname", "type", exactly as read_record shows
   that alternate name; the server binds it to that exact name
Only given and surname carry "was" here; an added or removed name carries the
name itself. "type" is one of: Also Known As, Birth Name, Married Name.

EVENT ("was" is read_record's date, place_id or description, "" for none):
 date:        "was", "now" (Gramps reads it at approval; one it cannot read
   is refused)
 place:       "was", "now" (place Gramps IDs, from find_place)
 description: "was", "now"

NOTE:
 prepend: "was" (read_record's "text_sha256"), "now" (text put at the top; the
   existing text stays below it unchanged). Use it to retire or amend a note.

One edit per field per record. "now" may not be empty, equal "was", start or end
with a space, hold two spaces in a row, or hold a tab; only prepend's "now" may
hold line breaks, between lines. The primary name cannot be removed, and a
surname of more than one part cannot be edited. To cite an ADDED name, put its
edit id in a citation's "attach_to" (with no other target on the same person).
No other edit can be cited, and a note cannot be attached to an edit. A private
record is refused by name.
"""

PROPOSE_LINKS_DESCRIPTION = """\
Change which records point at which, as ONE graph: share an existing event with
an existing person, remove a person's reference to an event, delete an event
nothing refers to, remove a child from a family, or change a child's
relationship type. Writes nothing; returns a proposal id and a preview. Then
approve_document, where the owner sees each change.

*** READ FIRST with read_record (a person's events, an event's participants, a
family's children). The server binds each edit but a share to what the tree
holds now; if it has changed by approval, nothing is written. ***

The graph is the propose_document graph plus "edits", a list. Each edit has
"id" (yours), "gramps_id", "field". Every value is a string.

 share_event:  "gramps_id" = the PERSON, "event" (an event Gramps ID), "role"
   (as for a new event; "" is Primary). A Birth or Death fills the person's
   birth or death slot when it is empty.
 remove_event: "gramps_id" = the PERSON, "event". Removes that person's one
   reference to the event. The event stays in the tree.
 delete_event: "gramps_id" = the EVENT. Refused while anything still refers
   to it (a person, a family, a note's link): remove a person's reference
   first, in the same proposal.
   Its citations, notes and place stay in the tree.
 remove_child: "gramps_id" = the FAMILY, "child" (a person). Both stay.
 child_relation: "gramps_id" = the FAMILY, "child", "side" (father or
   mother), "was" and "now" as read_record shows them ("" is None; a custom
   type is refused).

To MOVE an event: share_event to the new person and remove_event from the old
one, in one proposal. To delete an event someone is on: remove_event, then
delete_event, in one proposal.

One link edit per person and event. A delete cannot be combined with a share
or a field edit of the same event. Field changes (names, dates, places, notes)
go through propose_edit, and propose_links refuses them. A private record is
refused by name; a delete refused because of a record you cannot see says only
that the event is still in use.
"""

PROPOSE_CITATION_EDITS_DESCRIPTION = """\
Remove a citation from a record, or delete a citation nothing cites, as ONE
graph: how a DUPLICATE citation is merged into the one kept. Writes nothing;
returns a proposal id and a preview. Then approve_document, where the owner
sees each change.

*** READ FIRST: list_citations on each record (person, event, family or
place) to see what it cites. The server binds each edit to the citation as
the tree holds it now; if it has changed by approval, nothing is written. ***

The graph is the propose_document graph plus "edits", a list. Each edit has
"id" (yours), "gramps_id", "field". Every value is a string.

 remove_citation: "gramps_id" = the CITATION, "from" (the Gramps ID of a
   record citing it), "from_kind" (person, event, family or place). Removes
   it from that record's own citations only, never from a part of it (a
   name, an event reference, an attribute). The citation stays in the tree.
 delete_citation: "gramps_id" = the CITATION. Refused while anything still
   cites it: remove it from each record first, in the same proposal. Its
   source, notes and media stay in the tree.

To MERGE a duplicate into the citation you keep, in one proposal, for each
record citing the duplicate:
 1. attach the kept one: a "citations" node with its "gramps_id" and
    "attach_to" naming that record's node (leave this out if the record
    already cites it; attaching it again is refused);
 2. remove_citation the duplicate from that record;
then 3. delete_citation the duplicate. If that delete is refused naming a
record you removed it from, the duplicate is also inside a part of that
record, which this tool cannot change: leave the delete out.

One edit per citation and record, and one delete per citation; a citations
node may not name a citation being deleted. Event and child links go
through propose_links, field changes through propose_edit; this tool
refuses both. A private record is refused by name; a delete refused because
of anything but a visible person, event, family or place says only that it is
still in use.
"""

PROPOSE_FAMILY_EDITS_DESCRIPTION = """\
Add an existing person as a family's missing father or mother, as ONE graph.
Writes nothing; returns a proposal id and a preview. Then approve_document,
where the owner sees the person, the family and each child's relationship to
the side added.

*** READ FIRST: read_record on the family and the person. The server binds
each edit to the family as the tree holds it now; if it has changed by
approval, nothing is written. ***

The graph is the propose_document graph plus "edits", a list. Each edit has
"id" (yours), "gramps_id", "field". Every value is a string.

 add_parent: "gramps_id" = the FAMILY, "person" (a Gramps ID), "side"
   (father or mother). Refused unless that side is empty and the person is
   not already in the family. Gender is not checked; the owner sees it. The
   family is added at the end of the person's own family list. The
   children's relationships do not change: change one with child_relation
   through propose_links, in a separate proposal.

One edit per family. A graph with these edits may hold no "families" node.
Event and child links go through propose_links, citations through
propose_citation_edits, field changes through propose_edit; this tool
refuses them. A private record is refused by name; a refusal caused by a
record you cannot see says only that.
"""

PROPOSE_MEDIA_DESCRIPTION = """\
Link files ALREADY ON THIS COMPUTER (a scan, a photo, a PDF page) to
records as Gramps media, as ONE graph. Writes nothing; returns a proposal id
and a preview. Then approve_document. The file is never copied, moved or
renamed: the tree records where it is. Checking a file reads it, so a sync
client downloads a file kept online only.

The graph is the propose_document graph plus "media", a list. Each entry has
"id" (yours), "path", "sha256", "attach_to" (ids), and optionally
"description" (default: the file name) and "date".

 path: relative to the tree's media base path (Gramps Preferences, "Base
   path for relative media paths"), or a full path inside it. REFUSED: a path
   outside it, any ".." part, a junction or symbolic link below the base
   path, a folder the owner has refused, and a file that is missing, empty,
   over 100 MB, has a second name (a hard link) or no count of its names
   (unless on Windows its drive says it cannot hold hard links), or is marked
   cloud-only by its sync client (Google Drive for desktop marks none). A
   refusal names the entry's id, never its path.
 sha256: the file's SHA-256, 64 hex digits. The server reads the file and
   refuses if it differs, and reads it again before writing.
 attach_to: local ids of nodes in this graph, at least one a citation; the
   others may be events or people. Name an existing record by a node with its
   "gramps_id", as for a note.

One entry per file: two entries with one path or one sha256 are refused, and
so is a file the tree already holds as media. Several files may name one
citation; they are linked in the order given.

The dialog shows each file's full path, type, size and digest, and every
record it is linked to. read_record on the new media ID shows its path,
digest and the records linking it. "edits" is refused here: field changes go
through propose_edit, links through propose_links, citation merges through
propose_citation_edits.
"""


def _wrong_tool(graph: Any, fields: Mapping[str, str], tool: str, other: str) -> None:
    """⛔ Refuse an edit whose field belongs to the OTHER tool, naming it (plan G4).

    Each description then stays true: ``propose_edit`` documents the field
    edits and ``propose_links`` the link edits. Checked before parsing, so
    nothing is stored.
    """
    if not isinstance(graph, dict):
        return
    named = [
        str(edit.get("field"))
        for edit in graph.get("edits") or []
        if isinstance(edit, dict) and isinstance(edit.get("field"), str) and edit["field"] in fields
    ]
    if named:
        raise ToolRefusal(
            f"{tool} does not take the field "
            + ", ".join(repr(name) for name in dict.fromkeys(named))
            + f": use {other} for it. Nothing was stored."
        )


EDITS_BELONG_TO_PROPOSE_EDIT = (
    "propose_document does not take 'edits': it only creates records and attaches "
    "to records already in the tree. To change a field of a record already in the "
    "tree, use propose_edit. Nothing was stored."
)
"""⛔ Why ``propose_document`` refuses ``edits`` (plan C2, E4c): so its own
description, which says a top-level key that is not a group is refused, stays
true."""


def _bind_removals(graph: dict[str, Any], matched: Mapping[str, str]) -> dict[str, Any]:
    """``graph`` with each removal carrying the server's ``matched`` digest.

    ⛔ **The server writes it, never the agent** (plan C2, review r3 finding 1);
    the caller then parses the result in the BOUND shape, so a removal the
    ``/resolve`` answer gave no digest for is refused rather than stored.
    """
    bound = dict(graph)
    edits = []
    for edit in graph.get("edits") or []:
        entry = dict(edit)
        # ⭐ Every bound field, not only a name removal (plan G4).
        if entry.get("field") in document.MATCHED_FIELDS and str(entry.get("id")) in matched:
            entry[document.MATCHED] = matched[str(entry.get("id"))]
        edits.append(entry)
    bound["edits"] = edits
    return bound


MEDIA_NOT_CHECKED = "the file could not be checked"
"""``media.NOT_CHECKED``'s text, for an answer that does not account for an entry."""


def _media_verdicts(
    parsed: document.Graph, rows: Any
) -> tuple[list[tuple[str, str]], dict[str, str]]:
    """``(problems, matched)`` for every media entry, from ``/resolve``'s answer (M9).

    ⛔ **Every entry is accounted for or refused.** An entry the answer names no
    verdict for -- an older host, a malformed row -- is a problem, never bound,
    so it cannot be stored unchecked.
    """
    problems: list[tuple[str, str]] = []
    matched: dict[str, str] = {}
    answered: dict[str, dict[str, Any]] = {}
    if isinstance(rows, list):
        for row in rows:
            if isinstance(row, dict) and isinstance(row.get("id"), str):
                answered[row["id"]] = row
    for entry in parsed.media:
        local = str(entry.get("id"))
        row = answered.get(local)
        if row is not None and isinstance(row.get("problem"), str) and row["problem"]:
            problems.append((local, row["problem"]))
        elif row is not None and isinstance(row.get("matched"), str) and row["matched"]:
            matched[local] = row["matched"]
        else:
            problems.append((local, MEDIA_NOT_CHECKED))
    return problems, matched


def _bind_media(graph: dict[str, Any], matched: Mapping[str, str]) -> dict[str, Any]:
    """``graph`` with each media entry carrying the host's base-path digest (M9, Y1).

    ⛔ **The server writes it, never the agent**, the ``_bind_removals`` pattern;
    the caller then parses the result BOUND, so an entry with no digest is
    refused rather than stored.
    """
    bound = dict(graph)
    entries = []
    for entry in graph.get(document.MEDIA) or []:
        one = dict(entry)
        if str(one.get("id")) in matched:
            one[document.MATCHED] = matched[str(one.get("id"))]
        entries.append(one)
    bound[document.MEDIA] = entries
    return bound


MEDIA_BELONGS_TO_PROPOSE_MEDIA = (
    "{tool} does not take 'media': linking files already on this computer goes "
    "through propose_media. Nothing was stored."
)
"""⛔ Every other propose tool refuses ``media`` by name (plan M9), so each one's
description stays true."""


def _media_wrong_tool(graph: Any, tool: str) -> None:
    """Refuse ``media`` on a tool that is not ``propose_media``, naming it. Before parsing."""
    if isinstance(graph, dict) and document.MEDIA in graph:
        raise ToolRefusal(MEDIA_BELONGS_TO_PROPOSE_MEDIA.format(tool=tool))


EDITS_BELONG_ELSEWHERE_THAN_PROPOSE_MEDIA = (
    "propose_media does not take 'edits': field changes go through propose_edit, "
    "links through propose_links, citation merges through propose_citation_edits, "
    "and a missing parent through propose_family_edits. Nothing was stored."
)


class Tools:
    """Every tool, with the session injected.

    Everything the MCP layer above calls is a plain method here, so the whole
    surface is exercised without a client, a transport or an event loop.

    ⚠️ **``spawner``, ``ttl_seconds`` and ``platform`` are gone with the note
    flow.** They existed so a test could inject the console this server used to
    open, and so a proposal could expire before somebody typed into it. The
    document route holds no console handle and stores its proposal for a dialog
    inside Gramps, so there is nothing left for any of the three to configure.
    """

    def __init__(self, environ: Mapping[str, str], *, session: str | None = None) -> None:
        self._environ = environ
        self.session = proposals.new_session() if session is None else session

    # -- the document flow --------------------------------------------------

    def propose_document(self, graph: dict[str, object]) -> dict[str, object]:
        """Validate a document's findings and put them where approval can find them.

        ⭐ **The graph is STORED here and read back at approval time.** Nothing
        an agent says in the approve call reaches the dialog -- that is the whole
        binding, and it is the only place the binding lives now that the console
        the note flow approved at is retired.

        ⛔ **Nothing is written to the tree.** This returns a preview and an id.

        ⛔ **``edits`` is refused by name** (plan C2, review r1 finding 4): changes
        to records already in the tree go through ``propose_edit``, so this
        tool's description, which says a top-level key that is not a group is
        refused, stays true.
        """
        if isinstance(graph, dict) and "edits" in graph:
            raise ToolRefusal(EDITS_BELONG_TO_PROPOSE_EDIT)
        # ⛔ M9: ``media`` is refused by name, naming ``propose_media``.
        _media_wrong_tool(graph, "propose_document")
        return self._propose(graph)

    def propose_edit(self, graph: dict[str, object]) -> dict[str, object]:
        """Validate changes to records already in the tree, and store them for approval.

        ⭐ **The same backend as ``propose_document``** (plan C2, OQ-6): the same
        parse, the same store, then ``approve_document``. Only the description
        differs, because ``propose_document``'s has no room left to document
        ``edits``.

        ⛔ **A link edit is refused, naming ``propose_links``** (plan G4), a
        citation edit, naming ``propose_citation_edits`` (PR 3), and a family
        edit, naming ``propose_family_edits`` (M7 PR A).
        """
        _wrong_tool(graph, document.LINK_FIELDS, "propose_edit", "propose_links")
        _wrong_tool(graph, document.CITATION_FIELDS, "propose_edit", "propose_citation_edits")
        _wrong_tool(graph, document.FAMILY_FIELDS, "propose_edit", "propose_family_edits")
        _media_wrong_tool(graph, "propose_edit")
        return self._propose(graph)

    def propose_links(self, graph: dict[str, object]) -> dict[str, object]:
        """Validate link edits -- share, remove, delete events -- and store them for approval.

        ⭐ **The same backend as ``propose_edit``** (plan G4): one parse, one
        resolution, one store, then ``approve_document``. Its own description,
        because ``propose_edit``'s had 62 characters left. ⛔ A field edit is
        refused, naming ``propose_edit``, a citation edit, naming
        ``propose_citation_edits`` (PR 3), and a family edit, naming
        ``propose_family_edits`` (M7 PR A).
        """
        _wrong_tool(graph, document.EDIT_FIELDS, "propose_links", "propose_edit")
        _wrong_tool(graph, document.CITATION_FIELDS, "propose_links", "propose_citation_edits")
        _wrong_tool(graph, document.FAMILY_FIELDS, "propose_links", "propose_family_edits")
        _media_wrong_tool(graph, "propose_links")
        return self._propose(graph)

    def propose_citation_edits(self, graph: dict[str, object]) -> dict[str, object]:
        """Validate citation edits -- remove from a record, delete -- and store them for approval.

        ⭐ **The same backend as ``propose_links``** (plan G4 PR 3, OQ-A option C):
        one parse, one resolution, one store, then ``approve_document``. Its own
        description, because ``propose_links``' had 2 characters left. ⛔ A field
        edit is refused, naming ``propose_edit``; a link edit, naming
        ``propose_links``; and a family edit, naming ``propose_family_edits``
        (M7 PR A).
        """
        _wrong_tool(graph, document.EDIT_FIELDS, "propose_citation_edits", "propose_edit")
        _wrong_tool(graph, document.LINK_FIELDS, "propose_citation_edits", "propose_links")
        _wrong_tool(graph, document.FAMILY_FIELDS, "propose_citation_edits", "propose_family_edits")
        _media_wrong_tool(graph, "propose_citation_edits")
        return self._propose(graph)

    def propose_family_edits(self, graph: dict[str, object]) -> dict[str, object]:
        """Validate family edits -- add a missing parent -- and store them for approval.

        ⭐ **The same backend as ``propose_citation_edits``** (plan M7 PR A): one
        parse, one resolution, one store, then ``approve_document``. Its own
        description, because ``propose_links``' and ``propose_citation_edits``'
        had no room. ⛔ A field edit is refused, naming ``propose_edit``; a link
        edit, naming ``propose_links``; a citation edit, naming
        ``propose_citation_edits``.
        """
        _wrong_tool(graph, document.EDIT_FIELDS, "propose_family_edits", "propose_edit")
        _wrong_tool(graph, document.LINK_FIELDS, "propose_family_edits", "propose_links")
        _wrong_tool(
            graph, document.CITATION_FIELDS, "propose_family_edits", "propose_citation_edits"
        )
        _media_wrong_tool(graph, "propose_family_edits")
        return self._propose(graph)

    def propose_media(self, graph: dict[str, object]) -> dict[str, object]:
        """Validate links of files ALREADY ON DISK to records, and store them for approval.

        ⭐ **The same backend as every propose tool** (plan M9): one parse, one
        resolution, one store, then ``approve_document``. Its own tool because
        ``propose_document``'s description had 13 characters left. The host reads
        each file, checks every path rule and the digest, and binds each entry to
        the tree's media base path by its digest (Y1).

        ⛔ **``edits`` is refused by name**, naming the edit tools, and nothing on
        disk is ever copied, moved or renamed (OQ-2). Checking a file reads it,
        so a sync client downloads a file kept online only.
        """
        if isinstance(graph, dict) and "edits" in graph:
            raise ToolRefusal(EDITS_BELONG_ELSEWHERE_THAN_PROPOSE_MEDIA)
        return self._propose(graph)

    def _propose(self, graph: dict[str, object]) -> dict[str, object]:
        """Parse, resolve against the live tree, bind removals, store. Writes nothing."""
        parsed = document.parse(graph)

        # ⭐ Validate every gramps_id against the LIVE tree by KEYED lookup.
        # ⚠️ This used the name searches and that was wrong in both directions:
        # /find/place matches a place's NAME, so a valid P0123 did not match and
        # was reported missing, while /find/events answers the same empty result
        # for "no such person" and for "a person with no events", so a
        # nonexistent person passed. **A search is not an existence check.**
        missing, already_cited, unappliable, matched, sourced, linked = self._resolution(parsed)
        if missing:
            # ⛔ The advice comes from ``document.how_to_resolve_them()`` rather
            # than being spelled again here. Two copies of one sentence is how
            # this message went stale: events became attachable and only the tool
            # description was updated.
            raise ToolRefusal(
                "these Gramps IDs are not in the open tree: "
                + ", ".join(missing)
                + ". "
                + document.how_to_resolve_them()
            )
        # ⛔ **Refused HERE, before anything is stored or previewed**, not only at
        # approval. Without it the proposal was stored and its caller preview
        # claimed an attachment Gramps will not make; the refusal reached the
        # owner at the dialog. The message is ``document``'s one copy, so this and
        # ``Resolution.refusal`` cannot word it differently. The approval-time
        # refusal stays: the tree can change in between.
        if already_cited:
            raise ToolRefusal(document.already_cited_message(already_cited))
        # ⛔ **A stale, duplicate or unmatched edit is refused HERE**, before
        # anything is stored (plan C2, E3 and E11b), with ``document``'s one copy
        # of the message. The approval-side re-resolve refuses it again.
        if unappliable:
            raise ToolRefusal(document.unappliable_message(unappliable))
        # ⛔ M9: a media entry the tree or the disk refuses is refused HERE, before
        # anything is stored, with ``document``'s one copy of the message. The
        # host answered with fixed rules and digests only, never a path (Y4).
        media_problems, media_matched = linked
        if media_problems:
            raise ToolRefusal(document.media_message(media_problems, stored=True))

        stored = parsed.as_dict()
        if parsed.edits:
            # ⛔ **Each removal is bound to the name the tree matched** (review r3
            # finding 1): the server writes ``matched`` from ``/resolve``, never
            # the agent. Then the graph about to be stored is parsed in the BOUND
            # shape, so a removal with no digest can never be stored.
            stored = _bind_removals(stored, matched)
            parsed = document.parse(stored, bound=True)
        if parsed.media:
            # ⛔ M9 (Y1): each entry is bound to the base path the host resolved,
            # by its digest, written by the server and never by the agent; then
            # parsed BOUND, so an entry with no binding can never be stored.
            stored = _bind_media(stored, media_matched)
            parsed = document.parse(stored, bound=True)

        settings = config.load(self._environ)
        if settings.copy_path is None:
            raise config.ConfigError(
                f"no copy is configured -- set copy_path in "
                f"{config.user_config_path(self._environ)} or {config.ENV_COPY}"
            )
        copy = apply.authorise(settings.copy_path)

        directory = os.path.join(proposals.store_directory(copy.tree_dir), "documents")
        os.makedirs(directory, exist_ok=True)
        proposal_id = proposals.new_session()
        # ⚠️ ``created`` is recorded here because nothing else holds it: the
        # file's modification time is rewritten by ``unclaim``. Proposals stored
        # before M3 have none and ``pending_documents`` answers ``null``.
        record = {
            "id": proposal_id,
            "session": self.session,
            "created": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "graph": parsed.as_dict(),
        }
        path = os.path.join(directory, proposal_id + ".json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(record, handle, ensure_ascii=False, indent=2)

        answer: dict[str, object] = {
            "proposal_id": proposal_id,
            "summary": document.summary(parsed),
            "preview": document.caller_preview(parsed),
        }
        # ⭐ #328: a WARNING beside ``preview``, never inside it, and only when
        # there is one (OQ5). ``preview`` stays built from the graph alone, so
        # ``pending_documents`` still shows exactly what this returned.
        if sourced:
            answer["warnings"] = [document.source_already_cited_warning(e) for e in sourced]
        return answer

    def approve_document(self, proposal_id: str) -> dict[str, object]:
        """Load the STORED graph and put it in front of the owner in Gramps.

        ⚠️ **Still spelled ``approve_document`` although ``approve`` is now
        free.** The note flow's ``approve`` carried a console-and-digest contract
        this verb does not have, and reusing the shorter name would quietly put a
        different set of rules behind a word a reader may remember. It is not
        renamed back.

        ⚠️ **The answer is "shown", not an outcome.** The host returns 202 the
        moment the dialog is scheduled, because holding an HTTP connection while a
        human reads would time out mid-decision. **What the owner does with the
        dialog is between him and Gramps**; ``document_status`` reads afterwards
        what was recorded. The id travels in the query string only so the host
        can record that outcome under it -- the body is the stored graph, as ever.
        """
        settings = config.load(self._environ)
        if settings.copy_path is None:
            raise config.ConfigError("no copy is configured")
        copy = apply.authorise(settings.copy_path)

        # ⛔ The id is CALLER-CONTROLLED and is joined into a path. Without this
        # an absolute or ``../``-shaped id let approve_document read, claim and
        # UNLINK an arbitrary reachable .json -- and dispatch it for approval if
        # it happened to hold a "graph", which is a write path opened by a file
        # this server never minted.
        #
        # ⚠️ The same rule ``proposals.Store`` already applies to its own ids.
        # It was not applied here because this store was written beside that one
        # rather than through it, which is exactly how a rail gets left off.
        if not proposals._ID.fullmatch(proposal_id):
            raise proposals.ProposalNotFound(
                f"{proposal_id!r} is not the name of a document proposal"
            )

        directory = os.path.join(proposals.store_directory(copy.tree_dir), "documents")
        path = os.path.join(directory, proposal_id + ".json")

        claimed = os.path.join(directory, proposal_id + ".claimed.json")
        record = proposals.claim_document(path, claimed, proposal_id)

        def unclaim() -> None:
            """Put it back. ⚠️ ONLY when the host never showed the dialog."""
            with contextlib.suppress(OSError):
                os.replace(claimed, path)

        # ⛔ From the stored record. The argument named WHICH proposal; it did
        # not supply any part of what the dialog will show.
        graph = record["graph"]

        # ⚠️ Host discovery is INSIDE the guarded section. It raises when Gramps
        # is closed or the port file is gone, and raising outside meant the claim
        # was consumed for ever with no dialog ever scheduled -- a proposal spent
        # on nothing.
        try:
            port, token = self._host_address()
        except ToolRefusal:
            unclaim()
            raise

        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/document?"
            + urllib.parse.urlencode({"proposal": proposal_id}),
            data=json.dumps(graph).encode("utf-8"),
            method="POST",
            headers={
                "Authorization": "Bearer " + token,
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                answer = json.loads(response.read().decode("utf-8"))
                status = response.status
        except urllib.error.HTTPError as refusal:
            # The host refused before showing anything, so the proposal is still
            # unspent and goes back.
            unclaim()
            detail = refusal.read().decode("utf-8", "replace")
            return {"shown": False, "status": refusal.code, "detail": detail}
        except OSError as failure:
            unclaim()
            return {
                "shown": False,
                "detail": f"the Gramps host is not answering -- is Gramps open? ({failure})",
            }

        if not answer.get("shown"):
            unclaim()
            return {"shown": False, "status": status}

        return {"shown": bool(answer.get("shown")), "status": status}

    def document_status(self, proposal_id: str) -> dict[str, object]:
        """What happened to one proposal, from what vouches for it. ⛔ Never waits.

        ⭐ **Three sources, each used only for what it can vouch for** -- the
        intent journal in the tree, the running host's memory, and the ended
        record in the host's state directory -- and the store for a proposal
        never sent. ``outcomes.decide`` is the rule; this gathers its inputs.

        ⛔ **IDs pass the privacy check or are not returned.** Written and
        unchanged ids go through the host's ``/visible``, on the SAME tree the
        journal names; with no host, a different tree, or any failure, they
        are ``None``.

        ⛔ **One exception, by the owner's ruling (OQ-6, 4 Dec 2026):
        ``deleted``** lists the journal's IDs UNCHECKED, whatever ``/visible``
        answers, because the tree no longer holds a deleted event to check. A
        deleted event was public when deleted; every other ID is checked. The
        same ruling covers a deleted citation (OQ-C, 5 Dec 2026): a private one
        is refused by name, so one deleted was public when deleted.
        """
        if not outcomes.valid(proposal_id):
            raise proposals.ProposalNotFound(
                f"{proposal_id!r} is not the name of a document proposal"
            )
        answer = self._decide(proposal_id, self._authorised().tree_dir)
        written_in = answer.pop("trees", None)
        if answer["state"] not in (outcomes.WRITTEN, outcomes.UNCHANGED):
            answer["created"] = None
            answer["attached"] = None
            answer.pop("edited", None)
            answer.pop("deleted", None)
            return answer
        created = answer.get("created") or {}
        attached = answer.get("attached") or {}
        trees = written_in if isinstance(written_in, list) else []
        shown = self._visible(trees, created, attached)
        if shown is None:
            answer["created"] = None
            answer["attached"] = None
        else:
            answer["created"], answer["attached"] = shown
        # ⭐ ``edited`` through the SAME ``/visible`` gate, and only when the write
        # edited something (plan C2, BR-3): every other answer is unchanged.
        if "edited" in answer:
            checked = self._visible(trees, answer.get("edited") or {}, {})
            answer["edited"] = None if checked is None else checked[0]
        # ⛔ ``deleted`` is the journal's IDs UNCHECKED (OQ-6, the owner's ruling,
        # 4 Dec 2026): ``/visible`` drops an ID the tree no longer holds, which is
        # every deleted one. A deleted event was public when deleted (a private
        # one is refused), and its Gramps ID is not tree content; a deleted
        # citation likewise (OQ-C). Present only when the write deleted
        # something (BR-3).
        return answer

    def withdraw_document(self, proposal_id: str) -> dict[str, object]:
        """Make a stored proposal impossible to approve (M3). ⛔ Writes nothing to the tree.

        ⭐ **The full check first.** ``_decide`` is the same gathering
        ``document_status`` does, so a proposal whose journal, ended record or
        live entry says it went to Gramps is refused by its state rather than
        withdrawn: withdrawing cannot undo a dialog or a write (W3). Then
        ``proposals.withdraw_document`` takes the claim lock, so an approval that
        won a race in between is refused there (W5).

        Works with Gramps closed: the host is asked only for the live entry, and
        every failure of that is "no entry".
        """
        # ⛔ Before any path is built (W4): the id is agent-supplied filename text.
        if not outcomes.valid(proposal_id):
            raise proposals.ProposalNotFound(
                f"{proposal_id!r} is not the name of a document proposal"
            )
        tree_dir = self._authorised().tree_dir
        state = self._decide(proposal_id, tree_dir)["state"]
        if state == outcomes.WITHDRAWN:
            return {"proposal_id": proposal_id, "state": state, "already_withdrawn": True}
        if state != outcomes.PENDING:
            raise ToolRefusal(
                f"document proposal {proposal_id!r} is {state}, not pending, so it cannot "
                "be withdrawn: it was sent to Gramps, and withdrawing cannot undo a dialog "
                "or a write. document_status says what happened."
            )
        directory = self._document_store(tree_dir)
        did = proposals.withdraw_document(
            os.path.join(directory, proposal_id + ".json"),
            os.path.join(directory, proposal_id + ".claimed.json"),
            proposal_id,
        )
        return {
            "proposal_id": proposal_id,
            "state": outcomes.WITHDRAWN,
            "already_withdrawn": not did,
        }

    def pending_documents(self) -> dict[str, object]:
        """Every stored proposal nothing has claimed or withdrawn. ⛔ The STORE's answer only.

        ⚠️ It reads the store and nothing else: no journal, ended record or live
        entry, and no tree lookup. ``withdraw_document`` does the full check
        before it acts, so a proposal listed here that has in fact gone to Gramps
        is refused there by its state, never wrongly withdrawn.

        Each entry is ``proposal_id``, ``created``, and the ``summary`` and
        ``preview`` ``propose_document`` returned, rebuilt from the stored graph.
        A field that cannot be read is ``None`` and the entry is still listed.
        No ``session`` field (W6).
        """
        directory = self._document_store(self._authorised().tree_dir)
        try:
            names = sorted(os.listdir(directory))
        except OSError:
            names = []
        entries: list[dict[str, object]] = []
        for name in names:
            stem, suffix = os.path.splitext(name)
            if suffix != ".json" or not proposals._ID.fullmatch(stem):
                continue
            if os.path.exists(os.path.join(directory, stem + ".claimed.json")):
                continue
            entries.append(self._pending_entry(os.path.join(directory, name), stem))
        entries.sort(
            key=lambda e: (e["created"] is None, str(e["created"] or ""), str(e["proposal_id"]))
        )
        return {"pending": entries}

    @staticmethod
    def _pending_entry(path: str, proposal_id: str) -> dict[str, object]:
        entry: dict[str, object] = {
            "proposal_id": proposal_id,
            "created": None,
            "summary": None,
            "preview": None,
        }
        try:
            with open(path, encoding="utf-8") as handle:
                record = json.load(handle)
        except Exception:
            return entry
        if not isinstance(record, dict):
            return entry
        if isinstance(record.get("created"), str):
            entry["created"] = record["created"]
        try:
            # ⛔ ``bound=True``: a stored graph's removals carry the server's
            # ``matched`` (plan C2). Unbound would refuse every stored removal.
            parsed = document.parse(record["graph"], bound=True)
            entry["summary"] = document.summary(parsed)
            entry["preview"] = document.caller_preview(parsed)
        except Exception:
            pass
        return entry

    def _authorised(self) -> apply.WritableCopy:
        settings = config.load(self._environ)
        if settings.copy_path is None:
            raise config.ConfigError("no copy is configured")
        return apply.authorise(settings.copy_path)

    @staticmethod
    def _document_store(tree_dir: str) -> str:
        return os.path.join(proposals.store_directory(tree_dir), "documents")

    def _decide(self, proposal_id: str, tree_dir: str) -> dict[str, Any]:
        """``outcomes.decide`` over everything that vouches for ``proposal_id``.

        The gathering half of ``document_status``, shared with
        ``withdraw_document``. ⚠️ The answer still carries ``trees`` and
        unchecked ids: it is not returned to the agent as it stands.
        """
        live = self._progress(proposal_id)
        ended = outcomes.read_ended(
            str(paths.state_directory(self._environ) / outcomes.DIRECTORY), proposal_id
        )
        trees = [tree_dir]
        if ended is not None and isinstance(ended.get("tree"), str):
            trees.append(str(ended["tree"]))
        journals = outcomes.find_journals(trees, proposal_id, document.UNDO_DIRECTORY)

        directory = self._document_store(tree_dir)
        store: str | None = None
        # ⛔ The CLAIM first. ``claim_document`` creates it before it unlinks the
        # original and suppresses that unlink's failure, so both can exist, and a
        # claimed proposal is never "pending": ``approve_document`` refuses it.
        # A claim that records a withdrawal reads withdrawn (M3).
        claimed = os.path.join(directory, proposal_id + ".claimed.json")
        if os.path.exists(claimed):
            store = outcomes.WITHDRAWN if proposals.withdrawn(claimed) else "claimed"
        elif os.path.exists(os.path.join(directory, proposal_id + ".json")):
            store = outcomes.PENDING

        return outcomes.decide(proposal_id, journals=journals, ended=ended, live=live, store=store)

    def _progress(self, proposal_id: str) -> str | None:
        """The running host's live entry, or ``None``.

        ⚠️ **Every failure is "no entry"**: Gramps closed, the port file gone, a
        pre-G1 host answering 404. None of those is evidence of progress, and
        the reader then falls through to what is recorded.
        """
        try:
            answer = self._host("/document/progress", proposal=proposal_id)
        except (ToolRefusal, ValueError):
            return None
        progress = answer.get("progress")
        if progress in (outcomes.DISPATCHED, outcomes.SHOWN):
            return str(progress)
        return None

    def _visible(
        self,
        trees: list[str],
        created: dict[str, list[str]],
        attached: dict[str, list[str]],
    ) -> tuple[dict[str, list[str]], dict[str, list[str]]] | None:
        """``created`` and ``attached`` with every id the open tree may not show dropped.

        ⛔ ``None`` -- not the lists -- when the check cannot be made for every
        tree the ids came from. A partly checked answer is an unchecked one.
        """
        wanted: dict[str, list[str]] = {}
        for ids in (created, attached):
            for collection, values in ids.items():
                kind = outcomes.COLLECTION_KINDS.get(collection)
                if kind is None:
                    return None
                bucket = wanted.setdefault(kind, [])
                bucket.extend(value for value in values if value not in bucket)
        if not any(wanted.values()):
            return {}, {}
        if not trees:
            return None
        allowed: dict[str, set[str]] = {}
        for tree in trees:
            try:
                answer = self._post("/visible", {"tree": tree, "ids": wanted})
            except (ToolRefusal, ValueError):
                return None
            reply = answer.get("ids")
            if answer.get("ok") is not True or not isinstance(reply, dict):
                return None
            for kind, values in reply.items():
                if isinstance(values, list):
                    allowed.setdefault(str(kind), set()).update(str(v) for v in values)

        def keep(ids: dict[str, list[str]]) -> dict[str, list[str]]:
            kept: dict[str, list[str]] = {}
            for collection, values in ids.items():
                kind = outcomes.COLLECTION_KINDS[collection]
                shown = [v for v in values if v in allowed.get(kind, set())]
                if shown:
                    kept[collection] = shown
            return kept

        return keep(created), keep(attached)

    # -- the live reads, served by the host from the OPEN tree -------------

    def _host(self, path: str, **query: str) -> dict[str, object]:
        """One live read through the host. **Not the export.**

        ⚠️ **The export is a snapshot and the tree is not.** Three documents in a
        row were entered that were already in the tree, and nothing in the tool
        could say so; these reads exist so that question has an answer.
        """
        port, token = self._host_address()
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}{path}?" + urllib.parse.urlencode(query),
            headers={"Authorization": "Bearer " + token},
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return dict(json.loads(response.read().decode("utf-8")))
        except urllib.error.HTTPError as refusal:
            body = refusal.read().decode("utf-8", "replace")
            detail = json.loads(body or "{}")
            raise ToolRefusal(str(detail.get("detail") or detail.get("error") or refusal)) from None
        except OSError as failure:
            raise ToolRefusal(f"the Gramps host is not answering: {failure}") from None

    def _resolution(
        self, parsed: document.Graph
    ) -> tuple[
        list[str],
        list[tuple[str, str]],
        list[tuple[str, str]],
        dict[str, str],
        list[document.SourceAlreadyCited],
        tuple[list[tuple[str, str]], dict[str, str]],
    ]:
        """Missing ids, already-cited pairs, unappliable edits, each removal's
        digest, the #328 already-sourced entries, and (M9) each media entry's
        problem or base-path digest.

        ⭐ All six come from one ``/resolve`` answer, computed by ``resolve_nodes``
        -- the function approval uses -- so proposal and approval decide alike.

        ⛔ M9: a graph with media always asks, and an answer that does not
        account for every entry refuses it (``NOT_CHECKED``), never stores it.

        ⛔ **It runs whenever the graph names a record OR carries an edit** (plan
        C2, review r4 finding 1). An edit-only graph requests no node, and
        returning early for it would store an edit nothing had checked. With
        Gramps closed ``/resolve`` fails and the proposal is refused, as for an
        attach id.
        """
        if not document.requested(parsed) and not parsed.edits and not parsed.media:
            return [], [], [], {}, [], ([], {})
        answer = self._post("/resolve", parsed.as_dict())
        linked = _media_verdicts(parsed, answer.get("media"))
        rows = answer.get("missing")
        missing = [str(x) for x in rows] if isinstance(rows, list) else []
        pairs: list[tuple[str, str]] = []
        cited = answer.get("already_cited")
        if isinstance(cited, list):
            for row in cited:
                if isinstance(row, dict):
                    pairs.append((str(row.get("citation")), str(row.get("target"))))
        unappliable: list[tuple[str, str]] = []
        refused = answer.get("unappliable")
        if isinstance(refused, list):
            for row in refused:
                if isinstance(row, dict):
                    unappliable.append((str(row.get("id")), str(row.get("reason"))))
        matched: dict[str, str] = {}
        bound = answer.get("matched")
        if isinstance(bound, list):
            for row in bound:
                if isinstance(row, dict):
                    matched[str(row.get("id"))] = str(row.get("digest"))
        # ⭐ #328, read defensively: an answer without the key (every answer
        # with nothing to warn about, and any older host) reads as none.
        sourced: list[document.SourceAlreadyCited] = []
        warned = answer.get("already_sourced")
        if isinstance(warned, list):
            for row in warned:
                if not isinstance(row, dict):
                    continue
                through = row.get("through")
                local = row.get("target_local")
                # ⛔ An entry without the local id is SKIPPED: rendering the
                # drop advice from a missing key would name 'None', a value that
                # is not in attach_to (PR #340 review).
                if not (isinstance(through, list) and through):
                    continue
                if not (isinstance(local, str) and local):
                    continue
                sourced.append(
                    document.SourceAlreadyCited(
                        citation=str(row.get("citation")),
                        source=str(row.get("source")),
                        kind=str(row.get("kind")),
                        target=str(row.get("target")),
                        target_local=local,
                        through=tuple(str(x) for x in through),
                    )
                )
        return missing, pairs, unappliable, matched, sourced, linked

    def _post(self, path: str, payload: dict[str, object]) -> dict[str, object]:
        """A POST to the host, answered as JSON."""
        port, token = self._host_address()
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}{path}",
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return dict(json.loads(response.read().decode("utf-8")))
        except urllib.error.HTTPError as refusal:
            body = refusal.read().decode("utf-8", "replace")
            detail = json.loads(body or "{}")
            raise ToolRefusal(str(detail.get("detail") or detail.get("error") or refusal)) from None
        except OSError as failure:
            raise ToolRefusal(f"the Gramps host is not answering: {failure}") from None

    def _host_address(self) -> tuple[str, str]:
        """Where the host is listening, and the token it minted."""
        directory = paths.state_directory(self._environ)
        try:
            return (
                (directory / "port").read_text(encoding="utf-8").strip(),
                (directory / "token").read_text(encoding="utf-8").strip(),
            )
        except OSError:
            raise ToolRefusal(
                "the Gramps host is not running -- open Gramps on the blessed copy"
            ) from None

    def find_people(self, name: str) -> dict[str, object]:
        """People in the OPEN tree whose name contains ``name``, alternates included."""
        return self._host("/find/people", q=name)

    def find_place(self, text: str) -> dict[str, object]:
        return self._host("/find/place", q=text)

    def find_source(self, text: str) -> dict[str, object]:
        return self._host("/find/source", q=text)

    def find_citation(self, source: str, page: str = "") -> dict[str, object]:
        return self._host("/find/citation", source=source, page=page)

    def list_events(self, gramps_id: str) -> dict[str, object]:
        return self._host("/find/events", gramps_id=gramps_id)

    def find_families(self, gramps_id: str) -> dict[str, object]:
        return self._host("/find/families", gramps_id=gramps_id)

    def list_family_events(self, gramps_id: str) -> dict[str, object]:
        return self._host("/find/family-events", gramps_id=gramps_id)

    def list_notes(self, gramps_id: str, kind: str = "person") -> dict[str, object]:
        return self._host("/find/notes", gramps_id=gramps_id, kind=kind)

    def list_associations(self, gramps_id: str) -> dict[str, object]:
        return self._host("/find/associations", gramps_id=gramps_id)

    def list_citations(self, gramps_id: str, kind: str = "person") -> dict[str, object]:
        return self._host("/find/citations", gramps_id=gramps_id, kind=kind)

    def find_orphans(self, kind: str) -> dict[str, object]:
        return self._host("/find/orphans", kind=kind)

    def tree_totals(self) -> dict[str, object]:
        return self._host("/totals")

    def tree_name(self) -> dict[str, object]:
        """The tree's identity, from the route that already published it.

        ⛔ **``/health`` is NOT widened for this.** It has reported ``name``
        since the slice that introduced it; nothing could ask it through MCP,
        which made this an exposure gap rather than a missing capability. Adding
        a field to ``tree_totals`` was the other option and was refused -- that
        tool's contract is counts.
        """
        return self._host("/health")

    def changed_since(self, since: str, kind: str = "people") -> dict[str, object]:
        return self._host("/find/changed", since=since, kind=kind)

    def read_record(self, gramps_id: str, kind: str = "") -> dict[str, object]:
        return self._host("/find/record", gramps_id=gramps_id, kind=kind)

    def ancestors(
        self, gramps_id: str, generations: int = reads.GENERATIONS_DEFAULT
    ) -> dict[str, object]:
        return self._host("/find/ancestors", gramps_id=gramps_id, generations=str(generations))


def build_server(tools: Tools) -> MCPServer:
    """Every tool, registered. **Nothing decides anything here.**

    Every body below is one call into ``Tools``, so the transport is a
    transport: a bug in it cannot cause an unapproved write, because the write
    is gated by the dialog inside Gramps rather than by anything on this wire.
    """
    server = MCPServer(name=SERVER_NAME)

    @server.tool(name="find_people", description=FIND_PEOPLE_DESCRIPTION)
    def find_people(name: str) -> dict[str, object]:
        return tools.find_people(name)

    @server.tool(name="find_place", description=FIND_PLACE_DESCRIPTION)
    def find_place(text: str) -> dict[str, object]:
        return tools.find_place(text)

    @server.tool(name="find_source", description=FIND_SOURCE_DESCRIPTION)
    def find_source(text: str) -> dict[str, object]:
        return tools.find_source(text)

    @server.tool(name="find_citation", description=FIND_CITATION_DESCRIPTION)
    def find_citation(source: str, page: str = "") -> dict[str, object]:
        return tools.find_citation(source, page)

    @server.tool(name="list_events", description=LIST_EVENTS_DESCRIPTION)
    def list_events(gramps_id: str) -> dict[str, object]:
        return tools.list_events(gramps_id)

    @server.tool(name="find_families", description=FIND_FAMILIES_DESCRIPTION)
    def find_families(gramps_id: str) -> dict[str, object]:
        return tools.find_families(gramps_id)

    @server.tool(name="list_family_events", description=LIST_FAMILY_EVENTS_DESCRIPTION)
    def list_family_events(gramps_id: str) -> dict[str, object]:
        return tools.list_family_events(gramps_id)

    @server.tool(name="list_notes", description=LIST_NOTES_DESCRIPTION)
    def list_notes(gramps_id: str, kind: str = "person") -> dict[str, object]:
        return tools.list_notes(gramps_id, kind)

    @server.tool(name="list_associations", description=LIST_ASSOCIATIONS_DESCRIPTION)
    def list_associations(gramps_id: str) -> dict[str, object]:
        return tools.list_associations(gramps_id)

    @server.tool(name="list_citations", description=LIST_CITATIONS_DESCRIPTION)
    def list_citations(gramps_id: str, kind: str = "person") -> dict[str, object]:
        return tools.list_citations(gramps_id, kind)

    @server.tool(name="find_orphans", description=FIND_ORPHANS_DESCRIPTION)
    def find_orphans(kind: str) -> dict[str, object]:
        return tools.find_orphans(kind)

    @server.tool(name="tree_totals", description=TREE_TOTALS_DESCRIPTION)
    def tree_totals() -> dict[str, object]:
        return tools.tree_totals()

    @server.tool(name="tree_name", description=TREE_NAME_DESCRIPTION)
    def tree_name() -> dict[str, object]:
        return tools.tree_name()

    @server.tool(name="changed_since", description=CHANGED_SINCE_DESCRIPTION)
    def changed_since(since: str, kind: str = "people") -> dict[str, object]:
        return tools.changed_since(since, kind)

    @server.tool(name="read_record", description=READ_RECORD_DESCRIPTION)
    def read_record(gramps_id: str, kind: str = "") -> dict[str, object]:
        return tools.read_record(gramps_id, kind)

    @server.tool(name="ancestors", description=ANCESTORS_DESCRIPTION)
    def ancestors(
        gramps_id: str, generations: int = reads.GENERATIONS_DEFAULT
    ) -> dict[str, object]:
        return tools.ancestors(gramps_id, generations)

    @server.tool(name="propose_document", description=PROPOSE_DOCUMENT_DESCRIPTION)
    def propose_document(graph: dict[str, object]) -> dict[str, object]:
        return tools.propose_document(graph)

    @server.tool(name="propose_edit", description=PROPOSE_EDIT_DESCRIPTION)
    def propose_edit(graph: dict[str, object]) -> dict[str, object]:
        return tools.propose_edit(graph)

    @server.tool(name="propose_links", description=PROPOSE_LINKS_DESCRIPTION)
    def propose_links(graph: dict[str, object]) -> dict[str, object]:
        return tools.propose_links(graph)

    @server.tool(name="propose_citation_edits", description=PROPOSE_CITATION_EDITS_DESCRIPTION)
    def propose_citation_edits(graph: dict[str, object]) -> dict[str, object]:
        return tools.propose_citation_edits(graph)

    @server.tool(name="propose_family_edits", description=PROPOSE_FAMILY_EDITS_DESCRIPTION)
    def propose_family_edits(graph: dict[str, object]) -> dict[str, object]:
        return tools.propose_family_edits(graph)

    @server.tool(name="propose_media", description=PROPOSE_MEDIA_DESCRIPTION)
    def propose_media(graph: dict[str, object]) -> dict[str, object]:
        return tools.propose_media(graph)

    @server.tool(name="approve_document", description=APPROVE_DOCUMENT_DESCRIPTION)
    def approve_document(proposal_id: str) -> dict[str, object]:
        return tools.approve_document(proposal_id)

    @server.tool(name="document_status", description=DOCUMENT_STATUS_DESCRIPTION)
    def document_status(proposal_id: str) -> dict[str, object]:
        return tools.document_status(proposal_id)

    @server.tool(name="withdraw_document", description=WITHDRAW_DOCUMENT_DESCRIPTION)
    def withdraw_document(proposal_id: str) -> dict[str, object]:
        return tools.withdraw_document(proposal_id)

    @server.tool(name="pending_documents", description=PENDING_DOCUMENTS_DESCRIPTION)
    def pending_documents() -> dict[str, object]:
        return tools.pending_documents()

    @server.prompt(
        name=GETTING_STARTED_PROMPT,
        description=(
            "Read this first. What a new caller needs to avoid creating duplicates "
            "in somebody's family tree: which tree you are in, what to look up "
            "before creating anything, and what not to propose twice."
        ),
    )
    def getting_started() -> str:
        return GETTING_STARTED

    return server


class Servable(Protocol):
    """Whatever ``serve`` runs. Injected so the transport choice is assertable.

    ``Literal["stdio"]`` rather than ``str``: the SDK's ``run`` is overloaded per
    transport, and a protocol widening it to any string would not be satisfied
    by the real server -- which is the type checker saying, correctly, that this
    server has one transport.
    """

    def run(self, transport: Literal["stdio"] = "stdio") -> None: ...


def _configured() -> Servable:
    """The real server, reading the owner's own environment.

    The session id is minted here and nowhere else: it is what binds a proposal
    to **this run** of this process, so a proposal minted before a restart is
    refused rather than approved against rules that may have moved with it.
    """
    return build_server(Tools(os.environ))


def serve(build: Callable[[], Servable] = _configured) -> None:
    """Run the server on stdio, and only on stdio.

    ⚠️ **Named rather than left to the SDK's default.** The brief says no HTTP
    endpoint, and the SDK ships -- and installs -- a whole HTTP stack this
    project uses none of. The one place that choice is made is here, and a test
    asserts the word.
    """
    build().run(transport="stdio")
