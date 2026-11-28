from __future__ import annotations

from datetime import datetime
from pathlib import Path

from conftest import make_config
from pixelwand.config.models import Rule
from pixelwand.engine.rules import RuleEngine, parse_payload
from pixelwand.engine.scheduler import Scheduler
from pixelwand.engine.state import StateCache
from pixelwand.engine.templates import HAAccess


class Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.wall = datetime(2026, 11, 28, 12, 0)

    def __call__(self) -> float:
        return self.now


def scheduler(tmp_path: Path, cache: StateCache | None = None, **overrides: object) -> tuple[Scheduler, Clock]:
    clock = Clock()
    ha = HAAccess(cache or StateCache())
    return Scheduler(make_config(tmp_path, **overrides), ha.truthy, clock, lambda: clock.wall), clock


# --- Templates ---------------------------------------------------------------------


def test_templates_read_states_like_home_assistant(cache: StateCache):
    cache.load({"sensor.pv": 1234.5, "weather.home": {"state": "sunny", "attributes": {"temperature": 7}}})
    ha = HAAccess(cache)
    assert ha.render("{{ states('sensor.pv') | float | round(0) | int }} W") == "1234 W"
    assert ha.render("{{ state_attr('weather.home', 'temperature') }}") == "7"
    assert ha.truthy("{{ states('sensor.pv') | float > 100 }}")
    assert not ha.truthy("{{ is_state('weather.home', 'rainy') }}")
    assert ha.render("{{ states('sensor.fehlt') }}") == "unknown"
    assert ha.truthy(None)


def test_templates_are_sandboxed_and_fail_closed(cache: StateCache):
    ha = HAAccess(cache)
    assert ha.render("{{ ''.__class__.__mro__ }}") == ""
    assert ha.render("{{ 1 / 0 }}") == ""
    assert not ha.truthy("{{ kaputt( }}")


def test_plugin_permissions_filter_entities(cache: StateCache):
    cache.load({"sensor.outdoor_temp": 3, "lock.haustuer": "locked"})
    ha = HAAccess(cache, ["sensor.outdoor_*"])
    assert ha.state("sensor.outdoor_temp") == "3"
    assert ha.state("lock.haustuer") is None
    assert ha.render("{{ states('lock.haustuer') }}") == "unknown"


def test_history_records_numeric_values(cache: StateCache):
    cache.set("sensor.pv", 10)
    cache.set("sensor.pv", "unavailable")
    assert [v for _, v in cache.history("sensor.pv")] == [10.0]


# --- Scheduler ---------------------------------------------------------------------


def test_playlist_rotates_by_duration(tmp_path: Path):
    sched, clock = scheduler(tmp_path)
    assert sched.tick().key == "a"
    clock.now = 9.9
    assert sched.tick().key == "a"
    clock.now = 10.1
    assert sched.tick().key == "b"
    clock.now = 20.2
    assert sched.tick().key == "a"


def test_when_condition_skips_items(tmp_path: Path, cache: StateCache):
    cache.set("sensor.pv", 0)
    playlists = {
        "main": {
            "items": [
                {"scene": "a", "duration": 10},
                {"scene": "b", "duration": 10, "when": "{{ states('sensor.pv') | float > 100 }}"},
                {"scene": "c", "duration": 10},
            ]
        }
    }
    sched, clock = scheduler(tmp_path, cache, playlists=playlists)
    assert sched.tick().key == "a"
    clock.now = 11
    assert sched.tick().key == "c"
    cache.set("sensor.pv", 500)
    clock.now = 22
    assert sched.tick().key == "a"
    clock.now = 33
    assert sched.tick().key == "b"


def test_interrupt_returns_to_playlist(tmp_path: Path):
    sched, clock = scheduler(tmp_path)
    assert sched.tick().key == "a"
    sched.interrupt("c", duration=5)
    selection = sched.tick()
    assert (selection.key, selection.source) == ("c", "interrupt")
    clock.now = 5.1
    assert sched.tick().key == "a"


def test_higher_priority_preempts_and_lower_waits(tmp_path: Path):
    sched, clock = scheduler(tmp_path)
    sched.interrupt("a", duration=10, priority=5)
    assert sched.tick().key == "a"
    sched.interrupt("b", duration=10, priority=1)
    assert sched.tick().key == "a"  # niedrigere Priorität wartet
    sched.interrupt("c", duration=4, priority=9)
    assert sched.tick().key == "c"  # höhere verdrängt
    clock.now = 4.1
    assert sched.tick().key == "a"  # unterbrochene läuft weiter
    clock.now = 15
    assert sched.tick().key == "b"


