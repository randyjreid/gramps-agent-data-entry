"""Every ChildRefType, and the class's aliases, derived from Gramps' source.

⚠️ **MACHINE-GENERATED. DO NOT HAND-EDIT.** Regenerate it with
``scripts/derive_child_ref_types.py`` over an installation whose three files
match the digests below.

⚠️ **This module IS the package's copy of Gramps' child link types** (plan G4
PR 2, G4-8): ``child_relation`` compares and sets a ``ChildRef`` side by its
integer VALUE, named through this table, never through ``xml_str`` or the
translated text. The writer carries a copy, bound to this one by a test, and
refuses a ``child_relation`` graph before the transaction if the running
Gramps has drifted from it, aliases included.

⛔ The ``""`` spelling of NONE and which types an edit may set are this
project's rules, written beside it in ``host.document``, not derived here.

⚠️ **Its source is a RUNTIME, not a published standard**, as with the place-type
table: verification is re-run over an installation and diff against this file.
"""

from __future__ import annotations

SOURCE_DIGESTS: tuple[tuple[str, str], ...] = (
    ("gramps-version", "b3bf7ac5e561b93af3e9a195f2844e8d8248d29556a0043629af523767cf3e02"),
    ("gramps-childreftype", "4ff7ab09032360982d4e30a91350c44476d7df0fbd0579c7282832a5626ca607"),
    ("gramps-grampstype", "fcab9f771f6960c0d3c3d8365165c36c9d6676d94f4acfedfce961c715cd6c7a"),
)
"""Each file this was derived from, and the SHA-256 it was read from."""

GRAMPS_VERSION_TUPLE: tuple[int, ...] = (6, 0, 8)
"""What the installation this was derived from says Gramps IS."""

GRAMPS_PACKAGING_VERSION: str = "AIO64-6.0.8--1"
"""What the installer called the build, or empty where nothing states one."""

CHILD_REF_TYPES: tuple[tuple[str, int, str], ...] = (
    ("NONE", 0, "None"),
    ("BIRTH", 1, "Birth"),
    ("ADOPTED", 2, "Adopted"),
    ("STEPCHILD", 3, "Stepchild"),
    ("SPONSORED", 4, "Sponsored"),
    ("FOSTER", 5, "Foster"),
    ("UNKNOWN", 6, "Unknown"),
    ("CUSTOM", 7, "Custom"),
)
"""``(attribute, value, untranslated name)`` per ``_DATAMAP`` row, in order."""

CHILD_REF_ALIASES: tuple[tuple[str, int], ...] = (
    ("_CUSTOM", 7),
    ("_DEFAULT", 1),
)
"""``(alias, value)``: the custom value, and the value on creation."""
