"""E6: the frozen name-type table, and the writer's copy of it, bound.

The table's reproduction against its own generator is in
``test_derived_tables_reproduce.py``; the drift refusal against a RUNNING Gramps
is in ``test_edit_writer.py``. This file binds the pieces to each other.
"""

from __future__ import annotations

from gramps_live_api.core import _name_types
from gramps_live_api.host import document
from tests.fixtures.edits import writer_module

WRITER = writer_module("a_writer_for_name_types")


def test_the_accepted_set_is_the_rows_less_custom_and_unknown() -> None:
    expected = {
        key
        for attribute, _value, key in _name_types.NAME_TYPE_ROWS
        if attribute not in ("CUSTOM", "UNKNOWN")
    }
    assert expected == _name_types.ACCEPTED_NAME_TYPES
    assert expected == {"Also Known As", "Birth Name", "Married Name"}


def test_the_writers_copy_pairs_each_key_with_its_rows_attribute() -> None:
    """The writer resolves a key to an attribute NAME; the pairing must be the table's."""
    rows = {key: attribute for attribute, _value, key in _name_types.NAME_TYPE_ROWS}
    assert dict(WRITER.ACCEPTED_NAME_TYPES) == {
        key: rows[key] for key in _name_types.ACCEPTED_NAME_TYPES
    }


def test_the_package_uses_the_table_itself() -> None:
    assert document.NAME_TYPES is _name_types.ACCEPTED_NAME_TYPES


def test_custom_and_unknown_are_carried_but_not_accepted() -> None:
    attributes = {attribute for attribute, _value, _key in _name_types.NAME_TYPE_ROWS}
    assert {"CUSTOM", "UNKNOWN"} <= attributes
    assert not {"Custom", "Unknown"} & set(document.NAME_TYPES)
