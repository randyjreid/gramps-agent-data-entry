"""M9 M2 and M9 (twins): the path, base and file rules, under BOTH flavours on every runner.

⭐ **The flavour is a parameter** (``"nt"`` or ``"posix"``), and nothing in the
rules calls ``os.path``, so each nt case below runs on Linux CI exactly as on
Windows. A fake disk stands in for junctions, hard links and cloud placeholders;
the real ones are tested at the end, on Windows only, in ``tmp_path``.

⛔ **The writer's twin is run over the same generated table** and must agree
with the package's copy on every row (M9).

⚠️ Every path is invented and assembled by ``tests.fixtures.synthetic``.
"""

from __future__ import annotations

import itertools
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from gramps_live_api.host import accessor, media
from tests.fixtures.edits import DbState, Log, writer_module
from tests.fixtures.host import FakeDbState
from tests.fixtures.media import (
    CLOUD_TAG,
    JPEG,
    JUNCTION,
    NO_ANSWER,
    RESOLVED_BASE,
    SYMLINK,
    FakeDisk,
    FakeMedia,
    Holder,
    MediaTree,
    install_media_gramps,
    md5_of,
    nt_base,
    posix_base,
    sha256_of,
)
from tests.fixtures.synthetic import posix_path, unc_path, windows_path

WRITER = writer_module("a_writer_for_media_paths")
BACKSLASH = chr(92)


def base(flavour: str = "nt") -> media.Base:
    return media.resolve_base(nt_base() if flavour == "nt" else posix_base(), flavour)


def rule_of(call: Any) -> str | None:
    try:
        call()
    except media.MediaRefused as refusal:
        return refusal.rule
    return None


def writer_rule_of(call: Any) -> str | None:
    try:
        call()
    except WRITER.MediaRefused as refusal:
        return str(refusal.rule)
    return None


# ---------------------------------------------------------------------------
# B4: the base path
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("raw", [None, "", "   ", 7])
def test_b4_an_unset_base_is_refused(raw: Any) -> None:
    assert rule_of(lambda: media.resolve_base(raw, "nt")) == media.BASE_UNSET


@pytest.mark.parametrize(
    "raw",
    [
        "Evidence",
        "Invented" + BACKSLASH + "Evidence",
        "Q:Evidence",
        BACKSLASH + "Evidence",
        windows_path("Invented", "{GRAMPSHOME}", drive="Q"),
        windows_path("Invented", "..", "Evidence", drive="Q"),
    ],
)
def test_b4_a_relative_or_variable_base_is_refused(raw: str) -> None:
    assert rule_of(lambda: media.resolve_base(raw, "nt")) == media.BASE_NOT_FULL


def test_b4_a_relative_posix_base_is_refused() -> None:
    assert rule_of(lambda: media.resolve_base("Invented/Evidence", "posix")) == media.BASE_NOT_FULL


def test_the_base_resolves_as_gramps_does_and_its_digest_is_of_that() -> None:
    """Step 0: ``expand_media_path`` is lower-cased with ``/`` in Gramps' interpreter."""
    resolved = base("nt")
    assert resolved.resolved == RESOLVED_BASE
    assert resolved.digest == sha256_of(resolved.resolved.encode("utf-8"))
    spelled = media.resolve_base(
        windows_path("INVENTED-ARCHIVE", "Evidence", drive="q").replace(BACKSLASH, "/"), "nt"
    )
    assert spelled.digest == resolved.digest


def test_a_unc_base_resolves() -> None:
    resolved = media.resolve_base(unc_path("nas", "share", "Evidence"), "nt")
    assert resolved.resolved == "//nas/share/evidence"


# ---------------------------------------------------------------------------
# B1: no absolute-elsewhere, drive-relative or UNC path, and no ".."
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "rule"),
    [
        ("", media.PATH_EMPTY),
        ("  ", media.PATH_EMPTY),
        ("https://example.invalid/a.jpg", media.PATH_URL),
        ("file:a.jpg", media.PATH_BAD_NAME),
        ("Q:a.jpg", media.PATH_DRIVE_RELATIVE),
        (BACKSLASH + "a.jpg", media.PATH_DRIVE_RELATIVE),
        ("/a.jpg", media.PATH_DRIVE_RELATIVE),
        (unc_path("nas", "share", "a.jpg"), media.PATH_UNC),
        (BACKSLASH * 2 + "?" + BACKSLASH + "Q:" + BACKSLASH + "a.jpg", media.PATH_UNC),
        ("Sub" + BACKSLASH + ".." + BACKSLASH + "a.jpg", media.PATH_DOTDOT),
        ("../a.jpg", media.PATH_DOTDOT),
        ("Sub/../../Other/a.jpg", media.PATH_DOTDOT),
        (windows_path("Elsewhere", "a.jpg", drive="Q"), media.PATH_OUTSIDE),
        (windows_path("Invented-Archive", "Evidence", "a.jpg", drive="R"), media.PATH_OUTSIDE),
        (windows_path("Invented-Archive", "a.jpg", drive="Q"), media.PATH_OUTSIDE),
        (windows_path("Invented-Archive", "Evidence", drive="Q"), media.PATH_IS_BASE),
        ("Sub/a.jpg:stream", media.PATH_BAD_NAME),
        ("a.jpg:stream", media.PATH_BAD_NAME),
        ("Sub./a.jpg", media.PATH_BAD_NAME),
        ("Sub /a.jpg", media.PATH_BAD_NAME),
        ("a\x00.jpg", media.PATH_BAD_NAME),
        ("a?.jpg", media.PATH_BAD_NAME),
    ],
)
def test_b1_these_paths_are_refused_under_nt(path: str, rule: str) -> None:
    assert rule_of(lambda: media.relative_parts(path, base("nt"), "nt")) == rule


