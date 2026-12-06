"""Fakes for M9 (link a file already on disk): a disk, a tree that holds media, and
Gramps' media classes.

⭐ **Shaped like Gramps 6.0.8, as M9's step 0 measured it in Gramps' own
interpreter** (probe commit, throwaway tree):

* ``Media.set_path`` normalises a RELATIVE path with ``os.path.normpath``, which
  in Gramps' MINGW interpreter writes ``/`` (``Sub\\\\a.jpg`` is stored
  ``Sub/a.jpg``); a drive-letter path reads as a URL scheme to ``urlparse`` and
  is stored unchanged;
* ``add_media_reference`` APPENDS, with no deduplication; ``MediaRef.rect`` is
  ``None``;
* ``find_backlink_handles`` names every holder of a reference, a PRIVATE
  ``MediaRef`` included;
* ``AttributeType("SHA-256")`` is a custom type whose ``str`` is ``SHA-256``.

⛔ **Every MUTATING call is logged**, so a write test can assert exactly which
calls a write makes. Reads are not logged.

⚠️ Every name, ID and path is invented. Absolute paths are ASSEMBLED by
``tests.fixtures.synthetic``, never written as literals, because ``pii_guard``
scans committed content.
"""

from __future__ import annotations

import io
import re
import stat
import sys
from types import ModuleType
from typing import Any

import pytest

from gramps_live_api.host import media
from tests.fixtures.edits import QUIET, Log, install_fake_gramps
from tests.fixtures.synthetic import posix_path, windows_path

BASE_PARTS = ("Invented-Archive", "Evidence")
"""The tree's media base path below the drive (nt) or the root (posix)."""


def nt_base() -> str:
    return windows_path(*BASE_PARTS, drive="Q")


def nt_path(*below: str) -> str:
    """A full nt path below the base, assembled."""
    return windows_path(*BASE_PARTS, *below, drive="Q")


RESOLVED_BASE = "q" + ":" + "/" + "/".join(part.lower() for part in BASE_PARTS)
"""The base as Gramps resolves it (lower case, ``/``), assembled rather than written."""


def resolved(*below: str) -> str:
    """A path below the resolved base, as the dialog shows it."""
    return "/".join([RESOLVED_BASE, *below])


def posix_base() -> str:
    return posix_path(*BASE_PARTS)


JPEG = b"\xff\xd8\xff\xe0invented jpeg bytes\xff\xd9"
PDF = b"%PDF-1.4\ninvented pdf bytes\n%%EOF\n"


