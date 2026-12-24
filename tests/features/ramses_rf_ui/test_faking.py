"""Tests for the faked room and hot water sensors (ramses_rf_ui faking)."""

import asyncio
import copy
import inspect
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.ramses_extras.features.ramses_rf_ui import (
    faking,
    websocket_commands,
)
from custom_components.ramses_extras.features.ramses_rf_ui import (
    layout as layout_mod,
)
from custom_components.ramses_extras.features.ramses_rf_ui.zone_assign import (
    ZoneAssignError,
)

CTL = "01:145038"
CTL2 = "01:200000"
ROOM = "03:123456"
WATER = "07:123456"
VALVE = "04:000001"
THERMOSTAT = "34:000001"
HALL = "sensor.hall"
START = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

# Past require_admin and async_response, to the coroutines themselves.
ws_faked_add = inspect.unwrap(websocket_commands.ws_faked_add)
ws_faked_bind = inspect.unwrap(websocket_commands.ws_faked_bind)
ws_faked_check = inspect.unwrap(websocket_commands.ws_faked_check)
ws_faked_source = inspect.unwrap(websocket_commands.ws_faked_source)


def _schema() -> dict[str, Any]:
    """Return a schema with both faked sensors, in no zone yet."""
    return {
        "_owner": "me",
        "main_tcs": CTL,
        CTL: {
            "stored_hotwater": {"hotwater_valve": "13:000001"},
            "zones": {
                # A valve that stands in as the sensor, and a real sensor.
                "00": {"sensor": VALVE, "actuators": [VALVE]},
                "01": {"sensor": THERMOSTAT, "actuators": []},
            },
        },
        ROOM: {"_class": "THM", "_faked": True, "_owner": "me"},
        WATER: {"_class": "DHW", "_faked": True, "_owner": "me"},
        "orphans_heat": [ROOM, WATER],
    }


def _placed() -> dict[str, Any]:
    """Return the schema with both faked sensors where they were bound."""
    schema = faking.place_sensor(_schema(), ROOM, f"{CTL}_00")
    return faking.place_sensor(schema, WATER, f"{CTL}_HW")


# ---- The schema -------------------------------------------------------


@pytest.mark.parametrize(
    ("device_type", "name", "trait"),
    [("RND", " Hall ", {"_name": "Hall"}), ("DHW", "  ", {})],
)
def test_add_sensor(device_type: str, name: str, trait: dict[str, str]) -> None:
    # Arrange
    schema = {"_owner": "me", "orphans_heat": [VALVE]}
    before = copy.deepcopy(schema)

    # Act
    new = faking.add_sensor(schema, ROOM, device_type, name)

    # Assert
    assert new[ROOM] == {
        "_class": device_type,
        "_faked": True,
        "_owner": "me",
        **trait,
    }
    assert new["orphans_heat"] == [VALVE, ROOM]
    assert schema == before


def test_add_sensor_has_an_owner_when_the_schema_has_none() -> None:
    # Act
    new = faking.add_sensor({CTL: {}}, ROOM, "THM")

    # Assert: what ramses_cc takes for ours; without one it has to be accepted
    assert new[ROOM]["_owner"] == "me"
    assert "_owner" not in new


def test_new_device_id_is_not_one_in_use() -> None:
    # Arrange: one in a zone of the schema only, one only seen on the air
    schema = {CTL: {"zones": {"00": {"sensor": "03:002000"}}}}
    numbers = [2000, 3000, 4000]

    # Act
    with patch.object(faking.random, "randint", side_effect=numbers):
        dev_id = faking.new_device_id("THM", schema, ["03:003000"])

    # Assert
    assert dev_id == "03:004000"


@pytest.mark.parametrize(
    ("traits", "kind"),
    [
        ({"_class": "THM", "_faked": True}, "room"),
        ({"_class": "dts", "_faked": True}, "room"),
        ({"_class": "DHW", "_faked": True}, "dhw"),
        ({"_class": "THM"}, None),
        ({"_class": "THM", "_faked": False}, None),
        # Faked, but no temperature sensor: a remote, a radiator valve.
        ({"_class": "REM", "_faked": True}, None),
        ({"_class": "TRV", "_faked": True}, None),
        (None, None),
    ],
)
def test_sensor_kind(traits: Any, kind: str | None) -> None:
    assert faking.sensor_kind({ROOM: traits}, ROOM) == kind


def test_place_sensor_takes_the_place_of_a_stand_in_valve() -> None:
    # Arrange
    schema = _schema()
    before = copy.deepcopy(schema)

    # Act
    new = faking.place_sensor(schema, ROOM, f"{CTL}_00")

    # Assert: the valve stays an actuator, and the device stays faked
    assert new[CTL]["zones"]["00"]["sensor"] == ROOM
    assert new[CTL]["zones"]["00"]["actuators"] == [VALVE]
    assert new[ROOM] == schema[ROOM]
    assert new["orphans_heat"] == [WATER]
    assert faking.placed_in(new, ROOM) == f"{CTL}_00"
    assert faking.placed_in(schema, ROOM) is None
    assert schema == before


