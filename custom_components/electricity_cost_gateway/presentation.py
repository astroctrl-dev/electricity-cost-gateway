"""Presentation settings, independent of tariff acquisition."""

import json
from pathlib import Path

from .const import CONF_NAME_LANGUAGE, LANGUAGE_DEFAULT


def operator_label(name, areas):
    noun = "Price area" if len(areas) == 1 else "Price areas"
    return f"{name} — electricity grid operator. {noun}: {', '.join(areas)}."


def name_language(entry, ha_language):
    selected = entry.options.get(
        CONF_NAME_LANGUAGE, entry.data.get(CONF_NAME_LANGUAGE, LANGUAGE_DEFAULT)
    )
    language = ha_language if selected == LANGUAGE_DEFAULT else selected
    primary = language.lower().replace("_", "-").partition("-")[0]
    return {"nb": "nb", "no": "nb", "nn": "nn"}.get(primary, "en")


def read_sensor_names(language):
    """Read a bundled catalogue in the executor, never on the HA event loop."""
    path = Path(__file__).with_name("translations") / f"{language}.json"
    sensors = json.loads(path.read_text(encoding="utf-8"))["entity"]["sensor"]
    return {key: value["name"] for key, value in sensors.items()}
