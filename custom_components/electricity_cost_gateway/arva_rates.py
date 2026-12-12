"""Time-dependent variable network rate for a validated Arva snapshot."""
from datetime import datetime
from zoneinfo import ZoneInfo

from .arva_taxes import variable_rate_ore_per_kwh

OSLO = ZoneInfo("Europe/Oslo")


def current_variable_rate(state, instant, profile):
    """Return ore/kWh; never use expired or unavailable tariff data.

    Stale data remains usable only with its explicit source status.
    """
    if not isinstance(instant, datetime) or instant.utcoffset() is None:
        raise ValueError("timezone-aware timestamp required")
    if state.status not in ("fresh", "stale") or state.snapshot is None:
        raise ValueError("usable tariff unavailable")
    local = instant.astimezone(OSLO)
    if local.date() < state.snapshot["effective_from"]:
        raise ValueError("tariff not yet effective")
    if state.last_success is None or instant < state.last_success:
        raise ValueError("historical tariff not established")
    if (instant - state.last_success).total_seconds() > 48 * 3600:
        raise ValueError("tariff expired")
    start, end = state.snapshot["day_window"]
    day = start <= local.hour < end
    rate = state.snapshot["tiers"][0][4 if day else 5]
    return variable_rate_ore_per_kwh(rate, profile, local.date())
