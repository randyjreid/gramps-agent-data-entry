"""M9: the rules for linking a file ALREADY ON DISK to a record (plan M9, gap G8).

⛔ **Nothing here copies, moves or renames anything** (OQ-2, ruling R5: no
custody). The only file I/O is ``lstat`` on each name below the tree's media
base path, one listing of each folder on the way down, one question to the
file's drive when its link count is 0 (#364), and one bounded read of the file
to hash it. The bounded read may make a sync client download a file kept
online only.

⭐ **The definition of every check comes from the specification, never from the
running interpreter.** ``flavour`` (``"nt"`` or ``"posix"``) is a parameter, and
nothing below calls ``os.path``: Gramps' own interpreter is MINGW64 Python, where
``os.sep`` is ``/`` and ``ntpath.normpath`` writes forward slashes (measured in
step 0), while CPython on Windows writes backslashes and ``ntpath.isabs("\\\\x")``
changed meaning in 3.13. Each rule is therefore written out here and tested
under both flavours on every CI runner, including Linux. The file-system calls
are a parameter too (``FileSystem``), so a junction, a hard link and a cloud
placeholder are reachable in a test that has none of them.

⛔ **No path, full or relative, ever reaches a refusal** (plan Y4). Every
refusal is ``MediaRefused(rule)``, where ``rule`` is one of the fixed texts
below. Every OS call is wrapped, and an exception's own text, which carries
the full path, is never read.

⛔ **The writer carries a twin of this module** (``gramps_live_api_writer``,
which may not import the package). ``tests/unit/test_media_paths.py`` runs both
copies over one generated table and asserts they agree.
"""

from __future__ import annotations

import hashlib
import re
import stat
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

FLAVOURS = ("nt", "posix")

MEDIA_MAX_BYTES = 100 * 1024 * 1024
"""OQ-7: the largest file this links, and so the largest single read it makes."""

SHA256_ATTRIBUTE = "SHA-256"
"""OQ-3: the custom attribute type on the Media object that holds the SHA-256.

``checksum`` holds the MD5, the way Gramps' own editor sets it; Check & Repair
rewrites ``checksum`` and leaves this attribute alone (measured in step 0)."""

NAME_SURROGATE = 0x20000000
"""Microsoft's ``IsReparseTagNameSurrogate`` bit: a junction or mount point
(``0xA0000003``) and a symbolic link (``0xA000000C``) carry it; a cloud tag does not."""

FILE_ATTRIBUTE_OFFLINE = 0x1000
FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x40000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x400000
CLOUD_ATTRIBUTES = (
    FILE_ATTRIBUTE_OFFLINE | FILE_ATTRIBUTE_RECALL_ON_OPEN | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS
)
"""OQ-8: a file carrying any of these is not stored on this computer. A file its
sync client MARKS is refused before it is opened."""

FILE_SUPPORTS_HARD_LINKS = 0x00400000
"""#364: Windows' published volume flag (``GetVolumeInformationByHandleW``). A
drive without it cannot give a file a second hard-link name."""

CHUNK = 1024 * 1024

# -- the fixed refusal texts (Y4: never a path, never an exception's text) ----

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

_NT_SEPARATORS = "\\/"
WEB_PREFIXES = ("http://", "https://")
"""⭐ What Gramps 6.0.8 itself treats as a web address (``media_path_full`` and
``get_type``: ``startswith(("http://", "https://"))``, case-sensitive). Anything
else is a path Gramps joins to the base (M9 fix round 3); a colon in an nt name
is refused anyway, as not a plain name."""


def is_web_address(text: str) -> bool:
    """Gramps' own rule: ``http://`` or ``https://`` at the start, as written."""
    return text.startswith(WEB_PREFIXES)


_NT_DRIVE = re.compile(r"[A-Za-z]:")
_NT_FORBIDDEN = frozenset('<>:"|?*')


class MediaRefused(Exception):
    """One media rule is broken. ``rule`` is a fixed text that names no path."""

    def __init__(self, rule: str) -> None:
        super().__init__(rule)
        self.rule = rule


