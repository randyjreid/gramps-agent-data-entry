# Using it: a document is approved inside Gramps and written in one transaction

**There is one write route, and this page covers it.** Gramps stays open, an agent proposes a whole
document as one graph, you read it in a dialog inside Gramps, and it is written as one transaction.
**A byte-level copy of the tree is taken and verified before every write.**

> ⛔ **There used to be a second route and this page was mostly about it.** Three commands you typed
> — `preview`, `apply` and an `approve` console — took a note you proposed for a person, showed you
> the sentence, waited for a `y`, wrote it into a blessed copy and read it back in a fresh process.
> [R9](rulings/R9-retire-the-note-flow.md) retired all three, along with the Gramps XML export the
> note tools read and the `export_path` setting that named it. **If you configured an `export_path`,
> the tool now refuses your configuration file by name** — remove that key.
>
> ⚠️ **What went with them is one thing worth missing**: the approval console was a separate process
> this tool could not type into, and the dialog inside Gramps is a weaker argument. R9 accepted that
> as a stated cost.

> ⚠️ **This page has twice said something that later stopped being true** — that the tool "does
> exactly one thing", and that the second plugin "writes to no tree". Both were true when written.
> They are corrected here rather than quietly deleted, because a setup page that once told you
> something false is worth knowing about.

⛔ **There is no unattended path.** Every write waits for you.

> ⚠️ **Green CI is not evidence this works.** The runners have no Gramps, no `gi` and no tree, so the
> write, the plugin registration and the read-back cannot be observed there at all — the round trip
> test **skips**, by name, in the CI log. That is the stated cost of doing this through Gramps' own
> door rather than by parsing a file. **The verification is you, opening the tree in Gramps and
> finding what was written.**

---

## Once: three pieces of setup

> **Every command in this document is PowerShell**, and every one of them is run **from the root of
> this checkout** — that is what `$PWD` refers to below. Nothing here needs `cmd.exe`, and nothing
> here needs a placeholder filled in by hand.

### 1. A copy of your tree, blessed by hand

In Gramps: **Family Trees → Export** your tree to Gramps XML, then **Family Trees → Import into a new
family tree** and give it a name that says it is a copy.

Then find that copy's directory. Gramps keeps its trees under `$env:APPDATA\gramps\grampsdb\`, one
opaque directory per tree, with the tree's name in a `name.txt` inside it. This lists them by name:

```powershell
Get-ChildItem "$env:APPDATA\gramps\grampsdb" -Directory | ForEach-Object {
  [pscustomobject]@{ Name = (Get-Content "$($_.FullName)\name.txt" -Raw).Trim(); Path = $_.FullName }
}
```

Hold the copy's path in a variable — the next two steps both use it, and it is the one value in this
setup that is worth not retyping. **The table's `Path` column is already the full path**, so paste it
as it stands and do not put the directory in front of it again:

```powershell
$copy = "<the Path for your copy from the table above>"
```

**Then create an empty file inside that directory called `.gramps-live-api-copy`:**

```powershell
New-Item -ItemType File "$copy\.gramps-live-api-copy"
```

That file is the whole permission model. Nothing is written to any tree that does not carry it, there
is no flag that overrides it, and there is no configuration key that reaches the check. The check
resolves symlinks and junctions first, so a shortcut named like the copy cannot point at the live
tree.

> ⚠️ **Inside the tree's directory, not beside it.** Beside it means in `grampsdb\`, which holds
> *every* tree — including the live one.

### 2. The plugin, where Gramps looks for plugins

Gramps runs our code through its own CLI tool door, so it has to be able to find it. Make a junction
from Gramps' user plugin folder to this checkout — **from the checkout root**, so that `$PWD` is it:

