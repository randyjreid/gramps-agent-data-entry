"""Slice A: a citation already in the tree is cited again, never copied.

⭐ **The trigger is use-derived.** Entering one household from one certificate
created a second citation for every spouse write, leaving seven duplicate pairs,
because a citation already in the tree could not be named by ``gramps_id``.

Each test names the acceptance criterion it carries (A1-A13 in the plan). A7 --
the description fits its 2048-character budget -- is carried by
``test_tool_descriptions_fit.py::test_every_tool_description_is_delivered_WHOLE``,
which applies the ceiling to every description and is not repeated here.

⚠️ **Fixtures are keyword arguments, never JSON-shaped literals.** ``pii_guard``'s
P2 signature scores quoted key/value pairs by density over a whole file, and it
cannot tell an invented person from a real one by looking. Every name here is
invented.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from gramps_live_api.host import accessor, document, httpd
from tests.fixtures.host import FakeDbState, running_host
from tests.fixtures.host_sources import REPOSITORY_ROOT


def node(local_id: str, **fields: Any) -> dict[str, Any]:
    """A graph node. Spelled here rather than imported from another test module."""
    return dict(id=local_id, **fields)


REGISTER = node("s1", title="Invented Register")
"""A source the graph creates, for the created-citation cases."""

TREE_DISPLAY = "Invented Register  p.7  1900"
"""What the TREE says citation ``C0001`` is -- deliberately not the graph's page."""


def _found(local_id: str, gramps_id: str, kind: str, display: str = "") -> document.Resolved:
    return document.Resolved(local_id, gramps_id, kind, found=True, display=display)


def _attached_citation_resolution() -> document.Resolution:
    return document.Resolution(
        nodes=(
            _found("p1", "I0001", "person", "Quillfeather, Tabitha"),
            _found("c1", "C0001", "citation", TREE_DISPLAY),
        )
    )


def _writer(name: str) -> Any:
    """The REAL writer module, loaded from the plugin directory."""
    specification = importlib.util.spec_from_file_location(
        name, REPOSITORY_ROOT / "gramps_plugin" / "gramps_live_api_writer.py"
    )
    assert specification is not None and specification.loader is not None
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# Fakes that behave like Gramps where the behaviour matters
# ---------------------------------------------------------------------------


class _GrampsLikeTarget:
    """A record holding citations the way Gramps 6.0.8's ``CitationBase`` does.

    ⛔ **``add_citation`` returns False and does NOT append when the handle is
    already present** (``gen/lib/citationbase.py:78-93``), and True otherwise. A
    fake that always appends would hide exactly the defect the writer's commit
    guard exists for.
    """

    def __init__(self, handle: str, gramps_id: str, cited: tuple[str, ...] = ()) -> None:
        self.handle = handle
        self.gramps_id = gramps_id
        self.citations: list[str] = list(cited)

    def get_handle(self) -> str:
        return self.handle

    def get_gramps_id(self) -> str:
        return self.gramps_id

    def get_privacy(self) -> bool:
        return False

    def get_citation_list(self) -> list[str]:
        return list(self.citations)

    def add_citation(self, handle: str) -> bool:
        if handle in self.citations:
            return False
        self.citations.append(handle)
        return True


class _ExistingCitation:
    """A citation already in the tree: the claim the attach path must not touch."""

    def __init__(self, handle: str = "H_C1", gramps_id: str = "C0001") -> None:
        self.handle = handle
        self.gramps_id = gramps_id
        self.private = False

    def get_handle(self) -> str:
        return self.handle

    def get_gramps_id(self) -> str:
        return self.gramps_id

    def get_privacy(self) -> bool:
        return self.private

    def get_reference_handle(self) -> None:
        return None

    def get_page(self) -> str:
        return "7"

    def get_date_object(self) -> None:
        return None