@pytest.mark.parametrize(
    ("path", "rule"),
    [
        ("", media.PATH_EMPTY),
        ("../a.jpg", media.PATH_DOTDOT),
        (posix_path("Elsewhere", "a.jpg"), media.PATH_OUTSIDE),
        (posix_path("Invented-Archive", "Evidence"), media.PATH_IS_BASE),
        ("https://example.invalid/a.jpg", media.PATH_URL),
    ],
)
def test_b1_these_paths_are_refused_under_posix(path: str, rule: str) -> None:
    assert rule_of(lambda: media.relative_parts(path, base("posix"), "posix")) == rule


@pytest.mark.parametrize(
    ("path", "parts"),
    [
        ("a.jpg", ("a.jpg",)),
        ("Sub" + BACKSLASH + "a.jpg", ("Sub", "a.jpg")),
        ("Sub/./a.jpg", ("Sub", "a.jpg")),
        ("Sub//a.jpg", ("Sub", "a.jpg")),
        (windows_path("Invented-Archive", "Evidence", "Sub", "a.jpg", drive="Q"), ("Sub", "a.jpg")),
    ],
)
def test_a_relative_path_or_a_full_path_inside_the_base_gives_the_remainder(
    path: str, parts: tuple[str, ...]
) -> None:
    assert media.relative_parts(path, base("nt"), "nt") == parts
    assert media.stored_path(parts) == "/".join(parts)


def test_under_posix_a_backslash_is_part_of_a_name() -> None:
    assert media.relative_parts("Sub" + BACKSLASH + "a.jpg", base("posix"), "posix") == (
        "Sub" + BACKSLASH + "a.jpg",
    )


# ---------------------------------------------------------------------------
# B5: an absolute path in the other spelling is refused, never mapped; normcase
# ---------------------------------------------------------------------------


def test_b5_a_full_path_in_another_case_is_inside_under_nt() -> None:
    """``normcase``: the case variant of the base is the base (NC2's target)."""
    path = windows_path("invented-archive", "EVIDENCE", "Sub", "a.jpg", drive="q")
    assert media.relative_parts(path, base("nt"), "nt") == ("Sub", "a.jpg")


def test_b5_a_full_path_in_another_case_is_outside_under_posix() -> None:
    path = posix_path("invented-archive", "Evidence", "a.jpg")
    assert rule_of(lambda: media.relative_parts(path, base("posix"), "posix")) == media.PATH_OUTSIDE


def test_b5_the_other_spelling_of_the_synced_root_is_refused() -> None:
    """A UNC spelling of a folder the base names by drive letter is refused."""
    path = unc_path("nas", "share", "Invented-Archive", "Evidence", "a.jpg")
    assert rule_of(lambda: media.relative_parts(path, base("nt"), "nt")) == media.PATH_UNC
    other_drive = windows_path("Invented-Archive", "Evidence", "a.jpg", drive="S")
    assert rule_of(lambda: media.relative_parts(other_drive, base("nt"), "nt")) == (
        media.PATH_OUTSIDE
    )


# ---------------------------------------------------------------------------
# B3: refused folder names, case and separator variants included
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "Withheld-Folder/a.jpg",
        "withheld-folder" + BACKSLASH + "a.jpg",
        "Sub/WITHHELD-FOLDER/a.jpg",
        windows_path("Invented-Archive", "Evidence", "Withheld-Folder", "a.jpg", drive="Q"),
    ],
)
def test_b3_a_refused_folder_is_refused_in_any_case_or_separator(path: str) -> None:
    refused = media.refused_names("Other ; Withheld-Folder;", "nt")
    parts = media.relative_parts(path, base("nt"), "nt")
    assert rule_of(lambda: media.check_refused(parts, refused, "nt")) == media.REFUSED_FOLDER


def test_b3_the_refused_check_runs_before_any_disk_call() -> None:
    """A refused folder is never even looked at."""
    disk = FakeDisk()
    disk.fail["lstat"] = AssertionError("the disk was touched")
    disk.fail["listdir"] = AssertionError("the disk was touched")
    rule = rule_of(
        lambda: media.check_file(
            base(),
            ("Withheld-Folder", "a.jpg"),
            "nt",
            disk.file_system(),
            refused=media.refused_names("Withheld-Folder", "nt"),
        )
    )
    assert rule == media.REFUSED_FOLDER


def test_b3_an_alias_of_a_refused_folder_is_refused_as_not_its_own_name() -> None:
    """Measured on this box: ``REFUSE~1`` and ``Name.`` both open the real folder."""
    disk = FakeDisk()
    disk.file("Withheld Folder", "a.jpg")
    disk.alias(("WITHHE~1",), ("Withheld Folder",))
    refused = media.refused_names("Withheld Folder", "nt")
    rule = rule_of(
        lambda: media.check_file(
            base(), ("WITHHE~1", "a.jpg"), "nt", disk.file_system(), refused=refused
        )
    )
    assert rule == media.NOT_OWN_NAME


def test_an_unreadable_refused_list_refuses() -> None:
    assert rule_of(lambda: media.refused_names(object(), "nt")) == media.REFUSED_UNREADABLE


# ---------------------------------------------------------------------------
# B2 and B6, and M4: the file rules over a fake disk
# ---------------------------------------------------------------------------


def check(disk: FakeDisk, *parts: str, refused: str = "") -> media.FileFacts:
    return media.check_file(
        media.resolve_base(disk.root, disk.flavour),
        parts,
        disk.flavour,
        disk.file_system(),
        refused=media.refused_names(refused, disk.flavour),
    )


@pytest.mark.parametrize("flavour", ["nt", "posix"])
def test_a_plain_file_is_read_once_and_hashed(flavour: str) -> None:
    disk = FakeDisk(flavour)
    disk.file("Sub", "a.jpg", data=b"invented bytes")
    facts = check(disk, "Sub", "a.jpg")
    assert facts.sha256 == sha256_of(b"invented bytes") and facts.size == 14
    assert disk.reads == 1