```powershell
$folders = @(Get-ChildItem "$env:APPDATA\gramps" -Directory -ErrorAction SilentlyContinue |
             Where-Object { $_.Name -match '^gramps\d+$' })
if ($folders.Count -eq 0) { throw "No gramps<version> folder under $env:APPDATA\gramps -- start Gramps once, then run this again." }
if ($folders.Count -gt 1) { throw "More than one version folder under $env:APPDATA\gramps ($($folders.Name -join ', ')) and this will not choose between them -- see the two lines below." }
$plugins = Join-Path $folders[0].FullName "plugins"
$link    = "$plugins\gramps-live-api"
New-Item -ItemType Directory -Force $plugins | Out-Null
if (Test-Path $link) {
  "already there: $((Get-Item $link).Target)"
} else {
  New-Item -ItemType Junction -Path $link -Target "$PWD\gramps_plugin" | Out-Null
  "created"
}
```

⭐ **One version folder is not a choice; two are, and it refuses to make it.**
This used to hardcode `gramps60`, then it ranked the `gramps<digits>` folders and
took the greatest. Ranking is wrong whenever a machine carries more than one,
which an upgrade leaves behind as a matter of course: the junction lands under
the newest while an older Gramps is the one that launches, and nothing says so.

⛔ **So with two or more it stops and names them**, which is the discipline
`config.discover_runtime` already applies to runtimes — it raises rather than
sorting, because a plain sort puts 6.0.9 above 6.0.11 and a version comparison is
a thing this project would then own and get wrong. **The cost is one manual step
in a case most machines never reach**, and it is written out immediately below.

⚠️ **This refusal replaced a derivation, deliberately.** An earlier version of
this snippet resolved the ambiguity by finding the installation and reading
`VERSION_TUPLE` out of its own `version.py`. That worked, and it was correct, and
it drew a genuine defect in review every time it was touched — a first-time setup
with no `plugins` folder, a nonstandard install location, then a machine with an
unrelated leftover installation in the usual place. **The machinery existed to
save one person one line of typing, and it cost four rounds.** A refusal has no
such surface. ⭐ **A Gramps installed anywhere at all is fine now**, because
nothing here asks where Gramps lives.

⚠️ The version folder is created by Gramps itself, on its first run, before you
have installed any addon; `plugins` underneath it is ours to create, which is why
only that one is forced.

**If it stopped because you have more than one version folder**, run these two
lines with the one your Gramps actually uses — its version is in Gramps under
*Help → About*:

```powershell
$plugins = "$env:APPDATA\gramps\gramps60\plugins"    # <- your version, not necessarily this one
$link    = "$plugins\gramps-live-api"
New-Item -ItemType Directory -Force $plugins | Out-Null
if (Test-Path $link) {
  "already there: $((Get-Item $link).Target)"
} else {
  New-Item -ItemType Junction -Path $link -Target "$PWD\gramps_plugin" | Out-Null
  "created"
}
```

⚠️ **Run it twice and it says so, rather than failing.** The first version of this
step used a bare `New-Item`, which errors with *"an item with the specified name
already exists"* on the second run — and that reads exactly like the setup is
broken when it is in fact already done. It prints what the junction points at, so
a link left over from an earlier checkout is visible rather than assumed.

A **junction** does not require Administrator — only a symbolic link does. If that surprises you, it
surprised us too; it is measured, not assumed.

Copying the files works just as well and goes stale; the junction does not.

> ⚠️ **That folder holds a second plugin**, R8's loopback host, which Gramps starts at launch. It
> binds `127.0.0.1` and needs a bearer token; `docs/slice-a-demo.md` says what it does and how to
> see it. **A copy rather than a junction breaks it**, because it finds its own source by resolving
> the link — one more reason to make the junction.
>
> ⛔ **That plugin is no longer read-only, and it no longer writes to no tree.** It carries **the**
> write route — *the document route* — which puts a dialog in front of you inside Gramps and writes
> through Gramps' own connection with the tree open. **[The write route](#the-write-route-a-document-approved-inside-gramps)
> below says what it does and what it backs up first.**

### 3. Where the copy is

The config file lives at `$env:APPDATA\gramps-live-api\config.json` and holds one key. Write it with
`ConvertTo-Json` rather than by hand — JSON requires every backslash in a Windows path to be doubled,
and that is a trap worth handing to the machine:

```powershell
New-Item -ItemType Directory -Force "$env:APPDATA\gramps-live-api" | Out-Null
@{ copy_path = $copy } | ConvertTo-Json | Set-Content "$env:APPDATA\gramps-live-api\config.json" -Encoding utf8
```