class _WriterTree:
    """The writer's database. Records every call so a forbidden one is visible."""

    def __init__(self, person: _GrampsLikeTarget, citation: _ExistingCitation) -> None:
        self.person = person
        self.citation = citation
        self.calls: list[str] = []
        self.commits: list[str] = []

    def get_person_from_gramps_id(self, gramps_id: str) -> Any:
        self.calls.append("get_person_from_gramps_id")
        return self.person if gramps_id == self.person.gramps_id else None

    def get_citation_from_gramps_id(self, gramps_id: str) -> Any:
        self.calls.append("get_citation_from_gramps_id")
        return self.citation if gramps_id == self.citation.gramps_id else None

    def get_person_from_handle(self, handle: str) -> Any:
        self.calls.append("get_person_from_handle")
        return self.person if handle == self.person.handle else None

    def commit_person(self, obj: Any, trans: Any) -> None:
        self.commits.append("commit_person")

    def __getattr__(self, name: str) -> Any:
        # ⛔ Anything else the writer reaches for is recorded and answered, so
        # ``add_citation`` or ``commit_citation`` on the DATABASE shows up in
        # ``calls`` rather than as an AttributeError swallowed somewhere.
        def recorded(*_args: Any, **_kwargs: Any) -> Any:
            self.calls.append(name)
            if name.startswith("commit_"):
                self.commits.append(name)
            return None

        return recorded


def _fake_gramps(monkeypatch: pytest.MonkeyPatch) -> None:
    """Just enough of ``gramps`` for ``write`` to import and open a transaction."""

    class DbTxn:
        def __init__(self, _title: str, _database: Any) -> None:
            pass

        def __enter__(self) -> DbTxn:
            return self

        def __exit__(self, *_exc: Any) -> bool:
            return False

    gramps = ModuleType("gramps")
    gen = ModuleType("gramps.gen")
    database = ModuleType("gramps.gen.db")
    lib = ModuleType("gramps.gen.lib")
    database.DbTxn = DbTxn  # type: ignore[attr-defined]
    for name in (
        "ChildRef",
        "Citation",
        "Event",
        "EventRef",
        "Family",
        "Name",
        "Note",
        "NoteType",
        "Place",
        "PlaceName",
        "Source",
        "Surname",
    ):
        setattr(lib, name, type(name, (), {}))
    lib.Person = type("Person", (), dict(MALE=1, FEMALE=0, UNKNOWN=2))  # type: ignore[attr-defined]
    gramps.gen = gen  # type: ignore[attr-defined]
    gen.db = database  # type: ignore[attr-defined]
    gen.lib = lib  # type: ignore[attr-defined]
    for name, module in (
        ("gramps", gramps),
        ("gramps.gen", gen),
        ("gramps.gen.db", database),
        ("gramps.gen.lib", lib),
    ):
        monkeypatch.setitem(sys.modules, name, module)


class _DbState:
    def __init__(self, db: Any) -> None:
        self.db = db


def _write_attached(monkeypatch: pytest.MonkeyPatch, cited: tuple[str, ...] = ()) -> tuple:
    """The motivating shape, through the real writer, against a recording tree."""
    _fake_gramps(monkeypatch)
    writer = _writer("a_writer_attaching_a_citation")
    person = _GrampsLikeTarget("H_P1", "I0001", cited)
    tree = _WriterTree(person, _ExistingCitation())
    graph = document.parse(
        dict(
            people=[node("p1", gramps_id="I0001")],
            citations=[node("c1", gramps_id="C0001", page="99", attach_to=["p1"])],
        )
    )
    result = writer.write(_DbState(tree), graph.as_dict())
    return result, tree, person


# ---------------------------------------------------------------------------
# A1 -- the writer attaches, and never writes the citation itself
# ---------------------------------------------------------------------------


