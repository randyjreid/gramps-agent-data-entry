"""Every object the accessor fetches goes through the privacy gate, asserted by reading it.

⚠️ **This test exists because A2 was enumerated rather than bounded.** It asked
*is the thing being returned private?* — and two leaks got through review as
separate patches because they were in what the returned thing **pointed at**:

1. a public person leaking a **private birth event's** date;
2. a public event leaking a **private place's** name;
3. and a third, found by audit rather than by review — ``/resolve`` answering
   ``found: true`` for a private record, confirming its existence to the agent.

⭐ **Three instances of one class is the signature of a rule with no fixed
point.** Patching the third would have been the same mistake as patching the
first two, so the bound is structural instead: **every** fetch goes through
``_public``, and this test reads ``accessor.py`` to say so.

⭐ **The shape is deliberately the thread-boundary test's.** That one discovers
accessor helpers by parsing the source rather than trusting a list, and it is
why a new helper cannot quietly skip ``@on_main_thread``. This does the same for
privacy: **a new read route inherits the bound by being written, not by somebody
remembering.**
"""

from __future__ import annotations

import ast
import pathlib
import re

ACCESSOR = (
    pathlib.Path(__file__).resolve().parents[2] / "src" / "gramps_live_api" / "host" / "accessor.py"
)

FETCH = re.compile(r"^get_\w+_from_(handle|gramps_id)$")
"""How Gramps hands back an object. Every one of these can carry ``priv``."""

GATE = "_public"

EXEMPT = {
    "person_status": (
        "⛔ DELIBERATE, and it is ruling 1's second enforcement point. This helper "
        "exists to answer 'does this ID name somebody, and may I use them' -- so it "
        "MUST fetch a private person and report private=True. Gating it would "
        "collapse 'no such person' and 'that person is private' into one answer, "
        "which is the exact thing the ruling forbids."
    ),
}


def fetch_calls() -> list[tuple[str, ast.Call, bool]]:
    """Every Gramps fetch in the accessor, and whether it is wrapped in the gate.

    ⚠️ **Everything here is resolved PER FUNCTION, and that is not tidiness.**
    An earlier version collected gated variable names module-wide, so because
    one route legitimately gates a variable called ``raw``, a future route
    containing an ungated ``raw = database.get_person_from_gramps_id(...)``
    counted as wrapped **without ever calling the gate.** The structural claim
    would then have passed while leaking -- a guard that reports success for a
    reason unrelated to the property, which is the failure this whole file
    exists to prevent one level down.
    """
    tree = ast.parse(ACCESSOR.read_text(encoding="utf-8"), filename=str(ACCESSOR))

    found: list[tuple[str, ast.Call, bool]] = []
    for function in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
        # 1. calls passed straight into the gate, inside THIS function
        wrapped: set[int] = set()
        gated_names: set[str] = set()
        for node in ast.walk(function):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == GATE
            ):
                for argument in node.args:
                    wrapped.add(id(argument))
                    if isinstance(argument, ast.Name):
                        gated_names.add(argument.id)

        # 2. ``raw = db.get_x(...)`` then ``obj = _public(raw)`` -- but only when
        #    both halves are in the SAME function. That two-line form is required
        #    by the direct-target routes: ``_public`` returns None for both
        #    *absent* and *private*, and those must stay distinguishable.
        for node in ast.walk(function):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id in gated_names:
                        wrapped.add(id(node.value))

        for node in ast.walk(function):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and FETCH.match(node.func.attr)
            ):
                found.append((function.name, node, id(node) in wrapped))
    return found


def test_the_accessor_actually_contains_fetches() -> None:
    """A test that watches nothing passes for the wrong reason."""
    calls = fetch_calls()
    assert len(calls) >= 5, f"only found {len(calls)} fetches -- is the pattern still right?"


def test_every_fetch_goes_through_the_privacy_gate() -> None:
    """⛔ The bound. A new read route inherits it by being written."""
    ungated = [
        (where, node.func.attr, node.lineno)
        for where, node, is_wrapped in fetch_calls()
        if not is_wrapped and where not in EXEMPT
    ]
    assert ungated == [], (
        "these fetches do not go through _public(), so whatever they return can "
        f"leak its text even when the tree marks it private: {ungated}"
    )


def test_the_exemption_is_documented_and_still_applies() -> None:
    """⚠️ An exemption nobody can read is an exemption nobody re-checks.

    It is also asserted to be USED: an exemption for a helper that no longer
    fetches anything is a hole left open for a reason that has expired.
    """
    for name, reason in EXEMPT.items():
        assert len(reason) > 80, f"{name}'s exemption needs a reason, not a label"
        assert any(where == name for where, _, _ in fetch_calls()), (
            f"{name} is exempted but fetches nothing -- drop the exemption"
        )


# ---------------------------------------------------------------------------
# The REFERENCE carries its own ``priv``, separately from what it points at.
# ---------------------------------------------------------------------------