@pytest.mark.parametrize("tag", [JUNCTION, SYMLINK])
@pytest.mark.parametrize("depth", [0, 1])
def test_b2_a_junction_or_symbolic_link_below_the_base_is_refused(tag: int, depth: int) -> None:
    disk = FakeDisk()
    disk.file("Sub", "Deeper", "a.jpg")
    disk.folder(*("Sub", "Deeper")[: depth + 1], reparse_tag=tag)
    assert rule_of(lambda: check(disk, "Sub", "Deeper", "a.jpg")) == media.REDIRECTED


def test_b2_a_linked_file_is_refused() -> None:
    disk = FakeDisk()
    disk.file("a.jpg", reparse_tag=SYMLINK)
    assert rule_of(lambda: check(disk, "a.jpg")) == media.REDIRECTED


def test_b2_a_posix_symbolic_link_is_refused() -> None:
    disk = FakeDisk("posix")
    disk.file("Sub", "a.jpg")
    disk.folder("Sub", symlink=True)
    assert rule_of(lambda: check(disk, "Sub", "a.jpg")) == media.REDIRECTED


def test_b2_a_cloud_tag_is_not_a_junction() -> None:
    disk = FakeDisk()
    disk.file("Sub", "a.jpg")
    disk.folder("Sub", reparse_tag=CLOUD_TAG)
    assert check(disk, "Sub", "a.jpg").size > 0


def test_b2_a_junctioned_base_is_not_checked() -> None:
    """The base and everything above it are never ``lstat``-ed."""
    disk = FakeDisk()
    disk.file("a.jpg")
    for node in disk.nodes.values():
        if node["kind"] == "dir":
            node["reparse_tag"] = JUNCTION
    assert check(disk, "a.jpg").size > 0


def test_b6_a_second_name_is_refused() -> None:
    disk = FakeDisk()
    disk.file("a.jpg", nlink=2)
    assert rule_of(lambda: check(disk, "a.jpg")) == media.SECOND_NAME


@pytest.mark.parametrize(
    ("build", "rule"),
    [
        (lambda d: None, media.MISSING),
        (lambda d: d.folder("a.jpg"), media.NOT_A_FILE),
        (lambda d: d.file("a.jpg", data=b""), media.EMPTY),
        (lambda d: d.file("a.jpg", size=media.MEDIA_MAX_BYTES + 1), media.TOO_BIG),
        (lambda d: d.file("a.jpg", attributes=media.FILE_ATTRIBUTE_OFFLINE), media.CLOUD_ONLY),
        (
            lambda d: d.file("a.jpg", attributes=media.FILE_ATTRIBUTE_RECALL_ON_OPEN),
            media.CLOUD_ONLY,
        ),
        (
            lambda d: d.file("a.jpg", attributes=media.FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS),
            media.CLOUD_ONLY,
        ),
        (lambda d: d.file("a.jpg", data=b"four", size=9), media.UNSTABLE),
    ],
)
def test_m4_the_file_rules(build: Any, rule: str) -> None:
    disk = FakeDisk()
    build(disk)
    assert rule_of(lambda: check(disk, "a.jpg")) == rule


def test_m4_a_cloud_only_file_is_refused_before_it_is_opened() -> None:
    disk = FakeDisk()
    disk.file("a.jpg", attributes=media.FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS)
    rule_of(lambda: check(disk, "a.jpg"))
    assert disk.reads == 0


def test_the_read_is_bounded() -> None:
    disk = FakeDisk()
    disk.file("a.jpg", data=b"x" * 40)
    rule = rule_of(
        lambda: media.check_file(
            media.resolve_base(disk.root, "nt"),
            ("a.jpg",),
            "nt",
            disk.file_system(),
            refused=frozenset(),
            max_bytes=10,
        )
    )
    assert rule == media.TOO_BIG


# ---------------------------------------------------------------------------
# M10 (paths half): an OS error's text never becomes a refusal
# ---------------------------------------------------------------------------

MARKER = "Marker-Folder-7Q"


@pytest.mark.parametrize("operation", ["lstat", "listdir", "open"])
@pytest.mark.parametrize(
    "error",
    [FileNotFoundError, PermissionError, IsADirectoryError, OSError],
)
def test_m10_an_os_error_is_a_fixed_rule(operation: str, error: type[OSError]) -> None:
    disk = FakeDisk()
    disk.file(MARKER, "a.jpg")
    disk.fail[operation] = error(13, "denied", disk.path(MARKER, "a.jpg"))
    try:
        check(disk, MARKER, "a.jpg")
    except media.MediaRefused as refusal:
        assert refusal.rule == media.MISSING
        assert MARKER not in str(refusal) and refusal.__cause__ is None
        assert refusal.__suppress_context__
    else:
        pytest.fail("no refusal")


# ---------------------------------------------------------------------------
# M9: the writer's twin agrees with the package over a generated table
# ---------------------------------------------------------------------------

_PIECES = ["Sub", "sub", "a.jpg", "..", ".", "", "Q:", "x:y", "Name.", "~1", "Withheld-Folder"]
_SEPARATORS = ["/", BACKSLASH]
_PATHS = sorted(
    {
        separator.join(combo)
        for length in (1, 2, 3)
        for combo in itertools.product(_PIECES, repeat=length)
        for separator in _SEPARATORS
    }
    | {
        nt_base() + BACKSLASH + "a.jpg",
        nt_base().upper() + "/Sub/a.jpg",
        unc_path("nas", "share", "a.jpg"),
        posix_base() + "/a.jpg",
        "https://example.invalid/a.jpg",
        "/a.jpg",
        BACKSLASH + "a.jpg",
    }
)
_BASES = [
    nt_base(),
    posix_base(),
    unc_path("nas", "share", "Evidence"),
    "Q:" + BACKSLASH,
    "relative",
    "",
    None,
    windows_path("{X}", drive="Q"),
]