That uses the `$copy` variable from step 1. Read it back to see what it wrote:

```powershell
Get-Content "$env:APPDATA\gramps-live-api\config.json"
```

One object, one key — `copy_path`, holding your copy's directory with each backslash doubled, which
is what makes writing it by hand worth avoiding.

**This file lives outside the repository, and that is deliberate** — it is the one value this project
must never commit. Nothing expands environment variables inside it, so the path is written out in
full. Add `"gramps_runtime"` beside it if you have more than one Gramps installed, or if it is not
under `$env:ProgramFiles\GrampsAIO64-<version>\`; with exactly one installed it is found for you, and
with two you are asked to name one rather than have this guess.

`GRAMPS_LIVE_API_COPY` and `GRAMPS_LIVE_API_RUNTIME` override both, for a one-off run.

---

## The one command

Run it from the checkout, once the setup above is done.

### First, make a virtual environment

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe --version
```

⚠️ **If the first line prints a Microsoft Store message instead of doing
anything, that is the Store alias, not Python.** On a stock Windows box `python`
is a stub that opens the Store, and it answers questions with a sentence rather
than an error — so it looks like output. **The failure announces itself here:
no `.venv` appears and the second line cannot run.**

**The remedy:** install Python 3.10 or newer from python.org, or turn the alias
off under *Settings → Apps → Advanced app settings → App execution aliases*. If
you have the `py` launcher, `py -3 -m venv .venv` works too and is never the stub.

⭐ **Every command below uses `.\.venv\Scripts\python.exe`**, so once that
second line prints a version, which interpreter you get stops being a question.

```powershell
$env:PYTHONPATH = "src"
```

### `check` — is everything in place?

```powershell
.\.venv\Scripts\python.exe -m gramps_live_api check
```

You should see the runtime, the plugin, the source it resolves to, your copy, and each of
the two files the check looks at:

```
  ok   runtime: ...\GrampsAIO64-<version>\grampsd.exe
  ok   plugin: ...\gramps\gramps60\plugins\gramps-live-api
  ok   source: ...\gramps-live-api\src
  ok   copy: ...\grampsdb\1a2b3c4d
  ok   name.txt: is a Gramps family tree directory
  ok   .gramps-live-api-copy: is blessed for writing by hand
  ok   lock: not locked

ready
```

> ⛔ **There used to be an `export` line and it is gone with the export.** It reported whether a
> Gramps XML export was configured and whether it was **stale** — a privacy check rather than a nag,
> because a person marked private after the export was taken was still listed by `list_people` and
> still accepted as a target. R9 retired the tool, the export and the setting, so there is no
> snapshot left to be stale.

**Now point it at your real tree** and watch it refuse — its directory is the *other* row in step 1's
table, the one whose `name.txt` holds your live tree's name:

```powershell
.\.venv\Scripts\python.exe -m gramps_live_api check "<the Path for your LIVE tree>"
```

The same report, with one line changed and a non-zero exit:

```
  ok   name.txt: is a Gramps family tree directory
  NO   .gramps-live-api-copy: is NOT blessed for writing by hand
  ok   lock: not locked

not ready: .gramps-live-api-copy
```

`check` opens no database. It looks at directories and reports, which is why it is safe to point at
anything.

> ⚠️ **This check is advisory.** It is here so a wrong path meets a sentence at your terminal
> instead of a refusal from inside Gramps. The one that decides runs *inside* Gramps, against the
> database Gramps has already opened — so a wrong path cannot produce a write even if this check were
> skipped entirely.

## The write route: a document, approved inside Gramps

Everything above is setup and the doctor. This is the write, and it works the other way round from a
command you type: **Gramps stays open, and the approval happens inside it.**

What you write is a **document** — a small graph of people, places, an event, a source and a
citation, written as one transaction.