def test_a1_an_existing_citation_is_attached_with_no_add_and_no_commit_of_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """⛔ C1: the handle is added to the target, and the citation is not written.

    No ``add_citation`` on the database (no second citation), no
    ``commit_citation`` (its page, source, date and confidence are the claim).
    The integration half -- count unchanged and fields equal, in a real Gramps --
    is ``tests/integration/test_round_trip.py``.
    """
    result, tree, person = _write_attached(monkeypatch)

    assert person.citations == ["H_C1"], person.citations
    assert "add_citation" not in tree.calls, tree.calls
    assert "commit_citation" not in tree.commits, tree.commits
    assert tree.commits == ["commit_person"], tree.commits
    assert result["attached"]["citations"] == ["C0001"], result
    assert result["created"]["citations"] == [], result


# ---------------------------------------------------------------------------
# A2 -- a missing or private citation refuses the batch
# ---------------------------------------------------------------------------


class _ResolvingTree:
    """``accessor``'s database: one person and, optionally, one citation."""

    def __init__(self, person: Any, citation: Any) -> None:
        self.person = person
        self.citation = citation

    def get_person_from_gramps_id(self, gramps_id: str) -> Any:
        return self.person if gramps_id == self.person.get_gramps_id() else None

    def get_citation_from_gramps_id(self, gramps_id: str) -> Any:
        if self.citation is None or gramps_id != self.citation.get_gramps_id():
            return None
        return self.citation

    def get_source_from_handle(self, handle: str) -> None:
        return None


def _resolve(person: Any, citation: Any, graph: dict[str, Any]) -> document.Resolution:
    accessor.bind(FakeDbState(db=_ResolvingTree(person, citation)))
    try:
        return accessor.resolve_nodes(graph)
    finally:
        accessor.forget()


MOTIVATING = dict(
    people=[node("p1", gramps_id="I0001")],
    citations=[node("c1", gramps_id="C0001", attach_to=["p1"])],
)


def test_a2_a_MISSING_citation_id_refuses_the_batch() -> None:
    """⛔ C2: an id the tree does not hold is refused, naming it."""
    resolution = _resolve(_GrampsLikeTarget("H_P1", "I0001"), None, MOTIVATING)

    refusal = resolution.refusal()
    assert refusal is not None and "C0001" in refusal and "not in the open tree" in refusal


def test_a2_a_PRIVATE_citation_id_refuses_the_batch_by_name() -> None:
    """⛔ C2: a private citation is refused as private, not reported absent."""
    private = _ExistingCitation()
    private.private = True
    resolution = _resolve(_GrampsLikeTarget("H_P1", "I0001"), private, MOTIVATING)

    refusal = resolution.refusal()
    assert refusal is not None and "C0001" in refusal and "private" in refusal


# ---------------------------------------------------------------------------
# A3 -- page is dropped and shown; source is refused by name
# ---------------------------------------------------------------------------


def test_a3_page_is_DROPPED_and_shown_as_dropped() -> None:
    graph = document.parse(
        dict(
            people=[node("p1", gramps_id="I0001")],
            citations=[node("c1", gramps_id="C0001", page="99", attach_to=["p1"])],
        )
    )

    assert document.dropped_fields(graph.citations[0]) == ("page",)
    shown = document.preview(graph, _attached_citation_resolution())
    unwrapped = " ".join(shown.split())
    assert "the document also gave page -- NOT applied" in unwrapped, shown
    assert "p.99" not in shown, shown


def test_a3_source_on_an_attached_citation_is_REFUSED_naming_the_field() -> None:
    with pytest.raises(document.GraphInvalid) as refused:
        document.parse(
            dict(
                source=REGISTER,
                people=[node("p1", gramps_id="I0001")],
                citations=[node("c1", gramps_id="C0001", source="s1", attach_to=["p1"])],
            )
        )

    assert "'source'" in str(refused.value), refused.value


# ---------------------------------------------------------------------------
# A4 -- the tree's display in the dialog; the split in caller_preview
# ---------------------------------------------------------------------------