def test_place_sensor_under_the_hot_water() -> None:
    # Arrange: it was under the hot water of another controller
    schema = _schema()
    schema[CTL2] = {"stored_hotwater": {"sensor": WATER}}

    # Act
    new = faking.place_sensor(schema, WATER, f"{CTL}_HW")

    # Assert
    assert new[CTL]["stored_hotwater"] == {
        "hotwater_valve": "13:000001",
        "sensor": WATER,
    }
    assert new[CTL2]["stored_hotwater"] == {}
    assert new["orphans_heat"] == [ROOM]
    assert faking.placed_in(new, WATER) == f"{CTL}_HW"


@pytest.mark.parametrize(
    ("dev_id", "zone_id", "code"),
    [
        (ROOM, f"{CTL}_01", "sensor_taken"),
        (ROOM, f"{CTL}_HW", "invalid_zone"),
        (WATER, f"{CTL}_00", "invalid_zone"),
        (WATER, f"{CTL2}_HW", "unknown_controller"),
        (THERMOSTAT, f"{CTL}_00", "not_faked"),
        (ROOM, "nonsense", "unknown_controller"),
    ],
)
def test_place_sensor_refused(dev_id: str, zone_id: str, code: str) -> None:
    with pytest.raises(ZoneAssignError) as err:
        faking.place_sensor(_schema(), dev_id, zone_id)
    assert err.value.code == code


def test_place_sensor_not_over_a_real_hot_water_sensor() -> None:
    # Arrange
    schema = _schema()
    schema[CTL]["stored_hotwater"]["sensor"] = "07:000001"

    # Act / Assert
    with pytest.raises(ZoneAssignError) as err:
        faking.place_sensor(schema, WATER, f"{CTL}_HW")
    assert err.value.code == "sensor_taken"


# ---- The temperatures -------------------------------------------------


def _state(value: str, unit: str | None = "°C") -> SimpleNamespace:
    return SimpleNamespace(state=value, attributes={"unit_of_measurement": unit})


class _Connection:
    def __init__(self) -> None:
        self.user = SimpleNamespace(is_admin=True)
        self.errors: list[tuple[str, str]] = []
        self.results: list[Any] = []

    def context(self, _msg: Any) -> str:
        return "the user"

    def send_error(self, _id: int, code: str, message: str) -> None:
        self.errors.append((code, message))

    def send_result(self, _id: int, payload: Any = None) -> None:
        self.results.append(payload)


class _House:
    """A Home Assistant with ramses_cc loaded, and a clock to move."""

    def __init__(self, schema: dict[str, Any]) -> None:
        self.now = START
        self.states: dict[str, Any] = {HALL: _state("20.0")}
        self.entry = SimpleNamespace(options={"schema": schema})
        self.coordinator = MagicMock(zones=[], devices=[], removed_devices=set())
        self.coordinator.entry = self.entry
        self.listeners: list[Any] = []
        self.coordinator.client.add_msg_handler = self._listen
        # What the controllers answer when asked, the last one again and
        # again: packets, or what sending the question raises.
        self.answers: list[list[str] | BaseException] = [[]]
        self.asked: list[str] = []
        self.clock = 0.0
        self.coordinator.client.create_cmd = dict
        self.coordinator.client.async_send_raw_command = self._send
        self.coordinator.entities = {
            f"{dev}-temperature": SimpleNamespace(
                entity_id=f"sensor.{dev.replace(':', '_')}_temperature"
            )
            for dev in (ROOM, WATER)
        }
        self.coordinator.discovery_manager.get_devices.return_value = []
        self.coordinator.discovery_manager.metadata = {}
        self.loaded = [SimpleNamespace(runtime_data=self.coordinator)]
        self.hass = MagicMock(data={})
        self.hass.loop = SimpleNamespace(
            time=lambda: self.clock,
            create_future=lambda: asyncio.get_running_loop().create_future(),
        )
        self.hass.states.get = lambda entity_id: self.states.get(entity_id)
        self.hass.services.async_call = AsyncMock()
        self.hass.config_entries.async_loaded_entries = lambda _: self.loaded
        self.hass.config_entries.async_update_entry = self._update_entry
        self.store = MagicMock(
            async_load=AsyncMock(return_value=None), async_save=AsyncMock()
        )

    def _update_entry(self, entry: Any, *, options: dict[str, Any]) -> None:
        entry.options = options

    def _listen(self, handler: Any) -> Any:
        self.listeners.append(handler)
        return lambda: self.listeners.remove(handler)

    def _receive(self, line: str) -> None:
        verb, addr1, addr2, _, code, _, payload = line.split()
        packet = SimpleNamespace(
            # As ramses_tx has them: two characters.
            verb=f"{verb:>2}",
            addr1=addr1,
            addr2=addr2,
            code=code,
            raw_payload=payload,
        )
        for handler in list(self.listeners):
            handler(packet)

    def hears(self, *packets: str) -> None:
        """Let ramses_cc receive these packets while it binds."""

        async def bind(*_: Any, **__: Any) -> None:
            for line in packets:
                self._receive(line)

        self.hass.services.async_call.side_effect = bind

    async def _send(self, command: dict[str, str]) -> None:
        self.asked.append(" ".join(command.values()))
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, BaseException):
            raise answer
        for line in answer:
            self._receive(line)

    async def sleep(self, seconds: float) -> None:
        """Stand in for ``asyncio.sleep``: only the clock of the house moves."""
        self.clock += seconds

    async def asks(self, run: Callable[..., Any], msg: dict[str, Any]) -> _Connection:
        """Run a command that asks the controller; without the waiting."""
        conn = _Connection()
        with (
            patch.object(faking.asyncio, "sleep", self.sleep),
            patch.object(faking, "ANSWER_WAIT", 0.01),
        ):
            await run(self.hass, conn, {"id": 1, **msg})
        return conn

    @property
    def schema(self) -> dict[str, Any]:
        return self.entry.options["schema"]

    def feed(self, sources: dict[str, str]) -> faking.FakedSensorFeed:
        with patch.object(faking, "Store", return_value=self.store):
            feed = faking.FakedSensorFeed(self.hass)
        feed.sources = sources
        self.hass.data[faking.DATA_KEY] = feed
        return feed

    async def check(self, feed: faking.FakedSensorFeed, minutes: float = 1) -> list:
        """Move the clock, check, and return the calls it made."""
        self.now += timedelta(minutes=minutes)
        self.hass.services.async_call.reset_mock()
        with patch.object(faking.dt_util, "utcnow", side_effect=lambda: self.now):
            await feed.async_check(self.now)
        return self.calls()

    def calls(self) -> list[tuple[str, Any, Any]]:
        """Return the ramses_cc actions called: name, who for, and what."""
        found = []
        for call in self.hass.services.async_call.await_args_list:
            domain, action, data = call.args
            assert domain == "ramses_cc"
            assert call.kwargs["blocking"] is True
            found.append((action, data.get("entity_id"), data.get("temperature")))
        return found


