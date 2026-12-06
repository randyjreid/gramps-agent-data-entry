"""M9 M6, and M3, M4 and M10 at the writer: the REAL writer over fake Gramps and a fake disk.

⭐ **Undo lives HERE and in ``docs/restoring.md``, never in shipped code.**
``undo`` below is Gramps' own Media-view delete (``remove_object_from_handle``,
measured in step 0): every referrer loses its reference, then the media object
is removed. The file on disk is never touched.

⛔ The writer re-reads every file before the transaction (plan Q1, point 3); a
refusal there creates nothing, which ``mutations`` checks call by call.

⚠️ Every name, ID and path is invented.
"""

from __future__ import annotations

import sys
from types import ModuleType
from typing import Any

import pytest

from gramps_live_api.host import document, media
from tests.fixtures.edits import DbState, Log, writer_module
from tests.fixtures.media import (
    JPEG,
    PDF,
    FakeDisk,
    FakeMedia,
    FakeMediaRef,
    Holder,
    MediaTree,
    install_media_gramps,
    md5_of,
    nt_base,
    nt_path,
    resolved,
    sha256_of,
)

WRITER = writer_module("a_writer_for_media")
MARKER = "Marker-Folder-7Q"


def digest() -> str:
    return media.resolve_base(nt_base(), "nt").digest


def entry(**overrides: Any) -> dict[str, Any]:
    one: dict[str, Any] = dict(
        id="m1", path="Sub/a.jpg", sha256=sha256_of(JPEG), attach_to=["c1"], matched=digest()
    )
    one.update(overrides)
    return {key: value for key, value in one.items() if value is not None}


def pdf(**overrides: Any) -> dict[str, Any]:
    return entry(id="m2", path="Sub/b.pdf", sha256=sha256_of(PDF), **overrides)


def graph(*entries: dict[str, Any], **groups: Any) -> dict[str, Any]:
    body: dict[str, Any] = dict(
        citations=[dict(id="c1", gramps_id="C9001")], media=list(entries) or [entry()]
    )
    body.update(groups)
    return body


def world(log: Log, **tree: Any) -> tuple[MediaTree, FakeDisk]:
    disk = FakeDisk()
    disk.file("Sub", "a.jpg", data=JPEG)
    disk.file("Sub", "b.pdf", data=PDF)
    holders = (
        Holder("H_C1", "C9001", "citation", log=log),
        Holder("H_E1", "E9001", "event", log=log),
        Holder("H_P1", "I9001", "person", log=log),
    )
    return MediaTree(*holders, mediapath=nt_base(), log=log, **tree), disk


def write(
    monkeypatch: pytest.MonkeyPatch,
    log: Log,
    tree: MediaTree,
    disk: FakeDisk,
    body: dict[str, Any],
    *,
    refused: Any = None,
    validated: bool = True,
) -> dict[str, Any]:
    install_media_gramps(monkeypatch, log)
    monkeypatch.setattr(WRITER, "_media_files", disk.writer_files)
    monkeypatch.setattr(WRITER, "_media_flavour", lambda: "nt")
    stored = document.parse(body, bound=True).as_dict() if validated else body
    log.calls.clear()
    return dict(WRITER.write(DbState(tree), stored, media_refused=refused))


def mutations(log: Log) -> list[tuple[str, str]]:
    return [(owner, method) for owner, method, _ in log.calls]


def stale(
    monkeypatch: pytest.MonkeyPatch,
    log: Log,
    tree: MediaTree,
    disk: FakeDisk,
    body: dict[str, Any],
    **kwargs: Any,
) -> str:
    with pytest.raises(WRITER.StaleMedia) as caught:
        write(monkeypatch, log, tree, disk, body, **kwargs)
    assert mutations(log) == [], "a refusal before the transaction must create nothing"
    return str(caught.value)


def undo(tree: MediaTree, result: dict[str, Any]) -> None:
    """``docs/restoring.md``: delete each created media in Gramps' Media view."""
    for gramps_id in result["created"]["media"]:
        held = tree.get_media_from_gramps_id(gramps_id)
        for _kind, handle in tree.find_backlink_handles(held.handle):
            holder = tree.holders[handle]
            holder.media_list[:] = [ref for ref in holder.media_list if ref.ref != held.handle]
        del tree.media[held.handle]


def references(tree: MediaTree) -> dict[str, list[str]]:
    return {
        holder.gramps_id: [tree.media[ref.ref].gramps_id for ref in holder.media_list]
        for holder in tree.holders.values()
    }


