"""Fake Gramps records and citations for the G4 PR 3 citation-edit tests.

⭐ **Shaped like Gramps 6.0.8, as the PR 3 probe measured it** (commit "Probe:
CITATION_FIELDS beside LINK_FIELDS", on a throwaway tree in Gramps' own
interpreter):

* a record holds its OWN ``citation_list``, and its parts (a name, an event
  reference, an attribute, ...) hold theirs, reached through
  ``get_citation_child_list``, two levels deep at most in Gramps;
* ``find_backlink_handles`` of a citation names the PRIMARY record for an
  occurrence anywhere in it, and a Note linking to it is a backlink of class
  Note (``extra_backlinks`` here);
* ``add_citation`` appends only an absent handle and returns ``False`` otherwise;
  ``set_citation_list`` keeps whatever it is given, a duplicate included;
* ``remove_citation`` deletes the row and leaves every holder's handle dangling;
  ``add_citation(..., set_gid=False)`` keeps the handle and the Gramps ID.

⛔ **Every MUTATING call is logged**, so the write-path tests can assert exactly
which calls a write makes. Reads are not logged.

⚠️ Every name and ID here is invented. Keyword arguments, never JSON-shaped
literals, because ``pii_guard`` scans committed content.
"""

from __future__ import annotations

from typing import Any

from tests.fixtures.edits import QUIET, Log
from tests.fixtures.link_edits import (
    FakeDate,
    LinkEvent,
    LinkFamily,
    LinkPerson,
    LinkRecord,
    LinkTree,
    state_of,
)


class Part:
    """A secondary object holding citations: a name, event reference, attribute, ..."""

    def __init__(
        self,
        *citations: str,
        private: bool = False,
        parts: tuple[Part, ...] = (),
        label: str = "part",
    ) -> None:
        self.citation_list = list(citations)
        self.private = private
        self.parts = list(parts)
        self.label = label

    def get_privacy(self) -> bool:
        return self.private

    def get_citation_list(self) -> list[str]:
        return self.citation_list

    def get_citation_child_list(self) -> list[Part]:
        return list(self.parts)

    def get_object_state(self) -> dict[str, Any]:
        return {
            "_class": "Part",
            "label": self.label,
            "private": self.private,
            "citation_list": self.citation_list,
            "parts": self.parts,
        }


class _Cites:
    """The ``CitationBase`` half every holder below shares, Gramps 6.0.8's logic."""

    citation_list: list[str]
    parts: list[Part]
    _log: Log
    _label: str

    def get_citation_list(self) -> list[str]:
        # ⭐ The live list, as Gramps hands it back.
        return self.citation_list

    def set_citation_list(self, handles: list[str]) -> None:
        self._log(self._label, "set_citation_list", list(handles))
        self.citation_list = handles

    def add_citation(self, handle: str) -> bool:
        self._log(self._label, "add_citation", handle)
        if handle in self.citation_list:
            return False
        self.citation_list.append(handle)
        return True

    def get_citation_child_list(self) -> list[Part]:
        return list(self.parts)

    def remove_citation_references(self, handles: list[str]) -> None:
        """Gramps' own call, which the writer must never make (NC1 relies on it).

        Measured (PR 3 probe): it removes only the FIRST own occurrence, and
        recurses into every part.
        """
        self._log(self._label, "remove_citation_references", list(handles))
        for handle in handles:
            if handle in self.citation_list:
                self.citation_list.remove(handle)

        def strip(part: Part) -> None:
            part.citation_list = [h for h in part.citation_list if h not in handles]
            for inner in part.parts:
                strip(inner)

        for part in self.parts:
            strip(part)


class CitedPerson(_Cites, LinkPerson):
    def __init__(
        self,
        handle: str,
        gramps_id: str,
        given: str,
        *citations: str,
        parts: tuple[Part, ...] = (),
        private: bool = False,
        log: Log = QUIET,
    ) -> None:
        LinkPerson.__init__(self, handle, gramps_id, given, private=private, log=log)
        self.citation_list = list(citations)
        self.parts = list(parts)
        self._label = "person"

    def get_object_state(self) -> dict[str, Any]:
        state = LinkPerson.get_object_state(self)
        state.update(citation_list=self.citation_list, parts=self.parts)
        return state


class CitedEvent(_Cites, LinkEvent):
    def __init__(
        self,
        handle: str,
        gramps_id: str,
        *citations: str,
        parts: tuple[Part, ...] = (),
        private: bool = False,
        log: Log = QUIET,
    ) -> None:
        LinkEvent.__init__(self, handle, gramps_id, private=private, log=log)
        self.citation_list = list(citations)
        self.parts = list(parts)
        self._label = "event"

    def get_object_state(self) -> dict[str, Any]:
        state = LinkEvent.get_object_state(self)
        state.update(parts=self.parts)
        return state