# The answer of the controller that binds its zone 00.


def has(payload: str) -> str:
    """Return the answer of a controller to which sensor it has."""
    length = len(payload) // 2
    return f"RP {CTL} 18:000001 --:------ 000C {length:03d} {payload}"


ANSWER_00 = f"W {CTL} {ROOM} --:------ 1FC9 006 00230906368E"
ROOM_ENTITY = "sensor.03_123456_temperature"
WATER_ENTITY = "sensor.07_123456_temperature"


@pytest.mark.parametrize(
    ("state", "value"),
    [(_state("20.456"), 20.46), (_state("68", "°F"), 20.0), (_state("-3"), -3.0)],
)
def test_read_source(state: Any, value: float) -> None:
    hass = MagicMock()
    hass.states.get.return_value = state
    assert faking.read_source(hass, HALL) == value


@pytest.mark.parametrize(
    "state",
    [
        None,
        _state("unavailable"),
        _state("unknown"),
        _state("nan"),
        _state("55", "%"),
        _state("20", None),
    ],
)
def test_read_source_without_a_temperature(state: Any) -> None:
    hass = MagicMock()
    hass.states.get.return_value = state
    with pytest.raises(faking.SourceError, match=HALL):
        faking.read_source(hass, HALL)


async def test_feed_sends_changes_and_repeats() -> None:
    # Arrange
    house = _House(_placed())
    feed = house.feed({ROOM: HALL})

    # Act / Assert: the first one, then nothing while it is the same
    assert await house.check(feed) == [("put_room_temp", ROOM_ENTITY, 20.0)]
    assert await house.check(feed) == []
    # a change of 0.1 is sent, a smaller one is not
    house.states[HALL] = _state("20.1")
    assert await house.check(feed) == [("put_room_temp", ROOM_ENTITY, 20.1)]
    house.states[HALL] = _state("20.05")
    assert await house.check(feed, 13) == []
    # and 15 minutes after the last one it is repeated
    assert await house.check(feed, 2) == [("put_room_temp", ROOM_ENTITY, 20.05)]


async def test_feed_hot_water_uses_its_own_action() -> None:
    house = _House(_placed())
    house.states[HALL] = _state("55.5")
    feed = house.feed({WATER: HALL})
    assert await house.check(feed) == [("put_dhw_temp", WATER_ENTITY, 55.5)]


async def test_feed_sends_nothing_before_it_is_bound() -> None:
    # Arrange: in no zone, and one that is not faked (any more)
    schema = _schema()
    del schema[WATER]["_faked"]
    house = _House(schema)
    feed = house.feed({ROOM: HALL, WATER: HALL, "03:999999": HALL})

    # Act / Assert
    assert await house.check(feed) == []
    # Bound: sent at the next check
    house.entry.options = {"schema": _placed()}
    calls = await house.check(feed)
    assert ("put_room_temp", ROOM_ENTITY, 20.0) in calls


async def test_feed_stops_while_the_source_is_unavailable() -> None:
    # Arrange
    house = _House(_placed())
    feed = house.feed({ROOM: HALL})
    await house.check(feed)

    # Act / Assert: the last temperature is not repeated
    house.states[HALL] = _state("unavailable")
    assert await house.check(feed, 20) == []
    status = feed.status(house.schema)[ROOM]
    assert status["problem"] == f"{HALL} is unavailable."
    assert (status["value"], status["zone"]) == (20.0, f"{CTL}_00")
    # and it goes on by itself
    house.states[HALL] = _state("20.0")
    assert await house.check(feed) == [("put_room_temp", ROOM_ENTITY, 20.0)]
    status = feed.status(house.schema)[ROOM]
    assert status == {
        "kind": "room",
        "zone": f"{CTL}_00",
        "source": HALL,
        "value": 20.0,
        "sent_at": house.now.isoformat(),
        "problem": None,
    }