def test_every_reference_is_gated_before_it_is_followed() -> None:
    """⛔ Bounded, not enumerated -- because enumerating is what failed before.

    Gramps records ``priv`` on the **reference** as well as on the object: the
    frozen schema checklist in ``core/_specified_containers.py`` carries
    ``childref``, ``eventref`` and ``personref`` entries for it. So a public
    person joined to a public event by a PRIVATE ``EventRef`` was returned in
    full -- the flag on the join was never read.

    ⚠️ **A review pass found three of the six instances.** That is the exact
    signature ``_public``'s own docstring describes: *"a third instance was then
    found by audit rather than by review, which is the signature of a rule that
    is enumerated rather than bounded."* Fixing the three that were reported
    would have left three live and this test unwritten.

    So the rule is structural. Any name whose ``.ref`` is dereferenced in a
    function must ALSO have been handed to ``_public`` somewhere in that same
    function. A seventh reference site inherits the bound by being written.

    ⛔ **What this does NOT bound, stated because it was measured rather than
    guessed.** This governs how a **reference** is followed. It says nothing
    about a leak that follows a bare **handle**, and there is at least one:
    ``get_parent_family_handle_list()`` returns handles, so a child joined to a
    family by a private ``ChildRef`` was reachable from the child's side with no
    ``.ref`` anywhere on the path. Removing the gate that fixes that case leaves
    THIS TEST GREEN -- confirmed by mutation.

    ⚠️ *No private relationship reaches the wire* is a universally quantified
    negative over the whole object graph and has no fixed point. This test is a
    bounded sub-property with one: **every reference dereference is gated**. It
    is not a proof of the larger claim and must not be read as one.
    """
    tree = ast.parse(ACCESSOR.read_text(encoding="utf-8"), filename=str(ACCESSOR))

    offenders: list[str] = []
    for function in ast.walk(tree):
        if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
            continue

        # Every name handed to _public() anywhere in this function.
        gated = {
            argument.id
            for node in ast.walk(function)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "_public"
            for argument in node.args
            if isinstance(argument, ast.Name)
        }

        # Every name whose .ref is read in this function.
        for node in ast.walk(function):
            if (
                isinstance(node, ast.Attribute)
                and node.attr == "ref"
                and isinstance(node.value, ast.Name)
                and node.value.id not in gated
            ):
                offenders.append(f"{function.name}: {node.value.id}.ref on line {node.lineno}")

    assert offenders == [], (
        "a reference is followed without its OWN privacy flag being read, so a "
        "record joined by a private reference reaches the wire: " + "; ".join(offenders)
    )


NAME_READERS = {"_name_spellings", "_name_shown", "_name_fields"}
"""The only functions allowed to take a ``Name`` apart. Both gate it first."""

NAME_METHODS = {"get_first_name", "get_surname", "get_surname_list"}


def test_a_name_is_only_read_inside_a_function_that_gates_it() -> None:
    """⛔ ``name`` carries its own ``priv``, beside ``person``'s.

    A person can be public while their NAME is not — the frozen checklist records
    ``name/priv`` — and both halves leaked:

    * **rendering**, where the display showed the name a flag said to hide;
    * **indexing**, which is the subtler one. The search corpus was built from
      the primary name and every alternate, ungated, so a private alternate
      spelling was *searchable*. The name never reached the wire, which is what
      made it hard to see: **the route became an oracle for it**, and nothing on
      the wire looked wrong.

    ⭐ **The bounded sub-property, stated as such: every name rendered or indexed
    by a read route is gated.** That closes. *No private data reaches the wire*
    does not, and is not what this claims — see the reference test above for the
    same distinction and what it does not cover.

    Enforced by confinement rather than by inspection: a ``Name`` may only be
    taken apart inside the two helpers, and both call ``_public`` on it first.
    """
    tree = ast.parse(ACCESSOR.read_text(encoding="utf-8"), filename=str(ACCESSOR))

    offenders: list[str] = []
    for function in ast.walk(tree):
        if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        if function.name in NAME_READERS:
            continue
        for node in ast.walk(function):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in NAME_METHODS
            ):
                offenders.append(f"{function.name}: {node.func.attr}() on line {node.lineno}")

    assert offenders == [], (
        "a name is taken apart outside the gated helpers, so a private name can "
        "be rendered or indexed: " + "; ".join(offenders)
    )


def test_both_name_helpers_actually_gate() -> None:
    """⚠️ Confinement is worth nothing if the helper it confines to does not gate.

    Without this, deleting the ``_public`` call inside a helper leaves the test
    above green — the confinement holds and the property does not.
    """
    tree = ast.parse(ACCESSOR.read_text(encoding="utf-8"), filename=str(ACCESSOR))

    for function in ast.walk(tree):
        if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        if function.name not in NAME_READERS:
            continue
        gates = [
            node
            for node in ast.walk(function)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == GATE
        ]
        assert gates, f"{function.name} reads a name and never calls {GATE}"