> ⛔ **The host must be able to import the project from inside Gramps**, which is the one requirement
> `check`'s other lines do not cover on their own. It gets there by resolving its own plugin
> directory and stepping up one level — which works because that directory is a **junction into the checkout**. Copy the files
> instead and it lands in Gramps' plugin folder, where there is no `src`, and every document route
> fails on import. `check` reports that as its own `source` line, so a passing check does now mean
> this route has what it needs; if it says `NO`, re-make the junction or set `GRAMPS_LIVE_API_SRC`.

### What you do

1. **Leave Gramps open**, on the blessed copy. ⛔ Open it with `-O <tree name>` — reopening on the
   tree manager leaves the plugin bound to no tree.
2. The agent calls **`propose_document`**, which stores the graph and hands back an id. Nothing is
   written and nothing is shown yet.
3. The agent calls **`approve_document`** with that id. **A dialog appears in Gramps.**
4. **You read it and say yes or no.** That dialog is the approval — there is no second confirmation
   and no console step.
5. **A draft you drop is withdrawn, not left waiting.** The agent calls **`pending_documents`** to
   list proposals nobody has approved, and **`withdraw_document`** on any you no longer want. A
   withdrawn proposal can never be approved, and `document_status` reads *withdrawn*. It works with
   Gramps closed; a proposal already sent to Gramps is refused, because withdrawing cannot undo a
   dialog or a write.

> ⚠️ **The answer the agent gets is "accepted", not "written" — and not even "shown".** The host
> **schedules** the dialog and replies immediately (`service._document` calls `schedule(show)` and
> returns), because holding an HTTP connection open while a person reads would time out
> mid-decision. **What happens next is between you and the dialog.** The agent learns it only
> afterwards, by calling `document_status`, which reports what was recorded and answers *unknown*
> when nothing recorded says how it ended.
>
> ⛔ **So a reply does not prove a dialog appeared.** Two cases where it does not:
>
> * **another document is already awaiting approval** — the queued dialog is refused, with the
>   reason in `host.log`, and `document_status` reads *refused*, reason `in-flight`;
> * **Gramps closes first** — the queued callback never runs at all.
>
> ⚠️ **This page previously said the host "replies the moment the dialog is up".** That was false: it
> replies the moment the dialog is *queued*. If an agent tells you a document was shown and you saw
> nothing, **that is a state the system can genuinely be in** — have it call `document_status`,
> check `host.log`, and propose it again.

### What the dialog is for

**The dialog has two sections, and the difference between them is the whole point.**

⭐ **Under *ATTACHING TO EXISTING*, every name is read from the tree** — never from what the agent
sent. If the model picked the wrong Gramps ID you see the wrong person's name and cancel, and **that
is the only check there is.** An agent echoing back a name it chose itself would defeat it entirely,
which is why the preview resolves each id against the open database instead.

⛔ **Under *CREATING NEW*, the names are the agent's own words.** Nothing exists in the tree to read
them from yet, so there is nothing to check them against — they are a proposal, and approving them is
you deciding they are right.

> ⚠️ **This page previously said "every name is read from the tree", without that split.** It was
> wrong in the direction that matters: it invited you to read a model-proposed name as if the tree
> had confirmed it. **A new person is created exactly as spelled, and nothing is matched by name** —
> if they are already in your tree, you get a second copy.

⛔ **Read the names, not the shape.** The shape is nearly always right; the identity is the thing
worth your attention — and under *CREATING NEW*, the spelling is too.

### What it does before it writes

**A byte-level copy of the tree is taken first, every time, before the dialog opens.**

- It is taken through a second read-only connection to the tree's own database file — not through
  Gramps' connection, and not by exporting.