async def test_feed_problem_of_one_sensor_does_not_stop_the_others() -> None:
    # Arrange: ramses_cc refuses the first one
    house = _House(_placed())
    feed = house.feed({ROOM: HALL, WATER: HALL})
    house.hass.services.async_call.side_effect = [RuntimeError("no radio"), None]

    # Act
    calls = await house.check(feed)

    # Assert: tried again at the next check, as it was not sent
    assert [c[0] for c in calls] == ["put_room_temp", "put_dhw_temp"]
    status = feed.status(house.schema)
    assert status[ROOM]["problem"] == "no radio"
    assert status[ROOM]["sent_at"] is None
    assert status[WATER]["problem"] is None
    house.hass.services.async_call.side_effect = None
    assert [c[0] for c in await house.check(feed)] == ["put_room_temp"]
    assert feed.status(house.schema)[ROOM]["problem"] is None


async def test_feed_does_not_send_what_ramses_cc_refuses() -> None:
    # Arrange: out of the range of the action; no entity to send it with
    house = _House(_placed())
    house.states[HALL] = _state("-5")
    feed = house.feed({WATER: HALL, ROOM: HALL})
    del house.coordinator.entities[f"{ROOM}-temperature"]

    # Act / Assert
    assert await house.check(feed) == []
    status = feed.status(house.schema)
    assert "out of range" in status[WATER]["problem"]
    assert "no temperature entity" in status[ROOM]["problem"]


async def test_feed_waits_while_ramses_cc_reloads_or_a_send_is_running() -> None:
    # Arrange
    house = _House(_placed())
    feed = house.feed({ROOM: HALL})
    loaded, house.loaded = house.loaded, []

    # Act / Assert
    assert await house.check(feed) == []
    house.loaded = loaded

    async def check_again(*_: Any, **__: Any) -> None:
        await feed.async_check()

    house.hass.services.async_call.side_effect = check_again
    assert len(await house.check(feed)) == 1


async def test_feed_loads_and_saves_its_sources() -> None:
    # Arrange: an entry without a sensor is left out
    house = _House(_placed())
    saved = {"sources": {ROOM: HALL, WATER: None}}
    house.store.async_load.return_value = saved
    feed = house.feed({})
    house.hass.data.clear()
    stop = MagicMock(return_value="truthy")

    # Act
    with patch.object(faking, "async_track_time_interval", return_value=stop) as track:
        await feed.async_start()

    # Assert: running once a minute, with what was saved
    assert faking.get_feed(house.hass) is feed
    assert track.call_args.args == (house.hass, feed.async_check, timedelta(minutes=1))
    assert feed.sources == {ROOM: HALL}
    # A new source is saved and sent at once; without one nothing is
    await feed.async_set_source(ROOM, "sensor.attic")
    assert house.store.async_save.await_args.args == (
        {"sources": {ROOM: "sensor.attic"}},
    )
    assert feed.status(house.schema)[ROOM]["problem"] == "sensor.attic does not exist."
    await feed.async_set_source(ROOM, HALL)
    assert house.calls() == [("put_room_temp", ROOM_ENTITY, 20.0)]
    await feed.async_set_source(ROOM, None)
    assert house.store.async_save.await_args.args == ({"sources": {}},)
    # Stopped; Home Assistant wants None from an unload
    assert feed.async_stop() is None
    stop.assert_called_once_with()
    assert faking.get_feed(house.hass) is None


# ---- The websocket commands ------------------------------------------


def _with_layout(house: _House) -> None:
    """Give the house the saved layout, as when the feature is running."""
    with patch.object(layout_mod, "Store", return_value=house.store):
        house.hass.data[layout_mod.DATA_KEY] = layout_mod.PanelLayout(house.hass)


@pytest.mark.parametrize(
    ("device_type", "dev_id", "kind"),
    [
        # What the ramses_cc wiki allows for a faked sensor.
        ("THM", "03:004000", "room"),
        ("DTS", "12:004000", "room"),
        ("DT2", "22:004000", "room"),
        ("RND", "34:004000", "room"),
        ("DHW", "07:004000", "dhw"),
    ],
)
async def test_ws_faked_add_is_of_the_type_picked(
    device_type: str, dev_id: str, kind: str
) -> None:
    # Arrange
    house = _House(_schema())
    _with_layout(house)
    conn = _Connection()

    # Act
    with patch.object(faking.random, "randint", return_value=4000):
        await ws_faked_add(house.hass, conn, {"id": 1, "device_type": device_type})

    # Assert
    assert not conn.errors
    assert conn.results[0]["device_id"] == dev_id
    assert house.schema[dev_id]["_class"] == device_type
    assert faking.sensor_kind(house.schema, dev_id) == kind


def test_ws_systems_tree_has_the_types_to_pick_from() -> None:
    # Arrange
    house = _House(_schema())
    _with_layout(house)
    conn = _Connection()

    # Act
    websocket_commands.ws_systems_tree(house.hass, conn, {"id": 1})

    # Assert: per place, the one that is picked by default first
    types = conn.results[0]["faked_types"]
    assert [(t["kind"], t["type"], t["prefix"]) for t in types] == [
        ("room", "THM", "03"),
        ("room", "DTS", "12"),
        ("room", "DT2", "22"),
        ("room", "RND", "34"),
        ("dhw", "DHW", "07"),
    ]
    assert all(t["name"] for t in types)