def sha256_of(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()


def md5_of(data: bytes) -> str:
    import hashlib

    return hashlib.md5(data).hexdigest()  # noqa: S324 -- Gramps' checksum


# ---------------------------------------------------------------------------
# The disk
# ---------------------------------------------------------------------------


class FakeStat:
    """An ``os.stat_result`` with the fields the media rules read."""

    def __init__(
        self,
        mode: int,
        *,
        nlink: int = 1,
        size: int = 0,
        reparse_tag: int = 0,
        file_attributes: int = 0,
    ) -> None:
        self.st_mode = mode
        self.st_nlink = nlink
        self.st_size = size
        self.st_reparse_tag = reparse_tag
        self.st_file_attributes = file_attributes


JUNCTION = 0xA0000003
SYMLINK = 0xA000000C
CLOUD_TAG = 0x9000001A
"""A cloud-files reparse tag: NOT a name surrogate, so not refused as a junction."""

NO_ANSWER = object()
"""``FakeDisk(hard_links=NO_ANSWER)``: the drive is asked and answers ``None``."""


class FakeDisk:
    """Folders and files keyed by path; ``lstat``, ``listdir`` and ``open`` read them.

    ⭐ An ALIAS (a short ``8.3`` name, a trailing dot) answers ``lstat`` like
    Windows does, but ``listdir`` of its folder lists only the real name.
    ``fail`` maps an operation to an exception it raises, carrying the path
    in its text the way an ``OSError`` does (M10).

    ``hard_links`` is what the drive answers when asked whether it can hold hard
    links (#364): ``None`` (the default) gives no way to ask at all, the shape
    every disk had before; ``True``, ``False`` or ``NO_ANSWER`` is answered, and
    every path asked is recorded in ``asked``.
    """

    def __init__(self, flavour: str = "nt", *, hard_links: Any = None) -> None:
        self.flavour = flavour
        self.nodes: dict[str, dict[str, Any]] = {}
        self.aliases: dict[str, str] = {}
        self.fail: dict[str, BaseException] = {}
        self.reads = 0
        self.hard_links = hard_links
        self.asked: list[str] = []
        base = nt_base() if flavour == "nt" else posix_base()
        self.root = base
        root_parts = self._split(base)
        for depth in range(1, len(root_parts) + 1):
            self._put(root_parts[:depth], kind="dir")

    # -- keys ----------------------------------------------------------------

    def _split(self, path: str) -> list[str]:
        separators = "\\/" if self.flavour == "nt" else "/"
        parts = [path]
        for separator in separators:
            parts = [piece for part in parts for piece in part.split(separator)]
        return [part for part in parts if part]

    def _key(self, parts: list[str] | tuple[str, ...]) -> str:
        joined = "/".join(parts)
        return joined.lower() if self.flavour == "nt" else joined

    def _put(self, parts: list[str] | tuple[str, ...], **node: Any) -> None:
        self.nodes[self._key(parts)] = {"name": parts[-1], "parent": self._key(parts[:-1]), **node}

    def path(self, *below: str) -> str:
        """An OS path below the base, in this flavour's separator."""
        separator = "\\" if self.flavour == "nt" else "/"
        return separator.join([self.root, *below])

    # -- building ------------------------------------------------------------

    def folder(self, *below: str, reparse_tag: int = 0, symlink: bool = False) -> None:
        parts = [*self._split(self.root), *below]
        for depth in range(len(self._split(self.root)) + 1, len(parts)):
            if self._key(parts[:depth]) not in self.nodes:
                self._put(parts[:depth], kind="dir")
        self._put(parts, kind="dir", reparse_tag=reparse_tag, symlink=symlink)

    def file(
        self,
        *below: str,
        data: bytes = JPEG,
        nlink: int = 1,
        attributes: int = 0,
        reparse_tag: int = 0,
        symlink: bool = False,
        size: int | None = None,
    ) -> None:
        if len(below) > 1:
            parts = [*self._split(self.root), *below[:-1]]
            for depth in range(len(self._split(self.root)) + 1, len(parts) + 1):
                if self._key(parts[:depth]) not in self.nodes:
                    self._put(parts[:depth], kind="dir")
        self._put(
            [*self._split(self.root), *below],
            kind="file",
            data=data,
            nlink=nlink,
            attributes=attributes,
            reparse_tag=reparse_tag,
            symlink=symlink,
            size=len(data) if size is None else size,
        )

    def alias(self, alias: tuple[str, ...], real: tuple[str, ...]) -> None:
        """``alias`` (below the base) reaches the node ``real`` does."""
        root = self._split(self.root)
        self.aliases[self._key([*root, *alias])] = self._key([*root, *real])

    # -- the calls -----------------------------------------------------------

    def _node(self, path: str) -> dict[str, Any]:
        key = self._key(self._split(path))
        for alias, real in self.aliases.items():
            if key == alias or key.startswith(alias + "/"):
                key = real + key[len(alias) :]
        node = self.nodes.get(key)
        if node is None:
            raise FileNotFoundError(2, "No such file or directory", path)
        return node

    def lstat(self, path: str) -> FakeStat:
        if "lstat" in self.fail:
            raise self.fail["lstat"]
        node = self._node(path)
        if node["kind"] == "dir":
            mode = stat.S_IFLNK if node.get("symlink") else stat.S_IFDIR
            return FakeStat(mode | 0o755, reparse_tag=node.get("reparse_tag", 0))
        mode = stat.S_IFLNK if node.get("symlink") else stat.S_IFREG
        return FakeStat(
            mode | 0o644,
            nlink=node["nlink"],
            size=node["size"],
            reparse_tag=node.get("reparse_tag", 0),
            file_attributes=node.get("attributes", 0),
        )

    def listdir(self, path: str) -> list[str]:
        if "listdir" in self.fail:
            raise self.fail["listdir"]
        node_key = self._key(self._split(path))
        if node_key not in self.nodes and node_key != "":
            raise FileNotFoundError(2, "No such file or directory", path)
        return [node["name"] for node in self.nodes.values() if node["parent"] == node_key]

    def open(self, path: str) -> io.BytesIO:
        if "open" in self.fail:
            raise self.fail["open"]
        self.reads += 1
        return io.BytesIO(self._node(path)["data"])

    def volume_has_hard_links(self, path: str) -> bool | None:
        self.asked.append(path)
        return None if self.hard_links is NO_ANSWER else bool(self.hard_links)

    def file_system(self) -> media.FileSystem:
        if self.hard_links is None:
            return media.FileSystem(lstat=self.lstat, listdir=self.listdir, open=self.open)
        return media.FileSystem(
            lstat=self.lstat,
            listdir=self.listdir,
            open=self.open,
            hard_links=self.volume_has_hard_links,
        )

    def writer_files(self) -> tuple[Any, ...]:
        if self.hard_links is None:
            return (self.lstat, self.listdir, self.open)
        return (self.lstat, self.listdir, self.open, self.volume_has_hard_links)


# ---------------------------------------------------------------------------
# The tree
# ---------------------------------------------------------------------------


class FakeMediaRef:
    def __init__(self, ref: str = "", *, private: bool = False, log: Log = QUIET) -> None:
        self.ref = ref
        self.private = private
        self.rect = None
        self._log = log

    def set_reference_handle(self, handle: str) -> None:
        self._log("mediaref", "set_reference_handle", handle)
        self.ref = handle

    def get_reference_handle(self) -> str:
        return self.ref

    def get_rectangle(self) -> Any:
        return self.rect

    def get_privacy(self) -> bool:
        return self.private


class FakeAttributeType:
    """``AttributeType(str)``: an unknown string is a custom type printed as itself."""

    def __init__(self, value: Any = None) -> None:
        self.string = str(value)

    def is_custom(self) -> bool:
        return True

    def __str__(self) -> str:
        return self.string


class FakeAttribute:
    def __init__(
        self, kind: str = "", value: str = "", *, private: bool = False, log: Log = QUIET
    ) -> None:
        self.kind: Any = FakeAttributeType(kind) if kind else None
        self.value = value
        self.private = private
        self._log = log

    def set_type(self, kind: Any) -> None:
        self._log("attribute", "set_type", str(kind))
        self.kind = kind

    def get_type(self) -> Any:
        return self.kind

    def set_value(self, value: str) -> None:
        self._log("attribute", "set_value", value)
        self.value = value

    def get_value(self) -> str:
        return self.value

    def get_privacy(self) -> bool:
        return self.private


class FakeMediaDate:
    def __init__(self, text: str = "") -> None:
        self.text = text

    def is_empty(self) -> bool:
        return not self.text

    def __str__(self) -> str:
        return self.text


class FakeMedia:
    """A Gramps ``Media`` object, ``set_path`` normalising as step 0 measured."""

    def __init__(
        self,
        handle: str = "",
        gramps_id: str = "",
        *,
        path: str = "",
        checksum: str = "",
        description: str = "",
        mime: str = "",
        sha256: str | None = None,
        sha256_private: bool = False,
        private: bool = False,
        log: Log = QUIET,
    ) -> None:
        self.handle = handle
        self.gramps_id = gramps_id
        self.path = path
        self.checksum = checksum
        self.desc = description
        self.mime = mime
        self.private = private
        self.date: Any = FakeMediaDate()
        self.attribute_list: list[FakeAttribute] = []
        if sha256 is not None:
            self.attribute_list.append(
                FakeAttribute(media.SHA256_ATTRIBUTE, sha256, private=sha256_private)
            )
        self._log = log

    def set_path(self, path: str) -> None:
        self._log("media", "set_path", path)
        if re.match(r"[A-Za-z][A-Za-z0-9+.-]*:", path):
            self.path = path
            return
        parts = [part for part in re.split(r"[\\/]", path) if part not in ("", ".")]
        self.path = "/".join(parts)

    def get_path(self) -> str:
        return self.path

    def set_mime_type(self, mime: str) -> None:
        self._log("media", "set_mime_type", mime)
        self.mime = mime

    def get_mime_type(self) -> str:
        return self.mime

    def set_description(self, text: str) -> None:
        self._log("media", "set_description", text)
        self.desc = text

    def get_description(self) -> str:
        return self.desc

    def set_checksum(self, value: str) -> None:
        self._log("media", "set_checksum", value)
        self.checksum = value

    def get_checksum(self) -> str:
        return self.checksum

    def add_attribute(self, attribute: FakeAttribute) -> None:
        self._log("media", "add_attribute", str(attribute.get_type()))
        self.attribute_list.append(attribute)

    def get_attribute_list(self) -> list[FakeAttribute]:
        return self.attribute_list

    def set_date_object(self, date: Any) -> None:
        self._log("media", "set_date_object", str(date))
        self.date = date

    def get_date_object(self) -> Any:
        return self.date

    def get_handle(self) -> str:
        return self.handle

    def get_gramps_id(self) -> str:
        return self.gramps_id

    def get_privacy(self) -> bool:
        return self.private


class Holder:
    """A citation, event or person that can hold media references."""

    def __init__(
        self,
        handle: str,
        gramps_id: str,
        kind: str,
        *,
        refs: tuple[FakeMediaRef, ...] = (),
        private: bool = False,
        display: str = "",
        log: Log = QUIET,
    ) -> None:
        self.handle = handle
        self.gramps_id = gramps_id
        self.kind = kind
        self.media_list = list(refs)
        self.private = private
        self.display = display or f"Invented {kind} {gramps_id}"
        self._log = log

    def get_media_list(self) -> list[FakeMediaRef]:
        return self.media_list

    def add_media_reference(self, ref: FakeMediaRef) -> None:
        self._log(self.kind, "add_media_reference", ref.ref)
        self.media_list.append(ref)

    def get_handle(self) -> str:
        return self.handle

    def get_gramps_id(self) -> str:
        return self.gramps_id

    def get_privacy(self) -> bool:
        return self.private

    # The few reads ``_display_of`` makes; anything else it asks raises, and the
    # accessor shows "(could not read its name)".
    def get_page(self) -> str:
        return self.display

    def get_reference_handle(self) -> str:
        return ""

    def get_date_object(self) -> FakeMediaDate:
        return FakeMediaDate()

    def get(self) -> str:
        return self.display


class MediaTree:
    """A tree of citations, events, people, notes and media; every mutation logged."""

    def __init__(
        self,
        *holders: Holder,
        held: tuple[FakeMedia, ...] = (),
        mediapath: str | None = None,
        log: Log = QUIET,
        iterate_fails: bool = False,
    ) -> None:
        self.holders = {holder.handle: holder for holder in holders}
        self.media = {one.handle: one for one in held}
        self.mediapath = mediapath
        self.log = log
        self.iterate_fails = iterate_fails
        self.iterations = 0

    def get_mediapath(self) -> str | None:
        return self.mediapath

    def iter_media(self) -> Any:
        self.iterations += 1
        if self.iterate_fails:
            raise RuntimeError("the media table could not be read")
        return iter(list(self.media.values()))

    def _by_id(self, kind: str, gramps_id: str) -> Any:
        return next(
            (h for h in self.holders.values() if h.kind == kind and h.gramps_id == gramps_id),
            None,
        )

    def _by_handle(self, kind: str, handle: str) -> Any:
        holder = self.holders.get(handle)
        return holder if holder is not None and holder.kind == kind else None

    def get_citation_from_gramps_id(self, gramps_id: str) -> Any:
        return self._by_id("citation", gramps_id)

    def get_event_from_gramps_id(self, gramps_id: str) -> Any:
        return self._by_id("event", gramps_id)

    def get_person_from_gramps_id(self, gramps_id: str) -> Any:
        return self._by_id("person", gramps_id)

    def get_citation_from_handle(self, handle: str) -> Any:
        return self._by_handle("citation", handle)

    def get_event_from_handle(self, handle: str) -> Any:
        return self._by_handle("event", handle)

    def get_person_from_handle(self, handle: str) -> Any:
        return self._by_handle("person", handle)

    def get_family_from_handle(self, handle: str) -> Any:
        return self._by_handle("family", handle)

    def get_place_from_handle(self, handle: str) -> Any:
        return self._by_handle("place", handle)

    def get_source_from_handle(self, handle: str) -> Any:
        return self._by_handle("source", handle)

    def get_note_from_handle(self, handle: str) -> Any:
        return self._by_handle("note", handle)

    def get_media_from_handle(self, handle: str) -> Any:
        return self.media.get(handle)

    def get_media_from_gramps_id(self, gramps_id: str) -> Any:
        return next((m for m in self.media.values() if m.gramps_id == gramps_id), None)

    def find_backlink_handles(self, handle: str) -> list[tuple[str, str]]:
        """Like Gramps: every holder of a reference, PRIVATE references included."""
        return [
            (holder.kind.capitalize(), holder.handle)
            for holder in self.holders.values()
            if any(ref.ref == handle for ref in holder.media_list)
        ]

    def add_media(self, one: FakeMedia, _trans: Any) -> str:
        self.log("tree", "add_media", one.path)
        one.handle = one.handle or f"H_O{len(self.media) + 900}"
        one.gramps_id = one.gramps_id or f"O{len(self.media) + 900:04d}"
        self.media[one.handle] = one
        return one.handle

    def commit_citation(self, holder: Holder, _trans: Any) -> None:
        self.log("tree", "commit_citation", holder.gramps_id)

    def commit_event(self, holder: Holder, _trans: Any) -> None:
        self.log("tree", "commit_event", holder.gramps_id)

    def commit_person(self, holder: Holder, _trans: Any) -> None:
        self.log("tree", "commit_person", holder.gramps_id)


def install_media_gramps(monkeypatch: pytest.MonkeyPatch, log: Log) -> None:
    """``install_fake_gramps``, plus ``Media``, ``MediaRef``, ``Attribute``,
    ``AttributeType``, and ``gramps.gen.mime.get_type`` by extension."""
    install_fake_gramps(monkeypatch, log)
    lib = sys.modules["gramps.gen.lib"]
    lib.Media = lambda: FakeMedia(log=log)  # type: ignore[attr-defined]
    lib.MediaRef = lambda: FakeMediaRef(log=log)  # type: ignore[attr-defined]
    lib.Attribute = lambda: FakeAttribute(log=log)  # type: ignore[attr-defined]
    lib.AttributeType = FakeAttributeType  # type: ignore[attr-defined]
    mime = ModuleType("gramps.gen.mime")

    def get_type(path: str) -> str:
        return {"jpg": "image/jpeg", "pdf": "application/pdf"}.get(
            path.rsplit(".", 1)[-1].lower(), "unknown"
        )

    mime.get_type = get_type  # type: ignore[attr-defined]
    sys.modules["gramps.gen"].mime = mime  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "gramps.gen.mime", mime)

    # ⭐ Gramps' ``DbTxn.add`` runs on every add and commit, so a transaction's
    # length counts both (the ``install_link_gramps`` precedent).
    db = sys.modules["gramps.gen.db"]
    original = db.DbTxn  # type: ignore[attr-defined]

    class DbTxn(original):  # type: ignore[misc, valid-type]
        def __len__(self) -> int:
            return sum(1 for call in log.calls if call[1].startswith(("commit_", "add_media")))

    db.DbTxn = DbTxn  # type: ignore[attr-defined]
