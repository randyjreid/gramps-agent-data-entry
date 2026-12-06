"""M9: ``resolve_nodes`` on a graph that links files (M3 proposal and re-resolve, M4, M5, M10).

⭐ **The REAL accessor**, over a fake tree and a fake disk injected through
``accessor._media_environment``. The proposal (unbound) and the re-resolve
before the dialog (bound) are the same function, so both points are tested here.

⛔ OQ-4: ``resolve_nodes``' bounded-read claim has ONE stated exception, the media
table walk in ``_media_held``. The ``ast`` walk below fails if any other
``iter_*`` call is reachable from ``resolve_nodes``.

⚠️ Every name, ID and path is invented.
"""

from __future__ import annotations

import ast
import inspect
import json
import textwrap
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from gramps_live_api.host import accessor, document, media
from tests.fixtures.host import FakeDbState, running_host
from tests.fixtures.media import (
    JPEG,
    PDF,
    RESOLVED_BASE,
    FakeDisk,
    FakeMedia,
    Holder,
    MediaTree,
    md5_of,
    nt_base,
    nt_path,
    resolved,
    sha256_of,
)
from tests.unit.test_edit_resolution import _post_resolve

MARKER = "Marker-Folder-7Q"


def world(**tree: Any) -> tuple[MediaTree, FakeDisk]:
    disk = FakeDisk()
    disk.file("Sub", "a.jpg", data=JPEG)
    disk.file("Sub", "b.pdf", data=PDF)
    holders = tree.pop("holders", (Holder("H_C1", "C9001", "citation"),))
    return MediaTree(*holders, mediapath=tree.pop("mediapath", nt_base()), **tree), disk


@pytest.fixture
def install(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    def bind(tree: MediaTree, disk: FakeDisk, refused: Any = None) -> None:
        accessor.bind(FakeDbState(db=tree))
        monkeypatch.setattr(
            accessor, "_media_environment", lambda: (disk.file_system(), "nt", refused)
        )

    yield bind
    accessor.forget()


def entry(**overrides: Any) -> dict[str, Any]:
    one: dict[str, Any] = dict(id="m1", path="Sub/a.jpg", sha256=sha256_of(JPEG), attach_to=["c1"])
    one.update(overrides)
    return one


def graph(*entries: dict[str, Any]) -> dict[str, Any]:
    return dict(citations=[dict(id="c1", gramps_id="C9001")], media=list(entries) or [entry()])


def states(body: dict[str, Any], *, bound: bool = False) -> list[document.MediaState]:
    return list(accessor.resolve_nodes(body, bound=bound).media)


def digest() -> str:
    return media.resolve_base(nt_base(), "nt").digest


# ---------------------------------------------------------------------------
# What a good entry resolves to
# ---------------------------------------------------------------------------


def test_a_good_entry_resolves_with_its_binding_and_the_dialogs_facts(install: Any) -> None:
    tree, disk = world()
    install(tree, disk)
    (state,) = states(graph())
    assert state.problem is None
    assert state.matched == digest()
    assert state.stored == "Sub/a.jpg"
    assert state.base == RESOLVED_BASE
    assert state.full == resolved("Sub", "a.jpg")
    assert (state.size, state.sha256) == (len(JPEG), sha256_of(JPEG))
    assert accessor.resolve_nodes(graph()).refusal() is None


def test_a_full_path_inside_the_base_resolves_to_the_same_stored_path(install: Any) -> None:
    tree, disk = world()
    install(tree, disk)
    (state,) = states(graph(entry(path=disk.path("Sub", "a.jpg"))))
    assert state.problem is None and state.stored == "Sub/a.jpg"


def test_two_files_resolve_in_graph_order_and_the_table_is_walked_once(install: Any) -> None:
    tree, disk = world()
    install(tree, disk)
    found = states(graph(entry(), entry(id="m2", path="Sub/b.pdf", sha256=sha256_of(PDF))))
    assert [(s.local_id, s.problem) for s in found] == [("m1", None), ("m2", None)]
    assert tree.iterations == 1


def test_a_graph_without_media_never_walks_the_media_table(install: Any) -> None:
    tree, disk = world()
    install(tree, disk)
    resolution = accessor.resolve_nodes(dict(citations=[dict(id="c1", gramps_id="C9001")]))
    assert resolution.media == () and tree.iterations == 0 and disk.reads == 0


# ---------------------------------------------------------------------------
# B4 at the tree: an unset or relative base refuses every entry
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("mediapath", "rule"),
    [(None, media.BASE_UNSET), ("", media.BASE_UNSET), ("relative-folder", media.BASE_NOT_FULL)],
)
def test_b4_an_unset_or_relative_base_refuses_every_entry(
    install: Any, mediapath: Any, rule: str
) -> None:
    tree, disk = world(mediapath=mediapath)
    install(tree, disk)
    found = states(graph(entry(), entry(id="m2", path="Sub/b.pdf", sha256=sha256_of(PDF))))
    assert [(s.local_id, s.problem) for s in found] == [("m1", rule), ("m2", rule)]
    assert disk.reads == 0


