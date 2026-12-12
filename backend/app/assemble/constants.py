"""Shared constants for the briefing assembler."""

from __future__ import annotations

from datetime import timedelta

from ..models.briefing import Flag

DISCLAIMER = (
    "Decision support only — not a decision-maker. The PIC is the final "
    "authority. Verify every value against current official sources and the "
    "aircraft AFM before flight."
)

# Guardrail (spec section 9): a decision-relevant source that could not be
# retrieved is never silently passed. Its section (and its "not retrieved" row)
# is flagged INCOMPLETE alongside the "verify manually" note, so the overall
# verdict cannot read OK without it, while CAUTION stays reserved for real
# findings. Applies to Weather, DABS and NOTAM (and to route parts outside
# DABS coverage). NOTAM is a stub until P4, so briefings without a real
# finding read INCOMPLETE ("not checked: NOTAM") unless the pilot confirms a
# manual NOTAM check (notam_confirmed_at, valid 6 h; see sections/notam.py).
UNAVAILABLE_SOURCE_FLAG = Flag.INCOMPLETE

# Manual NOTAM confirmation: the pilot ticks "NOTAM checked on SkyBriefing".
# It only counts while fresh (NOTAMs change), and a timestamp from the future
# (beyond clock skew) is ignored.
NOTAM_CONFIRMATION_MAX_AGE = timedelta(hours=6)
NOTAM_CONFIRMATION_FUTURE_TOLERANCE = timedelta(minutes=5)