@dataclass(frozen=True)
class Base:
    """The tree's media base path, as Gramps resolves it (``expand_media_path``)."""

    root: str
    """``c:`` or ``//server/share`` (nt, as given), or ``""`` (posix)."""
    parts: tuple[str, ...]
    """The folder names below the root, as the owner spelled them."""
    resolved: str
    """The base as Gramps resolves it: lower-cased under nt, ``/`` between parts.
    Shown in the owner's dialog; its digest is the binding (Y1)."""
    digest: str
    """SHA-256 of ``resolved``: what ``matched`` carries. The base itself is never
    stored or sent to the caller."""


@dataclass(frozen=True)
class FileFacts:
    """What one read of the file found."""

    size: int
    sha256: str
    md5: str


@dataclass(frozen=True)
class FileSystem:
    """The file-system calls the checks make, injectable (``config``'s precedent)."""

    lstat: Callable[[str], Any]
    listdir: Callable[[str], Iterable[str]]
    open: Callable[[str], Any]
    hard_links: Callable[[str], bool | None] | None = None
    """Can the file's drive hold hard links? ``True``, ``False``, or ``None`` for no
    answer (#364). Asked only for a file whose link count is 0. Left unset, nothing
    is asked and a count of 0 is refused as ``LINKS_UNREPORTED``."""


def real_file_system() -> FileSystem:
    """The calls this process would make on the owner's disk."""
    import os

    return FileSystem(
        lstat=os.lstat,
        listdir=os.listdir,
        open=lambda path: open(path, "rb"),  # noqa: SIM115 -- closed by the reader
        hard_links=volume_has_hard_links,
    )


_FILE_READ_ATTRIBUTES = 0x80
_FILE_SHARE_ALL = 0x1 | 0x2 | 0x4
_OPEN_EXISTING = 3
_FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
_FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000


def volume_has_hard_links(path: str) -> bool | None:
    """Does the drive holding ``path`` say it can hold hard links (#364)?

    ⭐ The handle is opened with the access ``os.lstat`` uses (read attributes,
    backup semantics, the reparse point itself), so the file's data is not read
    and a sync client has nothing to download. The answer is Windows' published
    ``FILE_SUPPORTS_HARD_LINKS`` flag of the volume.

    ⛔ **Any failure, and every platform but Windows, is ``None``**, which
    refuses. No error's text is read: it carries the path (Y4).
    """
    import os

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
        handle = create(
            path,
            _FILE_READ_ATTRIBUTES,
            _FILE_SHARE_ALL,
            None,
            _OPEN_EXISTING,
            _FILE_FLAG_BACKUP_SEMANTICS | _FILE_FLAG_OPEN_REPARSE_POINT,
            None,
        )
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


def _no_hard_links(files: FileSystem, path: str) -> bool:
    """True only on a definite "no" from the drive; no way to ask, or any failure, is not one."""
    ask = files.hard_links
    if ask is None:
        return False
    try:
        return ask(path) is False
    except Exception:
        # ⛔ Y4: the exception's text carries the full path. It is never read.
        return False


def normcase(text: str, flavour: str) -> str:
    """``normcase`` by the specification: lower-cased under nt, unchanged under posix."""
    return text.lower() if flavour == "nt" else text


def _separators(flavour: str) -> str:
    return _NT_SEPARATORS if flavour == "nt" else "/"


def _split(text: str, flavour: str) -> list[str]:
    parts = [text]
    for separator in _separators(flavour):
        parts = [piece for part in parts for piece in part.split(separator)]
    return parts


def _plain_name(name: str, flavour: str) -> bool:
    """A name a folder or file can actually have, under the flavour's own rules."""
    if any(ord(character) < 32 or ord(character) == 127 for character in name):
        return False
    if flavour == "nt":
        if any(character in _NT_FORBIDDEN for character in name):
            return False
        # ⛔ Windows strips a trailing dot or space when it opens a name, so
        # ``Folder.`` reaches ``Folder``: a spelling that is not the name.
        if name.endswith((".", " ")):
            return False
    return True