- It lands in `%APPDATA%\gramps-live-api\backups\<digest>\`, where `<digest>` identifies the tree by
  its directory. A file named `which-tree.txt` inside says which tree that is, in words.
- **Twenty are kept per tree.** Older ones are removed after a successful write.
- On the owner's tree it takes about **a tenth of a second**, so the dialog does not feel delayed.

⛔ **If the copy cannot be taken, nothing is written and no dialog appears.** Not an export instead,
not a write without one, and not a dialog that opens and then apologises — a decision you cannot
have honoured should not cost you the attention of making it.

⚠️ **A cancelled dialog discards its copy**, and so does any other exit before the write. A backup
kept for a write that never happened would push a real one out of the twenty.

### What it leaves behind

One record in `.gramps-live-api-undo\` inside the tree, written **before** the transaction and
completed after it. It holds the backup's path, the time the backup was taken, the time the write
landed, the sentence you approved, and the Gramps IDs created.

⭐ **The two timestamps are the point.** They let you tell, without any archaeology, whether the
backup on disk predates the change you are looking at.

When it succeeds, the dialog tells you what was written, where the undo record is, and which backup
preceded it.

### When the document route refuses

| What you see | What it means |
| --- | --- |
| nothing at all, and a line in `host.log` | another document is already awaiting approval. Finish or cancel that dialog first — a second one is refused, not queued |
| `Nothing was written — no backup` | the copy could not be taken. Nothing was touched |
| `has not been blessed for writing` | the open tree has no sentinel. It names the tree so you can tell which one |
| `is not a Gramps family tree directory` | the path is not a tree at all — a different problem from the one above, and said differently on purpose |
| `the open tree changed after the backup was taken` | the tree was closed or swapped while the dialog was up. The backup is of the old one, so the write is refused |

`host.log` lives at `%APPDATA%\gramps-live-api\host.log` and is the only place the detail of a
failure inside Gramps is visible — Gramps' plugin loader swallows exceptions and the all-in-one
build has no console. `document_status` says only that it failed, never why.

> ⛔ **If something did go wrong, [`docs/restoring.md`](restoring.md) is the procedure.** Read it
> before you touch anything, and in particular before you delete anything.

### Changing records already in the tree: `propose_edit`

`propose_document` never changes a record that is already in your tree. `propose_edit` does, for
named fields only: a person's primary given name and surname, adding an alternate name, and removing
one; an event's date, place and description; and text put at the top of a note (to mark it
superseded or amend it, with the existing text kept below). It is approved in the same dialog,
through `approve_document`.

- The dialog shows a section **EDITING EXISTING** first, with each person read from the tree and one
  line per change, `before -> after`. The before-value is what the tree holds, never what the agent
  said it holds.
- Every change names the value it expects to find. If the tree holds something else when the
  proposal is made, or when you approve it, nothing is written.
- A removed alternate name is bound to the exact name the proposal saw, every part of it. If that
  name changed in any way since, the removal is refused.
- The undo record lists each change with what was there before; [`docs/restoring.md`](restoring.md)
  says how to reverse it.
- A private person, or a private name, is never changed. A private alternate name is not visible to
  `propose_edit` at all.
- An edited event is shared, so the dialog names every person and family on it, with their role.
  If one of them is private it is not named; the dialog says that one exists.
- A new date is read by Gramps when you approve, and the dialog shows the form Gramps will store. A
  date Gramps cannot read as a date is refused rather than stored as text, and so is one that would
  store exactly the date the event already has.
- A new place is named by its Gramps ID and shown as the tree holds it. A place that is private, or
  not in the tree, is refused.
- A note's new text and its existing text are both shown in full, with their spacing as it is. A tab
  in the existing text is shown as a space, and the dialog says so; the tree keeps it.
- `document_status` reports `edited`: the people, events and notes that were changed.

### Changing which records point at which: `propose_links`

`propose_links` takes the same `edits` list for three changes that `propose_edit` does not make:
sharing an existing event with an existing person, removing a person's reference to an event, and
deleting an event that nothing refers to. Moving an event from one person to another is a share and
a removal in one proposal; deleting an event somebody is on is a removal and a delete in one
proposal. Each tool refuses the other's edits, so a name change and a move need two proposals.

- The dialog shows each change under **EDITING EXISTING**: the event as the tree holds it, who is on
  it, and, for a removal, who is left on it afterwards. A removal that leaves nobody on an event
  says so, and says the event stays in the tree, unless the same proposal deletes it.
- A shared Birth or Death becomes the person's birth or death event when they have none, exactly as
  a new one does. Removing a person's birth or death reference is allowed, and the dialog says they
  will have no birth (or death) event afterwards.
- A removal is bound to the exact reference the proposal saw: its role, its privacy, its own
  citations and notes. If any of that changed since, nothing is written. A delete is bound to the
  whole event the same way.
- A delete is refused while anything still refers to the event, after the removals in the same
  proposal: a person, a family, or a note whose text links to it. The people and families are named
  when they are all public and nothing else refers to it; otherwise the refusal says only that the
  event is still in use.
- An event's own citations, notes and place are never deleted with it; the dialog lists them, and
  `find_orphans` shows any that nothing else uses afterwards.
- `document_status` reports `edited` for the people changed and `deleted` for the events deleted.
  `deleted` lists the Gramps IDs from the undo record as they are, because the tree no longer holds
  them to check.

`propose_links` also takes two edits of a family's children (`gramps_id` is the family):

- `remove_child` (`child`: the person) removes the family's link to the child and the family from
  the child's parent families, together or not at all. The person and the family both stay in the
  tree; the dialog shows the link's father and mother relationship types, and the link's own
  citations and notes, which go with it.
- `child_relation` (`child`, `side`: `father` or `mother`, `was`, `now`) changes one side's
  relationship type. `was` and `now` are what `read_record` shows: `""` for none, `Birth`,
  `Adopted`, `Stepchild`, `Sponsored`, `Foster` or `Unknown`. A custom type is not one this tool
  changes. A father and a mother edit on the same link both apply.
- Both are bound to the one link the proposal saw. A link marked private is never matched, and is
  answered exactly as no link at all; a family holding two links to the same child is refused: as
  ambiguous when both are public, and without saying more when one is marked private. If the link
  changed since, or was made private, nothing is written.
- A proposal cannot list a child under a `families` node and remove that child from that family.
- `document_status` reports the family under `edited`, and for a removal the child too.

### Merging a duplicate citation: `propose_citation_edits`

`propose_citation_edits` takes the same `edits` list for two changes, and refuses every other edit:

- `remove_citation` (`gramps_id`: the citation; `from`: a record's Gramps ID; `from_kind`:
  `person`, `event`, `family` or `place`) takes the citation off that record's **own** citations.
  It never touches a citation held inside a part of the record (a name, an event reference, an
  attribute). The citation stays in the tree.
- `delete_citation` (`gramps_id`: the citation) deletes a citation nothing cites, after the removals
  in the same proposal. Its source, notes and media stay in the tree.

To merge a duplicate into the citation you keep, one proposal attaches the kept one to each record
citing the duplicate (a `citations` node with its `gramps_id` and `attach_to`), removes the
duplicate from each of those records, and deletes the duplicate. If a record already cites the kept
one, leave its attach out: attaching it again is refused.

- The dialog shows each change under **EDITING EXISTING**, headed by the citation as the tree holds
  it: which record no longer cites it directly, and whether it stays in the tree or is deleted. The
  kept citation is shown under **ATTACHING TO EXISTING**, as any attach is.
- Both edits are bound to the citation the proposal saw, and a removal to the record's own list
  holding it exactly once. If the citation or that reference changed since, nothing is written. A
  record holding the citation twice in its own list is refused as ambiguous.
- A delete is refused while anything still cites the citation: any record, in its own list or
  inside a part, or a note whose text links to it. The records are named when each is a person,
  event, family or place and they and every remaining reference are public, with a note when the
  reference is inside a part (which this tool cannot remove); otherwise, including whenever a media
  object, source, repository, another citation or a note cites it, the refusal says only that the
  citation is still in use.
- The write removes, then deletes, then attaches the kept citation, in one transaction.
- `document_status` reports the records changed under `edited` and the deleted citations under
  `deleted`, listed from the undo record as they are, like deleted events.

### Adding a missing parent to a family: `propose_family_edits`

`propose_family_edits` takes the same `edits` list for one change, and refuses every other edit:

- `add_parent` (`gramps_id`: the family; `person`: a person's Gramps ID; `side`: `father` or
  `mother`) puts an existing person on a family's empty side, and adds the family **at the end** of
  that person's own family list (the families they are a parent in), together or not at all.
- It is refused when that side is not empty, when the person is already the family's other parent
  or one of its children, or when the person's own family list already holds the family. A side
  held by someone public is named; a side held by someone marked private, or a person in the
  family only through a child link marked private, gives a refusal that says only that the edit
  involves a record you cannot see. A private family or person you named is refused by name.
- Gender is not checked. The dialog shows the person's recorded gender, the family's other parent,
  and each child's relationship to the side being added, which this edit does not change. To change
  one, use `child_relation` through `propose_links`, in a separate proposal. A child link marked
  private is not named; the dialog says one exists.
- The edit is bound to the whole family the proposal saw. If anything in it changed since (a child
  added, a relationship changed, that side filled), or the person has since listed the family,
  nothing is written. A reorder of the person's other families changes nothing.
- A proposal with a family edit may not also hold a `families` node, new or existing, so a new
  family, a child added to a family, or a family event go in a separate proposal.
- `document_status` reports the family and the person under `edited`.

### Linking a file already on this computer: `propose_media`

`propose_media` takes the `propose_document` graph plus `media`, a list of files already on this
computer, each linked to a citation and optionally to events or people. **Nothing on disk is
copied, moved or renamed**: the tree records where the file is. Checking a file reads it, so a
sync client downloads a file kept online only.

- **Set the tree's media base path first** (Gramps Preferences, "Base path for relative media
  paths"), as a full path. With none set, or a relative one, every file is refused.
- Each entry has `id`, `path` (relative to the base path, or a full path inside it), `sha256` (the
  file's SHA-256), `attach_to` (local ids, at least one a citation), and optionally `description`
  and `date`.
- Refused: a path outside the base path or with a `..` part; a junction or symbolic link below the
  base path; a name that is not the folder's or file's own (a short `8.3` spelling, a trailing dot);
  a file that is missing, empty, over 100 MB, has a second name (a hard link) or a drive that
  cannot say, or is marked cloud-only by its sync client (Google Drive for desktop marks none); a
  file the tree already holds; and a path through a folder the owner has refused. A refusal names
  the entry's id and the rule, never the path. On a drive that does not report how many names a
  file has, the one-name check rests on the drive saying it cannot hold hard links.
- **Refused folders** are set in the configuration file beside `copy_path`, as
  `media_refused_folders`: folder names separated by `;`, matched below the base path whatever
  their case. Each entry is ONE folder name, and spaces around it are ignored. An entry that
  holds a folder separator, is `.` or `..`, or is a name the path rules refuse (such as one ending
  in a dot, on Windows) refuses every file, and the refusal says so. A configuration that cannot
  be read refuses every file too.
- Only `http://` and `https://` count as web addresses, as in Gramps; they are refused.
- The file is read three times: at proposal, when the dialog is built, and again by the writer just
  before writing. A file changed after it was proposed, or a base path changed, is refused with
  nothing written.
