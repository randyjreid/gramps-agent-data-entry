"""M3: withdrawing a proposal, at the store -- the core leg, no ``mcp`` needed.

⛔ **Withdrawal takes the SAME lock as approval**: ``<id>.claimed.json`` created
with ``O_CREAT | O_EXCL``. A rename to another name was refused at the plan
gate because it can be shown breaking -- approve reads the original, withdraw
renames it away, and approve's ``O_EXCL`` then succeeds on a name that never
existed. One lock for both verbs means exactly one wins (W5), asserted below on
real threads.

The MCP tool's checks (state, id shape, the pending list) are in
``tests/unit/test_withdraw_document.py``.
"""

from __future__ import annotations

import json
import pathlib
import threading

import pytest

from gramps_live_api.core import proposals

ID = "00000000feedface"


def a_proposal(directory: pathlib.Path, proposal_id: str = ID) -> tuple[str, str]:
    """A stored proposal, and the name its claim would take."""
    path = directory / f"{proposal_id}.json"
    # Keyword arguments, not a JSON literal: see ``test_document_claim``.
    record = dict(id=proposal_id, graph=dict(people=[dict(id="p1")]))
    path.write_text(json.dumps(record), encoding="utf-8")
    return str(path), str(directory / f"{proposal_id}.claimed.json")


def test_withdraw_takes_the_claim_and_keeps_the_record(tmp_path: pathlib.Path) -> None:
    path, claimed = a_proposal(tmp_path)
    original = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))

    assert proposals.withdraw_document(path, claimed, ID) is True

    assert not pathlib.Path(path).exists(), "the original is consumed"
    record = json.loads(pathlib.Path(claimed).read_text(encoding="utf-8"))
    assert record["id"] == ID
    assert isinstance(record["withdrawn"], str)
    assert record["proposal"] == original
    assert proposals.withdrawn(claimed)


def test_withdrawing_twice_answers_false_the_second_time(tmp_path: pathlib.Path) -> None:
    path, claimed = a_proposal(tmp_path)
    assert proposals.withdraw_document(path, claimed, ID) is True
    before = pathlib.Path(claimed).read_text(encoding="utf-8")

    assert proposals.withdraw_document(path, claimed, ID) is False
    assert pathlib.Path(claimed).read_text(encoding="utf-8") == before


def test_withdrawing_twice_with_the_original_restored_still_answers_false(
    tmp_path: pathlib.Path,
) -> None:
    """The second call reaches ``O_EXCL`` and trips over the withdrawal."""
    path, claimed = a_proposal(tmp_path)
    proposals.withdraw_document(path, claimed, ID)
    a_proposal(tmp_path)

    assert proposals.withdraw_document(path, claimed, ID) is False


def test_withdraw_after_a_claim_is_refused(tmp_path: pathlib.Path) -> None:
    """⛔ The proposal went to Gramps: withdrawing cannot undo a dialog or a write."""
    path, claimed = a_proposal(tmp_path)
    proposals.claim_document(path, claimed, ID)
    before = pathlib.Path(claimed).read_text(encoding="utf-8")

    with pytest.raises(proposals.ProposalError) as refusal:
        proposals.withdraw_document(path, claimed, ID)

    assert not isinstance(refusal.value, proposals.ProposalNotFound)
    assert "cannot undo" in str(refusal.value)
    assert pathlib.Path(claimed).read_text(encoding="utf-8") == before
    assert not proposals.withdrawn(claimed)


def test_withdraw_after_a_claim_is_refused_even_if_the_original_is_restored(
    tmp_path: pathlib.Path,
) -> None:
    path, claimed = a_proposal(tmp_path)
    proposals.claim_document(path, claimed, ID)
    a_proposal(tmp_path)

    with pytest.raises(proposals.ProposalError) as refusal:
        proposals.withdraw_document(path, claimed, ID)
    assert not isinstance(refusal.value, proposals.ProposalNotFound)


def test_a_claim_after_a_withdrawal_is_refused_as_withdrawn(tmp_path: pathlib.Path) -> None:
    """The branch where the original is gone."""
    path, claimed = a_proposal(tmp_path)
    proposals.withdraw_document(path, claimed, ID)

    with pytest.raises(proposals.ProposalWithdrawn) as refusal:
        proposals.claim_document(path, claimed, ID)
    assert "was withdrawn and cannot be approved" in str(refusal.value)


def test_a_claim_after_a_withdrawal_is_refused_as_withdrawn_at_the_lock(
    tmp_path: pathlib.Path,
) -> None:
    """The branch where the original is back, so the refusal comes from ``O_EXCL``."""
    path, claimed = a_proposal(tmp_path)
    proposals.withdraw_document(path, claimed, ID)
    a_proposal(tmp_path)

    with pytest.raises(proposals.ProposalWithdrawn):
        proposals.claim_document(path, claimed, ID)
    assert proposals.withdrawn(claimed), "the refused claim must not replace the withdrawal"