def _components(text: str, flavour: str) -> list[str]:
    """The names in a path, ``.`` and empty parts dropped. Refuses ``..``."""
    names = [part for part in _split(text, flavour) if part not in ("", ".")]
    if ".." in names:
        raise MediaRefused(PATH_DOTDOT)
    for name in names:
        if not _plain_name(name, flavour):
            raise MediaRefused(PATH_BAD_NAME)
    return names


def _nt_root(text: str) -> tuple[str, str] | None:
    """``(root, rest)`` for a full nt path, or ``None`` if it is not one.

    Full means a drive letter followed by a separator, or two separators followed
    by a server name and a share name.
    """
    if len(text) >= 3 and _NT_DRIVE.match(text) and text[2] in _NT_SEPARATORS:
        return text[:2], text[3:]
    if len(text) >= 2 and text[0] in _NT_SEPARATORS and text[1] in _NT_SEPARATORS:
        pieces = [part for part in _split(text[2:], "nt")]
        if len(pieces) >= 2 and pieces[0] and pieces[1]:
            return "//" + pieces[0] + "/" + pieces[1], "/".join(pieces[2:])
    return None


def resolve_base(raw: Any, flavour: str) -> Base:
    """The tree's base path, or ``MediaRefused`` (OQ-5).

    ⛔ **Unset, empty, relative, or carrying a ``{`` (a Gramps variable) is
    refused**, never resolved: Gramps resolves an unset base to the Pictures
    folder and a relative one against the tree's own folder (measured in step
    0), and neither is where the owner keeps documents.
    """
    if raw is None or not isinstance(raw, str) or not raw.strip():
        raise MediaRefused(BASE_UNSET)
    if "{" in raw or "}" in raw:
        raise MediaRefused(BASE_NOT_FULL)
    if flavour == "nt":
        split = _nt_root(raw)
        if split is None:
            raise MediaRefused(BASE_NOT_FULL)
        root, rest = split
    else:
        if not raw.startswith("/"):
            raise MediaRefused(BASE_NOT_FULL)
        root, rest = "", raw
    try:
        parts = tuple(_components(rest, flavour))
    except MediaRefused:
        raise MediaRefused(BASE_NOT_FULL) from None
    resolved = normcase(root + "/" + "/".join(parts), flavour)
    if flavour == "nt" and not parts:
        resolved = normcase(root + "/", flavour)
    return Base(
        root=root,
        parts=parts,
        resolved=resolved,
        digest=hashlib.sha256(resolved.encode("utf-8")).hexdigest(),
    )


def relative_parts(path: Any, base: Base, flavour: str) -> tuple[str, ...]:
    """The names below ``base`` that ``path`` gives, or ``MediaRefused`` (rules 2, 3).

    A relative path is joined to the base. A full path must sit lexically inside
    the base under ``normcase``, and what is kept is the remainder. ⛔ **A full
    path in another spelling of the same folder is refused, never mapped** (OQ-5).
    """
    if not isinstance(path, str) or not path.strip():
        raise MediaRefused(PATH_EMPTY)
    if is_web_address(path):
        raise MediaRefused(PATH_URL)
    if flavour == "nt":
        if len(path) >= 2 and path[0] in _NT_SEPARATORS and path[1] in _NT_SEPARATORS:
            raise MediaRefused(PATH_UNC)
        split = _nt_root(path)
        if split is None and (_NT_DRIVE.match(path) or path[0] in _NT_SEPARATORS):
            raise MediaRefused(PATH_DRIVE_RELATIVE)
        if split is None:
            return _below(_components(path, flavour))
        root, rest = split
    else:
        if not path.startswith("/"):
            return _below(_components(path, flavour))
        root, rest = "", path
    names = _components(rest, flavour)
    if normcase(root, flavour) != normcase(base.root, flavour):
        raise MediaRefused(PATH_OUTSIDE)
    head = names[: len(base.parts)]
    if len(head) < len(base.parts) or [normcase(n, flavour) for n in head] != [
        normcase(n, flavour) for n in base.parts
    ]:
        raise MediaRefused(PATH_OUTSIDE)
    return _below(names[len(base.parts) :])


