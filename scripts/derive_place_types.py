r"""Derive the frozen place-type table from an installed Gramps' own source.

Run this by hand, never in CI. It reads two files out of one **installation
root** and prints ``_place_types.py`` on standard output:

    python scripts/derive_place_types.py <installation root> \
        > src/gramps_live_api/core/_place_types.py

⚠️ **On Windows, redirect through ``cmd /c`` or a POSIX shell, never through
PowerShell's ``>``**, which prepends a UTF-8 BOM (issue #47). The output is CRLF
on Windows however it is redirected, which is Python's own stdout translation;
compare the re-derivation against the file in the WORKING TREE, not against
``git show``.

⭐ **The note-type derivation's pattern, applied to ``PlaceType``.** Same two
files (``gramps/version.py`` for the version, the type's own module for the
rows), same refusal to carry a typed literal for anything the files state, same
``ast`` reading rather than a regexp, and the same fail-closed rule: any element
of the declared list it cannot read stops the run and names the line.

⚠️ **One difference from ``NoteType``, and it is Gramps' rather than ours.**
``PlaceType`` declares ONE list, ``_DATAMAP``, where ``NoteType`` splits its rows
into ``_DATAMAPREAL`` and ``_DATAMAPIGNORE``. Every row is offered wherever a
place's type is edited, so the accepted set is that one list less ``CUSTOM``
and ``UNKNOWN`` -- the same two rows, excluded for the same two reasons.

Verification: re-run over the same installation root and diff against
``src/gramps_live_api/core/_place_types.py`` in the working tree. It was run
that way when the committed table was made and the diff was empty.
"""

from __future__ import annotations

import ast
import hashlib
import sys
from pathlib import Path

INSTALLATION_FILES: tuple[tuple[str, str], ...] = (
    ("gramps-version", "gramps/version.py"),
    ("gramps-placetype", "gramps/gen/lib/placetype.py"),
)
"""Each file this reads, labelled, relative to the installation root.

⚠️ Labels rather than the root in the committed table: the table is tracked
content in a public repository, and the root is a path on somebody's machine.
"""

CLASS_NAME = "PlaceType"
"""The class whose list is the whole vocabulary."""

DATAMAP_LIST = "_DATAMAP"
"""The one list ``PlaceType`` declares its rows in."""

EXCLUDED_FROM_ACCEPTED: tuple[str, ...] = ("CUSTOM", "UNKNOWN")
"""The two rows the accepted set is computed by REMOVING.

``CUSTOM`` is the door a custom place type would come through, and a word that
is not in Gramps' list is refused rather than invented as one. ``UNKNOWN`` is
what Gramps holds when nobody chose; a caller wanting that leaves ``type`` out.
Both stay in the table, only out of the accepted set.
"""

TRANSLATION_CALL = "_"
"""What ``placetype.py`` binds ``glocale.translation.gettext`` to."""


def parsed(text: str, source: str) -> ast.Module:
    """``text`` as syntax, or a refusal naming the artifact."""
    try:
        return ast.parse(text)
    except SyntaxError as failure:
        raise SystemExit(
            f"{source} is not readable as Python ({failure}) -- the derivation "
            "would silently omit everything it could not parse"
        ) from failure


def place_type_class(module: ast.Module, source: str) -> ast.ClassDef:
    """The ``PlaceType`` class node, or a refusal."""
    for node in module.body:
        if isinstance(node, ast.ClassDef) and node.name == CLASS_NAME:
            return node
    raise SystemExit(f"{source} declares no {CLASS_NAME} class, so there is nothing to derive from")


def integer_constants(class_node: ast.ClassDef) -> dict[str, int]:
    """Every class attribute assigned a plain integer literal, by name.

    ⚠️ ``_CUSTOM = CUSTOM`` and ``_DEFAULT = UNKNOWN`` assign a NAME, not a
    literal, so they never enter this mapping and no row resolves through one.
    """
    found: dict[str, int] = {}
    for node in class_node.body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        target = node.targets[0]
        if not isinstance(target, ast.Name):
            continue
        try:
            value = ast.literal_eval(node.value)
        except (ValueError, SyntaxError, TypeError):
            continue
        if isinstance(value, int) and not isinstance(value, bool):
            found[target.id] = value
    return found


