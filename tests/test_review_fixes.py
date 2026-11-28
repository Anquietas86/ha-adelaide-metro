"""Regression tests for the 2026-11-28 review fixes."""

from __future__ import annotations

import time
import zipfile
from datetime import timedelta
from unittest.mock import patch

import pytest
from aiohttp import ClientError
from google.transit import gtfs_realtime_pb2
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.adelaide_metro.api import parse_static_gtfs
from custom_components.adelaide_metro.const import (
    DOMAIN,
    SERVICE_ALERTS_URL,
    STATIC_GTFS_URL,
    TRIP_UPDATES_URL,
    VEHICLE_POSITIONS_URL,
)
from custom_components.adelaide_metro.gtfs_cache import StaticGtfsCache

from .conftest import (
    SCHEDULED_IN_S,
    build_static_zip,
    build_trip_updates,
    build_vehicles,
)


def _feed() -> gtfs_realtime_pb2.FeedMessage:
    feed = gtfs_realtime_pb2.FeedMessage()
    feed.header.gtfs_realtime_version = "2.0"
    return feed


def _serve(aioclient_mock, trip_updates: bytes, alerts: bytes, scheduled_in_s: int | None = None) -> None:
    aioclient_mock.clear_requests()
    aioclient_mock.get(STATIC_GTFS_URL, content=build_static_zip(scheduled_in_s))
    aioclient_mock.get(TRIP_UPDATES_URL, content=trip_updates)
    aioclient_mock.get(SERVICE_ALERTS_URL, content=alerts)
    aioclient_mock.get(VEHICLE_POSITIONS_URL, content=build_vehicles([]))


async def _setup(hass: HomeAssistant, entry) -> None:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def _next_departure(hass: HomeAssistant, stop_id: str = "16490"):
    entity_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"adelaide_metro_{stop_id}_next_departure")
    assert entity_id
    return hass.states.get(entity_id)


# --- Static timetable filter ---------------------------------------------------


def test_static_filter_keeps_only_requested_stops() -> None:
    static = parse_static_gtfs(build_static_zip(), frozenset({"SEAFRD"}), frozenset({"16490"}))
    assert set(static.schedules) == {"16490"}
    # Indexes are still complete
    assert set(static.stops) == {"16490", "16491"}


def test_static_filter_by_route_when_no_stops() -> None:
    static = parse_static_gtfs(build_static_zip(), frozenset({"SEAFRD"}))
    assert set(static.schedules) == {"16490", "16491"}
    assert parse_static_gtfs(build_static_zip(), frozenset({"OTHER"})).schedules == {}


def test_static_unfiltered_keeps_no_timetables() -> None:
    assert parse_static_gtfs(build_static_zip()).schedules == {}


# --- Static cache validation ---------------------------------------------------


async def test_invalid_download_keeps_cached_bundle(hass: HomeAssistant, aioclient_mock) -> None:
    good = build_static_zip()
    aioclient_mock.get(STATIC_GTFS_URL, content=good)
    cache = StaticGtfsCache(hass)
    assert await cache.async_get(timedelta(hours=24)) == good

    aioclient_mock.clear_requests()
    aioclient_mock.get(STATIC_GTFS_URL, content=b"<html>Down for maintenance</html>")
    assert await cache.async_get(timedelta(hours=24), force=True) == good
    assert cache.zip_path.read_bytes() == good