def _below(names: list[str]) -> tuple[str, ...]:
    if not names:
        raise MediaRefused(PATH_IS_BASE)
    return tuple(names)


def stored_path(parts: Iterable[str]) -> str:
    """The path Gramps stores: the names below the base, joined by ``/``.

    ⭐ Measured in step 0: Gramps 6.0.8's ``Media.set_path`` stores a relative
    ``Sub\\\\a.jpg`` as ``Sub/a.jpg`` in its own interpreter.
    """
    return "/".join(parts)


def identity(parts: Iterable[str], flavour: str) -> str:
    """One file's identity below one base, for the duplicate checks."""
    return "/".join(normcase(name, flavour) for name in parts)


def full_identity(base: Base, parts: Iterable[str], flavour: str) -> str:
    """The file's identity under the base as Gramps resolves it."""
    return base.resolved.rstrip("/") + "/" + identity(parts, flavour)


def is_anchored(stored: str, flavour: str) -> bool:
    """For ``held_identity`` ONLY: is this stored path anchored to anything but the base?

    Under nt: a drive letter (full OR drive-relative) or a leading separator
    (root-relative or a network path). Under posix: a leading ``/``. A
    drive-relative path is anchored here because its file cannot be placed
    under the base without knowing that drive's current folder, so the
    duplicate scan gives it no identity (unchanged from before fix round 1).

    ⚠️ Not the read's rule: see ``is_rooted``.
    """
    if flavour == "nt":
        return bool(_NT_DRIVE.match(stored)) or stored[:1] in tuple(_NT_SEPARATORS)
    return stored.startswith("/")


def is_rooted(stored: str, flavour: str) -> bool:
    """For the READ (``read_record``'s ``absolute`` flag): is this a full or rooted path?

    Under nt: a drive letter FOLLOWED BY a separator, or a leading separator.
    Under posix: a leading ``/``. ⭐ A drive-relative nt path (a drive letter
    with no separator after it) is NOT rooted: Gramps' own ``isabs`` says so,
    and the read shows it in full, as it did before fix round 1 (M9 fix round
    2). A rooted path is shown by its file name only (OQ-11).
    """
    if flavour == "nt":
        return bool(
            len(stored) >= 3 and _NT_DRIVE.match(stored) and stored[2] in _NT_SEPARATORS
        ) or stored[:1] in tuple(_NT_SEPARATORS)
    return stored.startswith("/")


def held_identity(stored: Any, base: Base, flavour: str) -> str | None:
    """The full identity of a path Gramps already holds, or ``None`` if it has none.

    A relative stored path resolves against the CURRENT base, as Gramps'
    ``media_path_full`` does. Used by the duplicate scan (OQ-4).
    """
    if not isinstance(stored, str) or not stored or is_web_address(stored):
        return None
    try:
        if flavour == "nt":
            split = _nt_root(stored)
            if split is None and is_anchored(stored, flavour):
                return None
            if split is not None:
                root, rest = split
                return normcase(root, flavour) + "/" + identity(_components(rest, flavour), flavour)
        elif is_anchored(stored, flavour):
            return "/" + identity(_components(stored, flavour), flavour)
        return full_identity(base, _components(stored, flavour), flavour)
    except MediaRefused:
        return None