def test_an_unreadable_configuration_refuses_every_entry(install: Any) -> None:
    tree, disk = world()
    install(tree, disk, refused=accessor.MEDIA_UNREADABLE)
    (state,) = states(graph())
    assert state.problem == media.REFUSED_UNREADABLE


def test_a_refused_folder_refuses_without_reading(install: Any) -> None:
    tree, disk = world()
    install(tree, disk, refused="sub")
    (state,) = states(graph())
    assert state.problem == media.REFUSED_FOLDER and disk.reads == 0


# ---------------------------------------------------------------------------
# M3: the digest, at the proposal and at the re-resolve; the base binding (Y1)
# ---------------------------------------------------------------------------


def test_m3_a_digest_mismatch_at_the_proposal_names_both_digests(install: Any) -> None:
    tree, disk = world()
    install(tree, disk)
    wrong = "ab" * 32
    (state,) = states(graph(entry(sha256=wrong)))
    assert state.problem == (f"the file's SHA-256 is {sha256_of(JPEG)}, the proposal says {wrong}")


def test_m3_a_file_changed_after_proposing_is_refused_at_the_re_resolve(install: Any) -> None:
    tree, disk = world()
    install(tree, disk)
    disk.file("Sub", "a.jpg", data=JPEG + b"changed")
    (state,) = states(graph(entry(matched=digest())), bound=True)
    assert state.problem == (
        f"the file changed after it was proposed (SHA-256 now {sha256_of(JPEG + b'changed')}, "
        f"proposed {sha256_of(JPEG)})"
    )
    message = accessor.resolve_nodes(graph(entry(matched=digest())), bound=True).refusal()
    assert message is not None and message.startswith("media 'm1': the file changed")
    assert message.endswith("Nothing was written.")


def test_m3_a_changed_base_is_refused_at_the_re_resolve(install: Any) -> None:
    tree, disk = world()
    install(tree, disk)
    (state,) = states(graph(entry(matched="00" * 32)), bound=True)
    assert state.problem == media.BASE_CHANGED


def test_m3_an_unchanged_base_and_file_pass_the_re_resolve(install: Any) -> None:
    tree, disk = world()
    install(tree, disk)
    (state,) = states(graph(entry(matched=digest())), bound=True)
    assert state.problem is None


# ---------------------------------------------------------------------------
# M4: the file rules, at the proposal and at the re-resolve
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bound", [False, True])
@pytest.mark.parametrize(
    ("build", "rule"),
    [
        (lambda d: d.nodes.pop(resolved("sub", "a.jpg")), media.MISSING),
        (lambda d: d.folder("Sub", "a.jpg"), media.NOT_A_FILE),
        (lambda d: d.file("Sub", "a.jpg", data=b""), media.EMPTY),
        (lambda d: d.file("Sub", "a.jpg", size=media.MEDIA_MAX_BYTES + 1), media.TOO_BIG),
        (
            lambda d: d.file("Sub", "a.jpg", attributes=media.FILE_ATTRIBUTE_OFFLINE),
            media.CLOUD_ONLY,
        ),
        (lambda d: d.file("Sub", "a.jpg", nlink=2), media.SECOND_NAME),
        (lambda d: d.folder("Sub", reparse_tag=0xA0000003), media.REDIRECTED),
    ],
)
def test_m4_each_file_rule_at_each_resolve(
    install: Any, bound: bool, build: Any, rule: str
) -> None:
    tree, disk = world()
    install(tree, disk)
    build(disk)
    body = graph(entry(matched=digest())) if bound else graph()
    (state,) = states(body, bound=bound)
    assert state.problem == rule