class CitedFamily(_Cites, LinkFamily):
    def __init__(
        self,
        handle: str,
        gramps_id: str,
        *citations: str,
        parts: tuple[Part, ...] = (),
        private: bool = False,
        log: Log = QUIET,
    ) -> None:
        LinkFamily.__init__(self, handle, gramps_id, private=private, log=log)
        self.citation_list = list(citations)
        self.parts = list(parts)
        self._label = "family"

    def get_object_state(self) -> dict[str, Any]:
        state = LinkFamily.get_object_state(self)
        state.update(citation_list=self.citation_list, parts=self.parts)
        return state


class _PlaceName:
    def __init__(self, value: str) -> None:
        self.value = value

    def get_value(self) -> str:
        return self.value


class CitedPlace(_Cites):
    def __init__(
        self,
        handle: str,
        gramps_id: str,
        name: str,
        *citations: str,
        parts: tuple[Part, ...] = (),
        private: bool = False,
        log: Log = QUIET,
    ) -> None:
        self.handle = handle
        self.gramps_id = gramps_id
        self.name = name
        self.citation_list = list(citations)
        self.parts = list(parts)
        self.private = private
        self._log = log
        self._label = "place"

    def get_handle(self) -> str:
        return self.handle

    def get_gramps_id(self) -> str:
        return self.gramps_id

    def get_privacy(self) -> bool:
        return self.private

    def get_name(self) -> _PlaceName:
        return _PlaceName(self.name)

    def get_title(self) -> str:
        return self.name

    def get_object_state(self) -> dict[str, Any]:
        return {
            "_class": "Place",
            "handle": self.handle,
            "gramps_id": self.gramps_id,
            "private": self.private,
            "citation_list": self.citation_list,
            "parts": self.parts,
        }


class TreeSource(LinkRecord):
    """A source: a title, its own privacy."""

    def __init__(self, handle: str, gramps_id: str, title: str, *, private: bool = False) -> None:
        super().__init__(handle, gramps_id, private=private)
        self.title = title

    def get_title(self) -> str:
        return self.title

    def get_author(self) -> str:
        return ""


class MediaRef:
    """A citation's media reference: the media's handle and its own privacy."""

    def __init__(self, ref: str, *, private: bool = False) -> None:
        self.ref = ref
        self.private = private

    def get_privacy(self) -> bool:
        return self.private

    def get_object_state(self) -> dict[str, Any]:
        return {"_class": "MediaRef", "ref": self.ref, "private": self.private}


class TreeCitation:
    """A ``Citation``: page, date, confidence, source, notes, media, attributes."""

    def __init__(
        self,
        handle: str,
        gramps_id: str,
        *,
        source: str = "H_S1",
        page: str = "folio 3",
        confidence: int = 2,
        notes: tuple[str, ...] = (),
        media: tuple[MediaRef, ...] = (),
        attributes: tuple[tuple[str, str], ...] = (),
        private: bool = False,
        change: int = 1700000000,
    ) -> None:
        self.handle = handle
        self.gramps_id = gramps_id
        self.source = source
        self.page = page
        self.confidence = confidence
        self.note_list = list(notes)
        self.media_list = list(media)
        self.attribute_list = [list(pair) for pair in attributes]
        self.private = private
        self.change = change
        self.date = FakeDate()

    def get_handle(self) -> str:
        return self.handle

    def get_gramps_id(self) -> str:
        return self.gramps_id

    def get_privacy(self) -> bool:
        return self.private

    def get_page(self) -> str:
        return self.page

    def set_page(self, page: str) -> None:
        self.page = page

    def get_reference_handle(self) -> str:
        return self.source

    def get_date_object(self) -> FakeDate:
        return self.date

    def get_note_list(self) -> list[str]:
        return list(self.note_list)

    def get_media_list(self) -> list[MediaRef]:
        return list(self.media_list)

    def get_object_state(self) -> dict[str, Any]:
        return {
            "_class": "Citation",
            "handle": self.handle,
            "gramps_id": self.gramps_id,
            "source_handle": self.source,
            "page": self.page,
            "confidence": self.confidence,
            "note_list": self.note_list,
            "media_list": self.media_list,
            "attribute_list": self.attribute_list,
            "private": self.private,
            "change": self.change,
            "date": self.date,
        }


def state_to_citation(state: dict[str, Any]) -> TreeCitation:
    """The test-side ``json_utils.data_to_object`` for a ``Citation``."""
    citation = TreeCitation(
        state["handle"],
        state["gramps_id"],
        source=state["source_handle"],
        page=state["page"],
        confidence=state["confidence"],
        notes=tuple(state["note_list"]),
        media=tuple(MediaRef(m["ref"], private=m["private"]) for m in state["media_list"]),
        attributes=tuple(tuple(pair) for pair in state["attribute_list"]),  # type: ignore[misc]
        private=state["private"],
        change=state["change"],
    )
    return citation


