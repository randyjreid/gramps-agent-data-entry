"""Fake Gramps families and people for the M7 PR A ``add_parent`` tests.

⭐ **Shaped like Gramps 6.0.8, as the M7 PR A step 0 probe measured it** (commit
"Probe: FAMILY_FIELDS beside CITATION_FIELDS", on a throwaway tree in Gramps'
own interpreter):

* an empty family side reads ``None``, from ``get_mother_handle`` and in
  ``object_to_dict`` alike;
* ``set_father_handle`` / ``set_mother_handle`` set the side and nothing else:
  the children's relations are untouched;
* ``Person.add_family_handle`` APPENDS a handle that is absent and does nothing
  when it is present; ``get_family_handle_list`` is the live list;
* ``Person.get_gender`` is ``FEMALE`` 0, ``MALE`` 1, ``UNKNOWN`` 2, ``OTHER`` 3.

⛔ **Every MUTATING call is logged**, so the write-path tests can assert exactly
which calls a write makes. Reads are not logged.

⚠️ Every name and ID here is invented. Keyword arguments, never JSON-shaped
literals, because ``pii_guard`` scans committed content.
"""

from __future__ import annotations

from typing import Any

from tests.fixtures.edits import QUIET, Log
from tests.fixtures.link_edits import LinkChildRef, LinkFamily, LinkPerson, LinkTree, state_of

FEMALE, MALE, UNKNOWN, OTHER = 0, 1, 2, 3


class ParentFamily(LinkFamily):
    """A ``Family`` with its two sides, Gramps 6.0.8's way (``None`` when empty)."""

    def __init__(
        self,
        handle: str,
        gramps_id: str,
        *,
        father: str | None = None,
        mother: str | None = None,
        children: tuple[LinkChildRef, ...] = (),
        private: bool = False,
        log: Log = QUIET,
    ) -> None:
        LinkFamily.__init__(self, handle, gramps_id, private=private, children=children, log=log)
        self.father_handle = father
        self.mother_handle = mother

    def get_father_handle(self) -> str | None:  # type: ignore[override]
        return self.father_handle

    def get_mother_handle(self) -> str | None:  # type: ignore[override]
        return self.mother_handle

    def set_father_handle(self, handle: str | None) -> None:
        self._log("family", "set_father_handle", handle)
        self.father_handle = handle

    def set_mother_handle(self, handle: str | None) -> None:
        self._log("family", "set_mother_handle", handle)
        self.mother_handle = handle

    def get_object_state(self) -> dict[str, Any]:
        state = LinkFamily.get_object_state(self)
        state.update(father_handle=self.father_handle, mother_handle=self.mother_handle)
        return state


class ParentPerson(LinkPerson):
    """A ``Person`` with a gender and its own family list (where it is a parent)."""

    def __init__(
        self,
        handle: str,
        gramps_id: str,
        given: str,
        *,
        gender: int = UNKNOWN,
        families: tuple[str, ...] = (),
        parent_families: tuple[str, ...] = (),
        private: bool = False,
        log: Log = QUIET,
    ) -> None:
        LinkPerson.__init__(
            self,
            handle,
            gramps_id,
            given,
            private=private,
            parent_families=parent_families,
            log=log,
        )
        self.gender = gender
        self.family_list = list(families)

    def get_gender(self) -> int:
        return self.gender

    def get_family_handle_list(self) -> list[str]:
        # ⭐ The live list, as Gramps hands it back.
        return self.family_list

    def set_family_handle_list(self, handles: list[str]) -> None:
        self._log("person", "set_family_handle_list", list(handles))
        self.family_list = handles

    def add_family_handle(self, handle: str) -> None:
        """Gramps 6.0.8 (``person.py:876-877``, measured): appends only when absent."""
        self._log("person", "add_family_handle", handle)
        if handle not in self.family_list:
            self.family_list.append(handle)

    def get_object_state(self) -> dict[str, Any]:
        state = LinkPerson.get_object_state(self)
        state.update(gender=self.gender, family_list=self.family_list)
        return state


def family_world(log: Log = QUIET) -> LinkTree:
    """M6 step 1's shape, invented: F9001 has a father and no mother.

    * F9001: father I9001, mother side empty, child I9003 (Birth to both sides);
    * I9001 (male) lists F9001; I9003 lists F9001 among its parent families;
    * I9002 (female) is the mother of F9002 and lists only F9002;
    * I9004 (male) is in no family.
    """
    return LinkTree(
        ParentPerson("H_P1", "I9001", "Orrin", gender=MALE, families=("H_F1",), log=log),
        ParentPerson("H_P2", "I9002", "Velda", gender=FEMALE, families=("H_F2",), log=log),
        ParentPerson("H_P3", "I9003", "Tamsin", parent_families=("H_F1",), log=log),
        ParentPerson("H_P4", "I9004", "Brannoc", gender=MALE, log=log),
        ParentFamily(
            "H_F1",
            "F9001",
            father="H_P1",
            children=(LinkChildRef("H_P3", "Birth", "Birth", log=log),),
            log=log,
        ),
        ParentFamily("H_F2", "F9002", mother="H_P2", log=log),
        log=log,
    )


def snapshot(tree: LinkTree) -> Any:
    """Every person and family, whole, for before/after comparison."""
    return tuple(
        {handle: state_of(record) for handle, record in sorted(table.items())}
        for table in (tree.people, tree.families)
    )


def add_parent(**over: Any) -> dict[str, Any]:
    """An ``add_parent`` as the AGENT sends it: I9002 as F9001's mother."""
    edit: dict[str, Any] = dict(
        id="a1", gramps_id="F9001", field="add_parent", person="I9002", side="mother"
    )
    edit.update(over)
    return edit