async def test_ws_faked_add() -> None:
    # Arrange
    house = _House({"_owner": "me", CTL: {"zones": {"00": {}}}})
    house.coordinator.devices = [SimpleNamespace(id="03:002000")]
    _with_layout(house)
    feed = house.feed({})
    conn = _Connection()
    msg = {"id": 1, "device_type": "THM", "name": "Hall", "source": HALL}

    # Act
    with patch.object(faking.random, "randint", side_effect=[2000, 3000]):
        await ws_faked_add(house.hass, conn, msg)

    # Assert: in the schema, in no zone, and nothing is sent yet
    assert not conn.errors
    (result,) = conn.results
    assert result["device_id"] == "03:003000"
    assert result["schema"] == house.schema
    assert house.schema["03:003000"]["_faked"] is True
    assert house.schema["03:003000"]["_name"] == "Hall"
    assert house.schema["orphans_heat"] == ["03:003000"]
    assert feed.sources == {"03:003000": HALL}
    assert house.calls() == []


async def test_ws_faked_bind() -> None:
    # Arrange: ramses_cc saves something else while it waits
    house = _House(_schema())
    _with_layout(house)
    house.hears(ANSWER_00)
    bind = house.hass.services.async_call.side_effect

    async def answer(*_: Any, **__: Any) -> None:
        schema = copy.deepcopy(house.schema)
        schema[CTL]["zones"]["02"] = {}
        house.entry.options = {"schema": schema}
        await bind()

    house.hass.services.async_call.side_effect = answer

    # Act
    conn = await house.asks(ws_faked_bind, {"device_id": ROOM, "zone_id": f"{CTL}_00"})

    # Assert: ramses_cc binds, then the sensor is in the zone
    house.hass.services.async_call.assert_awaited_once_with(
        "ramses_cc",
        "bind_device",
        {
            "device_id": ROOM,
            "offer": {"2309": "00", "30C9": "00", "0008": "00"},
            "confirm": {"2309": "00"},
        },
        blocking=True,
        context="the user",
    )
    assert not conn.errors
    assert conn.results[0]["zone_id"] == f"{CTL}_00"
    assert faking.placed_in(house.schema, ROOM) == f"{CTL}_00"
    assert "02" in house.schema[CTL]["zones"]
    assert not house.listeners


async def test_ws_faked_bind_hot_water_again() -> None:
    # Arrange: it is in its place already
    house = _House(_placed())
    before = house.entry.options
    _with_layout(house)
    house.hears(f"W {CTL} {WATER} --:------ 1FC9 006 0010A006368E")
    house.answers = [[has("000D001DE240")]]

    # Act
    conn = await house.asks(ws_faked_bind, {"device_id": WATER, "zone_id": f"{CTL}_HW"})

    # Assert: bound, and no write, so no reload
    data = house.hass.services.async_call.await_args.args[2]
    assert data == {
        "device_id": WATER,
        "offer": {"1260": "00"},
        "confirm": {"1260": "00"},
    }
    assert conn.results == [
        {"schema": before["schema"], "zone_id": f"{CTL}_HW", "listed": WATER}
    ]
    assert house.asked == [f"RQ {CTL} 000C 000D"]
    assert house.entry.options is before


async def test_ws_faked_bind_without_an_answer_changes_nothing() -> None:
    # Arrange
    house = _House(_schema())
    before = house.entry.options
    _with_layout(house)
    house.hass.services.async_call.side_effect = RuntimeError("Timed out")

    # Act
    conn = await house.asks(ws_faked_bind, {"device_id": ROOM, "zone_id": f"{CTL}_00"})

    # Assert
    assert conn.errors == [("bind_failed", "Timed out")]
    assert not conn.results
    assert house.entry.options is before
    assert not house.listeners


@pytest.mark.parametrize(
    ("kind", "offer", "confirm"),
    [
        # Recorded from a real DTS92 and a real CS92, see the binding logs
        # and tests of ramses_rf.
        (
            "room",
            "0023095A23FD0030C95A23FD0000085A23FD001FC95A23FD",
            "0023095A23FD",
        ),
        ("dhw", "0012601CB388001FC91CB388", "0012601CB388"),
    ],
)
def test_binds_with_the_codes_of_a_real_sensor(
    kind: str, offer: str, confirm: str
) -> None:
    # Arrange: six bytes for each code; ramses_rf adds the last one
    codes = [offer[i + 2 : i + 6] for i in range(0, len(offer), 12)]

    # Assert
    assert [*faking.KINDS[kind].offer, "1FC9"] == codes
    assert faking.KINDS[kind].confirm == confirm[2:6]