@pytest.mark.parametrize("flavour", media.FLAVOURS)
def test_m9_the_base_rule_agrees_with_the_writers_twin(flavour: str) -> None:
    for raw in _BASES:
        ours: Any
        try:
            resolved = media.resolve_base(raw, flavour)
            ours = (resolved.root, resolved.parts, resolved.resolved, resolved.digest)
        except media.MediaRefused as refusal:
            ours = refusal.rule
        try:
            theirs: Any = WRITER.media_base(raw, flavour)
        except WRITER.MediaRefused as refusal:
            theirs = refusal.rule
        assert ours == theirs, raw


@pytest.mark.parametrize("flavour", media.FLAVOURS)
def test_m9_the_path_rule_agrees_with_the_writers_twin(flavour: str) -> None:
    resolved = base(flavour)
    twin_base = WRITER.media_base(nt_base() if flavour == "nt" else posix_base(), flavour)
    assert len(_PATHS) > 1000
    for path in _PATHS:
        ours: Any
        try:
            ours = media.relative_parts(path, resolved, flavour)
        except media.MediaRefused as refusal:
            ours = refusal.rule
        try:
            theirs: Any = WRITER.media_relative_parts(path, twin_base, flavour)
        except WRITER.MediaRefused as refusal:
            theirs = refusal.rule
        assert ours == theirs, path
        assert media.held_identity(path, resolved, flavour) == WRITER.media_held_identity(
            path, twin_base, flavour
        ), path


@pytest.mark.parametrize("flavour", media.FLAVOURS)
def test_m9_the_refused_names_and_identity_agree(flavour: str) -> None:
    for raw in ["", "A;b", " A ; ; B ", None, "Withheld-Folder"]:
        assert media.refused_names(raw, flavour) == WRITER.media_refused_names(raw, flavour)
    for parts in [("Sub", "A.jpg"), ("a.jpg",)]:
        assert media.identity(parts, flavour) == WRITER.media_identity(parts, flavour)
        assert media.stored_path(parts) == WRITER.media_stored_path(parts)


_FILE_CASES = [
    ("plain", lambda d: d.file("Sub", "a.jpg")),
    ("junction", lambda d: (d.file("Sub", "a.jpg"), d.folder("Sub", reparse_tag=JUNCTION))),
    ("linked file", lambda d: d.file("Sub", "a.jpg", reparse_tag=SYMLINK)),
    ("cloud tag", lambda d: (d.file("Sub", "a.jpg"), d.folder("Sub", reparse_tag=CLOUD_TAG))),
    ("hard link", lambda d: d.file("Sub", "a.jpg", nlink=3)),
    ("offline", lambda d: d.file("Sub", "a.jpg", attributes=media.FILE_ATTRIBUTE_OFFLINE)),
    ("empty", lambda d: d.file("Sub", "a.jpg", data=b"")),
    ("too big", lambda d: d.file("Sub", "a.jpg", size=media.MEDIA_MAX_BYTES + 5)),
    ("folder", lambda d: d.folder("Sub", "a.jpg")),
    ("missing", lambda d: d.folder("Sub")),
    ("alias", lambda d: (d.file("Real", "a.jpg"), d.alias(("Sub",), ("Real",)))),
    ("unstable", lambda d: d.file("Sub", "a.jpg", data=b"ab", size=5)),
]


@pytest.mark.parametrize("flavour", media.FLAVOURS)
@pytest.mark.parametrize(("label", "build"), _FILE_CASES, ids=[c[0] for c in _FILE_CASES])
@pytest.mark.parametrize("refused", ["", "sub"])
def test_m9_the_file_rule_agrees_with_the_writers_twin(
    flavour: str, label: str, build: Any, refused: str
) -> None:
    disk = FakeDisk(flavour)
    build(disk)
    resolved = media.resolve_base(disk.root, flavour)
    twin_base = WRITER.media_base(disk.root, flavour)
    ours: Any
    try:
        facts = media.check_file(
            resolved,
            ("Sub", "a.jpg"),
            flavour,
            disk.file_system(),
            refused=media.refused_names(refused, flavour),
        )
        ours = (facts.size, facts.sha256, facts.md5)
    except media.MediaRefused as refusal:
        ours = refusal.rule
    try:
        theirs: Any = WRITER.media_check_file(
            twin_base,
            ("Sub", "a.jpg"),
            flavour,
            disk.writer_files(),
            WRITER.media_refused_names(refused, flavour),
        )
    except WRITER.MediaRefused as refusal:
        theirs = refusal.rule
    assert ours == theirs


def test_m9_every_fixed_rule_text_is_the_same_in_both_copies() -> None:
    names = [
        name
        for name, value in vars(media).items()
        if name.isupper()
        and isinstance(value, str)
        and name not in ("SHA256_ATTRIBUTE",)
        and name != "FLAVOURS"
    ]
    assert len(names) >= 25
    for name in names:
        assert getattr(WRITER, name) == getattr(media, name), name
    assert WRITER.SHA256_ATTRIBUTE == media.SHA256_ATTRIBUTE
    assert WRITER.MEDIA_MAX_BYTES == media.MEDIA_MAX_BYTES
    assert WRITER.NAME_SURROGATE == media.NAME_SURROGATE
    assert WRITER.CLOUD_ATTRIBUTES == media.CLOUD_ATTRIBUTES


# ---------------------------------------------------------------------------
# The real thing, on Windows only: a junction, a hard link, an alias
# ---------------------------------------------------------------------------

windows_only = pytest.mark.skipif(
    sys.platform != "win32",
    reason="junctions, 8.3 names and NTFS hard links are Windows facts; the fake disk "
    "covers the rules on every runner",
)


def _real(tmp_path: Path, *parts: str, refused: str = "") -> media.FileFacts:
    return media.check_file(
        media.resolve_base(str(tmp_path / "base"), "nt"),
        parts,
        "nt",
        media.real_file_system(),
        refused=media.refused_names(refused, "nt"),
    )