# ---------------------------------------------------------------------------
# M5: duplicates, public named and private generic
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "held",
    [
        lambda: FakeMedia("H_O1", "O9001", path="Sub/a.jpg"),
        lambda: FakeMedia("H_O1", "O9001", path="SUB\\A.JPG"),
        lambda: FakeMedia("H_O1", "O9001", path=nt_path("Sub", "a.jpg")),
        lambda: FakeMedia("H_O1", "O9001", path="Other/x.jpg", checksum=md5_of(JPEG)),
        lambda: FakeMedia("H_O1", "O9001", path="Other/x.jpg", sha256=sha256_of(JPEG)),
    ],
)
def test_m5_a_public_duplicate_is_named(install: Any, held: Any) -> None:
    tree, disk = world(held=(held(),))
    install(tree, disk)
    (state,) = states(graph())
    assert state.problem == f"{media.ALREADY_HELD} as O9001"


@pytest.mark.parametrize(
    "held",
    [
        lambda: FakeMedia("H_O1", "O9007", path="Sub/a.jpg", private=True),
        lambda: FakeMedia("H_O1", "O9007", path="x", checksum=md5_of(JPEG), private=True),
        lambda: FakeMedia("H_O1", "O9007", path="x", sha256=sha256_of(JPEG), sha256_private=True),
    ],
)
def test_m5_a_private_duplicate_is_generic(install: Any, held: Any) -> None:
    tree, disk = world(held=(held(),))
    install(tree, disk)
    (state,) = states(graph())
    assert state.problem == media.ALREADY_HELD
    message = accessor.resolve_nodes(graph()).refusal() or ""
    assert "O9007" not in message


def test_m5_a_public_duplicate_is_named_even_beside_a_private_one(install: Any) -> None:
    tree, disk = world(
        held=(
            FakeMedia("H_O0", "O9007", path="Sub/a.jpg", private=True),
            FakeMedia("H_O1", "O9001", path="x", checksum=md5_of(JPEG)),
        )
    )
    install(tree, disk)
    (state,) = states(graph())
    assert state.problem == f"{media.ALREADY_HELD} as O9001"


def test_m5_an_unrelated_media_is_not_a_duplicate(install: Any) -> None:
    tree, disk = world(held=(FakeMedia("H_O1", "O9001", path="Sub/b.pdf", checksum="00"),))
    install(tree, disk)
    (state,) = states(graph())
    assert state.problem is None


def test_m5_two_spellings_of_one_file_are_one_file(install: Any) -> None:
    """Behind ``parse``, which refuses one digest twice: a graph that reached here
    around it still cannot link one file twice."""
    tree, disk = world()
    install(tree, disk)
    second = entry(id="m2", path=disk.path("SUB", "a.jpg"))
    found = accessor._media_states(tree, document.Graph(media=(entry(), second)), bound=False)
    assert [s.problem for s in found] == [None, media.SAME_FILE]


def test_m5_two_spellings_with_two_digests_are_refused_by_the_digest(install: Any) -> None:
    tree, disk = world()
    install(tree, disk)
    found = states(graph(entry(), entry(id="m2", path=disk.path("SUB", "a.jpg"), sha256="ab" * 32)))
    assert found[1].problem is not None and "the proposal says" in found[1].problem


def test_m5_a_media_table_that_cannot_be_read_refuses(install: Any) -> None:
    tree, disk = world(iterate_fails=True)
    install(tree, disk)
    (state,) = states(graph())
    assert state.problem == media.NOT_CHECKED


# ---------------------------------------------------------------------------
# M10 at the proposal point: no path in a problem, and nothing escapes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("operation", ["lstat", "listdir", "open"])
@pytest.mark.parametrize("error", [FileNotFoundError, PermissionError, IsADirectoryError, OSError])
def test_m10_an_os_error_at_the_proposal_carries_no_path(
    install: Any, operation: str, error: type[OSError]
) -> None:
    tree, disk = world()
    disk.file(MARKER, "a.jpg", data=JPEG)
    install(tree, disk)
    disk.fail[operation] = error(13, "denied", disk.path(MARKER, "a.jpg"))
    resolution = accessor.resolve_nodes(graph(entry(path=MARKER + "/a.jpg")))
    (state,) = resolution.media
    assert state.problem == media.MISSING
    refusal = resolution.refusal() or ""
    assert MARKER not in refusal and "denied" not in refusal


