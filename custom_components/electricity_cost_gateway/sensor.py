try:
    from homeassistant.components.sensor import SensorEntity
    from homeassistant.components.sensor import SensorDeviceClass
    from homeassistant.helpers.update_coordinator import CoordinatorEntity
    from homeassistant.helpers.entity import EntityCategory
except ImportError:  # Offline contract tests without the HA runtime.
    from enum import Enum

    class SensorEntity:
        pass

    class SensorDeviceClass:
        ENUM = "enum"

    class CoordinatorEntity:
        def __init__(self, coordinator):
            self.coordinator = coordinator

    class EntityCategory(Enum):
        DIAGNOSTIC = "diagnostic"

from decimal import Decimal

from .const import DOMAIN
from .presentation import name_language, read_sensor_names
from .arva_rates import OSLO
from .arva_rates import current_variable_rate
from .arva_taxes import residential_tax_profile, tax_profile_provenance
from .arva_parser import SOURCE

CAPACITY_TIERS = (
    ("0_2", 0, 2), ("2_5", 2, 5), ("5_10", 5, 10),
    ("10_15", 10, 15), ("15_20", 15, 20), ("20_25", 20, 25),
    ("25_50", 25, 50), ("50_75", 50, 75), ("75_100", 75, 100),
    ("100_plus", 100, None),
)

def _current_state(coordinator):
    provider = getattr(coordinator, "provider", None)
    current = getattr(provider, "state", None) if provider is not None else None
    return current if current is not None else getattr(coordinator, "data", None)


def _json_safe(value):
    """Convert numeric attribute values at the HA boundary, not in calculations."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def _documented_fields(coordinator, state):
    if state is None or state.snapshot is None or state.status not in ("fresh", "stale"):
        return {
            "source_window_observation": {
                "status": "not_found",
                "reported_day_window": None,
                "reported_night_window": None,
                "reported_change": False,
            },
            "effective_from": None,
            "last_success": None if state is None or state.last_success is None
            else state.last_success.isoformat(),
            "freshness": "unavailable" if state is None else state.status,
        }
    snapshot = state.snapshot
    return {
        "day_window_oslo": list(snapshot["day_window"]),
        "night_window_oslo": list(snapshot["night_window"]),
        "source_window_observation": snapshot.get(
            "source_window_observation", {
                "status": "not_found",
                "reported_day_window": None,
                "reported_night_window": None,
                "reported_change": False,
            }),
        "effective_from": snapshot["effective_from"].isoformat(),
        "last_success": state.last_success.isoformat() if state.last_success else None,
        "freshness": state.status,
        "valid_from": snapshot["effective_from"].isoformat(),
        "valid_to": "–",
    }


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = hass.data[DOMAIN][entry.entry_id]
    entities = [
        ArvaPriceSensor(coordinator),
        ArvaHealthSensor(coordinator),
        ArvaComponentSensor(coordinator, "day_energy_rate"),
        ArvaComponentSensor(coordinator, "night_energy_rate"),
        ArvaComponentSensor(coordinator, "consumption_tax"),
        ArvaComponentSensor(coordinator, "energy_fund"),
        ArvaComponentSensor(coordinator, "vat"),
        *(ArvaComponentSensor(coordinator, "capacity_" + key)
          for key, _, _ in CAPACITY_TIERS),
        ArvaValueStatusSensor(coordinator),
    ]
    language = name_language(entry, hass.config.language)
    names = await hass.async_add_executor_job(read_sensor_names, language)
    for entity in entities:
        # Supply the original English object ID before localising the name.
        # HA resolves collisions and keeps existing registry IDs by unique ID.
        english = entity._attr_name
        object_id = ("electricity_grid_cost" if isinstance(entity, ArvaPriceSensor)
                     else english.lower().replace(" ", "_").replace("–", "_"))
        entity.entity_id = "sensor." + object_id
        entity._attr_name = names[entity._attr_translation_key]
    async_add_entities(entities)


class ArvaNamedSensor(CoordinatorEntity, SensorEntity):
    @property
    def name(self):
        """Use the entry's name language; keep the translation key for enum states."""
        return self._attr_name


class ArvaPriceSensor(ArvaNamedSensor):
    _attr_has_entity_name = True
    _attr_name = "Grid electricity cost"
    _attr_translation_key = "electricity_price"
    _attr_native_unit_of_measurement = "NOK/kWh"

    def __init__(self, coordinator):
        super().__init__(coordinator)
        self._attr_unique_id = "arva_electricity_price"

    @property
    def native_value(self):
        state = _current_state(self.coordinator)
        if state is None or state.snapshot is None or state.status not in ("fresh", "stale"):
            return None
        try:
            return current_variable_rate(
                state, self.coordinator.provider._clock(), self.coordinator.profile) / 100
        except ValueError:
            return None

    @property
    def extra_state_attributes(self):
        state = _current_state(self.coordinator)
        fields = _documented_fields(self.coordinator, state)
        fields["source_health"] = "unavailable" if state is None else state.status
        return fields

    @property
    def available(self):
        state = _current_state(self.coordinator)
        return bool(state and state.snapshot and state.status in ("fresh", "stale"))