def test_a_claim_over_a_dispatch_is_still_refused_as_dispatched(tmp_path: pathlib.Path) -> None:
    """The existing message is unchanged when the claim is not a withdrawal."""
    path, claimed = a_proposal(tmp_path)
    proposals.claim_document(path, claimed, ID)

    with pytest.raises(proposals.ProposalError) as refusal:
        proposals.claim_document(path, claimed, ID)
    assert not isinstance(refusal.value, proposals.ProposalWithdrawn)
    assert "already been dispatched" in str(refusal.value)


def test_withdrawing_something_never_proposed_is_not_found(tmp_path: pathlib.Path) -> None:
    with pytest.raises(proposals.ProposalNotFound):
        proposals.withdraw_document(
            str(tmp_path / f"{ID}.json"), str(tmp_path / f"{ID}.claimed.json"), ID
        )
    assert list(tmp_path.iterdir()) == []


def test_an_original_that_will_not_parse_is_still_withdrawn(tmp_path: pathlib.Path) -> None:
    path = tmp_path / f"{ID}.json"
    path.write_text("{ not json", encoding="utf-8")
    claimed = str(tmp_path / f"{ID}.claimed.json")

    assert proposals.withdraw_document(str(path), claimed, ID) is True

    record = json.loads(pathlib.Path(claimed).read_text(encoding="utf-8"))
    assert record["proposal"] is None
    assert proposals.withdrawn(claimed)
    with pytest.raises(proposals.ProposalWithdrawn):
        proposals.claim_document(str(path), claimed, ID)


@pytest.mark.parametrize(
    "content",
    ["", "{ not json", "[]", '{"withdrawn": true}', '{"withdrawn": null}', '{"id": "x"}'],
    ids=["empty", "unparseable", "list", "bool", "null", "no-key"],
)
def test_withdrawn_is_true_only_for_an_object_with_a_string(
    tmp_path: pathlib.Path, content: str
) -> None:
    claimed = tmp_path / "c.json"
    claimed.write_text(content, encoding="utf-8")
    assert proposals.withdrawn(str(claimed)) is False


def test_withdrawn_is_false_for_a_missing_file(tmp_path: pathlib.Path) -> None:
    assert proposals.withdrawn(str(tmp_path / "absent.json")) is False


# ---------------------------------------------------------------------------
# W5 -- the race: one lock, exactly one winner
# ---------------------------------------------------------------------------

RACES = 200


def _race(path: str, claimed: str, proposal_id: str) -> dict[str, object]:
    """Start approve's claim and a withdrawal on one barrier; return what each got."""
    barrier = threading.Barrier(2)
    outcome: dict[str, object] = {}

    def claim() -> None:
        barrier.wait()
        try:
            outcome["claim"] = proposals.claim_document(path, claimed, proposal_id)
        except proposals.ProposalError as refusal:
            outcome["claim"] = refusal

    def withdraw() -> None:
        barrier.wait()
        try:
            outcome["withdraw"] = proposals.withdraw_document(path, claimed, proposal_id)
        except proposals.ProposalError as refusal:
            outcome["withdraw"] = refusal

    threads = [threading.Thread(target=claim), threading.Thread(target=withdraw)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return outcome


def test_W5_claim_and_withdraw_started_together_have_exactly_one_winner(
    tmp_path: pathlib.Path,
) -> None:
    """⛔ Over many fresh ids, approve's claim and withdraw start on a barrier.

    Exactly one of them may succeed each time. Two successes would mean a
    proposal reported withdrawn was also sent to the dialog; none would mean a
    proposal refused by both. Each loser must have been REFUSED, never left
    believing it won.
    """
    winners = {"claim": 0, "withdraw": 0}
    for n in range(RACES):
        proposal_id = f"{n:016x}"
        path, claimed = a_proposal(tmp_path, proposal_id)
        outcome = _race(path, claimed, proposal_id)

        claim_won = isinstance(outcome["claim"], dict)
        withdraw_won = outcome["withdraw"] is True
        assert claim_won != withdraw_won, (proposal_id, outcome)
        if claim_won:
            assert isinstance(outcome["withdraw"], proposals.ProposalError), outcome
            assert not proposals.withdrawn(claimed)
        else:
            assert isinstance(outcome["claim"], proposals.ProposalError), outcome
            assert proposals.withdrawn(claimed)
        winners["claim" if claim_won else "withdraw"] += 1

    assert sum(winners.values()) == RACES
