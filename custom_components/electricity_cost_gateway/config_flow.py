import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers.selector import SelectSelector, SelectSelectorConfig
from .const import (
    DOMAIN, CONF_SOURCE, SOURCE_ARVA, CONF_TAX_PROFILE,
    CONF_NAME_LANGUAGE, LANGUAGE_DEFAULT, SUPPORTED_TAX_PROFILES,
)
from .presentation import operator_label


def _settings_schema(settings, *, setup=False):
    source = settings.get(CONF_SOURCE, SOURCE_ARVA)
    fields = {
        vol.Required(
            CONF_SOURCE, default=[source] if isinstance(source, str) else source
        ): SelectSelector(SelectSelectorConfig(
            multiple=True,
            options=[{"value": SOURCE_ARVA, "label": operator_label("Arva", ("NO4",))}],
        )),
        vol.Required(CONF_NAME_LANGUAGE, default=settings.get(
            CONF_NAME_LANGUAGE, LANGUAGE_DEFAULT)): SelectSelector(SelectSelectorConfig(
                options=[
                    {"value": LANGUAGE_DEFAULT, "label": "Default (follow HA configured language)"},
                    {"value": "en-GB", "label": "English (GB)"},
                    {"value": "nb", "label": "Norsk bokmål"},
                    {"value": "nn", "label": "Norsk nynorsk"},
                ],
            )),
    }
    if setup:
        fields[vol.Required(CONF_TAX_PROFILE)] = vol.In(SUPPORTED_TAX_PROFILES)
    return vol.Schema(fields)


class ArvaConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        if user_input is not None and user_input[CONF_SOURCE] == [SOURCE_ARVA]:
            return self.async_create_entry(title="Arva", data=user_input)
        return self.async_show_form(
            step_id="user",
            data_schema=_settings_schema(user_input or {}, setup=True),
            errors={CONF_SOURCE: "select_arva"} if user_input is not None else {},
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return GatewayOptionsFlow()


class GatewayOptionsFlow(config_entries.OptionsFlow):
    async def async_step_init(self, user_input=None):
        entry = self.config_entry
        if user_input is not None and user_input[CONF_SOURCE] == [SOURCE_ARVA]:
            return self.async_create_entry(title="", data={**entry.options, **user_input})
        return self.async_show_form(
            step_id="init",
            data_schema=_settings_schema({**entry.data, **entry.options, **(user_input or {})}),
            errors={CONF_SOURCE: "select_arva"} if user_input is not None else {},
        )
