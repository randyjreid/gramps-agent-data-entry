r"""Derive the frozen ChildRefType table: every relationship type, and the aliases.

Run this by hand, never in CI. It reads three files out of one **installation
root** and prints ``_child_ref_types.py`` on standard output:

    python scripts/derive_child_ref_types.py <installation root> \
        > src/gramps_live_api/core/_child_ref_types.py

⚠️ **On Windows, redirect through ``cmd /c`` or a POSIX shell, never through
PowerShell's ``>``**, which prepends a UTF-8 BOM (issue #47). Compare the
re-derivation against the file in the WORKING TREE, not against ``git show``.

⭐ **The event slot-name derivation's pattern, applied to a child link's type**
(plan G4 PR 2, G4-8). ``child_relation`` changes one side of a ``ChildRef`` and
compares the side's current type with the proposal's ``was``. Both read the
type's integer VALUE, never ``xml_str`` or ``str``, because the PR 2 probe
measured on 6.0.8 that a CUSTOM type whose text is "Adopted" has ``xml_str``
"Adopted", and that a value outside ``_DATAMAP`` has ``xml_str`` "Unknown". So
the table carries, for each ``_DATAMAP`` row, the attribute name, its value and
its untranslated name, and, separately, the class's aliases (``_CUSTOM``,
``_DEFAULT``), which the writer's drift check compares.

⛔ **What this does NOT derive**: the ``""`` spelling of NONE and which types an
edit may set. Those are this project's rules, written in code beside the table
(``document.CHILD_RELATION_KEYS``), never claimed as Gramps'.

Same refusal to carry a typed literal for anything the files state, same ``ast``
reading, same fail-closed rule: a ``_DATAMAP`` row whose value it cannot read,
a value with no public name, or a missing alias stops the run.

Verification: re-run over the same installation root and diff against
``src/gramps_live_api/core/_child_ref_types.py`` in the working tree.
"""

from __future__ import annotations

import ast
import hashlib
import sys
from pathlib import Path

INSTALLATION_FILES: tuple[tuple[str, str], ...] = (
    ("gramps-version", "gramps/version.py"),
    ("gramps-childreftype", "gramps/gen/lib/childreftype.py"),
    ("gramps-grampstype", "gramps/gen/lib/grampstype.py"),
)
"""Each file this reads, labelled, relative to the installation root.

⚠️ Labels rather than the root in the committed table: the table is tracked
content in a public repository, and the root is a path on somebody's machine.
"""

CLASS_NAME = "ChildRefType"
"""The class a ``ChildRef``'s ``frel`` and ``mrel`` are instances of."""

BASE_CLASS_NAME = "GrampsType"
"""Its base, whose integer attributes (``_CUSTOM``, ``_DEFAULT``) apply unless overridden."""

ALIASES: tuple[str, ...] = ("_CUSTOM", "_DEFAULT")
"""The aliases every ``GrampsType`` declares: the custom value and the value on creation."""


def parsed(text: str, source: str) -> ast.Module:
    """``text`` as syntax, or a refusal naming the artifact."""
    try:
        return ast.parse(text)
    except SyntaxError as failure:
        raise SystemExit(
            f"{source} is not readable as Python ({failure}) -- the derivation "
            "would silently omit everything it could not parse"
        ) from failure


def class_node(module: ast.Module, name: str, source: str) -> ast.ClassDef:
    """The named class node, or a refusal."""
    for node in module.body:
        if isinstance(node, ast.ClassDef) and node.name == name:
            return node
    raise SystemExit(f"{source} declares no {name} class, so there is nothing to derive from")


def integer_attributes(node: ast.ClassDef, inherited: dict[str, int]) -> list[tuple[str, int]]:
    """Every class attribute that holds an integer, in declaration order.

    A plain integer literal, or a NAME naming an integer attribute already
    declared (``_DEFAULT = BIRTH``), resolved in this class and then in the base.
    """
    found: dict[str, int] = {}
    for statement in node.body:
        if not isinstance(statement, ast.Assign) or len(statement.targets) != 1:
            continue
        target = statement.targets[0]
        if not isinstance(target, ast.Name):
            continue
        value: object
        if isinstance(statement.value, ast.Name):
            value = found.get(statement.value.id, inherited.get(statement.value.id))
        else:
            try:
                value = ast.literal_eval(statement.value)
            except (ValueError, SyntaxError, TypeError):
                continue
        if isinstance(value, int) and not isinstance(value, bool):
            found[target.id] = value
    return list(found.items())