def test_adhoc_interrupt_ends_when_scene_reports_done(tmp_path: Path):
    sched, _ = scheduler(tmp_path)
    sched.interrupt("__notify_1", None, definition={"type": "core.notification", "text": "x"})
    assert sched.tick().definition is not None
    assert sched.tick(current_done=True).source == "playlist"


def test_schedule_over_midnight_and_manual_override(tmp_path: Path):
    schedule = [
        {"between": ["06:30", "23:00"], "playlist": "main"},
        {"between": ["23:00", "06:30"], "playlist": "other"},
    ]
    sched, clock = scheduler(tmp_path, schedule=schedule)
    assert sched.active_playlist() == "main"
    clock.wall = datetime(2026, 11, 28, 23, 30)
    assert sched.active_playlist() == "other"
    clock.wall = datetime(2026, 11, 29, 3, 0)
    assert sched.tick().key == "c"
    sched.manual_playlist = "main"
    assert sched.tick().key == "a"


def test_pinned_scene_and_failed_scene(tmp_path: Path):
    sched, _ = scheduler(tmp_path)
    sched.pinned = "c"
    assert sched.tick().source == "pinned"
    sched.next()
    assert sched.tick().key == "a"
    sched.mark_failed("a")
    assert sched.tick().key == "b"
    sched.mark_failed("b")
    assert sched.tick().source == "fallback"


# --- Regeln ------------------------------------------------------------------------


class Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def show(self, scene, duration=None, priority=5):
        self.calls.append(("show", scene, duration, priority))

    def notify(self, payload):
        self.calls.append(("notify", payload))

    def set_brightness(self, percent):
        self.calls.append(("brightness", percent))

    def set_power(self, on):
        self.calls.append(("power", on))

    def set_playlist(self, name):
        self.calls.append(("playlist", name))

    def next(self):
        self.calls.append(("next",))


def rules(cache: StateCache, *definitions: dict) -> Recorder:
    recorder = Recorder()
    RuleEngine([Rule.model_validate(d) for d in definitions], cache, HAAccess(cache), recorder)
    return recorder


def test_state_trigger_fires_on_transition_only(cache: StateCache):
    cache.set("binary_sensor.klingel", "off")
    rec = rules(
        cache,
        {
            "trigger": {"state": "binary_sensor.klingel", "to": "on"},
            "action": {"show": "a", "duration": 20, "priority": 10},
        },
    )
    cache.set("binary_sensor.klingel", "off", {"x": 1})  # nur Attribut geändert
    assert rec.calls == []
    cache.set("binary_sensor.klingel", "on")
    assert rec.calls == [("show", "a", 20, 10)]


def test_initial_state_does_not_fire(cache: StateCache):
    rec = rules(cache, {"trigger": {"state": "binary_sensor.klingel", "to": "on"}, "action": {"next": True}})
    cache.set("binary_sensor.klingel", "on")  # Erstbefüllung beim Verbinden
    assert rec.calls == []


def test_event_trigger_passes_payload(cache: StateCache):
    rec = rules(cache, {"trigger": {"event": "pixelwand_notify"}, "action": {"notify": "{{ trigger.event.data }}"}})
    cache.fire_event("pixelwand_notify", {"text": "Hallo", "icon": "bell"})
    assert rec.calls == [("notify", {"text": "Hallo", "icon": "bell", "priority": 5})]


def test_condition_and_time_trigger(cache: StateCache):
    cache.set("input_boolean.gaeste", "on")
    recorder = Recorder()
    engine = RuleEngine(
        [
            Rule.model_validate(
                {
                    "trigger": {"time": "7:00"},
                    "condition": "{{ is_state('input_boolean.gaeste', 'off') }}",
                    "action": {"power": True},
                }
            ),
            Rule.model_validate({"trigger": {"time": "07:00"}, "action": {"playlist": "auto", "brightness": 40}}),
        ],
        cache,
        HAAccess(cache),
        recorder,
    )
    engine.tick(datetime(2026, 1, 1, 6, 59))
    engine.tick(datetime(2026, 1, 1, 7, 0))
    engine.tick(datetime(2026, 1, 1, 7, 0, 30))
    assert recorder.calls == [("brightness", 40), ("playlist", None)]


def test_parse_payload_variants():
    assert parse_payload('{"text": "a", "priority": 9}') == {"text": "a", "priority": 9}
    assert parse_payload("{'text': 'b'}") == {"text": "b"}
    assert parse_payload("Nur Text") == {"text": "Nur Text"}