def test_a4_the_approval_preview_shows_the_TREE_display_not_the_graph_page() -> None:
    graph = document.parse(
        dict(
            people=[node("p1", gramps_id="I0001")],
            citations=[node("c1", gramps_id="C0001", page="99", attach_to=["p1"])],
        )
    )

    shown = document.preview(graph, _attached_citation_resolution())

    assert f"+ Citation -> C0001  {TREE_DISPLAY}" in shown, shown
    assert "p.99" not in shown, shown


def test_a4_caller_preview_says_a_NEW_citation_is_created_new() -> None:
    graph = document.parse(
        dict(source=REGISTER, citations=[node("c1", source="s1")]),
    )

    text = document.caller_preview(graph)

    assert "1 citations (created new)" in text, text
    assert "always created" not in text, text


def test_a4_caller_preview_lists_an_ATTACHED_citation_by_its_gramps_id() -> None:
    graph = document.parse(MOTIVATING)

    text = document.caller_preview(graph)

    head, _, rest = text.partition("ATTACHING TO EXISTING RECORDS")
    assert rest, text
    attaching = rest.split("\n\n")[0]
    assert "citation C0001" in attaching, text
    assert "created" not in text, text
    assert "always created" not in text, text


# ---------------------------------------------------------------------------
# A5, A6 -- the motivating shape parses; one record, one local id
# ---------------------------------------------------------------------------


def test_a5_the_MOTIVATING_shape_parses_as_a_write() -> None:
    """⭐ An existing citation onto an existing person: nothing created, one edge.

    ⚠️ Refused as *"would not change the tree"* until ``_writes_anything`` counted
    ``attach_to`` again.
    """
    parsed = document.parse(MOTIVATING, writes=True)

    assert parsed.citations[0]["gramps_id"] == "C0001"


def test_a6_two_local_ids_naming_ONE_citation_are_refused_naming_both() -> None:
    with pytest.raises(document.GraphInvalid) as refused:
        document.parse(
            dict(
                people=[node("p1", gramps_id="I0001")],
                citations=[
                    node("c1", gramps_id="C0001", attach_to=["p1"]),
                    node("c2", gramps_id="C0001", attach_to=["p1"]),
                ],
            )
        )

    message = str(refused.value)
    assert "'c1'" in message and "'c2'" in message and "C0001" in message, message


# ---------------------------------------------------------------------------
# A8 -- a citation can be held only by a person, place, event or family
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("attached", [True, False], ids=["attached", "new"])
@pytest.mark.parametrize("target_kind", ["citation", "source"])
def test_a8_a_citation_onto_a_CITATION_or_a_SOURCE_is_refused(
    attached: bool, target_kind: str
) -> None:
    """⛔ Gramps gives a citation or a source nowhere to hold a citation.

    ``Citation`` and ``Source`` inherit ``IndirectCitationBase``, which has no
    ``add_citation``: the writer's ``_attach`` raised inside a print-and-continue,
    so the dialog showed an edge that was never written.
    """
    subject = (
        node("c1", gramps_id="C0001", attach_to=["t1"])
        if attached
        else node("c1", source="s1", attach_to=["t1"])
    )
    if target_kind == "citation":
        body = dict(
            source=REGISTER,
            citations=[subject, node("t1", source="s1")],
        )
    else:
        body = dict(source=node("t1", title="Invented Register"), citations=[subject])
        if not attached:
            subject["source"] = "t1"

    with pytest.raises(document.GraphInvalid) as refused:
        document.parse(body)

    assert f"which is a {target_kind}" in str(refused.value), refused.value


# ---------------------------------------------------------------------------
# A9 -- the instruction, the parser and the writer agree
# ---------------------------------------------------------------------------


