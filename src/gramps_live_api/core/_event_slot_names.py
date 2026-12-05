"""The EventType names that fill a birth or death slot, derived from Gramps' source.

⚠️ **MACHINE-GENERATED. DO NOT HAND-EDIT.** Regenerate it with
``scripts/derive_event_slot_names.py`` over an installation whose three files
match the digests below.

⚠️ **This module IS the accessor's copy of the writer's slot rule** for a new
event (G4 PR 1): the writer's ``_event_type`` resolves an upper-cased ``type``
on ``EventType`` by attribute name, so an alias such as ``_DEFAULT`` fills the
birth slot as ``BIRTH`` does. The writer carries a copy, bound to this one by a
test, and refuses a share graph before the transaction if the running Gramps
has drifted from it.

⚠️ **Its source is a RUNTIME, not a published standard**, as with the place-type
table: verification is re-run over an installation and diff against this file.
"""

from __future__ import annotations

SOURCE_DIGESTS: tuple[tuple[str, str], ...] = (
    ("gramps-version", "b3bf7ac5e561b93af3e9a195f2844e8d8248d29556a0043629af523767cf3e02"),
    ("gramps-eventtype", "cd21dfe55e701cb44630fe5e0c6f66ae84631af52b33aed47e980d328ad0377e"),
    ("gramps-grampstype", "fcab9f771f6960c0d3c3d8365165c36c9d6676d94f4acfedfce961c715cd6c7a"),
)
"""Each file this was derived from, and the SHA-256 it was read from."""

GRAMPS_VERSION_TUPLE: tuple[int, ...] = (6, 0, 8)
"""What the installation this was derived from says Gramps IS."""

GRAMPS_PACKAGING_VERSION: str = "AIO64-6.0.8--1"
"""What the installer called the build, or empty where nothing states one."""

VITAL_SLOT_NAMES: tuple[tuple[str, str], ...] = (
    ("BIRTH", "birth"),
    ("DEATH", "death"),
    ("_DEFAULT", "birth"),
)
"""Every reachable ``EventType`` name equal to ``BIRTH`` or ``DEATH``, and its slot.

Upper-case names only, because the writer upper-cases the key; the class's
own names in declaration order, then the base's names it does not override.
"""
