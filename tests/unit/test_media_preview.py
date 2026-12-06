"""M9 M7: the owner's dialog and the caller's preview for linked files.

⭐ **Every entry and every edge appears once, in the writer's order**: one block
per file in graph order, each naming every record it is linked to, from the
tree. The digest line appears only when the file was read and matched.

⛔ The caller's preview shows the caller's own path and digest, never the base
path, and marks a date as provisional (OQ-13).

⚠️ Every name, ID and path is invented.
"""

from __future__ import annotations

from typing import Any

import pytest

from gramps_live_api.core import render_guard
from gramps_live_api.host import document
from tests.fixtures.media import RESOLVED_BASE

A = "aa" * 32
B = "bb" * 32
BASE = RESOLVED_BASE


def graph(**overrides: Any) -> document.Graph:
    body: dict[str, Any] = dict(
        citations=[dict(id="c1", gramps_id="C9001")],
        events=[dict(id="e1", gramps_id="E9001")],
        media=[
            dict(id="m1", path="Sub\\oath.jpg", sha256=A, attach_to=["c1", "e1", "c1"]),
            dict(
                id="m2",
                path="Sub/family.pdf",
                sha256=B,
                attach_to=["c1"],
                description="Family page",
                date="2 Mar 1901",
            ),
        ],
    )
    body.update(overrides)
    return document.parse(body)


def resolution(*, problem: str | None = None, stored_date: str | None = "1901-03-02") -> Any:
    return document.Resolution(
        nodes=(
            document.Resolved("c1", "C9001", "citation", found=True, display="Invented register"),
            document.Resolved("e1", "E9001", "event", found=True, display="Census 1901"),
        ),
        media=(
            document.MediaState(
                "m1",
                problem=problem,
                matched="cc" * 32,
                stored="Sub/oath.jpg",
                base=BASE,
                full=BASE + "/Sub/oath.jpg",
                size=1234567,
                sha256=A,
                mime="image/jpeg",
            ),
            document.MediaState(
                "m2",
                matched="cc" * 32,
                stored="Sub/family.pdf",
                base=BASE,
                full=BASE + "/Sub/family.pdf",
                size=42,
                sha256=B,
                mime="application/pdf",
                stored_date=stored_date,
            ),
        ),
    )


def block(text: str, start: str, end: str) -> list[str]:
    lines = text.splitlines()
    first = lines.index(start)
    last = next(i for i in range(first + 1, len(lines)) if lines[i].startswith(end))
    return lines[first:last]


def flat(text: str) -> str:
    return " ".join(line.strip() for line in text.splitlines())


def test_m7_each_file_once_in_graph_order_with_every_edge_once() -> None:
    shown = document.preview(graph(), resolution())
    lines = shown.splitlines()
    assert lines[3] == document.MEDIA_HEADING
    assert "  media folder: " + BASE in lines
    media_lines = block(shown, document.MEDIA_HEADING, "ATTACHING TO EXISTING")
    blocks = [line for line in media_lines if line.startswith("  + Media (new)")]
    assert blocks == ["  + Media (new)  Sub/oath.jpg", "  + Media (new)  Sub/family.pdf"]
    linked = [line.strip() for line in media_lines if "linked to:" in line]
    assert linked == [
        "linked to: C9001  Invented register; E9001  Census 1901",
        "linked to: C9001  Invented register",
    ]


def test_m7_the_dialog_shows_the_full_path_type_size_date_title_and_digest() -> None:
    shown = document.preview(graph(), resolution())
    assert "        full path: " + BASE + "/Sub/oath.jpg" in shown
    assert "        type image/jpeg; 1,234,567 bytes" in shown
    assert "        title: oath.jpg" in shown
    assert "        title: Family page" in shown
    assert "date 1901-03-02 (as Gramps stores it)" in flat(shown)
    assert "SHA-256, read from the file when this dialog was built and matching" in flat(shown)
    assert "          " + A in shown.splitlines() and "          " + B in shown.splitlines()


def test_m7_the_digest_line_appears_only_when_it_matched() -> None:
    shown = document.preview(graph(), resolution(problem="some rule"))
    first = block(shown, "  + Media (new)  Sub/oath.jpg", "  + Media (new)  Sub/family.pdf")
    assert not [line for line in first if "SHA-256" in line or A in line]
    assert "        " + document.MEDIA_NOT_READ in first


