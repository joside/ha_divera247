"""Data update coordinator for DIVERA 24/7."""

from __future__ import annotations

import asyncio
from datetime import timedelta
import json
import logging
from typing import Any

import aiohttp

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_SCAN_INTERVAL
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import DiveraAuthError, DiveraClient, DiveraError
from .const import (
    CONF_ACCESSKEY,
    CONF_GROUPS,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    EVENT_NEW_ALARM,
    WS_FALLBACK_INTERVAL,
    WS_HEARTBEAT,
    WS_RECONNECT_MAX,
    WS_RECONNECT_MIN,
    WS_REFRESH_EVENTS,
    WS_URL,
    alarm_group_ids,
    parse_group_ids,
)

_LOGGER = logging.getLogger(__name__)
_UNSET: Any = object()

type DiveraConfigEntry = ConfigEntry[DiveraCoordinator]


class DiveraCoordinator(DataUpdateCoordinator[dict[str, Any] | None]):
    """Fetch the last alarm from DIVERA 24/7.

    A WebSocket tells us when the unit's data changed, then the alarm is fetched
    over REST right away. Polling keeps running as a safety net: at the
    configured interval while the WebSocket is down, at most every
    WS_FALLBACK_INTERVAL seconds while it is up.
    """

    config_entry: DiveraConfigEntry

    def __init__(self, hass: HomeAssistant, entry: DiveraConfigEntry) -> None:
        seconds = entry.options.get(
            CONF_SCAN_INTERVAL,
            entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
        )
        self._poll_interval = timedelta(seconds=int(seconds))
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=self._poll_interval,
        )
        self._session = async_get_clientsession(hass)
        self.client = DiveraClient(self._session, entry.data[CONF_ACCESSKEY])
        self.group_names: dict[str, str] = {}
        self.push_connected = False
        self._ws_delay = WS_RECONNECT_MIN
        self._last_alarm_id: Any = _UNSET

    async def async_load_group_names(self) -> None:
        """Fetch group names once; failures only cost the nice names."""
        try:
            self.group_names = await self.client.async_get_names()
        except DiveraError as err:
            _LOGGER.debug("Could not load DIVERA groups: %s", err)
            self.group_names = {}

    def names_for(self, group_ids: list[str]) -> list[str]:
        """Readable names for group ids (falls back to the id)."""
        return [self.group_names.get(gid, gid) for gid in group_ids]

    async def _async_update_data(self) -> dict[str, Any] | None:
        try:
            alarm = await self.client.async_get_last_alarm()
        except DiveraAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except DiveraError as err:
            raise UpdateFailed(str(err)) from err
        self._fire_if_new(alarm)
        return alarm

    def _fire_if_new(self, alarm: dict[str, Any] | None) -> None:
        """Fire EVENT_NEW_ALARM once per alarm id; not for the alarm found at startup."""
        alarm_id = str(alarm.get("id")) if alarm else None
        first = self._last_alarm_id is _UNSET
        previous, self._last_alarm_id = self._last_alarm_id, alarm_id
        if first or alarm is None or alarm_id == previous:
            return
        groups = alarm_group_ids(alarm)
        wanted = parse_group_ids(self.config_entry.options.get(CONF_GROUPS))
        self.hass.bus.async_fire(
            EVENT_NEW_ALARM,
            {
                "entry_id": self.config_entry.entry_id,
                "id": alarm.get("id"),
                "title": alarm.get("title"),
                "text": alarm.get("text"),
                "address": alarm.get("address"),
                "latitude": alarm.get("lat"),
                "longitude": alarm.get("lng"),
                "priority": alarm.get("priority"),
                "groups": groups,
                "group_names": self.names_for(groups),
                "matches_group_filter": not wanted or any(g in wanted for g in groups),
                "date": alarm.get("date"),
            },
        )

    # --- WebSocket push -------------------------------------------------------

    def start_push(self) -> None:
        """Run the WebSocket listener until the entry is unloaded."""
        self.config_entry.async_create_background_task(
            self.hass, self._async_push_loop(), f"{DOMAIN} websocket"
        )

    def _set_push_connected(self, connected: bool) -> None:
        if connected == self.push_connected:
            return
        self.push_connected = connected
        if connected:
            _LOGGER.debug("DIVERA WebSocket connected, polling slowed down")
            self.update_interval = max(
                self._poll_interval, timedelta(seconds=WS_FALLBACK_INTERVAL)
            )
        else:
            _LOGGER.debug("DIVERA WebSocket down, polling every %s", self._poll_interval)
            self.update_interval = self._poll_interval
        self.async_update_listeners()

    async def _async_push_loop(self) -> None:
        try:
            while True:
                try:
                    await self._async_push_session()
                    _LOGGER.debug("DIVERA WebSocket closed by the server")
                except DiveraAuthError:
                    # The key may not be allowed to use the WebSocket; polling
                    # still works, so only retry rarely.
                    _LOGGER.debug("DIVERA refused a WebSocket token")
                    self._ws_delay = WS_RECONNECT_MAX
                except (DiveraError, aiohttp.ClientError, TimeoutError) as err:
                    _LOGGER.debug("DIVERA WebSocket lost: %s", err)
                self._set_push_connected(False)
                await asyncio.sleep(self._ws_delay)
                self._ws_delay = min(self._ws_delay * 2, WS_RECONNECT_MAX)
        finally:
            self.push_connected = False

    async def _async_push_session(self) -> None:
        jwt = await self.client.async_get_jwt()
        async with self._session.ws_connect(WS_URL, heartbeat=WS_HEARTBEAT) as ws:
            await ws.send_json(_authenticate(jwt))
            refreshed_token = False
            async for msg in ws:
                if msg.type is not aiohttp.WSMsgType.TEXT:
                    continue
                msg_type = _message_type(msg.data)
                if msg_type == "init":
                    self._ws_delay = WS_RECONNECT_MIN
                    refreshed_token = False
                    self._set_push_connected(True)
                    # Catch up on anything missed while disconnected.
                    await self.async_request_refresh()
                elif msg_type == "jwtExpired":
                    if refreshed_token:
                        # A fresh token was rejected too: start over with backoff.
                        raise DiveraError("WebSocket token rejected")
                    refreshed_token = True
                    await ws.send_json(_authenticate(await self.client.async_get_jwt()))
                elif msg_type in WS_REFRESH_EVENTS or "alarm" in msg_type:
                    # Debounced: a burst of events causes a single request.
                    await self.async_request_refresh()
                else:
                    _LOGGER.debug("Ignoring DIVERA WebSocket event %s", msg_type)


def _authenticate(jwt: str) -> dict[str, Any]:
    return {"type": "authenticate", "payload": {"jwt": jwt}}


def _message_type(raw: str) -> str:
    try:
        message = json.loads(raw)
    except ValueError:
        return ""
    value = message.get("type") if isinstance(message, dict) else None
    return value if isinstance(value, str) else ""