@windows_only
def test_a_real_junction_below_the_base_is_refused(tmp_path: Path) -> None:
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / "a.jpg").write_bytes(b"invented")
    (tmp_path / "base").mkdir()
    made = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(tmp_path / "base" / "Link"), str(tmp_path / "elsewhere")],
        capture_output=True,
        check=False,
    )
    assert made.returncode == 0, made.stderr
    try:
        assert rule_of(lambda: _real(tmp_path, "Link", "a.jpg")) == media.REDIRECTED
        (tmp_path / "base" / "Real").mkdir()
        (tmp_path / "base" / "Real" / "a.jpg").write_bytes(b"invented")
        assert _real(tmp_path, "Real", "a.jpg").size == 8
    finally:
        # ⭐ Removes the junction itself, never what it points at.
        os.rmdir(tmp_path / "base" / "Link")


@windows_only
def test_a_real_hard_link_is_refused_by_both_names(tmp_path: Path) -> None:
    (tmp_path / "base").mkdir()
    (tmp_path / "base" / "a.jpg").write_bytes(b"invented")
    os.link(tmp_path / "base" / "a.jpg", tmp_path / "base" / "b.jpg")
    assert rule_of(lambda: _real(tmp_path, "a.jpg")) == media.SECOND_NAME
    assert rule_of(lambda: _real(tmp_path, "b.jpg")) == media.SECOND_NAME


@windows_only
def test_a_real_trailing_dot_alias_of_a_refused_folder_is_refused(tmp_path: Path) -> None:
    (tmp_path / "base" / "Withheld Folder").mkdir(parents=True)
    (tmp_path / "base" / "Withheld Folder" / "a.jpg").write_bytes(b"invented")
    assert os.path.exists(str(tmp_path / "base" / "Withheld Folder.") + BACKSLASH + "a.jpg")
    assert rule_of(
        lambda: media.check_file(
            media.resolve_base(str(tmp_path / "base"), "nt"),
            ("Withheld Folder.", "a.jpg"),
            "nt",
            media.real_file_system(),
            refused=media.refused_names("Withheld Folder", "nt"),
        )
    ) in (media.NOT_OWN_NAME, media.PATH_BAD_NAME)
    alias = os.path.join(str(tmp_path / "base"), "WITHHE~1")
    if not os.path.exists(alias):
        pytest.skip(
            "8.3 short names are not generated on this volume; the property is covered "
            "here by the seam twin "
            "test_b3_an_alias_of_a_refused_folder_is_refused_as_not_its_own_name"
        )
    assert (
        rule_of(
            lambda: media.check_file(
                media.resolve_base(str(tmp_path / "base"), "nt"),
                ("WITHHE~1", "a.jpg"),
                "nt",
                media.real_file_system(),
                refused=media.refused_names("Withheld Folder", "nt"),
            )
        )
        == media.NOT_OWN_NAME
    )


# ---------------------------------------------------------------------------
# M9 fix round 2: the read's rule (is_rooted) and held_identity's (is_anchored)
# ---------------------------------------------------------------------------

_DRIVE = "Q" + ":"
_ROW_TABLE = sorted(
    set(_PATHS)
    | {lead + path for lead in ("/", BACKSLASH, BACKSLASH * 2, "//") for path in _PATHS[:300]}
    | {_DRIVE + "dir/x.jpg", _DRIVE + "x.jpg", _DRIVE + "/dir/x.jpg", _DRIVE}
)


