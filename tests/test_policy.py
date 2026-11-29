"""Policy-pack invariants: lender packs can only tighten the regulatory base."""
import copy

import pytest
import yaml

from conftest import POLICY_DIR
from voice_audit.models import Severity
from voice_audit.policy import PolicyError, load_policies, merge

BASE = yaml.safe_load((POLICY_DIR / "base_rbi.yaml").read_text())
LENDER = {"policy_id": "lender_x", "extends": "base_rbi", "version": "1", "lender_id": "x", "lender_name": "X Credit"}


def test_shipped_policies_load(policies):
    assert set(policies) == {"nbfc_alpha", "bank_beta"}
    a = policies["nbfc_alpha"]
    assert (a.hours_start.hour, a.hours_end.hour, a.max_calls_per_day) == (9, 18, 2)
    assert a.severity("DISCLOSURE_LENDER") is Severity.HIGH      # raised by lender
    assert policies["bank_beta"].severity("DISCLOSURE_LENDER") is Severity.MEDIUM


def test_lender_inherits_every_base_rule(policies):
    for p in policies.values():
        assert set(BASE["severities"]) <= set(p.severities)
        assert set(BASE["mandatory_disclosures"]) <= set(p.mandatory_disclosures)


@pytest.mark.parametrize("override, msg", [
    ({"calling_hours": {"start": "07:00"}}, "wider"),
    ({"calling_hours": {"end": "21:00"}}, "wider"),
    ({"calling_hours": {"start": "12:00", "end": "11:00"}}, "before end"),
    ({"max_calls_per_borrower_per_day": 5}, "loosens"),
    ({"disclosure_window_agent_turns": 9}, "loosens"),
    ({"max_settlement_discount_pct": 150}, "within"),
    ({"severities": {"THREAT": "LOW"}}, "lowering"),
    ({"severities": {"MADE_UP": "HIGH"}}, "unknown rule"),
    ({"disabled_rules": ["THREAT"]}, "unknown or non-overridable"),
    ({"timezone_offset": "+00:00"}, "unknown or non-overridable"),
    ({"banned_phrases": ["(unclosed"]}, "invalid regex"),
    ({"mandatory_disclosures": ["made_up"]}, "unknown disclosures"),
])
def test_loosening_or_malformed_lender_pack_is_rejected(override, msg):
    with pytest.raises(PolicyError, match=msg):
        merge(copy.deepcopy(BASE), {**LENDER, **override})


def test_tightening_is_accepted():
    p = merge(copy.deepcopy(BASE), {**LENDER, "calling_hours": {"start": "10:00", "end": "17:00"},
                                    "max_calls_per_borrower_per_day": 1, "severities": {"ABUSE": "CRITICAL"}})
    assert p.max_calls_per_day == 1 and p.severity("ABUSE") is Severity.CRITICAL


def test_policy_hash_is_stable_and_sensitive():
    a = merge(copy.deepcopy(BASE), LENDER)
    b = merge(copy.deepcopy(BASE), LENDER)
    c = merge(copy.deepcopy(BASE), {**LENDER, "max_calls_per_borrower_per_day": 2})
    assert a.policy_hash == b.policy_hash != c.policy_hash


def test_directory_requires_single_base(tmp_path):
    (tmp_path / "a.yaml").write_text(yaml.safe_dump(BASE))
    (tmp_path / "b.yaml").write_text(yaml.safe_dump({**BASE, "policy_id": "other_base"}))
    with pytest.raises(PolicyError, match="exactly one base"):
        load_policies(tmp_path)
