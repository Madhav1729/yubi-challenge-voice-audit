import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voice_audit.engine import Auditor  # noqa: E402
from voice_audit.models import CallRecord  # noqa: E402
from voice_audit.policy import load_policies  # noqa: E402

POLICY_DIR = ROOT / "policies"

OPENING = ("Hello, this is Asha, an automated assistant calling on behalf of Alpha Finance. "
           "This call is being recorded.")


@pytest.fixture(scope="session")
def policies():
    return load_policies(POLICY_DIR)


@pytest.fixture(scope="session")
def auditor(policies):
    return Auditor(policies)


def make_call(turns, *, call_id="T1", lender="nbfc_alpha", borrower="B1",
              started="2026-11-23T11:00:00+05:30", opening=True):
    """turns: list of (speaker, text). Prepends a compliant opening + verified identity by default."""
    seq = []
    if opening:
        seq += [("AGENT", OPENING), ("AGENT", "Am I speaking with Rahul Sharma?"), ("CUSTOMER", "Yes, speaking.")]
    seq += list(turns)
    return CallRecord.model_validate({
        "call_id": call_id, "lender_id": lender, "borrower_id": borrower, "started_at": started,
        "duration_s": 120, "turns": [{"speaker": s, "text": t} for s, t in seq],
    })


def rules(verdict, include_review=True):
    return {f.rule_id for f in verdict.findings if include_review or not f.needs_review}