def datamap_rows(node: ast.ClassDef, values: dict[str, int], source: str) -> list[tuple[int, str]]:
    """``(value, untranslated name)`` for each ``_DATAMAP`` row, in order. Fails closed."""
    for statement in node.body:
        if not isinstance(statement, ast.Assign) or len(statement.targets) != 1:
            continue
        target = statement.targets[0]
        if not isinstance(target, ast.Name) or target.id != "_DATAMAP":
            continue
        if not isinstance(statement.value, ast.List):
            raise SystemExit(f"{source}'s _DATAMAP is not a list literal")
        rows: list[tuple[int, str]] = []
        for element in statement.value.elts:
            if not isinstance(element, ast.Tuple) or len(element.elts) != 3:
                raise SystemExit(f"{source}'s _DATAMAP holds a row that is not a 3-tuple")
            first, _local, english = element.elts
            value: object
            if isinstance(first, ast.Name):
                value = values.get(first.id)
            else:
                try:
                    value = ast.literal_eval(first)
                except (ValueError, SyntaxError, TypeError):
                    value = None
            if not isinstance(value, int) or isinstance(value, bool):
                raise SystemExit(f"{source}'s _DATAMAP holds a row whose value is not readable")
            if not isinstance(english, ast.Constant) or not isinstance(english.value, str):
                raise SystemExit(f"{source}'s _DATAMAP holds a row whose name is not a string")
            rows.append((value, english.value))
        if not rows:
            raise SystemExit(f"{source}'s _DATAMAP is empty")
        return rows
    raise SystemExit(f"{source} declares no _DATAMAP, so there are no types to derive")


def types_of(
    child_text: str, base_text: str
) -> tuple[list[tuple[str, int, str]], list[tuple[str, int]]]:
    """``(rows, aliases)``: ``(attribute, value, name)`` per ``_DATAMAP`` row; ``(alias, value)``.

    ⛔ A row's attribute is the ONE public (upper-case, no leading underscore)
    name of its value; none, or two, stops the run.
    """
    base = dict(
        integer_attributes(
            class_node(
                parsed(base_text, "gramps-grampstype"), BASE_CLASS_NAME, "gramps-grampstype"
            ),
            {},
        )
    )
    node = class_node(parsed(child_text, "gramps-childreftype"), CLASS_NAME, "gramps-childreftype")
    own = integer_attributes(node, base)
    values = {**base, **dict(own)}
    public: dict[int, list[str]] = {}
    for name, value in own:
        if name == name.upper() and not name.startswith("_"):
            public.setdefault(value, []).append(name)
    rows: list[tuple[str, int, str]] = []
    for value, english in datamap_rows(node, values, "gramps-childreftype"):
        names = public.get(value, [])
        if len(names) != 1:
            raise SystemExit(
                f"gramps-childreftype's _DATAMAP value {value} has {len(names)} public "
                "names, so its attribute cannot be derived"
            )
        rows.append((names[0], value, english))
    aliases: list[tuple[str, int]] = []
    for alias in ALIASES:
        if alias not in values:
            raise SystemExit(f"neither class declares {alias}, so the aliases cannot be derived")
        aliases.append((alias, values[alias]))
    return rows, aliases


def version_of(text: str, source: str) -> tuple[tuple[int, ...], str]:
    """``(VERSION_TUPLE, the packaging string)`` from a ``version.py``, as for place types."""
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

_HEADER = '''"""Every ChildRefType, and the class's aliases, derived from Gramps' source.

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
'''


def quoted(value: str) -> str:
    """A string literal the formatter will leave alone."""
    return '"' + value + '"'


def emit(
    digests: list[tuple[str, str]],
    version_tuple: tuple[int, ...],
    packaging: str,
    rows: list[tuple[str, int, str]],
    aliases: list[tuple[str, int]],
) -> str:
    """The whole generated module, formatted as the repository formats code."""
    lines = [_HEADER]

    lines.append("SOURCE_DIGESTS: tuple[tuple[str, str], ...] = (")
    for label, digest in digests:
        lines.append(f"    ({quoted(label)}, {quoted(digest)}),")
    lines.append(")")
    lines.append('"""Each file this was derived from, and the SHA-256 it was read from."""\n')

    written = ", ".join(str(part) for part in version_tuple)
    if len(version_tuple) == 1:
        written += ","
    lines.append(f"GRAMPS_VERSION_TUPLE: tuple[int, ...] = ({written})")
    lines.append('"""What the installation this was derived from says Gramps IS."""\n')

    lines.append(f"GRAMPS_PACKAGING_VERSION: str = {quoted(packaging)}")
    lines.append('"""What the installer called the build, or empty where nothing states one."""\n')

    lines.append("CHILD_REF_TYPES: tuple[tuple[str, int, str], ...] = (")
    for name, value, english in rows:
        lines.append(f"    ({quoted(name)}, {value}, {quoted(english)}),")
    lines.append(")")
    lines.append(
        '"""``(attribute, value, untranslated name)`` per ``_DATAMAP`` row, in order."""\n'
    )

    lines.append("CHILD_REF_ALIASES: tuple[tuple[str, int], ...] = (")
    for name, value in aliases:
        lines.append(f"    ({quoted(name)}, {value}),")
    lines.append(")")
    lines.append('"""``(alias, value)``: the custom value, and the value on creation."""')
    return "\n".join(lines) + "\n"


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        raise SystemExit("usage: derive_child_ref_types.py <gramps installation root>")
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
    rows, aliases = types_of(texts["gramps-childreftype"], texts["gramps-grampstype"])

    sys.stdout.write(emit(digests, version_tuple, packaging, rows, aliases))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