def test_a9_the_MCP_INSTRUCTION_and_the_PARSER_agree_about_attached_citations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """⛔ The attached-node sentence is a claim about the code; this checks it.

    In the style of ``test_the_MCP_INSTRUCTION_and_the_PARSER_agree_about_attached_
    events``: what the sentence calls REFUSED is refused, what it calls dropped is
    reported dropped and rendered without its value, and what it calls JOINING is
    not dropped and is written.
    """
    instruction = (REPOSITORY_ROOT / "src" / "gramps_live_api_mcp" / "server.py").read_text(
        encoding="utf-8"
    )
    sentence = instruction[instruction.index('A node with "gramps_id" is ATTACHED TO') :][:400]
    flat = " ".join(sentence.split())

    # REFUSED, named in the sentence, and refused by parse.
    assert 'CITATION "source"' in flat, flat
    assert 'PLACE "parent"' in flat, flat
    with pytest.raises(document.GraphInvalid):
        document.parse(
            dict(
                source=REGISTER,
                people=[node("p1", gramps_id="I0001")],
                citations=[node("c1", gramps_id="C0001", source="s1", attach_to=["p1"])],
            )
        )
    with pytest.raises(document.GraphInvalid):
        document.parse(
            dict(
                people=[node("p1", given="Anon", surname="Invented")],
                places=[node("pl1", gramps_id="P0001", parent="pl0"), node("pl0", title="X")],
            )
        )

    # DROPPED: reported, and rendered without the supplied value.
    parsed = document.parse(
        dict(
            people=[node("p1", gramps_id="I0001")],
            citations=[node("c1", gramps_id="C0001", page="99", attach_to=["p1"])],
        )
    )
    assert "page" in document.dropped_fields(parsed.citations[0])
    shown = document.preview(parsed, _attached_citation_resolution())
    assert "page" in shown and "99" not in shown, shown

    # JOINING: named as joining, not dropped, and written.
    assert 'a citation\'s "attach_to", which JOIN it' in flat, flat
    assert "attach_to" not in document.dropped_fields(parsed.citations[0])
    _, _, person = _write_attached(monkeypatch)
    assert person.citations == ["H_C1"], person.citations


def test_a9_the_fake_target_behaves_like_GRAMPS_when_the_handle_is_present() -> None:
    """⛔ The fake A9 and A11 rest on must model Gramps' False return, or they prove nothing."""
    target = _GrampsLikeTarget("H_P1", "I0001", cited=("H_C1",))

    assert target.add_citation("H_C1") is False
    assert target.citations == ["H_C1"]
    assert target.add_citation("H_C2") is True
    assert target.citations == ["H_C1", "H_C2"]


# ---------------------------------------------------------------------------
# A10 -- an attached citation that is only a note's target
# ---------------------------------------------------------------------------


def test_a10_a_note_on_an_attached_citation_renders_under_it_and_nowhere_else() -> None:
    graph = document.parse(
        dict(
            citations=[node("c1", gramps_id="C0001")],
            notes=[dict(text="remark", attach_to=["c1"])],
        )
    )
    resolution = document.Resolution(nodes=(_found("c1", "C0001", "citation", TREE_DISPLAY),))

    shown = document.preview(graph, resolution)

    lines = shown.splitlines()
    header = next(i for i, line in enumerate(lines) if line.strip().startswith("C0001"))
    note_at = next(i for i, line in enumerate(lines) if "remark" in line)
    assert note_at > header, shown
    assert "ALSO WRITTEN" not in shown, shown
    assert "on: nothing" not in shown, shown


def test_a10_a_CREATED_citation_attached_to_nothing_still_reaches_ALSO_WRITTEN() -> None:
    """⛔ The pseudo-target's original reason, kept: a created citation is written."""
    graph = document.parse(dict(source=REGISTER, citations=[node("c1", source="s1")]))

    shown = document.preview(graph)

    assert "ALSO WRITTEN" in shown, shown
    assert "on: nothing" in shown, shown


# ---------------------------------------------------------------------------
# A11 -- already cited: refused at resolution, found by the accessor, and
# the writer's commit guard behind both
# ---------------------------------------------------------------------------


