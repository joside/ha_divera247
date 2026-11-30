"""Tests for the DIVERA WebSocket push."""

from contextlib import asynccontextmanager
from datetime import timedelta
import json
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ha_divera247.api import DiveraClient, DiveraError
from custom_components.ha_divera247.const import CONF_ACCESSKEY, DOMAIN
from custom_components.ha_divera247.coordinator import DiveraCoordinator


def _text(payload) -> MagicMock:
    return MagicMock(type=aiohttp.WSMsgType.TEXT, data=json.dumps(payload))


class FakeWebSocket:
    def __init__(self, messages):
        self._messages = list(messages)
        self.sent = []

    async def send_json(self, data):
        self.sent.append(data)

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self._messages:
            raise StopAsyncIteration
        return self._messages.pop(0)


def _coordinator(hass, ws) -> DiveraCoordinator:
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_ACCESSKEY: "key"})
    entry.add_to_hass(hass)
    coordinator = DiveraCoordinator(hass, entry)

    @asynccontextmanager
    async def ws_connect(url, **kwargs):
        assert url == "wss://ws.divera247.com/ws"
        yield ws

    coordinator._session = MagicMock(ws_connect=ws_connect)
    coordinator.client = MagicMock()
    coordinator.client.async_get_jwt = AsyncMock(side_effect=["jwt1", "jwt2", "jwt3"])
    coordinator.async_request_refresh = AsyncMock()
    return coordinator


async def test_authenticates_and_refreshes_on_events(hass):
    ws = FakeWebSocket(
        [
            _text({"type": "init", "payload": {}}),
            _text({"type": "cluster-pull", "payload": {}}),
            _text({"type": "user-status", "payload": {}}),
            MagicMock(type=aiohttp.WSMsgType.BINARY, data=b""),
        ]
    )
    coordinator = _coordinator(hass, ws)
    await coordinator._async_push_session()

    assert ws.sent == [{"type": "authenticate", "payload": {"jwt": "jwt1"}}]
    assert coordinator.push_connected
    # once after init (catch up), once for cluster-pull, not for user-status
    assert coordinator.async_request_refresh.await_count == 2
    assert coordinator.update_interval == timedelta(seconds=300)


async def test_reauthenticates_once_on_expired_token(hass):
    ws = FakeWebSocket(
        [
            _text({"type": "jwtExpired"}),
            _text({"type": "init"}),
            _text({"type": "jwtExpired"}),
            _text({"type": "jwtExpired"}),
        ]
    )
    coordinator = _coordinator(hass, ws)
    with pytest.raises(DiveraError):
        await coordinator._async_push_session()
    assert [m["payload"]["jwt"] for m in ws.sent] == ["jwt1", "jwt2", "jwt3"]


async def test_disconnect_restores_poll_interval(hass):
    coordinator = _coordinator(hass, FakeWebSocket([]))
    coordinator._set_push_connected(True)
    assert coordinator.update_interval == timedelta(seconds=300)
    coordinator._set_push_connected(False)
    assert coordinator.update_interval == timedelta(seconds=60)


async def test_get_jwt():
    response = MagicMock(status=200)
    response.json = AsyncMock(return_value={"success": True, "data": {"jwt": "abc"}})
    session = MagicMock(get=AsyncMock(return_value=response))
    assert await DiveraClient(session, "key").async_get_jwt() == "abc"

    response.json = AsyncMock(return_value={"success": False, "data": {}})
    with pytest.raises(DiveraError):
        await DiveraClient(session, "key").async_get_jwt()


async def test_new_alarm_event(hass):
    from pytest_homeassistant_custom_component.common import async_capture_events

    events = async_capture_events(hass, "ha_divera247_new_alarm")
    coordinator = _coordinator(hass, FakeWebSocket([]))
    coordinator.client.async_get_last_alarm = AsyncMock(
        side_effect=[
            {"id": 1, "title": "alt"},
            {"id": 1, "title": "alt"},
            {"id": 2, "title": "B3 Wohnung", "group": [177768]},
        ]
    )
    for _ in range(3):
        await coordinator._async_update_data()
    await hass.async_block_till_done()

    assert len(events) == 1  # not for the alarm present at startup
    assert events[0].data["id"] == 2
    assert events[0].data["title"] == "B3 Wohnung"
    assert events[0].data["groups"] == ["177768"]
    assert events[0].data["matches_group_filter"] is True
