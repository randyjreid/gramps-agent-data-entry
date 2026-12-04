"""The name types the installed Gramps declares, derived from its own source.

⚠️ **MACHINE-GENERATED. DO NOT HAND-EDIT.** Regenerate it with
``scripts/derive_name_types.py`` over an installation whose two files match the
digests below.

⚠️ **This module IS the vocabulary** an alternate name's ``type`` is checked
against, and the document route imports it. The writer carries a copy, bound to
this one by a test, because the plugin may not import the package.

⚠️ **Its source is a RUNTIME, not a published standard**, as with the note-type
table: verification is re-run over an installation and diff against this file.
No derivation date is recorded, because a timestamp would make every such run
differ from the file it is checking.
"""

from __future__ import annotations

SOURCE_DIGESTS: tuple[tuple[str, str], ...] = (
    ("gramps-version", "b3bf7ac5e561b93af3e9a195f2844e8d8248d29556a0043629af523767cf3e02"),
    ("gramps-nametype", "26d23bda6cb1bea6b072a9100b004dca76368c62537b3c031ae405e64062e9fd"),
)
"""Each file this was derived from, and the SHA-256 it was read from."""

GRAMPS_VERSION_TUPLE: tuple[int, ...] = (6, 0, 8)
"""What the installation this was derived from says Gramps IS."""

GRAMPS_PACKAGING_VERSION: str = "AIO64-6.0.8--1"
"""What the installer called the build, or empty where nothing states one."""

DATAMAP_LIST: str = "_DATAMAP"
"""The one list ``NameType`` declares its rows in."""

EXCLUDED_FROM_ACCEPTED: tuple[str, ...] = (
    "CUSTOM",
    "UNKNOWN",
)
"""The two rows carried and NOT accepted.

``CUSTOM`` is the door a custom name type would come through; ``UNKNOWN``
is not a type anybody chooses for a name they are adding. Both stay in
the table so a test can name them.
"""

NAME_TYPE_ROWS: tuple[tuple[str, int, str], ...] = (
    ("UNKNOWN", -1, "Unknown"),
    ("CUSTOM", 0, "Custom"),
    ("AKA", 1, "Also Known As"),
    ("BIRTH", 2, "Birth Name"),
    ("MARRIED", 3, "Married Name"),
)
"""Every row of ``_DATAMAP``: attribute name, integer, key string.

⚠️ The integers are recorded and used by nothing: the writer resolves a
key to its attribute NAME and then ``getattr``, so a renumbering cannot
silently give a name the wrong type.
"""

ACCEPTED_NAME_TYPES: frozenset[str] = frozenset(
    key for attribute, _value, key in NAME_TYPE_ROWS if attribute not in EXCLUDED_FROM_ACCEPTED
)
"""The wire vocabulary: what an alternate name's ``type`` may be.

⭐ COMPUTED from the rows above, never listed. The wire name is the KEY,
the English string Gramps writes for the type (plan C2, OQ-10).
"""