# ---------------------------------------------------------------------------
# M6: what is written
# ---------------------------------------------------------------------------


def test_m6_two_files_on_one_citation_and_one_on_an_event(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree, disk = world(log)
    body = graph(entry(), pdf(attach_to=["c1", "e1"]), events=[dict(id="e1", gramps_id="E9001")])
    result = write(monkeypatch, log, tree, disk, body)

    assert result["created"]["media"] == ["O0900", "O0901"]
    first, second = (tree.get_media_from_gramps_id(i) for i in ("O0900", "O0901"))
    assert (first.path, first.mime, first.desc) == ("Sub/a.jpg", "image/jpeg", "a.jpg")
    assert (second.path, second.mime, second.desc) == ("Sub/b.pdf", "application/pdf", "b.pdf")
    assert first.checksum == md5_of(JPEG) and second.checksum == md5_of(PDF)
    assert [(str(a.get_type()), a.get_value()) for a in first.attribute_list] == [
        (media.SHA256_ATTRIBUTE, sha256_of(JPEG))
    ]
    assert references(tree) == {"C9001": ["O0900", "O0901"], "E9001": ["O0901"], "I9001": []}
    assert all(ref.rect is None for h in tree.holders.values() for ref in h.media_list)


def test_m6_one_commit_per_target_after_every_media_is_created(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree, disk = world(log)
    body = graph(entry(), pdf(attach_to=["c1", "e1"]), events=[dict(id="e1", gramps_id="E9001")])
    write(monkeypatch, log, tree, disk, body)
    tree_calls = [method for owner, method in mutations(log) if owner == "tree"]
    assert tree_calls == ["add_media", "add_media", "commit_citation", "commit_event"]
    refs = [(owner, method) for owner, method in mutations(log) if method == "add_media_reference"]
    assert refs == [("citation", "add_media_reference")] * 2 + [("event", "add_media_reference")]


def test_m6_a_target_named_twice_is_linked_once(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree, disk = world(log)
    write(monkeypatch, log, tree, disk, graph(entry(attach_to=["c1", "c1"])))
    assert references(tree)["C9001"] == ["O0900"]


def test_m6_the_description_and_a_person_target(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree, disk = world(log)
    body = graph(
        entry(description="Manifest, oath page", attach_to=["c1", "p1"]),
        people=[dict(id="p1", gramps_id="I9001")],
    )
    write(monkeypatch, log, tree, disk, body)
    assert tree.get_media_from_gramps_id("O0900").desc == "Manifest, oath page"
    assert references(tree)["I9001"] == ["O0900"]


def test_m6_the_existing_references_stay_first(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree, disk = world(log, held=(FakeMedia("H_O1", "O9001", path="Other/x.jpg"),))
    tree.holders["H_C1"].media_list.append(FakeMediaRef("H_O1"))
    write(monkeypatch, log, tree, disk, graph())
    assert references(tree)["C9001"] == ["O9001", "O0901"]


def test_m6_a_failed_link_raises_rather_than_being_swallowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """NC4's target: ``_attach`` swallows a failure; the media helper may not."""
    log = Log()
    tree, disk = world(log)

    def broken(ref: Any) -> None:
        raise RuntimeError("the reference could not be added")

    monkeypatch.setattr(tree.holders["H_C1"], "add_media_reference", broken)
    with pytest.raises(RuntimeError):
        write(monkeypatch, log, tree, disk, graph())


def test_m6_the_undo_restores_every_holder_and_leaves_the_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree, disk = world(log)
    before = references(tree)
    files_before = {key: dict(node) for key, node in disk.nodes.items()}
    body = graph(entry(), pdf(attach_to=["c1", "e1"]), events=[dict(id="e1", gramps_id="E9001")])
    result = write(monkeypatch, log, tree, disk, body)
    undo(tree, result)
    assert references(tree) == before and tree.media == {}
    assert disk.nodes == files_before


def test_m6_a_date_is_stored_in_gramps_form(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree, disk = world(log)

    class Parsed:
        MOD_TEXTONLY = 6

        def __init__(self, text: str) -> None:
            self.text = text

        def is_empty(self) -> bool:
            return False

        def get_modifier(self) -> int:
            return self.MOD_TEXTONLY if "?" in self.text else 0

        def __str__(self) -> str:
            return "1901-03-02"

    handler = ModuleType("gramps.gen.datehandler")
    handler.parser = type("P", (), {"parse": staticmethod(Parsed)})  # type: ignore[attr-defined]
    install_media_gramps(monkeypatch, log)
    monkeypatch.setitem(sys.modules, "gramps.gen.datehandler", handler)

    def write_dated(text: str) -> dict[str, Any]:
        monkeypatch.setattr(WRITER, "_media_files", disk.writer_files)
        monkeypatch.setattr(WRITER, "_media_flavour", lambda: "nt")
        stored = document.parse(graph(entry(date=text)), bound=True).as_dict()
        return dict(WRITER.write(DbState(tree), stored, media_refused=None))

    write_dated("2 Mar 1901")
    assert str(tree.get_media_from_gramps_id("O0900").date) == "1901-03-02"
    tree.media.clear()
    tree.holders["H_C1"].media_list.clear()
    with pytest.raises(WRITER.StaleMedia) as caught:
        write_dated("about Lent?")
    assert "cannot read the date" in str(caught.value)


# ---------------------------------------------------------------------------
# M3 at the writer: the digest and the base (Y1)
# ---------------------------------------------------------------------------


def test_m3_a_file_changed_after_the_dialog_is_refused_by_the_writer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree, disk = world(log)
    disk.file("Sub", "a.jpg", data=JPEG + b"changed")
    message = stale(monkeypatch, log, tree, disk, graph())
    assert message == (
        f"media 'm1': the file changed after it was proposed (SHA-256 now "
        f"{sha256_of(JPEG + b'changed')}, proposed {sha256_of(JPEG)}). Nothing was written."
    )


def test_m3_a_changed_base_is_refused_by_the_writer(monkeypatch: pytest.MonkeyPatch) -> None:
    """NC12's target."""
    log = Log()
    tree, disk = world(log)
    tree.mediapath = nt_base() + "\\Sub"
    message = stale(monkeypatch, log, tree, disk, graph())
    assert message == f"media 'm1': {media.BASE_CHANGED}. Nothing was written."


def test_m3_a_base_unset_after_proposing_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree, disk = world(log)
    tree.mediapath = None
    assert media.BASE_UNSET in stale(monkeypatch, log, tree, disk, graph())


def test_a_graph_written_without_its_binding_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree, disk = world(log)
    body = graph(entry(matched=None))
    message = stale(monkeypatch, log, tree, disk, body, validated=False)
    assert media.BASE_CHANGED in message


# ---------------------------------------------------------------------------
# M4, B2, B6, OQ-6 at the writer
# ---------------------------------------------------------------------------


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
def test_m4_b2_b6_each_rule_refuses_at_the_writer(
    monkeypatch: pytest.MonkeyPatch, build: Any, rule: str
) -> None:
    """B2's writer case is NC8's target; B6's is NC9's."""
    log = Log()
    tree, disk = world(log)
    build(disk)
    assert stale(monkeypatch, log, tree, disk, graph()) == (
        f"media 'm1': {rule}. Nothing was written."
    )


def test_a_refused_folder_refuses_at_the_writer(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree, disk = world(log)
    message = stale(monkeypatch, log, tree, disk, graph(), refused="SUB")
    assert media.REFUSED_FOLDER in message


def test_a_writer_not_told_the_refused_list_refuses(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree, disk = world(log)
    install_media_gramps(monkeypatch, log)
    monkeypatch.setattr(WRITER, "_media_files", disk.writer_files)
    stored = document.parse(graph(), bound=True).as_dict()
    log.calls.clear()
    with pytest.raises(WRITER.StaleMedia) as caught:
        WRITER.write(DbState(tree), stored)
    assert media.REFUSED_UNREADABLE in str(caught.value) and mutations(log) == []


# ---------------------------------------------------------------------------
# M5 at the writer
# ---------------------------------------------------------------------------


def test_m5_a_public_duplicate_is_named_by_the_writer(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree, disk = world(log, held=(FakeMedia("H_O1", "O9001", path="Sub/a.jpg"),))
    message = stale(monkeypatch, log, tree, disk, graph())
    assert message == f"media 'm1': {media.ALREADY_HELD} as O9001. Nothing was written."


def test_m5_a_private_duplicate_is_generic_at_the_writer(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    held = FakeMedia("H_O1", "O9007", path="x", checksum=md5_of(JPEG), private=True)
    tree, disk = world(log, held=(held,))
    message = stale(monkeypatch, log, tree, disk, graph())
    assert message == f"media 'm1': {media.ALREADY_HELD}. Nothing was written."
    assert "O9007" not in message


_BACKSLASH = chr(92)


@pytest.mark.parametrize(
    "other",
    [
        "SUB/A.JPG",
        "Sub" + _BACKSLASH + "a.jpg",
        "./Sub//a.jpg",
        nt_path("sub", "A.jpg"),
    ],
    ids=["case", "separator", "dotted", "full path"],
)
def test_nt_spelling_variants_are_refused_by_the_writer(
    monkeypatch: pytest.MonkeyPatch, other: str
) -> None:
    """M9 fix round 1: ``parse`` no longer folds spellings, so the writer's own
    identity check is a line that matters. Same digest: one file twice; another
    digest: that digest."""
    log = Log()
    tree, disk = world(log)
    same = graph(entry(), entry(id="m2", path=other))
    assert stale(monkeypatch, log, tree, disk, same, validated=False) == (
        f"media 'm2': {media.SAME_FILE}. Nothing was written."
    )
    wrong = "cd" * 32
    changed = graph(entry(), entry(id="m2", path=other, sha256=wrong))
    assert stale(monkeypatch, log, tree, disk, changed) == (
        f"media 'm2': the file changed after it was proposed (SHA-256 now "
        f"{sha256_of(JPEG)}, proposed {wrong}). Nothing was written."
    )


def test_two_entries_naming_one_file_are_refused_by_the_writer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = Log()
    tree, disk = world(log)
    body = graph(entry(), entry(id="m2", path=disk.path("Sub", "a.jpg")))
    assert media.SAME_FILE in stale(monkeypatch, log, tree, disk, body, validated=False)


# ---------------------------------------------------------------------------
# M10 at the writer
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("operation", ["lstat", "listdir", "open"])
@pytest.mark.parametrize("error", [FileNotFoundError, PermissionError, IsADirectoryError, OSError])
def test_m10_an_os_error_at_the_writer_carries_no_path(
    monkeypatch: pytest.MonkeyPatch, operation: str, error: type[OSError]
) -> None:
    log = Log()
    tree, disk = world(log)
    disk.file(MARKER, "a.jpg", data=JPEG)
    disk.fail[operation] = error(13, "denied", disk.path(MARKER, "a.jpg"))
    message = stale(monkeypatch, log, tree, disk, graph(entry(path=MARKER + "/a.jpg")))
    assert message == f"media 'm1': {media.MISSING}. Nothing was written."
    assert MARKER not in message


def test_m10_a_mediapath_read_that_raises_is_a_fixed_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    log = Log()
    tree, disk = world(log)

    def broken() -> str:
        raise OSError(13, "denied", MARKER)

    monkeypatch.setattr(tree, "get_mediapath", broken)
    message = stale(monkeypatch, log, tree, disk, graph())
    assert message == f"media 'm1': {media.NOT_CHECKED}. Nothing was written."


# ---------------------------------------------------------------------------
# M9 fix round 3
# ---------------------------------------------------------------------------


def test_m5_a_public_media_matched_only_by_a_private_attribute_is_generic_at_the_writer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Y1: the package's rule. A match through a PRIVATE SHA-256 attribute names
    nothing, even on a public media object."""
    log = Log()
    held = FakeMedia("H_O1", "O9007", path="x", sha256=sha256_of(JPEG), sha256_private=True)
    tree, disk = world(log, held=(held,))
    message = stale(monkeypatch, log, tree, disk, graph())
    assert message == f"media 'm1': {media.ALREADY_HELD}. Nothing was written."
    assert "O9007" not in message


def test_m5_an_unreadable_media_record_refuses_at_the_writer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Y1: fails closed. A record whose attributes cannot be read refuses the
    write as could not be checked, rather than being skipped."""

    class Unreadable(FakeMedia):
        def get_attribute_list(self) -> list[Any]:
            raise RuntimeError("this media object cannot be read")

    log = Log()
    tree, disk = world(log, held=(Unreadable("H_O1", "O9007", path="x"),))
    message = stale(monkeypatch, log, tree, disk, graph())
    assert message == f"media 'm1': {media.NOT_CHECKED}. Nothing was written."


@pytest.mark.parametrize("refused", ["Living" + chr(92), "Private/Living", ".."])
def test_y3_a_bad_refused_entry_refuses_at_the_writer(
    monkeypatch: pytest.MonkeyPatch, refused: str
) -> None:
    log = Log()
    tree, disk = world(log)
    message = stale(monkeypatch, log, tree, disk, graph(), refused=refused)
    assert message == f"media 'm1': {media.REFUSED_NOT_A_NAME}. Nothing was written."