def test_a11_i_an_already_cited_pair_is_REFUSED_naming_citation_and_target() -> None:
    resolution = document.Resolution(
        nodes=(_found("p1", "I0001", "person"), _found("c1", "C0001", "citation")),
        already_cited=(("C0001", "I0001"),),
    )

    refusal = resolution.refusal()

    assert refusal == document.already_cited_message((("C0001", "I0001"),))
    assert refusal is not None and "C0001 on I0001" in refusal


def test_a11_i_private_and_missing_still_take_PRECEDENCE() -> None:
    pair = (("C0001", "I0001"),)
    private = document.Resolution(
        nodes=(document.Resolved("p1", "I0001", "person", found=False, private=True),),
        already_cited=pair,
    )
    missing = document.Resolution(
        nodes=(document.Resolved("p1", "I0001", "person", found=False),),
        already_cited=pair,
    )

    assert "private" in (private.refusal() or ""), private.refusal()
    assert "not in the open tree" in (missing.refusal() or ""), missing.refusal()


@pytest.mark.parametrize("holds", [True, False], ids=["already-holds", "does-not"])
def test_a11_ii_the_accessor_finds_a_target_that_ALREADY_holds_the_citation(
    holds: bool,
) -> None:
    person = _GrampsLikeTarget("H_P1", "I0001", cited=("H_C1",) if holds else ())

    resolution = _resolve(person, _ExistingCitation(), MOTIVATING)

    assert resolution.already_cited == ((("C0001", "I0001"),) if holds else ())


def test_a11_iii_the_writer_does_not_commit_when_Gramps_says_already_present() -> None:
    writer = _writer("a_writer_guarding_its_commit")
    held = _GrampsLikeTarget("H_P1", "I0001", cited=("H_C1",))
    tree = _WriterTree(held, _ExistingCitation())

    writer._attach(tree, None, "H_P1", "person", "citation", "H_C1")
    assert tree.commits == [], tree.commits

    absent = _GrampsLikeTarget("H_P1", "I0001")
    tree = _WriterTree(absent, _ExistingCitation())
    writer._attach(tree, None, "H_P1", "person", "citation", "H_C1")
    assert tree.commits == ["commit_person"], tree.commits