async def test_ws_faked_bind_goes_where_the_controller_answered_for() -> None:
    # Arrange: zone 00 is picked, but another controller binds its zone 03.
    # What else is on the air is not the answer.
    schema = _schema()
    schema[CTL2] = {"zones": {"03": {}}}
    house = _House(schema)
    _with_layout(house)
    house.hears(
        f"I {ROOM} --:------ {ROOM} 1FC9 012 0030C90DE240001FC90DE240",
        f"W {CTL} {THERMOSTAT} --:------ 1FC9 006 01230906368E",
        f"W {CTL} {ROOM} --:------ 2309 003 0107D0",
        f"W {CTL2} {ROOM} --:------ 1FC9 006 032309070D40",
        ANSWER_00,
    )

    # Act
    conn = await house.asks(ws_faked_bind, {"device_id": ROOM, "zone_id": f"{CTL}_00"})

    # Assert
    assert not conn.errors
    assert conn.results[0]["zone_id"] == f"{CTL2}_03"
    assert faking.placed_in(house.schema, ROOM) == f"{CTL2}_03"


@pytest.mark.parametrize(
    ("answer", "code", "text"),
    [
        # Zone 01 has a real thermostat; a controller of the neighbours.
        (f"W {CTL} {ROOM} --:------ 1FC9 006 01230906368E", "sensor_taken", "zone 01"),
        (f"W {CTL2} {ROOM} --:------ 1FC9 006 032309070D40", "not_found", "zone 03"),
    ],
)
async def test_ws_faked_bind_cannot_go_where_the_controller_answered_for(
    answer: str, code: str, text: str
) -> None:
    # Arrange
    house = _House(_schema())
    before = house.entry.options
    _with_layout(house)
    house.hears(answer)

    # Act
    conn = await house.asks(ws_faked_bind, {"device_id": ROOM, "zone_id": f"{CTL}_00"})

    # Assert: it says who answered, and for what
    [(error, message)] = conn.errors
    assert error == code
    assert message.startswith(f"{answer.split()[1]} answered, for its {text}, but")
    assert house.entry.options is before


async def test_ws_faked_bind_is_not_bound_when_it_is_not_known_by_whom() -> None:
    # Arrange: ramses_cc reports no problem, but no answer was seen
    house = _House(_schema())
    before = house.entry.options
    _with_layout(house)

    # Act
    conn = await house.asks(ws_faked_bind, {"device_id": ROOM, "zone_id": f"{CTL}_00"})

    # Assert
    assert [c for c, _ in conn.errors] == ["bind_failed"]
    assert house.entry.options is before


@pytest.mark.parametrize(
    ("dev_id", "zone_id", "code"),
    [
        (ROOM, f"{CTL}_01", "sensor_taken"),
        (THERMOSTAT, f"{CTL}_00", "not_faked"),
        (WATER, f"{CTL2}_HW", "not_found"),
    ],
)
async def test_ws_faked_bind_refused_before_anything_is_sent(
    dev_id: str, zone_id: str, code: str
) -> None:
    # Arrange
    house = _House(_schema())
    _with_layout(house)

    # Act
    conn = await house.asks(ws_faked_bind, {"device_id": dev_id, "zone_id": zone_id})

    # Assert
    assert [c for c, _ in conn.errors] == [code]
    house.hass.services.async_call.assert_not_awaited()


@pytest.mark.parametrize(
    ("payload", "listed"),
    [
        # Recorded from real controllers, see the logs in the ramses_rf tests.
        ("0304003029F4", "12:010740"),
        ("01047FFFFFFF", ""),
        ("000D001CB763", "07:046947"),
        ("000D7FFFFFFF", ""),
    ],
)
async def test_ask_sensor(payload: str, listed: str) -> None:
    # Arrange
    house = _House(_schema())
    house.answers = [[has(payload)]]
    index = "HW" if payload[2:4] == "0D" else payload[:2]

    # Act
    answer = await faking.async_ask_sensor(house.hass, f"{CTL}_{index}")

    # Assert
    assert answer == listed
    assert house.asked == [f"RQ {CTL} 000C {payload[:4]}"]
    assert not house.listeners


NONE_00 = "00047FFFFFFF"
ROOM_00 = "0004000DE240"
OTHER_00 = "000400880001"


@pytest.mark.parametrize(
    ("answers", "listed", "asked", "placed"),
    [
        # It can take the controller a moment.
        ([[], [NONE_00], [ROOM_00]], ROOM, 3, True),
        ([[NONE_00]], "", 7, False),
        ([[NONE_00], [OTHER_00], []], "34:000001", 7, False),
        # It answered the binding, and then says nothing: as far as known
        # it is bound.
        ([[]], None, 7, True),
        ([RuntimeError("No radio")], None, 7, True),
        # What ramses_rf raises when it stops: not that this is cancelled.
        ([asyncio.CancelledError()], None, 7, True),
    ],
)
async def test_ws_faked_bind_asks_whether_the_controller_has_it(
    answers: list[Any], listed: str | None, asked: int, placed: bool
) -> None:
    # Arrange
    house = _House(_schema())
    before = house.entry.options
    _with_layout(house)
    house.hears(ANSWER_00)
    house.answers = [
        a if isinstance(a, BaseException) else [has(p) for p in a] for a in answers
    ]

    # Act
    conn = await house.asks(ws_faked_bind, {"device_id": ROOM, "zone_id": f"{CTL}_00"})

    # Assert: in the zone, unless the controller has something else there
    assert not conn.errors
    [result] = conn.results
    assert (result["zone_id"], result["listed"]) == (f"{CTL}_00", listed)
    assert result["schema"] == house.schema
    assert house.asked == [f"RQ {CTL} 000C 0004"] * asked
    assert faking.placed_in(house.schema, ROOM) == (f"{CTL}_00" if placed else None)
    assert (house.entry.options is before) is not placed
    assert not house.listeners


