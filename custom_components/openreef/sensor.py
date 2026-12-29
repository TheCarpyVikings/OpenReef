"""Reef Health as an ordinary Home Assistant sensor, for other screens and automations."""
from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import health_monitor
from .const import DOMAIN, INTEGRATION_VERSION, NAME


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    async_add_entities([ReefHealthSensor(entry, hass.data[DOMAIN][health_monitor.KEY])])


class ReefHealthSensor(SensorEntity):
    """The score from 0 to 100, or unknown while OpenReef cannot see the tank."""

    _attr_has_entity_name = True
    _attr_translation_key = "reef_health"
    _attr_should_poll = False
    _attr_icon = "mdi:heart-pulse"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 0
    _unrecorded_attributes = frozenset({"next_action", "worked_out_at"})

    def __init__(self, entry: ConfigEntry, monitor: health_monitor.Monitor) -> None:
        self._monitor = monitor
        self._attr_unique_id = f"{entry.entry_id}_reef_health"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)}, name=NAME, manufacturer=NAME,
            entry_type=DeviceEntryType.SERVICE, sw_version=INTEGRATION_VERSION)

    async def async_added_to_hass(self) -> None:
        self._monitor.listeners.add(self.async_write_ha_state)
        self.async_on_remove(lambda: self._monitor.listeners.discard(self.async_write_ha_state))

    @property
    def native_value(self) -> int | None:
        return self._monitor.current["score"]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {key: value for key, value in self._monitor.current.items() if key != "score"}