class ArvaHealthSensor(ArvaNamedSensor):
    _attr_has_entity_name = True
    _attr_name = "Source health"
    _attr_translation_key = "source_health"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["healthy", "error", "suppressed", "unknown"]

    def __init__(self, coordinator):
        super().__init__(coordinator)
        self._attr_unique_id = "arva_source_health"

    @property
    def native_value(self):
        provider = self.coordinator.provider
        if provider._last_attempt == "suppressed":
            return "suppressed"
        if provider.diagnostics.get("failure_category") is not None:
            return "error"
        if provider._last_attempt in ("attempted", "dispatched"):
            return "healthy"
        return "unknown"

    @property
    def available(self):
        return _current_state(self.coordinator) is not None

    @property
    def extra_state_attributes(self):
        provider = self.coordinator.provider
        state = _current_state(self.coordinator)
        return {
            "metric_id": "arva.status.source_health",
            "source_type": "network_tariff",
            "source_name": "Arva",
            "public_reference": SOURCE,
            "last_attempt": provider._last_attempt,
            "last_attempt_at": provider.diagnostics.get("reservation_at"),
            "last_success": state.last_success.isoformat()
            if state and state.last_success else None,
            "retrieval_error": provider.diagnostics.get("failure_category"),
            "tax_provenance": list(tax_profile_provenance(self.coordinator.profile)),
            **provider.diagnostics,
        }