def declared_list(class_node: ast.ClassDef, source: str) -> list[ast.expr]:
    """The elements of ``_DATAMAP``, or a refusal. ⛔ An absent list is not empty."""
    for node in class_node.body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        target = node.targets[0]
        if isinstance(target, ast.Name) and target.id == DATAMAP_LIST:
            if not isinstance(node.value, ast.List):
                raise SystemExit(
                    f"{CLASS_NAME}.{DATAMAP_LIST} in {source} is not a list, so the "
                    "derivation would silently omit every row it holds"
                )
            return list(node.value.elts)
    raise SystemExit(
        f"{source} declares no {CLASS_NAME}.{DATAMAP_LIST}, so the derivation would "
        "silently omit every row"
    )


def _translation_call(node: ast.expr) -> bool:
    """Is ``node`` a call to the translation function with string literals only?"""
    if not isinstance(node, ast.Call):
        return False
    if not isinstance(node.func, ast.Name) or node.func.id != TRANSLATION_CALL:
        return False
    if node.keywords or len(node.args) not in (1, 2):
        return False
    return all(
        isinstance(argument, ast.Constant) and isinstance(argument.value, str)
        for argument in node.args
    )


def row_of(
    element: ast.expr, constants: dict[str, int], lines: list[str], source: str
) -> tuple[str, int, str]:
    """One ``(NAME, _("Label"), "Key")`` element as a table row, or a refusal.

    ⛔ A declared class constant, a translation call of literals, a string key.
    Anything else stops the run. The translated label is a fact about a locale
    and is not carried.
    """

    def refuse() -> SystemExit:
        line_number = getattr(element, "lineno", 0)
        quoted_line = lines[line_number - 1].strip() if 0 < line_number <= len(lines) else ""
        return SystemExit(
            f"unread element of {CLASS_NAME}.{DATAMAP_LIST} at line {line_number} of "
            f"{source}: {quoted_line!r} -- the derivation would silently omit it"
        )

    if not isinstance(element, ast.Tuple) or len(element.elts) != 3:
        raise refuse()
    attribute, translated, key = element.elts
    if not isinstance(attribute, ast.Name) or attribute.id not in constants:
        raise refuse()
    if not _translation_call(translated):
        raise refuse()
    if not isinstance(key, ast.Constant) or not isinstance(key.value, str):
        raise refuse()
    return (attribute.id, constants[attribute.id], key.value)


def rows_of(text: str, source: str) -> list[tuple[str, int, str]]:
    """Every row of ``_DATAMAP``, in declaration order."""
    class_node = place_type_class(parsed(text, source), source)
    constants = integer_constants(class_node)
    lines = text.splitlines()
    return [
        row_of(element, constants, lines, source) for element in declared_list(class_node, source)
    ]


def version_of(text: str, source: str) -> tuple[tuple[int, ...], str]:
    """``(VERSION_TUPLE, the packaging string)`` from a ``version.py``.

    Same rule as the note-type derivation: the tuple is what Gramps IS, the last
    ``VERSION`` assigned a string literal is what an installer called it.
    """
    version_tuple: tuple[int, ...] | None = None
    packaging = ""
    for node in parsed(text, source).body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        target = node.targets[0]
        if not isinstance(target, ast.Name):
            continue
        if target.id == "VERSION_TUPLE":
            try:
                value = ast.literal_eval(node.value)
            except (ValueError, SyntaxError, TypeError):
                value = None
            if not (
                isinstance(value, tuple)
                and value
                and all(isinstance(part, int) and not isinstance(part, bool) for part in value)
            ):
                raise SystemExit(
                    f"{source} declares a VERSION_TUPLE that is not a tuple of integers"
                )
            version_tuple = tuple(value)
        if (
            target.id == "VERSION"
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        ):
            packaging = node.value.value
    if version_tuple is None:
        raise SystemExit(
            f"{source} declares no VERSION_TUPLE, so the table would carry a typed literal"
        )
    return version_tuple, packaging


# ---------------------------------------------------------------------------
# Emitting the module.
# ---------------------------------------------------------------------------