def test_m7_without_a_resolution_nothing_claims_a_read() -> None:
    shown = document.preview(graph())
    assert "SHA-256" not in shown
    assert shown.count(document.MEDIA_NOT_READ) == 2
    assert "media folder: (not read from the tree)" in shown
    assert "(not yet read by Gramps)" in flat(shown)


def test_m7_the_default_title_is_the_writers_default_description() -> None:
    """M9 fix round 1: a stored path joins names with "/", and under posix a
    backslash is part of a name, so the title splits on "/" only, as the writer's
    default description does (``checked["stored"].split("/")[-1]``)."""
    stored = "Sub" + chr(92) + "a.jpg"
    parsed = document.parse(
        dict(
            citations=[dict(id="c1", gramps_id="C9001")],
            media=[dict(id="m1", path=stored, sha256=A, attach_to=["c1"])],
        )
    )
    state = document.MediaState("m1", matched="cc" * 32, stored=stored, sha256=A)
    shown = document.preview(parsed, document.Resolution(media=(state,)))
    assert "        title: " + stored.split("/")[-1] in shown.splitlines()
    nested = document.MediaState("m1", matched="cc" * 32, stored="Sub/a.jpg", sha256=A)
    shown = document.preview(parsed, document.Resolution(media=(nested,)))
    assert "        title: a.jpg" in shown.splitlines()


def test_m7_the_footer_stays_true() -> None:
    shown = document.preview(graph(), resolution())
    assert "Nothing already in your tree is modified. Existing objects are only" in shown


def test_the_render_guard_covers_the_media_section() -> None:
    hidden = "Family" + chr(0x200B) + " page"
    with pytest.raises(render_guard.UnrenderableTextError):
        document.preview(
            graph(
                media=[
                    dict(
                        id="m1",
                        path="a.jpg",
                        sha256=A,
                        attach_to=["c1"],
                        description=hidden,
                    )
                ]
            ),
            resolution(),
        )


def test_the_render_guard_covers_a_path() -> None:
    with pytest.raises(render_guard.UnrenderableTextError):
        document.preview(
            graph(
                media=[dict(id="m1", path="a" + chr(0x202E) + ".jpg", sha256=A, attach_to=["c1"])]
            )
        )


# ---------------------------------------------------------------------------
# The caller's preview and the summary
# ---------------------------------------------------------------------------


def test_the_callers_preview_names_its_own_paths_digests_and_targets() -> None:
    lines = document.caller_preview(graph()).splitlines()
    assert lines[:7] == [
        "LINKING FILES (nothing is copied, moved or changed on disk)",
        f"  m1  Sub\\oath.jpg  sha256 {A}",
        "      -> citation C9001, event E9001",
        f"  m2  Sub/family.pdf  sha256 {B}",
        "      -> citation C9001",
        '      date: requested "2 Mar 1901" (NOT the stored form: Gramps reads it at '
        "approval; a date it cannot read is refused)",
        "  (the dialog shows each record and the file's full path, and reads the file again)",
    ]


def test_the_callers_preview_names_a_new_citation_by_its_local_id() -> None:
    parsed = document.parse(
        dict(
            source=dict(id="s1", title="Invented register"),
            citations=[dict(id="c2", page="p. 3")],
            media=[dict(id="m1", path="a.jpg", sha256=A.upper(), attach_to=["c2"])],
        )
    )
    preview = document.caller_preview(parsed)
    assert "      -> citation c2 (new)" in preview
    assert f"sha256 {A}" in preview


def test_the_callers_preview_never_carries_the_base() -> None:
    assert "invented-archive" not in document.caller_preview(graph()).lower()


def test_the_summary_counts_media_only_when_there_are_some() -> None:
    assert document.summary(graph()) == "0 people, 1 events, 1 citations, 2 media"
    assert "media" not in document.summary(document.parse(dict(people=[dict(id="p1", given="A")])))


def test_summarise_created_counts_media() -> None:
    assert document.summarise_created({"media": ["O0001", "O0002"]}) == "2 media"
    assert document.CREATABLE[-1] == "media"