async def test_ask_sensor_only_takes_the_answer_to_the_question() -> None:
    # Arrange: the question itself, another controller, another zone, the
    # valves of this zone, another code, and one cut short
    house = _House(_schema())
    house.answers = [
        [
            f"RQ 18:000001 {CTL} --:------ 000C 002 0004",
            f"RP {CTL2} 18:000001 --:------ 000C 006 {ROOM_00}",
            has("0104000DE240"),
            has("0008000DE240"),
            f"RP {CTL} 18:000001 --:------ 0004 006 {ROOM_00}",
            has("000400"),
            f"I {CTL} --:------ {CTL} 000C 006 {ROOM_00}",
        ]
    ]

    # Act
    with patch.object(faking, "ANSWER_WAIT", 0.01):
        answer = await faking.async_ask_sensor(house.hass, f"{CTL}_00")

    # Assert
    assert answer is None


@pytest.mark.parametrize("reload", ["no ramses_cc", "no client"])
async def test_ask_sensor_while_ramses_cc_reloads(reload: str) -> None:
    # Arrange
    house = _House(_schema())
    if reload == "no client":
        house.coordinator.client = None
    else:
        house.loaded = []

    # Act and assert
    assert await faking.async_ask_sensor(house.hass, f"{CTL}_00") is None


@pytest.mark.parametrize(
    ("schema", "answer", "listed", "asked", "place"),
    [
        # Bound, but not in the zone yet: it goes there.
        (_schema(), ROOM_00, ROOM, 1, f"{CTL}_00"),
        (_placed(), ROOM_00, ROOM, 1, f"{CTL}_00"),
        # Only told: it stays where it is.
        (_placed(), NONE_00, "", 2, f"{CTL}_00"),
        (_schema(), OTHER_00, "34:000001", 2, None),
        (_schema(), None, None, 2, None),
    ],
)
async def test_ws_faked_check(
    schema: dict[str, Any],
    answer: str | None,
    listed: str | None,
    asked: int,
    place: str | None,
) -> None:
    # Arrange
    house = _House(copy.deepcopy(schema))
    before = house.entry.options
    _with_layout(house)
    house.answers = [[has(answer)] if answer else []]

    # Act
    conn = await house.asks(ws_faked_check, {"device_id": ROOM, "zone_id": f"{CTL}_00"})

    # Assert: it is not bound again, and only written when it moves
    assert not conn.errors
    [result] = conn.results
    assert (result["zone_id"], result["listed"]) == (f"{CTL}_00", listed)
    assert house.asked == [f"RQ {CTL} 000C 0004"] * asked
    assert faking.placed_in(house.schema, ROOM) == place
    moves = place != faking.placed_in(schema, ROOM)
    assert (house.entry.options is before) is not moves
    house.hass.services.async_call.assert_not_awaited()


async def test_ws_faked_check_keeps_what_changed_meanwhile() -> None:
    # Arrange: something else is saved while the controller is asked
    house = _House(_schema())
    _with_layout(house)
    house.answers = [[has(ROOM_00)]]
    send = house.coordinator.client.async_send_raw_command

    async def changes(command: dict[str, str]) -> None:
        schema = copy.deepcopy(house.schema)
        schema[CTL]["zones"]["02"] = {}
        house.entry.options = {"schema": schema}
        await send(command)

    house.coordinator.client.async_send_raw_command = changes

    # Act
    await house.asks(ws_faked_check, {"device_id": ROOM, "zone_id": f"{CTL}_00"})

    # Assert
    assert faking.placed_in(house.schema, ROOM) == f"{CTL}_00"
    assert "02" in house.schema[CTL]["zones"]


@pytest.mark.parametrize(
    ("dev_id", "zone_id", "code"),
    [
        (ROOM, f"{CTL}_01", "sensor_taken"),
        (THERMOSTAT, f"{CTL}_00", "not_faked"),
        (WATER, f"{CTL2}_HW", "not_found"),
    ],
)
async def test_ws_faked_check_does_not_ask_where_it_cannot_go(
    dev_id: str, zone_id: str, code: str
) -> None:
    # Arrange
    house = _House(_schema())
    _with_layout(house)

    # Act
    conn = await house.asks(ws_faked_check, {"device_id": dev_id, "zone_id": zone_id})

    # Assert
    assert [c for c, _ in conn.errors] == [code]
    assert not conn.errors[0][1].startswith(f"{zone_id.partition('_')[0]} answered")
    assert house.asked == []


async def test_ws_faked_source() -> None:
    # Arrange
    house = _House(_placed())
    _with_layout(house)
    feed = house.feed({})
    conn = _Connection()

    # Act
    await ws_faked_source(
        house.hass, conn, {"id": 1, "device_id": ROOM, "source": HALL}
    )

    # Assert: sent at once, without a change of the schema
    assert not conn.errors
    assert conn.results[0]["feed"]["value"] == 20.0
    assert house.calls() == [("put_room_temp", ROOM_ENTITY, 20.0)]
    assert house.schema == _placed()
    # None also for a sensor that is gone from the schema
    house.entry.options = {"schema": {}}
    await ws_faked_source(
        house.hass, conn, {"id": 2, "device_id": ROOM, "source": None}
    )
    assert conn.results[1] == {"feed": None}
    assert feed.sources == {}