async def test_invalid_download_without_cache_raises(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.get(STATIC_GTFS_URL, content=b"<html>nope</html>")
    cache = StaticGtfsCache(hass)
    with pytest.raises(zipfile.BadZipFile):
        await cache.async_get(timedelta(hours=24))
    assert not cache.zip_path.exists()


# --- Stable auto-discovery -----------------------------------------------------


async def test_auto_discovery_keeps_existing_stop_sensors(hass: HomeAssistant, feeds, monkeypatch) -> None:
    monkeypatch.setattr("custom_components.adelaide_metro.coordinator.MAX_AUTO_DISCOVERED_STOPS", 1)
    entry = MockConfigEntry(domain=DOMAIN, data={"routes": ["SEAFRD"], "stops": []})
    entry.add_to_hass(hass)
    # 16491 was picked on an earlier run; 16490 sorts first but must not displace it
    registry = er.async_get(hass)
    old = registry.async_get_or_create(
        "sensor", DOMAIN, "adelaide_metro_16491_next_departure", config_entry=entry, suggested_object_id="my_station"
    )
    await _setup(hass, entry)

    assert hass.data[DOMAIN][entry.entry_id].stops == ["16491"]
    assert registry.async_get_entity_id("sensor", DOMAIN, "adelaide_metro_16491_next_departure") == old.entity_id


# --- Delay-only and time-less stop updates ---------------------------------------


def _trip_update_without_time(delay: int | None) -> bytes:
    feed = _feed()
    ent = feed.entity.add(id="tu")
    ent.trip_update.trip.trip_id = "T3"
    ent.trip_update.trip.route_id = "SEAFRD"
    stu = ent.trip_update.stop_time_update.add(stop_id="16490")
    if delay is not None:
        stu.departure.delay = delay
    else:
        stu.stop_sequence = 1
    return feed.SerializeToString()


async def test_delay_only_update_uses_timetable_plus_delay(
    hass: HomeAssistant, aioclient_mock, config_entry
) -> None:
    _serve(aioclient_mock, _trip_update_without_time(120), _feed().SerializeToString(), SCHEDULED_IN_S)
    await _setup(hass, config_entry)

    dep = _next_departure(hass).attributes["departures"][0]
    assert dep["trip_id"] == "T3"
    assert dep["realtime"] is True
    assert dep["delay_minutes"] == 2
    assert dep["delay_source"] == "feed"
    assert dep["time"] - dep["scheduled_time"] == 120
    assert abs(dep["time"] - (time.time() + SCHEDULED_IN_S + 120)) < 5


async def test_stop_update_without_time_or_delay_falls_back_to_timetable(
    hass: HomeAssistant, aioclient_mock, config_entry
) -> None:
    _serve(aioclient_mock, _trip_update_without_time(None), _feed().SerializeToString(), SCHEDULED_IN_S)
    await _setup(hass, config_entry)

    dep = _next_departure(hass).attributes["departures"][0]
    assert dep["trip_id"] == "T3"
    assert dep["realtime"] is False


# --- Alerts ----------------------------------------------------------------------


async def test_disruption_from_alert_on_unmonitored_stop(hass: HomeAssistant, aioclient_mock, config_entry) -> None:
    alerts = _feed()
    ent = alerts.entity.add(id="A9")
    ent.alert.header_text.translation.add(text="Adelaide station closed")
    ent.alert.informed_entity.add(stop_id="16491")  # on SEAFRD, but only 16490 is monitored
    _serve(aioclient_mock, build_trip_updates(int(time.time()) + 600), alerts.SerializeToString())
    await _setup(hass, config_entry)

    entity_id = er.async_get(hass).async_get_entity_id("binary_sensor", DOMAIN, "adelaide_metro_route_SEAFRD_disruption")
    state = hass.states.get(entity_id)
    assert state.state == "on"
    assert state.attributes["alerts"] == ["Adelaide station closed"]


async def test_alerts_without_id_get_separate_entities(hass: HomeAssistant, aioclient_mock, config_entry) -> None:
    alerts = _feed()
    for header in ("Lift out of order", "Buses replace trains"):
        ent = alerts.entity.add(id="")
        ent.alert.header_text.translation.add(text=header)
        ent.alert.informed_entity.add(route_id="SEAFRD")
    _serve(aioclient_mock, build_trip_updates(int(time.time()) + 600), alerts.SerializeToString())
    await _setup(hass, config_entry)

    registry = er.async_get(hass)
    alert_entities = [
        e for e in er.async_entries_for_config_entry(registry, config_entry.entry_id)
        if e.unique_id.startswith("adelaide_metro_alert_")
    ]
    assert len(alert_entities) == 2
    assert {hass.states.get(e.entity_id).state for e in alert_entities} == {"Lift out of order", "Buses replace trains"}


# --- Repairs ---------------------------------------------------------------------


async def test_removing_entry_clears_repairs(hass: HomeAssistant, feeds) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data={"routes": ["SEAFRD", "NOPE"], "stops": ["16490"]})
    entry.add_to_hass(hass)
    await _setup(hass, entry)
    issue_id = f"unknown_routes_{entry.entry_id}"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


# --- Legacy string stops ---------------------------------------------------------


async def test_legacy_string_stops_are_split(hass: HomeAssistant, feeds) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"routes": ["SEAFRD"]},
        options={"routes": ["SEAFRD"], "stops": "16490, 16491"},
    )
    entry.add_to_hass(hass)
    await _setup(hass, entry)
    assert hass.data[DOMAIN][entry.entry_id].stops == ["16490", "16491"]


# --- Static refresh failure (replaces a test that never reached this path) -------


async def test_static_refresh_failure_backs_off(hass: HomeAssistant, feeds, config_entry) -> None:
    await _setup(hass, config_entry)
    coordinator = hass.data[DOMAIN][config_entry.entry_id]
    coordinator._last_static_gtfs_refresh -= timedelta(days=2)

    with patch.object(StaticGtfsCache, "async_get", side_effect=ClientError("boom")):
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61))
        await hass.async_block_till_done()

    assert coordinator.last_update_success
    assert coordinator.stop_index
    # Retries in about an hour rather than on the next poll
    age = dt_util.utcnow() - coordinator._last_static_gtfs_refresh
    expected = timedelta(hours=coordinator._static_gtfs_refresh_hours - 1)
    assert abs(age - expected) < timedelta(minutes=5)
    assert _next_departure(hass).state not in ("unavailable", "unknown")
