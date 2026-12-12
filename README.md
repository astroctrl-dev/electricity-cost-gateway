# Electricity Cost Gateway

Electricity Cost Gateway provides the current Arva grid tariff price per kWh in Home Assistant. It is not a spot-market price, a retail-provider bill, or a capacity-charge sensor.

## Name language and entity ID

Choose **Default (follow Home Assistant language)**, **English (GB)**, **Norsk bokmål**, or **Norsk nynorsk** in the integration's friendly-name language setting. The price sensor is named **Grid electricity cost** in English, **Nettkostnad for strøm** in Bokmål, and **Nettkostnad for straum** in Nynorsk. A new registry entry uses `sensor.electricity_grid_cost` independent of language.

## Installation and update

1. In HACS, add `https://github.com/astroctrl-dev/electricity-cost-gateway` as a custom repository of type **Integration**.
2. Install or update **Electricity Cost Gateway** to the latest release.
3. Restart Home Assistant when prompted.
4. Add and configure the integration and select **Arva**.

Version 1.0.3 is a version-only release with no functional changes.

Before updating an existing installation, note the price sensor's current entity ID, including any custom ID. The integration keeps the existing registered entity ID; no rename or bulk reference update is required. After updating and restarting, check that the price sensor still has that ID and that an existing automation referencing it still points to the sensor. New installations use `sensor.electricity_grid_cost` when available.

The entity-ID behavior is covered by offline registration tests. A live Home Assistant upgrade and automation execution have not been verified by this documentation change.
