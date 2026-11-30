"""Binary sensor: is there an active DIVERA 24/7 alarm?"""

from __future__ import annotations

from datetime import datetime, timedelta

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import (
    ACTIVE_ALARM_WINDOW,
    CONF_GROUPS,
    DOMAIN,
    alarm_group_ids,
    parse_group_ids,
)
from .coordinator import DiveraConfigEntry, DiveraCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DiveraConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the binary sensor from a config entry."""
    coordinator = entry.runtime_data
    async_add_entities(
        [DiveraActiveAlarmSensor(coordinator), DiveraPushSensor(coordinator)]
    )


def _device_info(coordinator: DiveraCoordinator) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, coordinator.config_entry.entry_id)},
        name="Divera247",
        manufacturer="DIVERA GmbH",
        entry_type=DeviceEntryType.SERVICE,
        configuration_url="https://app.divera247.com",
    )


def _is_closed(value) -> bool:
    """DIVERA may send true/false, 1/0 or "1"/"0"."""
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes")
    return bool(value)


def _alarm_start(alarm: dict) -> datetime | None:
    """Start time of the alarm from 'date' (or 'ts_create'), if usable."""
    for key in ("date", "ts_create"):
        value = alarm.get(key)
        if isinstance(value, str) and value.strip().isdigit():
            value = int(value.strip())
        if isinstance(value, (int, float)) and value > 0:
            if value > 1e11:  # milliseconds
                value = value / 1000
            try:
                return dt_util.utc_from_timestamp(value)
            except (OverflowError, OSError, ValueError):
                continue
    return None


class DiveraActiveAlarmSensor(CoordinatorEntity[DiveraCoordinator], BinarySensorEntity):
    """On while the last alarm is open and recent."""

    _attr_has_entity_name = True
    _attr_translation_key = "active_alarm"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: DiveraCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_active_alarm"
        self._attr_device_info = _device_info(coordinator)

    @property
    def _group_filter(self) -> list[str]:
        return parse_group_ids(self.coordinator.config_entry.options.get(CONF_GROUPS))

    @property
    def _matched_groups(self) -> list[str]:
        groups = alarm_group_ids(self.coordinator.data)
        wanted = self._group_filter
        return [g for g in groups if g in wanted] if wanted else groups

    @property
    def is_on(self) -> bool:
        alarm = self.coordinator.data
        if not alarm or _is_closed(alarm.get("closed")):
            return False
        if self._group_filter and not self._matched_groups:
            return False
        started = _alarm_start(alarm)
        if started is None:
            # No usable timestamp: rather alarm than miss an open alarm.
            return True
        age = dt_util.utcnow() - started
        return age <= timedelta(minutes=ACTIVE_ALARM_WINDOW)

    @property
    def icon(self) -> str:
        return "mdi:alarm-light" if self.is_on else "mdi:alarm-light-off-outline"

    @property
    def extra_state_attributes(self) -> dict:
        alarm = self.coordinator.data or {}
        return {
            "id": alarm.get("id"),
            "title": alarm.get("title"),
            "groups": alarm_group_ids(alarm),
            "group_filter": self._group_filter,
            "matched_groups": self._matched_groups,
            "matched_group_names": self.coordinator.names_for(self._matched_groups),
        }


class DiveraPushSensor(CoordinatorEntity[DiveraCoordinator], BinarySensorEntity):
    """On while DIVERA pushes changes over the WebSocket."""

    _attr_has_entity_name = True
    _attr_translation_key = "push_connected"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: DiveraCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_push_connected"
        self._attr_device_info = _device_info(coordinator)

    @property
    def available(self) -> bool:
        return True

    @property
    def is_on(self) -> bool:
        return self.coordinator.push_connected