class ArvaComponentSensor(ArvaNamedSensor):
    """A single independently addressable tariff or tax component."""

    _COMPONENTS = {
        "day_energy_rate": {
            "name": "Day energy rate",
            "unique_id": "arva_day_energy_rate",
            "unit": "NOK/kWh",
            "translation_key": "day_energy_rate",
            "metric_id": "arva.energy.day_nok_per_kwh",
        },
        "night_energy_rate": {
            "name": "Night energy rate",
            "unique_id": "arva_night_energy_rate",
            "unit": "NOK/kWh",
            "translation_key": "night_energy_rate",
            "metric_id": "arva.energy.night_nok_per_kwh",
        },
        "consumption_tax": {
            "name": "Consumption tax",
            "unique_id": "arva_consumption_tax",
            "unit": "NOK/kWh",
            "translation_key": "consumption_tax",
            "metric_id": "arva.tax.consumption_nok_per_kwh",
        },
        "energy_fund": {
            "name": "Energy fund",
            "unique_id": "arva_energy_fund",
            "unit": "NOK/kWh",
            "translation_key": "energy_fund",
            "metric_id": "arva.tax.energy_fund_nok_per_kwh",
        },
        "vat": {
            "name": "VAT",
            "unique_id": "arva_vat",
            "unit": "%",
            "translation_key": "vat",
            "metric_id": "arva.tax.vat_percent",
        },
    }
    _CAPACITY_NAMES = {
        "0_2": "Monthly capacity charge 0–2 kW",
        "2_5": "Monthly capacity charge 2–5 kW",
        "5_10": "Monthly capacity charge 5–10 kW",
        "10_15": "Monthly capacity charge 10–15 kW",
        "15_20": "Monthly capacity charge 15–20 kW",
        "20_25": "Monthly capacity charge 20–25 kW",
        "25_50": "Monthly capacity charge 25–50 kW",
        "50_75": "Monthly capacity charge 50–75 kW",
        "75_100": "Monthly capacity charge 75–100 kW",
        "100_plus": "Monthly capacity charge from 100 kW",
    }

    def __init__(self, coordinator, component):
        super().__init__(coordinator)
        if component not in self._COMPONENTS:
            if not component.startswith("capacity_") or (
                    component.removeprefix("capacity_") not in self._CAPACITY_NAMES):
                raise ValueError("unsupported Arva component")
        self._component = component
        self._attr_has_entity_name = True
        if component.startswith("capacity_"):
            tier_key = component.removeprefix("capacity_")
            suffix = "plus" if tier_key == "100_plus" else tier_key
            self._attr_translation_key = "capacity_" + suffix
            self._attr_name = self._CAPACITY_NAMES[tier_key]
            self._attr_unique_id = "arva_monthly_capacity_" + suffix
            self._attr_native_unit_of_measurement = "NOK/month"
            self._attr_suggested_display_precision = 0
        else:
            definition = self._COMPONENTS[component]
            self._attr_translation_key = definition["translation_key"]
            self._attr_name = definition["name"]
            self._attr_unique_id = definition["unique_id"]
            self._attr_native_unit_of_measurement = definition["unit"]
            self._attr_suggested_display_precision = 4

    def _value(self):
        state = _current_state(self.coordinator)
        if (state is None or state.snapshot is None or
                state.status not in ("fresh", "stale")):
            return None
        if self._component.startswith("capacity_"):
            tier_key = self._component.removeprefix("capacity_")
            tier_index = next((i for i, (key, _, _) in enumerate(CAPACITY_TIERS)
                               if key == tier_key), None)
            tiers = state.snapshot.get("tiers") or ()
            if tier_index is None or tier_index >= len(tiers):
                return None
            return tiers[tier_index][2]
        if self._component in ("day_energy_rate", "night_energy_rate"):
            tiers = state.snapshot.get("tiers") or ()
            if not tiers:
                return None
            index = 4 if self._component == "day_energy_rate" else 5
            return float(tiers[0][index] / 100)
        try:
            tax = residential_tax_profile(
                self.coordinator.profile,
                self.coordinator.provider._clock().astimezone(OSLO).date())
        except ValueError:
            return None
        values = {
            "consumption_tax": tax.consumption_ore_per_kwh / 100,
            "energy_fund": tax.energy_fund_ore_per_kwh / 100,
            "vat": tax.vat_fraction * 100,
        }
        return float(values[self._component])

    @property
    def native_value(self):
        return self._value()

    @property
    def available(self):
        return self._value() is not None

    @property
    def extra_state_attributes(self):
        state = _current_state(self.coordinator)
        if state is None or state.snapshot is None:
            return {
                "metric_id": self._metric_id(),
                "freshness": "unavailable" if state is None else state.status,
                "effective_from": None,
                "last_success": None if state is None or state.last_success is None
                else state.last_success.isoformat(),
                "valid_from": None,
                "valid_to": "–",
            }
        attrs = {
            "metric_id": self._metric_id(),
            "freshness": state.status,
            "effective_from": state.snapshot["effective_from"].isoformat(),
            "last_success": state.last_success.isoformat()
            if state.last_success else None,
            "valid_from": state.snapshot["effective_from"].isoformat(),
            "valid_to": "–",
        }
        if self._component.startswith("capacity_"):
            tier_key = self._component.removeprefix("capacity_")
            tier_index = next((i for i, (key, _, _) in enumerate(CAPACITY_TIERS)
                               if key == tier_key), None)
            if tier_index is not None:
                _, lower, upper = CAPACITY_TIERS[tier_index]
                attrs["lower_kw"] = lower
                attrs["upper_kw"] = upper
        elif self._component == "day_energy_rate":
            attrs["period_oslo"] = "06:00–22:00 Europe/Oslo"
        elif self._component == "night_energy_rate":
            attrs["period_oslo"] = "22:00–06:00 Europe/Oslo"
        if self._component in ("consumption_tax", "energy_fund", "vat"):
            try:
                tax = residential_tax_profile(
                    self.coordinator.profile,
                    self.coordinator.provider._clock().astimezone(OSLO).date())
                attrs.update({
                    "valid_from": tax.valid_from.isoformat(),
                    "valid_until_exclusive": tax.valid_until_exclusive.isoformat(),
                })
                if self._component == "vat":
                    attrs["vat_fraction"] = float(tax.vat_fraction)
            except ValueError:
                attrs["valid_from"] = None
                attrs["valid_until_exclusive"] = None
        return attrs

    def _metric_id(self):
        if self._component.startswith("capacity_"):
            return "arva.capacity.monthly_nok." + self._component.removeprefix("capacity_") + "_kw"
        return self._COMPONENTS[self._component]["metric_id"]


class ArvaValueStatusSensor(ArvaNamedSensor):
    """Freshness of the retained tariff values, distinct from source health."""

    _attr_has_entity_name = True
    _attr_translation_key = "arva_value_status"
    _attr_name = "Tariff value status"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["fresh", "stale", "unavailable"]
    _attr_suggested_display_precision = 0

    def __init__(self, coordinator):
        super().__init__(coordinator)
        self._attr_unique_id = "arva_tariff_value_status"

    @property
    def native_value(self):
        state = _current_state(self.coordinator)
        if state is None or state.snapshot is None:
            return "unavailable"
        return state.status if state.status in ("fresh", "stale") else "stale"

    @property
    def available(self):
        return _current_state(self.coordinator) is not None

    @property
    def extra_state_attributes(self):
        state = _current_state(self.coordinator)
        if state is None or state.snapshot is None:
            return {"metric_id": "arva.status.tariff_value",
                    "valid_from": None, "valid_to": "–",
                    "last_verified": None}
        return {
            "metric_id": "arva.status.tariff_value",
            "valid_from": state.snapshot["effective_from"].isoformat(),
            "valid_to": "–",
            "last_verified": state.last_success.isoformat()
            if state.last_success else None,
        }
