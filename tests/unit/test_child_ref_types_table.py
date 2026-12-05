"""G4 PR 2, G4-8: the frozen ChildRefType table, its generator, and the writer's copy.

⭐ **The round trip** (the committed module is what its generator would emit) is
``tests/unit/test_derived_tables_reproduce.py``'s, beside the other tables. This
file carries what that one does not: the generator's reading of a class it has
never seen, its fail-closed refusals, the aliases (``_CUSTOM``, ``_DEFAULT``)
recorded and compared, and the writer's copy bound to the committed one.

⚠️ Every class text below is INVENTED, shaped like Gramps' source; nothing here
copies a row of the committed table.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

from gramps_live_api.core import _child_ref_types
from tests.fixtures.link_edits import FakeChildRefType
from tests.unit.test_link_writer import WRITER

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "derive_child_ref_types.py"


def derivation() -> ModuleType:
    specification = importlib.util.spec_from_file_location("_derive_child_ref_types", SCRIPT)
    assert specification is not None and specification.loader is not None
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


BASE = """
class GrampsType(metaclass=GrampsTypeMeta):
    _CUSTOM = 0
    _DEFAULT = 0
"""

INVENTED = """
class ChildRefType(GrampsType):
    ZERO = 0
    KIN = 1
    WARD = 2
    OTHER = 3

    _CUSTOM = OTHER
    _DEFAULT = KIN

    _DATAMAP = [
        (ZERO, _("Zero"), "Zero"),
        (KIN, _("Kin", "relationship"), "Kin"),
        (WARD, _("Ward"), "Ward"),
        (OTHER, _("Other"), "Other"),
    ]
"""


def test_the_generator_reads_rows_names_and_aliases_from_an_invented_class() -> None:
    rows, aliases = derivation().types_of(INVENTED, BASE)
    assert rows == [
        ("ZERO", 0, "Zero"),
        ("KIN", 1, "Kin"),
        ("WARD", 2, "Ward"),
        ("OTHER", 3, "Other"),
    ]
    assert aliases == [("_CUSTOM", 3), ("_DEFAULT", 1)]


def test_an_alias_the_class_does_not_override_comes_from_the_base() -> None:
    text = INVENTED.replace("    _DEFAULT = KIN\n", "")
    _rows, aliases = derivation().types_of(text, BASE)
    assert aliases == [("_CUSTOM", 3), ("_DEFAULT", 0)]


@pytest.mark.parametrize(
    ("change", "said"),
    [
        (("    _DATAMAP = [", "    _NOT_A_MAP = ["), "no _DATAMAP"),
        (('(WARD, _("Ward"), "Ward"),', '(MISSING, _("Ward"), "Ward"),'), "not readable"),
        (('(WARD, _("Ward"), "Ward"),', '(WARD, _("Ward"), WARD),'), "not a string"),
        (("    WARD = 2\n", "    WARD = 2\n    GUARD = 2\n"), "2 public names"),
        (("class ChildRefType(", "class SomethingElse("), "no ChildRefType"),
    ],
)
def test_the_generator_fails_closed(change: tuple[str, str], said: str) -> None:
    text = INVENTED.replace(*change)
    assert text != INVENTED, "the change did not apply, so this proves nothing"
    with pytest.raises(SystemExit) as stopped:
        derivation().types_of(text, BASE)
    assert said in str(stopped.value)


def test_a_missing_alias_stops_the_run() -> None:
    with pytest.raises(SystemExit, match="_DEFAULT"):
        derivation().types_of(
            INVENTED.replace("    _DEFAULT = KIN\n", ""), BASE.replace("    _DEFAULT = 0\n", "")
        )


def test_the_committed_table_records_both_aliases() -> None:
    assert [name for name, _value in _child_ref_types.CHILD_REF_ALIASES] == ["_CUSTOM", "_DEFAULT"]


def test_the_writers_copy_is_the_committed_table() -> None:
    assert tuple(WRITER.CHILD_REF_TYPES) == tuple(_child_ref_types.CHILD_REF_TYPES)
    assert tuple(WRITER.CHILD_REF_ALIASES) == tuple(_child_ref_types.CHILD_REF_ALIASES)


def test_the_fake_child_ref_type_carries_exactly_the_committed_names() -> None:
    """So the writer tests' fake is the class the committed table describes."""
    running = {
        (name, getattr(FakeChildRefType, name))
        for name in dir(FakeChildRefType)
        if name == name.upper()
        and isinstance(getattr(FakeChildRefType, name), int)
        and not isinstance(getattr(FakeChildRefType, name), bool)
    }
    frozen = {(attribute, value) for attribute, value, _name in _child_ref_types.CHILD_REF_TYPES}
    assert running == frozen | set(_child_ref_types.CHILD_REF_ALIASES)
