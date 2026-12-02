"""The place types the installed Gramps declares, derived from its own source.

⚠️ **MACHINE-GENERATED. DO NOT HAND-EDIT.** Regenerate it with
``scripts/derive_place_types.py`` over an installation whose two files match the
digests below.

⚠️ **This module IS the vocabulary** a new place's ``type`` is checked against,
and the document route imports it. The writer carries a copy, bound to this one
by a test, because the plugin may not import the package.

⚠️ **Its source is a RUNTIME, not a published standard**, as with the note-type
table: verification is re-run over an installation and diff against this file.
No derivation date is recorded, because a timestamp would make every such run
differ from the file it is checking.
"""

from __future__ import annotations

SOURCE_DIGESTS: tuple[tuple[str, str], ...] = (
    ("gramps-version", "b3bf7ac5e561b93af3e9a195f2844e8d8248d29556a0043629af523767cf3e02"),
    ("gramps-placetype", "c8da559d9d12af2f50811350ce18095267bd6762ff698372a315108f741a8447"),
)
"""Each file this was derived from, and the SHA-256 it was read from."""

GRAMPS_VERSION_TUPLE: tuple[int, ...] = (6, 0, 8)
"""What the installation this was derived from says Gramps IS."""

GRAMPS_PACKAGING_VERSION: str = "AIO64-6.0.8--1"
"""What the installer called the build, or empty where nothing states one."""

DATAMAP_LIST: str = "_DATAMAP"
"""The one list ``PlaceType`` declares its rows in."""

EXCLUDED_FROM_ACCEPTED: tuple[str, ...] = (
    "CUSTOM",
    "UNKNOWN",
)
"""The two rows carried and NOT accepted.

``CUSTOM`` is the door a custom place type would come through; ``UNKNOWN``
is what Gramps holds when nobody chose, which a caller gets by leaving
``type`` out. Both stay in the table so a test can name them.
"""

PLACE_TYPE_ROWS: tuple[tuple[str, int, str], ...] = (
    ("UNKNOWN", -1, "Unknown"),
    ("CUSTOM", 0, "Custom"),
    ("COUNTRY", 1, "Country"),
    ("STATE", 2, "State"),
    ("COUNTY", 3, "County"),
    ("CITY", 4, "City"),
    ("PARISH", 5, "Parish"),
    ("LOCALITY", 6, "Locality"),
    ("STREET", 7, "Street"),
    ("PROVINCE", 8, "Province"),
    ("REGION", 9, "Region"),
    ("DEPARTMENT", 10, "Department"),
    ("NEIGHBORHOOD", 11, "Neighborhood"),
    ("DISTRICT", 12, "District"),
    ("BOROUGH", 13, "Borough"),
    ("MUNICIPALITY", 14, "Municipality"),
    ("TOWN", 15, "Town"),
    ("VILLAGE", 16, "Village"),
    ("HAMLET", 17, "Hamlet"),
    ("FARM", 18, "Farm"),
    ("BUILDING", 19, "Building"),
    ("NUMBER", 20, "Number"),
)
"""Every row of ``_DATAMAP``: attribute name, integer, key string.

⚠️ The integers are recorded and used by nothing: every lookup goes
through ``getattr`` on the attribute name, so a renumbering cannot
silently give a place the wrong type.
"""

ACCEPTED_PLACE_TYPES: frozenset[str] = frozenset(
    attribute.lower()
    for attribute, _value, _key in PLACE_TYPE_ROWS
    if attribute not in EXCLUDED_FROM_ACCEPTED
)
"""The wire vocabulary: what a caller may ask a new place to be.

⭐ COMPUTED from the rows above, never listed. The wire name is the
lowercased attribute name, which is what ``getattr`` resolves on Gramps'
own class, as for note types.
"""