- The dialog shows the base path, each file's full path, type, size, SHA-256 and every record it
  is linked to. The SHA-256 is stored as a `SHA-256` attribute on the media object, and `checksum`
  holds the MD5, the way Gramps' own editor sets it.
- `read_record` on a citation lists its media; on a media ID it gives the path, type, date,
  SHA-256, MD5 and the records linking it. `document_status` reports the new media under
  `created`.

## Why `check` refuses a locked tree

> ⚠️ **Why `locked` stops us, when the lock itself forbids nothing.** Gramps' lock is **advisory**: a
> text file holding one line of `user@host`, with no PID and no `flock`, and Gramps writes it on open
> **without ever checking whether one is already there**. A second process can open the same tree and
> SQLite will let it. So the lock is not what keeps one writer — it is only the signal that another
> process is holding the tree.
>
> **What actually makes a second writer unsafe is underneath it.** Gramps reads every Gramps ID
> counter into the memory of the process that opened the tree and writes them back **only when that
> process closes**. Two processes are therefore last-writer-wins on those counters: the second one to
> close overwrites what the first recorded, and the next ID Gramps issues **collides** — silent
> duplicate Gramps IDs, with no SQLite error to notice, because row locking says nothing about a value
> cached in another process's heap.
>
> **The policy does not change: we never touch a lock file, and we never write a tree Gramps has
> open.** Only the reason does.