@pytest.mark.parametrize("flavour", media.FLAVOURS)
def test_the_read_rule_shows_one_name_for_a_rooted_path(
    flavour: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over the generated table: a path the read calls rooted is shown as ONE name
    (no separator of the flavour left in it); any other is shown exactly as held."""
    monkeypatch.setattr(accessor, "_read_flavour", lambda: flavour)
    separators = (BACKSLASH, "/") if flavour == "nt" else ("/",)
    assert len(_ROW_TABLE) > 1000
    for stored in _ROW_TABLE:
        shown, rooted = accessor._media_path_shown(FakeMedia(path=stored))
        assert rooted is media.is_rooted(stored, flavour), stored
        if rooted:
            assert not any(separator in shown for separator in separators), stored
        else:
            assert shown == stored, stored


@pytest.mark.parametrize("flavour", media.FLAVOURS)
def test_held_identity_and_the_read_rule_differ_only_on_drive_relative_paths(
    flavour: str,
) -> None:
    """``is_anchored`` (the duplicate scan) and ``is_rooted`` (the read) agree on
    every row but an nt drive letter with no separator after it."""
    differing = [
        stored
        for stored in _ROW_TABLE
        if media.is_anchored(stored, flavour) != media.is_rooted(stored, flavour)
    ]
    if flavour == "posix":
        assert differing == []
        return
    assert differing, "the table holds no drive-relative row, so this proves nothing"
    for stored in differing:
        assert stored[0].isalpha() and stored[1] == ":", stored
        assert stored[2:3] not in ("/", BACKSLASH), stored
        assert media.is_anchored(stored, flavour) and not media.is_rooted(stored, flavour)


# ---------------------------------------------------------------------------
# M9 fix round 3, Y2: a web address is only what Gramps 6.0.8 treats as one
# ---------------------------------------------------------------------------

_Y2_ROWS = [
    # (path, nt rule or parts, posix rule or parts)
    ("https://example.invalid/a.jpg", media.PATH_URL, media.PATH_URL),
    ("http://example.invalid/a.jpg", media.PATH_URL, media.PATH_URL),
    ("scan:01.jpg", media.PATH_BAD_NAME, ("scan:01.jpg",)),
    ("file:a.jpg", media.PATH_BAD_NAME, ("file:a.jpg",)),
    ("mailto:x", media.PATH_BAD_NAME, ("mailto:x",)),
    ("ftp://example.invalid/a.jpg", media.PATH_BAD_NAME, ("ftp:", "example.invalid", "a.jpg")),
    ("HTTPS://example.invalid/a.jpg", media.PATH_BAD_NAME, ("HTTPS:", "example.invalid", "a.jpg")),
    ("Census/page:3.jpg", media.PATH_BAD_NAME, ("Census", "page:3.jpg")),
]


@pytest.mark.parametrize("flavour", media.FLAVOURS)
def test_y2_only_http_and_https_are_web_addresses(flavour: str) -> None:
    resolved = base(flavour)
    for path, nt_answer, posix_answer in _Y2_ROWS:
        expected = nt_answer if flavour == "nt" else posix_answer
        got = rule_of(lambda path=path: media.relative_parts(path, resolved, flavour))
        if got is None:
            got_parts: Any = media.relative_parts(path, resolved, flavour)
            assert got_parts == expected, (flavour, path)
        else:
            assert got == expected, (flavour, path)
    assert media.WEB_PREFIXES == ("http://", "https://")


@pytest.mark.parametrize("flavour", media.FLAVOURS)
def test_y2_the_web_address_rule_agrees_with_the_writers_twin(flavour: str) -> None:
    resolved = base(flavour)
    twin_base = WRITER.media_base(nt_base() if flavour == "nt" else posix_base(), flavour)
    for path, _nt, _posix in _Y2_ROWS:
        assert media.is_web_address(path) is WRITER._media_is_url(path), path
        ours: Any
        try:
            ours = media.relative_parts(path, resolved, flavour)
        except media.MediaRefused as refusal:
            ours = refusal.rule
        try:
            theirs: Any = WRITER.media_relative_parts(path, twin_base, flavour)
        except WRITER.MediaRefused as refusal:
            theirs = refusal.rule
        assert ours == theirs, path
        assert media.held_identity(path, resolved, flavour) == WRITER.media_held_identity(
            path, twin_base, flavour
        ), path


# ---------------------------------------------------------------------------
# M9 fix round 3, Y3: a refused-folder entry is ONE plain folder name, or refuses
# ---------------------------------------------------------------------------

_NOT_ONE_NAME = {
    "nt": [
        "99_Living" + BACKSLASH,
        "Private/Living",
        "a" + BACKSLASH + "b",
        ".",
        "..",
        "Living.",
        "Living ;Liv:ing",
        "Other; Liv?ing",
    ],
    "posix": ["99_Living/", "Private/Living", ".", "..", "Other; ..", "a\x00b"],
}


@pytest.mark.parametrize("flavour", media.FLAVOURS)
def test_y3_an_entry_that_is_not_one_folder_name_refuses(flavour: str) -> None:
    for raw in _NOT_ONE_NAME[flavour]:
        got = rule_of(lambda raw=raw: media.refused_names(raw, flavour))
        assert got == media.REFUSED_NOT_A_NAME, raw


def test_y3_posix_accepts_a_backslash_in_an_entry() -> None:
    """Under posix ``\\`` is part of a name, so ``a\\b`` is one folder name."""
    assert media.refused_names("a" + BACKSLASH + "b ; Living", "posix") == frozenset(
        {"a" + BACKSLASH + "b", "Living"}
    )


@pytest.mark.parametrize("flavour", media.FLAVOURS)
def test_m9_the_refused_names_twin_agrees_on_invalid_entries(flavour: str) -> None:
    for raw in _NOT_ONE_NAME["nt"] + _NOT_ONE_NAME["posix"] + ["Living", " A ; B "]:
        assert rule_of(lambda raw=raw: media.refused_names(raw, flavour)) == writer_rule_of(
            lambda raw=raw: WRITER.media_refused_names(raw, flavour)
        ), raw


# ---------------------------------------------------------------------------
# M9 fix round 3, Y1: the duplicate scan, package against the writer's twin
# ---------------------------------------------------------------------------


class _Unreadable(FakeMedia):
    def get_attribute_list(self) -> list[Any]:
        raise RuntimeError("this media object cannot be read")


_DUPLICATE_CASES = {
    "private attribute on public media": lambda: FakeMedia(
        "H_O1", "O9007", path="x", sha256=sha256_of(JPEG), sha256_private=True
    ),
    "public attribute": lambda: FakeMedia("H_O1", "O9007", path="x", sha256=sha256_of(JPEG)),
    "private media by path": lambda: FakeMedia("H_O1", "O9007", path="Sub/a.jpg", private=True),
    "public media by md5": lambda: FakeMedia("H_O1", "O9007", path="x", checksum=md5_of(JPEG)),
    "unreadable record": lambda: _Unreadable("H_O1", "O9007", path="x"),
    "unrelated": lambda: FakeMedia("H_O1", "O9007", path="other.jpg", checksum="00"),
}


@pytest.mark.parametrize("case", sorted(_DUPLICATE_CASES))
def test_m9_the_duplicate_scan_agrees_with_the_writers_twin(
    case: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The package (``_media_held`` through ``resolve_nodes``) and the writer
    (``_media_duplicate`` through ``media_befores``) give the same refusal text."""
    disk = FakeDisk()
    disk.file("Sub", "a.jpg", data=JPEG)
    tree = MediaTree(
        Holder("H_C1", "C9001", "citation"), held=(_DUPLICATE_CASES[case](),), mediapath=nt_base()
    )
    entry = dict(id="m1", path="Sub/a.jpg", sha256=sha256_of(JPEG), attach_to=["c1"])
    graph = dict(citations=[dict(id="c1", gramps_id="C9001")], media=[entry])
    accessor.bind(FakeDbState(db=tree))
    monkeypatch.setattr(accessor, "_media_environment", lambda: (disk.file_system(), "nt", None))
    try:
        ours = accessor.resolve_nodes(graph).refusal()
    finally:
        accessor.forget()
    install_media_gramps(monkeypatch, Log())
    monkeypatch.setattr(WRITER, "_media_files", disk.writer_files)
    monkeypatch.setattr(WRITER, "_media_flavour", lambda: "nt")
    bound = dict(graph, media=[dict(entry, matched=media.resolve_base(nt_base(), "nt").digest)])
    try:
        WRITER.media_befores(DbState(tree), bound, None)
        theirs = None
    except WRITER.StaleMedia as stale:
        theirs = str(stale)
    assert ours == theirs, case
    expected = {
        "private attribute on public media": media.ALREADY_HELD,
        "public attribute": media.ALREADY_HELD + " as O9007",
        "private media by path": media.ALREADY_HELD,
        "public media by md5": media.ALREADY_HELD + " as O9007",
        "unreadable record": media.NOT_CHECKED,
    }.get(case)
    assert ours == (None if expected is None else f"media 'm1': {expected}. Nothing was written.")


# ---------------------------------------------------------------------------
# M9 fix round 4: a drive-root base lists the drive's ROOT, never its current folder
# ---------------------------------------------------------------------------

_Q = "Q" + ":"
_UNC_ROOT = BACKSLASH * 2 + "nas" + BACKSLASH + "share"
_Y4_BASES = [
    # (raw base, flavour, first folder listed, path of Sub/a.jpg)
    (_Q + BACKSLASH, "nt", _Q + BACKSLASH, _Q + BACKSLASH + "Sub" + BACKSLASH + "a.jpg"),
    (_Q + "/", "nt", _Q + BACKSLASH, _Q + BACKSLASH + "Sub" + BACKSLASH + "a.jpg"),
    (
        _Q + BACKSLASH + "Archive",
        "nt",
        _Q + BACKSLASH + "Archive",
        BACKSLASH.join([_Q, "Archive", "Sub", "a.jpg"]),
    ),
    (_UNC_ROOT, "nt", _UNC_ROOT + BACKSLASH, BACKSLASH.join([_UNC_ROOT, "Sub", "a.jpg"])),
    (
        _UNC_ROOT + BACKSLASH + "Archive",
        "nt",
        _UNC_ROOT + BACKSLASH + "Archive",
        BACKSLASH.join([_UNC_ROOT, "Archive", "Sub", "a.jpg"]),
    ),
    ("/", "posix", "/", "/Sub/a.jpg"),
    ("/archive", "posix", "/archive", "/archive/Sub/a.jpg"),
]


class _RecordingDisk:
    """A file system that records every call: one folder holding ``a.jpg``.

    ⭐ No real disk is touched, so what is listed cannot depend on this machine's
    current folder on any drive."""

    def __init__(self) -> None:
        self.listed: list[str] = []
        self.statted: list[str] = []
        self.opened: list[str] = []

    def lstat(self, path: str) -> Any:
        import stat as stat_module

        from tests.fixtures.media import FakeStat

        self.statted.append(path)
        return FakeStat(stat_module.S_IFREG | 0o644, size=len(JPEG))

    def listdir(self, path: str) -> list[str]:
        self.listed.append(path)
        return ["a.jpg"]

    def open(self, path: str) -> Any:
        import io

        self.opened.append(path)
        return io.BytesIO(JPEG)


@pytest.mark.parametrize("raw", [_Q + BACKSLASH, _Q + "/"])
def test_y4_a_drive_root_base_lists_the_root(raw: str) -> None:
    ours = _RecordingDisk()
    media.check_file(
        media.resolve_base(raw, "nt"),
        ("a.jpg",),
        "nt",
        media.FileSystem(lstat=ours.lstat, listdir=ours.listdir, open=ours.open),
        refused=frozenset(),
    )
    theirs = _RecordingDisk()
    WRITER.media_check_file(
        WRITER.media_base(raw, "nt"),
        ("a.jpg",),
        "nt",
        (theirs.lstat, theirs.listdir, theirs.open),
        frozenset(),
    )
    for disk in (ours, theirs):
        assert disk.listed == [_Q + BACKSLASH], raw
        assert disk.statted == [_Q + BACKSLASH + "a.jpg"], raw
        assert disk.opened == [_Q + BACKSLASH + "a.jpg"], raw


@pytest.mark.parametrize(
    ("raw", "flavour", "listed", "file"), _Y4_BASES, ids=[row[0] for row in _Y4_BASES]
)
def test_y4_listing_targets_and_file_paths_per_base(
    raw: str, flavour: str, listed: str, file: str
) -> None:
    resolved = media.resolve_base(raw, flavour)
    assert media._os_path(resolved, (), flavour) == listed
    assert media._os_path(resolved, ("Sub", "a.jpg"), flavour) == file


@pytest.mark.parametrize(("raw", "flavour"), [(row[0], row[1]) for row in _Y4_BASES])
def test_m9_the_os_path_agrees_with_the_writers_twin(raw: str, flavour: str) -> None:
    resolved = media.resolve_base(raw, flavour)
    twin = WRITER.media_base(raw, flavour)
    for parts in [(), ("a.jpg",), ("Sub", "a.jpg")]:
        assert media._os_path(resolved, parts, flavour) == WRITER._media_os_path(
            twin, parts, flavour
        ), (raw, parts)


# ---------------------------------------------------------------------------
# #364: a link count of 0 is accepted only where the drive says it has no hard links
# ---------------------------------------------------------------------------

_SUB_A = ("Sub", "a.jpg")


def _ours(disk: FakeDisk, files: Any = None) -> Any:
    try:
        facts = media.check_file(
            media.resolve_base(disk.root, disk.flavour),
            _SUB_A,
            disk.flavour,
            disk.file_system() if files is None else files,
            refused=frozenset(),
        )
    except media.MediaRefused as refusal:
        return refusal.rule
    return (facts.size, facts.sha256, facts.md5)


def _theirs(disk: FakeDisk, files: Any = None) -> Any:
    try:
        return WRITER.media_check_file(
            WRITER.media_base(disk.root, disk.flavour),
            _SUB_A,
            disk.flavour,
            disk.writer_files() if files is None else files,
            frozenset(),
        )
    except WRITER.MediaRefused as refusal:
        return refusal.rule


def test_364_a_count_of_0_on_a_drive_without_hard_links_is_accepted() -> None:
    disk = FakeDisk("nt", hard_links=False)
    disk.file(*_SUB_A, data=JPEG, nlink=0)
    expected = (len(JPEG), sha256_of(JPEG), md5_of(JPEG))
    assert _ours(disk) == expected
    assert _theirs(disk) == expected
    # ⭐ The drive is asked about the file's own path, the one ``open`` reads.
    assert disk.asked == [disk.path(*_SUB_A)] * 2


@pytest.mark.parametrize("answer", [True, NO_ANSWER], ids=["has hard links", "no answer"])
def test_364_a_count_of_0_on_a_drive_that_does_not_say_no_is_unreported(answer: Any) -> None:
    disk = FakeDisk("nt", hard_links=answer)
    disk.file(*_SUB_A, nlink=0)
    assert _ours(disk) == media.LINKS_UNREPORTED
    assert _theirs(disk) == media.LINKS_UNREPORTED


def test_364_a_count_of_0_with_no_way_to_ask_is_unreported_never_missing() -> None:
    """Y1 and Y2: a 3-field ``FileSystem`` and a 3-tuple ask nothing and refuse."""
    disk = FakeDisk("nt")
    disk.file(*_SUB_A, nlink=0)
    three_fields = media.FileSystem(lstat=disk.lstat, listdir=disk.listdir, open=disk.open)
    assert three_fields.hard_links is None
    assert _ours(disk, three_fields) == media.LINKS_UNREPORTED
    assert _theirs(disk, (disk.lstat, disk.listdir, disk.open)) == media.LINKS_UNREPORTED
    assert disk.reads == 0


def test_364_a_failing_question_is_unreported_and_names_no_path() -> None:
    disk = FakeDisk("nt")
    disk.file(MARKER, "a.jpg", nlink=0)

    def fails(path: str) -> bool:
        raise OSError(5, "denied", path)

    refusals = []
    for call in (
        lambda: media.check_file(
            media.resolve_base(disk.root, "nt"),
            (MARKER, "a.jpg"),
            "nt",
            media.FileSystem(disk.lstat, disk.listdir, disk.open, hard_links=fails),
            refused=frozenset(),
        ),
        lambda: WRITER.media_check_file(
            WRITER.media_base(disk.root, "nt"),
            (MARKER, "a.jpg"),
            "nt",
            (disk.lstat, disk.listdir, disk.open, fails),
            frozenset(),
        ),
    ):
        try:
            call()
        except (media.MediaRefused, WRITER.MediaRefused) as refusal:
            refusals.append(refusal)
    assert [refusal.rule for refusal in refusals] == [media.LINKS_UNREPORTED] * 2
    for refusal in refusals:
        assert MARKER not in str(refusal) and refusal.__cause__ is None


def test_364_posix_rules_never_accept_a_count_of_0() -> None:
    disk = FakeDisk("posix", hard_links=False)
    disk.file(*_SUB_A, nlink=0)
    assert _ours(disk) == media.LINKS_UNREPORTED
    assert _theirs(disk) == media.LINKS_UNREPORTED
    assert disk.asked == []


@pytest.mark.parametrize("flavour", media.FLAVOURS)
def test_364_a_count_of_2_is_a_second_name_and_the_drive_is_not_asked(flavour: str) -> None:
    disk = FakeDisk(flavour, hard_links=False)
    disk.file(*_SUB_A, nlink=2)
    assert _ours(disk) == media.SECOND_NAME
    assert _theirs(disk) == media.SECOND_NAME
    assert disk.asked == []


@pytest.mark.parametrize("answer", [True, False, NO_ANSWER])
@pytest.mark.parametrize("flavour", media.FLAVOURS)
def test_364_a_count_of_1_never_asks_the_drive(flavour: str, answer: Any) -> None:
    disk = FakeDisk(flavour, hard_links=answer)
    disk.file(*_SUB_A, data=JPEG)
    assert _ours(disk) == _theirs(disk) == (len(JPEG), sha256_of(JPEG), md5_of(JPEG))
    assert disk.asked == []


@pytest.mark.parametrize(
    "answer", [False, True, NO_ANSWER, None], ids=["says no", "says yes", "no answer", "no 4th"]
)
@pytest.mark.parametrize("flavour", media.FLAVOURS)
def test_m9_the_count_of_0_rule_agrees_with_the_writers_twin(flavour: str, answer: Any) -> None:
    disk = FakeDisk(flavour, hard_links=answer)
    disk.file(*_SUB_A, data=JPEG, nlink=0)
    ours, theirs = _ours(disk), _theirs(disk)
    assert ours == theirs
    if flavour == "nt" and answer is False:
        assert ours == (len(JPEG), sha256_of(JPEG), md5_of(JPEG))
    else:
        assert ours == media.LINKS_UNREPORTED


def test_m9_the_hard_link_flag_is_the_same_in_both_copies() -> None:
    assert media.FILE_SUPPORTS_HARD_LINKS == 0x00400000
    assert WRITER.FILE_SUPPORTS_HARD_LINKS == media.FILE_SUPPORTS_HARD_LINKS


def test_364_the_real_file_systems_ask_the_drive() -> None:
    assert media.real_file_system().hard_links is media.volume_has_hard_links
    files = WRITER._media_files()
    assert len(files) == 4 and files[3] is WRITER._media_volume_has_hard_links


@windows_only
def test_364_the_real_call_finds_hard_links_on_ntfs(tmp_path: Path) -> None:
    target = tmp_path / "a.jpg"
    target.write_bytes(b"invented")
    assert media.volume_has_hard_links(str(target)) is True
    assert WRITER._media_volume_has_hard_links(str(target)) is True
    missing = str(tmp_path / "not-there.jpg")
    assert media.volume_has_hard_links(missing) is None
    assert WRITER._media_volume_has_hard_links(missing) is None


@pytest.mark.skipif(sys.platform == "win32", reason="the off-Windows answer, on other runners")
def test_364_off_windows_the_drive_is_never_said_to_lack_hard_links(tmp_path: Path) -> None:
    target = tmp_path / "a.jpg"
    target.write_bytes(b"invented")
    assert media.volume_has_hard_links(str(target)) is None
    assert WRITER._media_volume_has_hard_links(str(target)) is None