_HEADER = '''"""The place types the installed Gramps declares, derived from its own source.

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
'''


def quoted(value: str) -> str:
    """A string literal the formatter will leave alone."""
    return '"' + value + '"'


def emit(
    digests: list[tuple[str, str]],
    version_tuple: tuple[int, ...],
    packaging: str,
    rows: list[tuple[str, int, str]],
) -> str:
    """The whole generated module, formatted as the repository formats code."""
    lines = [_HEADER]

    lines.append("SOURCE_DIGESTS: tuple[tuple[str, str], ...] = (")
    for label, digest in digests:
        lines.append(f"    ({quoted(label)}, {quoted(digest)}),")
    lines.append(")")
    lines.append('"""Each file this was derived from, and the SHA-256 it was read from."""\n')

    # ⚠️ No trailing comma inside the parentheses: the formatter would explode
    # the literal, and the committed table would fail ``ruff format --check``.
    written = ", ".join(str(part) for part in version_tuple)
    if len(version_tuple) == 1:
        written += ","
    lines.append(f"GRAMPS_VERSION_TUPLE: tuple[int, ...] = ({written})")
    lines.append('"""What the installation this was derived from says Gramps IS."""\n')

    lines.append(f"GRAMPS_PACKAGING_VERSION: str = {quoted(packaging)}")
    lines.append('"""What the installer called the build, or empty where nothing states one."""\n')

    lines.append(f"DATAMAP_LIST: str = {quoted(DATAMAP_LIST)}")
    lines.append('"""The one list ``PlaceType`` declares its rows in."""\n')

    lines.append("EXCLUDED_FROM_ACCEPTED: tuple[str, ...] = (")
    for name in EXCLUDED_FROM_ACCEPTED:
        lines.append(f"    {quoted(name)},")
    lines.append(")")
    lines.append('"""The two rows carried and NOT accepted.')
    lines.append("")
    lines.append("``CUSTOM`` is the door a custom place type would come through; ``UNKNOWN``")
    lines.append("is what Gramps holds when nobody chose, which a caller gets by leaving")
    lines.append("``type`` out. Both stay in the table so a test can name them.")
    lines.append('"""\n')

    lines.append("PLACE_TYPE_ROWS: tuple[tuple[str, int, str], ...] = (")
    for attribute, value, key in rows:
        lines.append(f"    ({quoted(attribute)}, {value}, {quoted(key)}),")
    lines.append(")")
    lines.append('"""Every row of ``_DATAMAP``: attribute name, integer, key string.')
    lines.append("")
    lines.append("⚠️ The integers are recorded and used by nothing: every lookup goes")
    lines.append("through ``getattr`` on the attribute name, so a renumbering cannot")
    lines.append("silently give a place the wrong type.")
    lines.append('"""\n')

    lines.append("ACCEPTED_PLACE_TYPES: frozenset[str] = frozenset(")
    lines.append("    attribute.lower()")
    lines.append("    for attribute, _value, _key in PLACE_TYPE_ROWS")
    lines.append("    if attribute not in EXCLUDED_FROM_ACCEPTED")
    lines.append(")")
    lines.append('"""The wire vocabulary: what a caller may ask a new place to be.')
    lines.append("")
    lines.append("⭐ COMPUTED from the rows above, never listed. The wire name is the")
    lines.append("lowercased attribute name, which is what ``getattr`` resolves on Gramps'")
    lines.append("own class, as for note types.")
    lines.append('"""')
    return "\n".join(lines) + "\n"


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        raise SystemExit("usage: derive_place_types.py <gramps installation root>")
    root = Path(argv[0])
    raw = []
    for label, relative in INSTALLATION_FILES:
        path = root / relative
        if not path.is_file():
            raise SystemExit(f"the installation holds no {relative}, so there is nothing to derive")
        raw.append((label, path.read_bytes()))

    digests = [(label, hashlib.sha256(content).hexdigest()) for label, content in raw]
    texts = {label: content.decode("utf-8") for label, content in raw}

    version_tuple, packaging = version_of(texts["gramps-version"], "gramps-version")
    rows = rows_of(texts["gramps-placetype"], "gramps-placetype")

    sys.stdout.write(emit(digests, version_tuple, packaging, rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