def refused_names(raw: Any, flavour: str) -> frozenset[str]:
    """OQ-6: the configured folder names, ``;``-separated, under ``normcase``.

    ⛔ **Every entry must be ONE plain folder name** (M9 fix round 3): no
    separator of the flavour, not ``.`` or ``..``, and a name the flavour can
    hold. An entry such as ``Living\\`` or ``Private/Living`` could never match a
    single name below the base, so it would silently protect nothing; it refuses
    every media entry instead (``REFUSED_NOT_A_NAME``), never stripped or guessed.
    """
    if raw is None:
        return frozenset()
    if not isinstance(raw, str):
        raise MediaRefused(REFUSED_UNREADABLE)
    names = [name.strip() for name in raw.split(";") if name.strip()]
    for name in names:
        if (
            any(separator in name for separator in _separators(flavour))
            or name in (".", "..")
            or not _plain_name(name, flavour)
        ):
            raise MediaRefused(REFUSED_NOT_A_NAME)
    return frozenset(normcase(name, flavour) for name in names)


def check_refused(parts: Iterable[str], refused: frozenset[str], flavour: str) -> None:
    """Rule 5: no name below the base is a refused folder. Lexical, so it runs before any I/O."""
    for name in parts:
        if normcase(name, flavour) in refused:
            raise MediaRefused(REFUSED_FOLDER)


def _os_path(base: Base, parts: Iterable[str], flavour: str) -> str:
    separator = "\\" if flavour == "nt" else "/"
    if flavour == "nt":
        root = base.root.replace("/", "\\")
        names = [*base.parts, *parts]
        # ⛔ A drive letter and colon ALONE is that drive's CURRENT folder, not its
        # root (M9 fix round 4): with no names at all, the root keeps its separator.
        if not names:
            return root + separator
        return separator.join([root, *names])
    return "/" + "/".join([*base.parts, *parts])


def full_path(base: Base, parts: Iterable[str]) -> str:
    """The file's full path as the owner's dialog shows it. ⛔ The dialog only (Y4)."""
    return base.resolved.rstrip("/") + "/" + "/".join(parts)


def _redirected(status: Any, flavour: str) -> bool:
    if flavour == "nt":
        return bool(int(getattr(status, "st_reparse_tag", 0) or 0) & NAME_SURROGATE)
    return stat.S_ISLNK(status.st_mode)


def check_file(
    base: Base,
    parts: tuple[str, ...],
    flavour: str,
    files: FileSystem,
    *,
    refused: frozenset[str],
    max_bytes: int = MEDIA_MAX_BYTES,
) -> FileFacts:
    """Every file rule, then one bounded read. ``MediaRefused`` names the rule broken.

    Rule 4 (Y2): no name strictly below the base is a junction or symbolic link,
    every name is the entry its folder lists (so a short ``8.3`` spelling or a
    stripped trailing dot cannot stand in for a refused folder), and the file has
    exactly one name, or (nt only, a link count of 0) its drive says it cannot
    hold a second (#364). With these, the names below the base are the file's real
    and only location, so rule 5 (refused folders) closes. The base and
    everything above it are not checked.
    """
    check_refused(parts, refused, flavour)
    try:
        folder = _os_path(base, (), flavour)
        status: Any = None
        for depth, name in enumerate(parts):
            here = _os_path(base, parts[: depth + 1], flavour)
            # ⭐ ``lstat`` first: a name that does not exist is MISSING; one that
            # exists but is not what its folder lists is an alias.
            status = files.lstat(here)
            if _redirected(status, flavour):
                raise MediaRefused(REDIRECTED)
            listed = {normcase(entry, flavour) for entry in files.listdir(folder)}
            if normcase(name, flavour) not in listed:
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
            # ⭐ #364: a drive that cannot hold hard links cannot give the file a
            # second name, whatever count it reports. Any other 0 is refused.
            if not (flavour == "nt" and _no_hard_links(files, folder)):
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
        md5 = hashlib.md5()  # noqa: S324 -- Gramps' own checksum, not a security use
        total = 0
        handle = files.open(folder)
        try:
            while total <= max_bytes:
                chunk = handle.read(CHUNK)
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
        return FileFacts(size=size, sha256=sha256.hexdigest(), md5=md5.hexdigest())
    except MediaRefused:
        raise
    except Exception:
        # ⛔ Y4: the exception's text carries the full path. It is never read.
        raise MediaRefused(MISSING) from None