def _held(obj: Any, handle: str) -> bool:
    """Whether ``handle`` is anywhere in ``obj``: its own list or any part, any level."""
    if handle in obj.get_citation_list():
        return True
    return any(_held(part, handle) for part in obj.get_citation_child_list())


class CitationTree(LinkTree):
    """``LinkTree`` plus places, citations, sources, notes and media; backlinks walked."""

    def __init__(
        self,
        *records: Any,
        log: Log = QUIET,
        backlinks_fail: bool = False,
        extra_backlinks: dict[str, list[tuple[str, str]]] | None = None,
    ) -> None:
        super().__init__(
            *records, log=log, backlinks_fail=backlinks_fail, extra_backlinks=extra_backlinks
        )
        self.places = {r.handle: r for r in records if isinstance(r, CitedPlace)}
        self.citations = {r.handle: r for r in records if isinstance(r, TreeCitation)}

    # reads
    def get_place_from_handle(self, handle: str) -> Any:
        return self.places.get(handle) or self.others.get(handle)

    def get_place_from_gramps_id(self, gramps_id: str) -> Any:
        return next((p for p in self.places.values() if p.gramps_id == gramps_id), None)

    def get_citation_from_handle(self, handle: str) -> Any:
        return self.citations.get(handle)

    def get_citation_from_gramps_id(self, gramps_id: str) -> Any:
        return next((c for c in self.citations.values() if c.gramps_id == gramps_id), None)

    def get_source_from_handle(self, handle: str) -> Any:
        return self.others.get(handle)

    def get_source_from_gramps_id(self, gramps_id: str) -> Any:
        """A ``source`` node naming an existing source resolves (Codex r1, #328's netting)."""
        return next(
            (
                o
                for o in self.others.values()
                if isinstance(o, TreeSource) and o.gramps_id == gramps_id
            ),
            None,
        )

    def get_media_from_handle(self, handle: str) -> Any:
        return self.others.get(handle)

    def find_backlink_handles(self, handle: str) -> list[tuple[str, str]]:
        """Every record holding ``handle`` anywhere, by its PRIMARY class (PR 3 probe)."""
        if self.backlinks_fail:
            raise RuntimeError("the reference table could not be read")
        found: list[tuple[str, str]] = []
        for class_name, table in (
            ("Person", self.people),
            ("Event", self.events),
            ("Family", self.families),
            ("Place", self.places),
        ):
            for record in table.values():
                if _held(record, handle):
                    found.append((class_name, record.handle))
        return found + list(self.extra_backlinks.get(handle, []))

    # writes
    def commit_place(self, place: CitedPlace, _trans: Any) -> None:
        self.log("tree", "commit_place", place.gramps_id)

    def remove_citation(self, handle: str, _trans: Any) -> None:
        self.log("tree", "remove_citation", self.citations[handle].gramps_id)
        del self.citations[handle]

    def add_citation(self, citation: TreeCitation, _trans: Any, set_gid: bool = True) -> str:
        """Gramps' ``_add_base``: a set handle is kept; ``set_gid=False`` keeps the ID."""
        self.log("tree", "add_citation", citation.gramps_id or "(new)")
        if set_gid or not citation.gramps_id:
            citation.gramps_id = f"C{len(self.citations) + 900:04d}"
        self.citations[citation.handle] = citation
        return citation.handle


def citation_world(log: Log = QUIET, **extra: Any) -> CitationTree:
    """A duplicate pair, C9001 (kept) and C9002 (the duplicate), and their holders.

    * family F9001 cites C9002 in its own list (the T8 shape);
    * person I9001 cites C9002 in its own list, and C9003 in an alternate name;
    * event E9001 cites C9001 in its own list;
    * place P9001 cites nothing;
    * C9002's source S9001 is public; it carries note N9001 and media O9001.
    """
    records: list[Any] = [
        TreeSource("H_S1", "S9001", "Larkspur parish register"),
        LinkRecord("H_N1", "N9001"),
        LinkRecord("H_O1", "O9001"),
        TreeCitation("H_C1", "C9001", page="folio 3"),
        TreeCitation("H_C2", "C9002", page="folio 3", notes=("H_N1",), media=(MediaRef("H_O1"),)),
        TreeCitation("H_C3", "C9003", page="folio 7"),
        CitedFamily("H_F1", "F9001", "H_C2", log=log),
        CitedPerson(
            "H_P1",
            "I9001",
            "Quorvane",
            "H_C2",
            parts=(Part("H_C3", label="alternate name"),),
            log=log,
        ),
        CitedEvent("H_E1", "E9001", "H_C1", log=log),
        CitedPlace("H_PL1", "P9001", "Ashenmoor", log=log),
    ]
    records.extend(extra.get("more", ()))
    return CitationTree(*records, log=log)


def snapshot(tree: CitationTree) -> Any:
    """Every holder and citation, whole, for before/after comparison."""
    return tuple(
        {handle: state_of(record) for handle, record in sorted(table.items())}
        for table in (tree.people, tree.events, tree.families, tree.places, tree.citations)
    )
