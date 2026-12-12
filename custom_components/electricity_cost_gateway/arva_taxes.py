"""Explicit residential tax profiles for the 2026 calendar year.

Rates are separate from the Arva tariff. The caller must confirm that Arva
serves the meter and select the applicable household profile.
"""
from datetime import date
from decimal import Decimal
from dataclasses import dataclass

SOURCES = (
    "https://www.skatteetaten.no/satser/elektrisk-kraft/?year=2026",
    "https://www.skatteetaten.no/bedrift-og-organisasjon/avgifter/saravgifter/om/elektrisk-kraft/",
    "https://www.skatteetaten.no/rettskilder/type/handboker/merverdiavgiftshandboken/gjeldende/M-6/M-6-6/",
    "https://www.nve.no/reguleringsmyndigheten/regulering/nettvirksomhet/nettleie/nettleie-for-forbruk/",
)


@dataclass(frozen=True)
class TaxProfile:
    consumption_ore_per_kwh: Decimal
    energy_fund_ore_per_kwh: Decimal
    vat_fraction: Decimal
    valid_from: date
    valid_until_exclusive: date


def residential_tax_profile(profile, on_date):
    """Fail closed for unknown geography or unverified calendar years."""
    if type(on_date) is not date or on_date.year != 2026:
        raise ValueError("tax rates unavailable for requested date")
    if profile == "northern_household_standard":
        consumption = Decimal("7.13")
    elif profile == "northern_household_exempt":
        consumption = Decimal("0")
    else:
        raise ValueError("explicit supported tax profile required")
    return TaxProfile(consumption, Decimal("1"), Decimal("0"),
                      date(2026, 1, 1), date(2027, 1, 1))


def tax_profile_provenance(profile):
    """Verified references supporting this dated profile."""
    residential_tax_profile(profile, date(2026, 1, 1))
    return SOURCES


def variable_rate_ore_per_kwh(network_rate, profile, on_date):
    """Variable network cost only; excludes capacity and electricity supply."""
    if not isinstance(network_rate, Decimal) or not network_rate.is_finite() or network_rate < 0:
        raise ValueError("invalid network rate")
    tax = residential_tax_profile(profile, on_date)
    return (network_rate + tax.consumption_ore_per_kwh +
            tax.energy_fund_ore_per_kwh) * (1 + tax.vat_fraction)
