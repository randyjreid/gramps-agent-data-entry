"""M9 M8: ``read_record`` on a media object and on a citation (Y3, OQ-11).

⭐ **A referrer appears only through a PUBLIC reference to a PUBLIC media object,
for every backlink class.** ``find_backlink_handles`` names the holder of a
private ``MediaRef`` too (measured in step 0), so a read trusting it would name
a record the tree hides; the fake below does exactly what Gramps does.

⛔ No read hashes a file, and a full stored path is shown as its file name.

⚠️ Every name, ID and path is invented.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from gramps_live_api.host import accessor, reads
from tests.fixtures.host import FakeDbState
from tests.fixtures.media import (
    FakeMedia,
    FakeMediaRef,
    Holder,
    MediaTree,
    md5_of,
    nt_base,
    nt_path,
    posix_base,
)

DIGEST = "ab" * 32
CLASSES = ["citation", "event", "person", "family", "place", "source"]


@pytest.fixture
def bind() -> Iterator[Any]:
    def install(tree: MediaTree) -> None:
        accessor.bind(FakeDbState(db=tree))

    yield install
    accessor.forget()


def held(**overrides: Any) -> FakeMedia:
    fields: dict[str, Any] = dict(
        path="Sub/oath.jpg",
        checksum=md5_of(b"x"),
        description="Oath page",
        mime="image/jpeg",
        sha256=DIGEST,
    )
    fields.update(overrides)
    return FakeMedia("H_O1", "O9001", **fields)


def section(record: reads.Record, name: str) -> reads.Found:
    return dict(record.sections)[name]


# ---------------------------------------------------------------------------
# A media object
# ---------------------------------------------------------------------------


def test_m8_a_media_object_reads_its_path_type_digests_and_referrers(bind: Any) -> None:
    tree = MediaTree(
        Holder("H_C1", "C9001", "citation", refs=(FakeMediaRef("H_O1"),)), held=(held(),)
    )
    bind(tree)
    record = accessor.read_record("O9001", "media")
    assert (record.found, record.kind, record.display) == (True, "media", "Oath page")
    assert record.detail == {
        "path": "Sub/oath.jpg",
        "mime": "image/jpeg",
        "date": "",
        "sha256": DIGEST,
        "checksum_md5": md5_of(b"x"),
    }
    assert [m.gramps_id for m in section(record, "referrers").matches] == ["C9001"]


def test_m8_a_media_object_is_found_without_naming_its_kind(bind: Any) -> None:
    tree = MediaTree(held=(held(),))
    bind(tree)
    assert accessor.read_record("O9001").kind == "media"


def test_m8_a_full_stored_path_shows_only_its_file_name(
    bind: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # M9 fix round 1: the read takes the host's flavour; this is the nt case.
    monkeypatch.setattr(accessor, "_read_flavour", lambda: "nt")
    tree = MediaTree(held=(held(path=nt_path("Sub", "oath.jpg"), description=""),))
    bind(tree)
    record = accessor.read_record("O9001", "media")
    assert record.detail["path"] == "oath.jpg" and record.detail["absolute"] is True
    assert record.display == "oath.jpg"
    assert "Invented-Archive" not in repr(record)


def test_m8_a_private_media_object_is_refused_by_name(bind: Any) -> None:
    bind(MediaTree(held=(held(private=True),)))
    with pytest.raises(reads.TargetIsPrivate, match="media O9001"):
        accessor.read_record("O9001", "media")


def test_m8_a_private_sha256_attribute_is_not_shown(bind: Any) -> None:
    bind(MediaTree(held=(held(sha256_private=True),)))
    assert accessor.read_record("O9001", "media").detail["sha256"] == ""


@pytest.mark.parametrize("kind", CLASSES)
def test_m8_y3_every_class_is_listed_through_a_public_reference(bind: Any, kind: str) -> None:
    tree = MediaTree(Holder("H_X1", "X9001", kind, refs=(FakeMediaRef("H_O1"),)), held=(held(),))
    bind(tree)
    referrers = section(accessor.read_record("O9001", "media"), "referrers")
    assert [m.gramps_id for m in referrers.matches] == ["X9001"]


@pytest.mark.parametrize("kind", CLASSES)
def test_m8_y3_a_public_record_holding_only_a_private_reference_is_absent(
    bind: Any, kind: str
) -> None:
    """NC10's target: checking only the record's privacy would list it."""
    tree = MediaTree(
        Holder("H_X1", "X9001", kind, refs=(FakeMediaRef("H_O1", private=True),)),
        held=(held(),),
    )
    bind(tree)
    referrers = section(accessor.read_record("O9001", "media"), "referrers")
    assert referrers.matches == () and referrers.matched == 0


@pytest.mark.parametrize("kind", CLASSES)
def test_m8_y3_a_private_record_is_absent_and_not_counted(bind: Any, kind: str) -> None:
    tree = MediaTree(
        Holder("H_X1", "X9001", kind, refs=(FakeMediaRef("H_O1"),), private=True),
        Holder("H_C1", "C9001", "citation", refs=(FakeMediaRef("H_O1"),)),
        held=(held(),),
    )
    bind(tree)
    referrers = section(accessor.read_record("O9001", "media"), "referrers")
    assert [m.gramps_id for m in referrers.matches] == ["C9001"] and referrers.matched == 1


def test_m8_y3_a_public_note_linking_the_media_is_listed_and_a_private_one_is_not(
    bind: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    tree = MediaTree(
        Holder("H_N1", "N9001", "note"),
        Holder("H_N2", "N9002", "note", private=True),
        held=(held(),),
    )
    monkeypatch.setattr(
        tree, "find_backlink_handles", lambda handle: [("Note", "H_N1"), ("Note", "H_N2")]
    )
    bind(tree)
    referrers = section(accessor.read_record("O9001", "media"), "referrers")
    assert [m.gramps_id for m in referrers.matches] == ["N9001"]


def test_m8_y3_another_class_or_a_failed_fetch_is_absent(
    bind: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    tree = MediaTree(held=(held(),))
    monkeypatch.setattr(
        tree,
        "find_backlink_handles",
        lambda handle: [("Repository", "H_R1"), ("Citation", "H_GONE"), ("Tag", "H_T")],
    )
    bind(tree)
    referrers = section(accessor.read_record("O9001", "media"), "referrers")
    assert referrers.matches == () and referrers.matched == 0


def test_m8_no_read_opens_a_file(bind: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse() -> Any:
        raise AssertionError("a read reached the disk")

    monkeypatch.setattr(accessor, "_media_environment", refuse)
    tree = MediaTree(
        Holder("H_C1", "C9001", "citation", refs=(FakeMediaRef("H_O1"),)), held=(held(),)
    )
    bind(tree)
    accessor.read_record("O9001", "media")
    accessor.read_record("C9001", "citation")


# ---------------------------------------------------------------------------
# A citation's media
# ---------------------------------------------------------------------------


def test_m8_a_citation_lists_its_media_in_its_own_order(bind: Any) -> None:
    second = FakeMedia("H_O2", "O9002", path="Sub/family.pdf", description="Family page")
    tree = MediaTree(
        Holder("H_C1", "C9001", "citation", refs=(FakeMediaRef("H_O2"), FakeMediaRef("H_O1"))),
        held=(held(), second),
    )
    bind(tree)
    found = section(accessor.read_record("C9001", "citation"), "media")
    assert [(m.gramps_id, m.display) for m in found.matches] == [
        ("O9002", "Family page"),
        ("O9001", "Oath page"),
    ]
    assert found.matches[1].detail == {
        "path": "Sub/oath.jpg",
        "description": "Oath page",
        "sha256": DIGEST,
    }


def test_m8_a_citation_leaves_out_a_private_reference_and_a_private_media(bind: Any) -> None:
    hidden = FakeMedia("H_O2", "O9002", path="x.jpg", private=True)
    tree = MediaTree(
        Holder(
            "H_C1",
            "C9001",
            "citation",
            refs=(FakeMediaRef("H_O1", private=True), FakeMediaRef("H_O2")),
        ),
        held=(held(), hidden),
    )
    bind(tree)
    found = section(accessor.read_record("C9001", "citation"), "media")
    assert found.matches == () and found.matched == 0


def test_m8_a_citation_with_no_media_has_an_empty_section(bind: Any) -> None:
    bind(MediaTree(Holder("H_C1", "C9001", "citation")))
    found = section(accessor.read_record("C9001", "citation"), "media")
    assert found.matches == () and found.matched == 0


def test_m8_a_citations_absolute_media_path_is_its_file_name(
    bind: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # M9 fix round 1: the read takes the host's flavour; this is the nt case.
    monkeypatch.setattr(accessor, "_read_flavour", lambda: "nt")
    tree = MediaTree(
        Holder("H_C1", "C9001", "citation", refs=(FakeMediaRef("H_O1"),)),
        held=(held(path=nt_base() + "\\oath.jpg"),),
    )
    bind(tree)
    (row,) = section(accessor.read_record("C9001", "citation"), "media").matches
    assert row.detail["path"] == "oath.jpg" and row.detail["absolute"] is True


_BACKSLASH = chr(92)
_DRIVE_ROOTED = "C" + ":" + "/x.jpg"
"""A name a posix folder called ``C:`` can hold; assembled, as the guard requires."""


@pytest.mark.parametrize(
    "stored", [_DRIVE_ROOTED, _BACKSLASH + "x.jpg", "Sub" + _BACKSLASH + "x.jpg"]
)
def test_m8_under_posix_a_name_holding_a_backslash_or_colon_is_relative(
    bind: Any, monkeypatch: pytest.MonkeyPatch, stored: str
) -> None:
    """M9 fix round 1: under posix these are relative names, shown in full."""
    monkeypatch.setattr(accessor, "_read_flavour", lambda: "posix")
    bind(MediaTree(held=(held(path=stored, description=""),)))
    record = accessor.read_record("O9001", "media")
    assert record.detail["path"] == stored and "absolute" not in record.detail


@pytest.mark.parametrize(
    ("stored", "shown"),
    [(_DRIVE_ROOTED, "x.jpg"), (_BACKSLASH + "x.jpg", "x.jpg"), ("Sub/x.jpg", "Sub/x.jpg")],
)
def test_m8_under_nt_an_anchored_path_keeps_its_file_name_only(
    bind: Any, monkeypatch: pytest.MonkeyPatch, stored: str, shown: str
) -> None:
    monkeypatch.setattr(accessor, "_read_flavour", lambda: "nt")
    bind(MediaTree(held=(held(path=stored, description=""),)))
    record = accessor.read_record("O9001", "media")
    assert record.detail["path"] == shown
    assert record.detail.get("absolute", False) is (shown != stored)


def test_m8_a_posix_absolute_path_keeps_its_file_name_only(
    bind: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(accessor, "_read_flavour", lambda: "posix")
    bind(MediaTree(held=(held(path=posix_base() + "/Sub/oath.jpg", description=""),)))
    record = accessor.read_record("O9001", "media")
    assert record.detail["path"] == "oath.jpg" and record.detail["absolute"] is True


_DRIVE = "C" + ":"
"""A drive letter and colon, assembled, as the guard requires."""


@pytest.mark.parametrize("stored", [_DRIVE + "dir/x.jpg", _DRIVE + "x.jpg"])
def test_m8_under_nt_a_drive_relative_path_is_shown_in_full(
    bind: Any, monkeypatch: pytest.MonkeyPatch, stored: str
) -> None:
    """M9 fix round 2 (Codex r2 [P2]): a drive letter with no separator after it
    is not rooted (Gramps' ``isabs`` agrees), so it is shown in full with no
    ``absolute``, exactly as before fix round 1."""
    monkeypatch.setattr(accessor, "_read_flavour", lambda: "nt")
    bind(MediaTree(held=(held(path=stored, description=""),)))
    record = accessor.read_record("O9001", "media")
    assert record.detail["path"] == stored and "absolute" not in record.detail


@pytest.mark.parametrize("stored", [_DRIVE + "dir/x.jpg", _DRIVE + "x.jpg"])
def test_m8_under_posix_a_drive_shaped_relative_path_is_shown_in_full(
    bind: Any, monkeypatch: pytest.MonkeyPatch, stored: str
) -> None:
    monkeypatch.setattr(accessor, "_read_flavour", lambda: "posix")
    bind(MediaTree(held=(held(path=stored, description=""),)))
    record = accessor.read_record("O9001", "media")
    assert record.detail["path"] == stored and "absolute" not in record.detail


@pytest.mark.parametrize(
    "stored", [_DRIVE + "/dir/x.jpg", _DRIVE + _BACKSLASH + "dir" + _BACKSLASH + "x.jpg"]
)
def test_m8_under_nt_a_rooted_drive_path_shows_its_file_name_only(
    bind: Any, monkeypatch: pytest.MonkeyPatch, stored: str
) -> None:
    monkeypatch.setattr(accessor, "_read_flavour", lambda: "nt")
    bind(MediaTree(held=(held(path=stored, description=""),)))
    record = accessor.read_record("O9001", "media")
    assert record.detail["path"] == "x.jpg" and record.detail["absolute"] is True


def test_the_reads_flavour_follows_the_host() -> None:
    import os

    assert accessor._read_flavour() == ("nt" if os.name == "nt" else "posix")


# ---------------------------------------------------------------------------
# The kind lists
# ---------------------------------------------------------------------------


def test_media_is_a_record_and_a_visible_kind() -> None:
    assert "media" in accessor.RECORD_KINDS and "media" in accessor.VISIBLE_KINDS


def test_by_gramps_id_gates_a_media_object() -> None:
    public = MediaTree(held=(held(),))
    private = MediaTree(held=(held(private=True),))
    assert accessor._by_gramps_id(public, "media", "O9001")[1] is not None
    assert accessor._by_gramps_id(private, "media", "O9001") == (True, None)
    assert accessor._by_gramps_id(public, "media", "O9999") == (False, None)