def _post_resolve(host: Any, loop: Any, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """POST ``body`` to ``/resolve`` from a worker thread while the loop drains."""
    request = urllib.request.Request(
        f"http://{httpd.LOOPBACK}:{host.port}{httpd.RESOLVE_ROUTE}",
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={"Authorization": f"Bearer {host.token}", "Content-Type": "application/json"},
    )
    outcome: dict[str, Any] = {}

    def call() -> None:
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                outcome["answer"] = (response.status, json.loads(response.read()))
        except urllib.error.HTTPError as refusal:
            outcome["answer"] = (refusal.code, json.loads(refusal.read()))

    thread = threading.Thread(target=call, name="the-resolve-client")
    thread.start()
    while thread.is_alive():
        loop.drain()
        time.sleep(0.005)
    thread.join(timeout=30)
    assert "answer" in outcome, "the request produced no answer"
    return outcome["answer"]


@pytest.mark.parametrize("pairs", [(("C0001", "I0001"),), ()], ids=["one-pair", "none"])
def test_a11_iv_resolve_SERIALIZES_already_cited(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pairs: tuple
) -> None:
    stub = document.Resolution(
        nodes=(_found("p1", "I0001", "person"), _found("c1", "C0001", "citation")),
        already_cited=pairs,
    )
    with running_host(tmp_path, FakeDbState(db=object())) as (host, loop):
        monkeypatch.setattr(accessor, "resolve_nodes", lambda graph: stub)
        status, answer = _post_resolve(host, loop, MOTIVATING)

    assert status == 200, answer
    expected = [dict(citation=c, target=t) for c, t in pairs]
    assert answer["already_cited"] == expected, answer


# ---------------------------------------------------------------------------
# A12 -- an attached citation must reach something, when writing
# ---------------------------------------------------------------------------

UNRELATED_NEW_PERSON = dict(
    people=[node("pnew", given="Invented")],
    citations=[node("c1", gramps_id="C0001")],
)


def test_a12_an_edgeless_attached_citation_is_refused_even_beside_a_created_node() -> None:
    with pytest.raises(document.GraphInvalid) as refused:
        document.parse(UNRELATED_NEW_PERSON)

    assert "'c1'" in str(refused.value), refused.value


def test_a12_it_is_accepted_when_a_NOTE_targets_it() -> None:
    body = dict(UNRELATED_NEW_PERSON, notes=[dict(text="remark", attach_to=["c1"])])

    document.parse(body)


def test_a12_control_a_READ_accepts_both_shapes() -> None:
    """⛔ R4 finding 2: gated on ``writes``. A resolution writes nothing.

    The second body is ``test_every_ATTACHABLE_kind_is_resolved_and_every_other_
    kind_is_REFUSED``'s own body for citations.
    """
    document.parse(UNRELATED_NEW_PERSON, writes=False)
    document.parse(
        dict(people=[node("p0")], citations=[node("x1", gramps_id="X0001")]), writes=False
    )


# ---------------------------------------------------------------------------
# A13 -- the already-cited refusal at PROPOSAL time
# ---------------------------------------------------------------------------


def _tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pairs: list) -> tuple[Any, Path]:
    """``Tools`` on a blessed temporary copy, with the host's ``/resolve`` stubbed.

    ⭐ The harness ``test_document_render_guard.py``'s propose test uses, extended
    by stubbing ``_post`` and ``_host_address`` -- there is no Gramps here.
    """
    if importlib.util.find_spec("mcp") is None:  # pragma: no cover - installed in dev
        pytest.skip(
            "the MCP server is an optional extra and it is not installed, so "
            "propose_document cannot be reached at all -- there is nothing to cover "
            "here. CI's mcp leg installs '.[mcp]'."
        )
    from gramps_live_api import config
    from gramps_live_api.core import proposals
    from gramps_live_api_mcp import server as mcp_server
    from tests.fixtures import trees
    from tests.unit.test_cli import equipped

    environ = dict(equipped(tmp_path))
    environ["XDG_CONFIG_HOME"] = str(tmp_path / "xdg")
    environ["HOME"] = str(tmp_path / "home")
    copy = trees.blessed(tmp_path / "copy")
    environ[config.ENV_COPY] = copy.tree_dir
    tools = mcp_server.Tools(environ, session="attachcitationsession")
    answer = dict(ok=True, missing=[], already_cited=pairs)
    monkeypatch.setattr(tools, "_post", lambda path, payload: answer)
    monkeypatch.setattr(tools, "_host_address", lambda: ("1", "token"))
    documents = Path(proposals.store_directory(copy.tree_dir)) / "documents"
    return tools, documents


def _stored(documents: Path) -> list[Path]:
    return sorted(documents.glob("*.json")) if documents.exists() else []


def test_a13_propose_REFUSES_an_already_cited_pair_and_stores_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tools, documents = _tools(tmp_path, monkeypatch, [dict(citation="C0001", target="I0001")])
    # ⛔ After _tools(), never before: its find_spec guard is what skips without mcp.
    from gramps_live_api_mcp.server import ToolRefusal

    with pytest.raises(ToolRefusal) as refused:
        tools.propose_document(MOTIVATING)

    assert str(refused.value) == document.already_cited_message((("C0001", "I0001"),))
    assert _stored(documents) == [], _stored(documents)


def test_a13_positive_control_the_same_call_with_none_STORES_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """⛔ Shows the empty-directory assertion above can fail."""
    tools, documents = _tools(tmp_path, monkeypatch, [])

    tools.propose_document(MOTIVATING)

    assert len(_stored(documents)) == 1, _stored(documents)
