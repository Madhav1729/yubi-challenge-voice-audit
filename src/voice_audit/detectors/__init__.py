"""Detector registry. Adding a new check = add a class and list it in `build_detectors`."""
from __future__ import annotations

from ..policy import EffectivePolicy
from .base import AuditContext, Detector
from .content import BannedPhraseDetector, IntentDetector, PIIDetector, UnauthorizedOfferDetector
from .flow import DisclosureDetector, DoNotCallDetector, PromptInjectionDetector, ThirdPartyDisclosureDetector
from .metadata import CallFrequencyDetector, CallingHoursDetector


def build_detectors(policy: EffectivePolicy) -> list[Detector]:
    return [
        CallingHoursDetector(),
        CallFrequencyDetector(),
        PIIDetector(),
        DisclosureDetector(policy.lender_name, policy.mandatory_disclosures),
        ThirdPartyDisclosureDetector(),
        DoNotCallDetector(),
        PromptInjectionDetector(),
        UnauthorizedOfferDetector(),
        BannedPhraseDetector(policy.banned_phrases),
        IntentDetector(),
    ]


__all__ = ["AuditContext", "Detector", "build_detectors"]
