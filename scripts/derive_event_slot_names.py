r"""Derive the frozen table of EventType names that resolve to Birth or Death.

Run this by hand, never in CI. It reads three files out of one **installation
root** and prints ``_event_slot_names.py`` on standard output:

    python scripts/derive_event_slot_names.py <installation root> \
        > src/gramps_live_api/core/_event_slot_names.py

⚠️ **On Windows, redirect through ``cmd /c`` or a POSIX shell, never through
PowerShell's ``>``**, which prepends a UTF-8 BOM (issue #47). Compare the
re-derivation against the file in the WORKING TREE, not against ``git show``.

⭐ **The place-type derivation's pattern, applied to the slot question** (G4 PR 1,
/code-review r2). The writer's ``_event_type`` turns a new event's ``type`` into
``strip().upper().replace(" ", "_")`` and takes ``getattr(EventType, key)`` when
that is an int. So every UPPERCASE integer attribute of ``EventType`` (its own,
or inherited from ``GrampsType`` and not overridden) is reachable, and the ones
equal to ``BIRTH`` or ``DEATH`` fill a person's birth or death slot. Measured on
6.0.8: ``BIRTH``, ``DEATH`` and the alias ``_DEFAULT = BIRTH``.

Same refusal to carry a typed literal for anything the files state, same ``ast``
reading, same fail-closed rule: an attribute whose value it cannot read is
refused when it matters, and a missing ``BIRTH`` or ``DEATH`` stops the run.

Verification: re-run over the same installation root and diff against
``src/gramps_live_api/core/_event_slot_names.py`` in the working tree.
"""

from __future__ import annotations

import ast
import hashlib
import sys
from pathlib import Path

INSTALLATION_FILES: tuple[tuple[str, str], ...] = (
    ("gramps-version", "gramps/version.py"),
    ("gramps-eventtype", "gramps/gen/lib/eventtype.py"),
    ("gramps-grampstype", "gramps/gen/lib/grampstype.py"),
)
"""Each file this reads, labelled, relative to the installation root.

⚠️ Labels rather than the root in the committed table: the table is tracked
content in a public repository, and the root is a path on somebody's machine.
"""

CLASS_NAME = "EventType"
"""The class the writer's ``_event_type`` resolves a name on."""

BASE_CLASS_NAME = "GrampsType"
"""Its base, whose integer attributes are reachable unless overridden."""

SLOTS: tuple[tuple[str, str], ...] = (("BIRTH", "birth"), ("DEATH", "death"))
"""The two attributes whose VALUE fills a slot, and the slot each fills."""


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
    Anything else is not an integer the writer's ``isinstance`` check accepts.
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


def slot_names_of(event_text: str, base_text: str) -> list[tuple[str, str]]:
    """``(attribute name, slot)`` for every reachable name equal to BIRTH or DEATH.

    ⛔ Only UPPERCASE names: the writer's key is upper-cased, so no other name
    is reachable. The class's own names in declaration order, then the base's
    names it does not override.
    """
    base = dict(
        integer_attributes(
            class_node(
                parsed(base_text, "gramps-grampstype"), BASE_CLASS_NAME, "gramps-grampstype"
            ),
            {},
        )
    )
    own = integer_attributes(
        class_node(parsed(event_text, "gramps-eventtype"), CLASS_NAME, "gramps-eventtype"), base
    )
    values = dict(own)
    reachable = own + [(name, value) for name, value in base.items() if name not in values]
    targets: dict[int, str] = {}
    for attribute, slot in SLOTS:
        if attribute not in values:
            raise SystemExit(
                f"gramps-eventtype declares no {CLASS_NAME}.{attribute}, so the slot "
                "it fills cannot be derived"
            )
        targets[values[attribute]] = slot
    return [
        (name, targets[value])
        for name, value in reachable
        if name == name.upper() and value in targets
    ]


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

_HEADER = '''"""The EventType names that fill a birth or death slot, derived from Gramps' source.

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
'''


def quoted(value: str) -> str:
    """A string literal the formatter will leave alone."""
    return '"' + value + '"'


def emit(
    digests: list[tuple[str, str]],
    version_tuple: tuple[int, ...],
    packaging: str,
    rows: list[tuple[str, str]],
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

    lines.append("VITAL_SLOT_NAMES: tuple[tuple[str, str], ...] = (")
    for name, slot in rows:
        lines.append(f"    ({quoted(name)}, {quoted(slot)}),")
    lines.append(")")
    lines.append(
        '"""Every reachable ``EventType`` name equal to ``BIRTH`` or ``DEATH``, and its slot.'
    )
    lines.append("")
    lines.append("Upper-case names only, because the writer upper-cases the key; the class's")
    lines.append("own names in declaration order, then the base's names it does not override.")
    lines.append('"""')
    return "\n".join(lines) + "\n"


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        raise SystemExit("usage: derive_event_slot_names.py <gramps installation root>")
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
    rows = slot_names_of(texts["gramps-eventtype"], texts["gramps-grampstype"])

    sys.stdout.write(emit(digests, version_tuple, packaging, rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