def test_m10_an_environment_that_raises_is_a_fixed_rule(
    install: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    tree, disk = world()
    install(tree, disk)

    def broken() -> Any:
        raise OSError(13, "denied", MARKER)

    monkeypatch.setattr(accessor, "_media_environment", broken)
    (state,) = states(graph())
    assert state.problem == media.NOT_CHECKED


def test_a_closed_tree_refuses_every_entry() -> None:
    accessor.forget()
    resolution = accessor.resolve_nodes(graph())
    assert [s.problem for s in resolution.media] == [media.NOT_CHECKED]


# ---------------------------------------------------------------------------
# The /resolve wire: verdicts and the binding, never a path or the base
# ---------------------------------------------------------------------------


def test_the_resolve_answer_carries_a_verdict_per_entry_and_no_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tree, disk = world()
    disk.file(MARKER, "c.jpg", data=b"invented c")
    monkeypatch.setattr(accessor, "_media_environment", lambda: (disk.file_system(), "nt", None))
    body = graph(
        entry(),
        entry(id="m2", path=MARKER + "/c.jpg", sha256="ab" * 32),
    )
    with running_host(tmp_path, FakeDbState(db=tree)) as (host, loop):
        status, answer = _post_resolve(host, loop, body)
    accessor.forget()
    assert status == 200, answer
    assert answer["media"] == [
        dict(id="m1", matched=digest()),
        dict(
            id="m2",
            problem=f"the file's SHA-256 is {sha256_of(b'invented c')}, the proposal says "
            + "ab" * 32,
        ),
    ]
    wire = json.dumps(answer)
    assert MARKER not in wire and "invented-archive" not in wire.lower()


def test_a_resolve_without_media_answers_exactly_as_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tree, _disk = world()
    with running_host(tmp_path, FakeDbState(db=tree)) as (host, loop):
        status, answer = _post_resolve(
            host, loop, dict(citations=[dict(id="c1", gramps_id="C9001")])
        )
    accessor.forget()
    assert status == 200
    assert set(answer) == {"ok", "nodes", "missing", "already_cited"}


# ---------------------------------------------------------------------------
# OQ-4: the one table walk, checked by the syntax
# ---------------------------------------------------------------------------


def _reachable(start: str) -> set[str]:
    module = ast.parse(textwrap.dedent(inspect.getsource(accessor)))
    functions = {node.name: node for node in module.body if isinstance(node, ast.FunctionDef)}
    seen: set[str] = set()
    todo = [start]
    while todo:
        name = todo.pop()
        if name in seen or name not in functions:
            continue
        seen.add(name)
        for node in ast.walk(functions[name]):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                todo.append(node.func.id)
    return seen


def test_oq4_the_only_table_walk_reachable_from_resolve_nodes_is_the_media_one() -> None:
    module = ast.parse(textwrap.dedent(inspect.getsource(accessor)))
    functions = {node.name: node for node in module.body if isinstance(node, ast.FunctionDef)}
    walks = {
        (name, node.func.attr)
        for name in _reachable("resolve_nodes")
        for node in ast.walk(functions[name])
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr.startswith("iter_")
    }
    assert walks == {("_media_held", "iter_media")}
    assert "_media_held" in _reachable("_media_states")


def test_oq4_the_docstring_states_the_exception() -> None:
    text = accessor.resolve_nodes.__doc__ or ""
    assert "ONE stated exception" in text and "_media_held" in text
    assert "media.MEDIA_MAX_BYTES" in text


# ---------------------------------------------------------------------------
# M9 fix round 1: parse compares the path text exactly, so two spellings of one
# file under nt are refused HERE, by the resolved, flavoured identity.
# ---------------------------------------------------------------------------

BACKSLASH = chr(92)
NT_VARIANTS = {
    "case": "SUB/A.JPG",
    "separator": "Sub" + BACKSLASH + "a.jpg",
    "dotted": "./Sub//a.jpg",
    "full path": nt_path("sub", "A.jpg"),
}


@pytest.mark.parametrize("variant", sorted(NT_VARIANTS))
def test_nt_spelling_variants_are_refused_at_the_proposal_and_re_resolve(
    install: Any, variant: str
) -> None:
    """With the file's own digest the second entry is the same file: ``SAME_FILE``
    (``parse``'s one-sha256 refusal is bypassed to reach this guard). With another
    digest it is refused by that digest. Both at the proposal and the re-resolve."""
    tree, disk = world()
    install(tree, disk)
    other = NT_VARIANTS[variant]
    citations = (dict(id="c1", gramps_id="C9001"),)
    same = (entry(), entry(id="m2", path=other))
    for bound in (False, True):
        shaped = tuple(dict(e, matched=digest()) for e in same) if bound else same
        found = accessor._media_states(
            tree, document.Graph(citations=citations, media=shaped), bound=bound
        )
        assert [s.problem for s in found] == [None, media.SAME_FILE], (variant, bound)

    wrong = "cd" * 32
    unbound = states(graph(entry(), entry(id="m2", path=other, sha256=wrong)))
    assert unbound[0].problem is None
    assert unbound[1].problem == (
        f"the file's SHA-256 is {sha256_of(JPEG)}, the proposal says {wrong}"
    )
    rebound = states(
        graph(
            entry(matched=digest()),
            entry(id="m2", path=other, sha256=wrong, matched=digest()),
        ),
        bound=True,
    )
    assert rebound[1].problem is not None
    assert rebound[1].problem.startswith("the file changed after it was proposed")


def test_posix_names_differing_in_case_each_resolve_to_their_own_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Codex r1 [P2]'s input end to end: two posix files ``A.jpg`` and ``a.jpg``."""
    disk = FakeDisk("posix")
    disk.file("A.jpg", data=b"invented upper")
    disk.file("a.jpg", data=b"invented lower")
    tree = MediaTree(Holder("H_C1", "C9001", "citation"), mediapath=disk.root)
    accessor.bind(FakeDbState(db=tree))
    monkeypatch.setattr(accessor, "_media_environment", lambda: (disk.file_system(), "posix", None))
    try:
        found = states(
            graph(
                entry(path="A.jpg", sha256=sha256_of(b"invented upper")),
                entry(id="m2", path="a.jpg", sha256=sha256_of(b"invented lower")),
            )
        )
    finally:
        accessor.forget()
    assert [(s.problem, s.stored) for s in found] == [(None, "A.jpg"), (None, "a.jpg")]


def test_posix_scan_colon_name_resolves_to_its_file(monkeypatch: pytest.MonkeyPatch) -> None:
    """M9 fix round 3, Y2: under posix ``scan:01.jpg`` is a file name, not a web
    address (Gramps 6.0.8 treats only http:// and https:// as addresses)."""
    disk = FakeDisk("posix")
    disk.file("scan:01.jpg", data=b"invented scan")
    tree = MediaTree(Holder("H_C1", "C9001", "citation"), mediapath=disk.root)
    accessor.bind(FakeDbState(db=tree))
    monkeypatch.setattr(accessor, "_media_environment", lambda: (disk.file_system(), "posix", None))
    try:
        found = states(graph(entry(path="scan:01.jpg", sha256=sha256_of(b"invented scan"))))
    finally:
        accessor.forget()
    assert [(s.problem, s.stored) for s in found] == [(None, "scan:01.jpg")]


@pytest.mark.parametrize("refused", ["Living" + chr(92), "Private/Living", ".", "Other; Living."])
def test_y3_a_bad_refused_entry_refuses_every_entry_at_the_proposal(
    install: Any, refused: str
) -> None:
    """M9 fix round 3, Y3: an entry that is not one folder name refuses every
    media entry, before any disk read."""
    tree, disk = world()
    install(tree, disk, refused=refused)
    found = states(graph(entry(), entry(id="m2", path="Sub/b.pdf", sha256=sha256_of(PDF))))
    assert [s.problem for s in found] == [media.REFUSED_NOT_A_NAME] * 2
    assert disk.reads == 0