@pytest.mark.parametrize(
    ("dev_id", "source", "code"),
    [
        # Itself, another faked sensor, and not a sensor.
        (ROOM, ROOM_ENTITY, "invalid_source"),
        (ROOM, WATER_ENTITY, "invalid_source"),
        (ROOM, "climate.hall", "invalid_source"),
        (THERMOSTAT, HALL, "not_found"),
    ],
)
async def test_ws_faked_source_refused(dev_id: str, source: str, code: str) -> None:
    # Arrange
    house = _House(_placed())
    _with_layout(house)
    feed = house.feed({})
    conn = _Connection()

    # Act
    await ws_faked_source(
        house.hass, conn, {"id": 1, "device_id": dev_id, "source": source}
    )

    # Assert
    assert [c for c, _ in conn.errors] == [code]
    assert feed.sources == {}


def test_ws_systems_tree_marks_the_faked_sensors() -> None:
    # Arrange: a room sensor in its zone, the hot water one not bound
    schema = faking.place_sensor(_schema(), ROOM, f"{CTL}_00")
    house = _House(schema)
    _with_layout(house)
    house.feed({ROOM: HALL})
    conn = _Connection()

    # Act
    websocket_commands.ws_systems_tree(house.hass, conn, {"id": 1})

    # Assert
    (tree,) = conn.results
    zones = tree["systems"][0]["zones"]
    room, valve = zones[0]["devices"]
    assert (room["id"], room["faked"]) == (ROOM, True)
    assert room["feed"]["source"] == HALL
    assert room["feed"]["zone"] == f"{CTL}_00"
    assert (valve["faked"], valve["feed"]) == (False, None)
    (water,) = [d for d in tree["other_devices"] if d["id"] == WATER]
    assert (water["faked"], water["feed"]["zone"]) == (True, None)


def test_ws_systems_tree_without_the_devices_that_were_removed() -> None:
    # Arrange: ramses_rf still has all three; one is back in the schema
    house = _House({CTL: {"zones": {}}, "03:000002": {"_class": "THM"}})
    house.coordinator.devices = [
        SimpleNamespace(id=f"03:00000{n}", _SLUG="THM") for n in (1, 2, 3)
    ]
    house.coordinator.removed_devices = {"03:000001", "03:000002"}
    _with_layout(house)
    conn = _Connection()

    # Act
    websocket_commands.ws_systems_tree(house.hass, conn, {"id": 1})

    # Assert
    others = [d["id"] for d in conn.results[0]["other_devices"]]
    assert others == ["03:000002", "03:000003"]


@pytest.mark.parametrize(
    ("traits", "metadata", "status", "enabled"),
    [
        # In the schema as ours: ramses_cc keeps no record of it, and gives
        # one it has no record of the status of a new device.
        ({"_owner": "me"}, {}, "accepted", True),
        # New to ramses_cc as well, someone else's, and not in the schema.
        ({"_owner": "me"}, {ROOM: object()}, "new", False),
        ({"_owner": "neighbour"}, {}, "new", False),
        (None, {}, "new", False),
    ],
)
def test_ws_discovery_devices_new_only_when_ramses_cc_has_it_as_new(
    traits: dict[str, Any] | None,
    metadata: dict[str, Any],
    status: str,
    enabled: bool,
) -> None:
    # Arrange
    house = _House({"_owner": "me", **({ROOM: traits} if traits else {})})
    _with_layout(house)
    entry = MagicMock()
    entry.to_dict.return_value = {
        "device_id": ROOM,
        "status": "new",
        "enabled": False,
    }
    house.coordinator.discovery_manager.get_devices.return_value = [entry]
    house.coordinator.discovery_manager.metadata = metadata
    conn = _Connection()

    # Act
    websocket_commands.ws_discovery_devices(house.hass, conn, {"id": 1})

    # Assert: ramses_cc can only disable what it has a record of
    [device] = conn.results[0]["devices"]
    assert (device["status"], device["enabled"]) == (status, enabled)
    assert device["recorded"] is (ROOM in metadata)


def test_ws_discovery_devices_faked_as_in_the_schema() -> None:
    # Arrange: the scan does not know which devices are faked
    house = _House(_schema())
    _with_layout(house)
    entries = []
    for dev_id, faked in ((ROOM, False), (VALVE, False), ("37:000001", True)):
        entry = MagicMock()
        entry.to_dict.return_value = {
            "device_id": dev_id,
            "status": "accepted",
            "faked": faked,
        }
        entries.append(entry)
    house.coordinator.discovery_manager.get_devices.return_value = entries
    conn = _Connection()

    # Act
    websocket_commands.ws_discovery_devices(house.hass, conn, {"id": 1})

    # Assert
    faked_ids = [d["device_id"] for d in conn.results[0]["devices"] if d["faked"]]
    assert faked_ids == [ROOM, "37:000001"]
