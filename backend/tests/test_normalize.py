import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.ingest.normalize import normalize_shelly, normalize_tuya  # noqa: E402


def test_tuya_smoke_is_safety():
    ev = normalize_tuya(
        [{"code": "smoke_sensor_state", "value": "alarm"}],
        on_threshold_w=10, plug_state={}, key="d",
    )
    assert [e.kind for e in ev] == ["smoke"]
    assert ev[0].safety is True


def test_tuya_motion():
    ev = normalize_tuya([{"code": "pir", "value": "pir"}], on_threshold_w=10, plug_state={}, key="d")
    assert [e.kind for e in ev] == ["motion"]


def test_tuya_camera_movement_detect_pic():
    # IPC-Kamera-Bewegungsalarm: value ist ein base64-JSON-Blob (Snapshot-Pfad),
    # kein An/Aus-Wert - allein das Vorhandensein des Codes zählt als Ereignis.
    # Format live gegen eine echte Kamera verifiziert (2026-09-25).
    ev = normalize_tuya(
        [{"code": "movement_detect_pic", "value": "eyJ2IjoiMy4wIn0="}],
        on_threshold_w=10, plug_state={}, key="d",
    )
    assert [e.kind for e in ev] == ["motion"]


def test_tuya_camera_wireless_awake():
    # Anderes Kameramodell (batteriebetrieben, schläft zwischen PIR-Weckern):
    # "wireless_awake"=True beim Aufwachen ist hier das Bewegungssignal statt
    # movement_detect_pic. Live verifiziert (2026-09-29) - dieselbe Nachricht
    # enthielt auch wireless_powermode/wireless_electricity/ipc_lan_ip/
    # sd_status, die absichtlich nichts auslösen (kein Match in normalize.py).
    ev = normalize_tuya(
        [{"code": "wireless_awake", "value": True}], on_threshold_w=10, plug_state={}, key="d"
    )
    assert [e.kind for e in ev] == ["motion"]
    # False = Gerät geht wieder schlafen, kein Ereignis
    assert normalize_tuya(
        [{"code": "wireless_awake", "value": False}], on_threshold_w=10, plug_state={}, key="d"
    ) == []


def test_tuya_plug_edges():
    st: dict = {}
    assert normalize_tuya([{"code": "cur_power", "value": 20}], on_threshold_w=10, plug_state=st, key="p") == []
    on = normalize_tuya([{"code": "cur_power", "value": 900}], on_threshold_w=10, plug_state=st, key="p")
    assert on and on[0].kind == "appliance_on"
    assert normalize_tuya([{"code": "cur_power", "value": 950}], on_threshold_w=10, plug_state=st, key="p") == []
    off = normalize_tuya([{"code": "cur_power", "value": 5}], on_threshold_w=10, plug_state=st, key="p")
    assert off and off[0].kind == "appliance_off"


def test_shelly_gen2_switch_power():
    st: dict = {}
    on = normalize_shelly({"switch:0": {"apower": 80.0}}, on_threshold_w=10, plug_state=st, key="s")
    assert on and on[0].kind == "appliance_on"


def test_shelly_gen2_motion_and_smoke():
    ev = normalize_shelly(
        {"sensor:0": {"motion": True}, "smoke:0": {"alarm": True}},
        on_threshold_w=10, plug_state={}, key="s",
    )
    kinds = {e.kind for e in ev}
    assert "motion" in kinds and "smoke" in kinds
    assert any(e.safety for e in ev if e.kind == "smoke")


def test_shelly_gen1_meters():
    st: dict = {}
    on = normalize_shelly({"meters": [{"power": 42.0}]}, on_threshold_w=10, plug_state=st, key="g1")
    assert on and on[0].kind == "appliance_on"


# -- Tuya-Abfrage: Zustandswerte zählen nur bei Änderung --------------------
def _poll(status, last, key="d"):
    return [e.kind for e in normalize_tuya(
        status, on_threshold_w=10, plug_state={}, key=key, last_values=last, changes_only=True
    )]


def test_tuya_poll_door_counts_only_changes():
    last = {}
    assert _poll([{"code": "doorcontact_state", "value": False}], last) == []  # Basis nach Start
    assert _poll([{"code": "doorcontact_state", "value": False}], last) == []
    assert _poll([{"code": "doorcontact_state", "value": True}], last) == ["door"]  # geöffnet
    assert _poll([{"code": "doorcontact_state", "value": True}], last) == []  # steht offen
    assert _poll([{"code": "doorcontact_state", "value": False}], last) == ["door"]  # geschlossen


def test_tuya_poll_light_and_plug_switch_count_only_when_switched_on():
    last = {}
    assert _poll([{"code": "switch_1", "value": True}], last) == []  # Basis: Steckdose schon an
    assert _poll([{"code": "switch_1", "value": True}], last) == []  # bleibt an: kein Ereignis
    assert _poll([{"code": "switch_1", "value": False}], last) == []  # ausschalten zählt nicht
    assert _poll([{"code": "switch_1", "value": True}], last) == ["light"]


def test_tuya_poll_pir_state_and_button_not_repeated():
    last = {}
    _poll([{"code": "pir", "value": "none"}, {"code": "switch1_value", "value": "single_click"}], last)
    assert _poll([{"code": "pir", "value": "pir"}], last) == ["motion"]
    assert _poll([{"code": "pir", "value": "pir"}], last) == []
    assert _poll([{"code": "switch1_value", "value": "single_click"}], last) == []
    assert _poll([{"code": "switch1_value", "value": "double_click"}], last) == ["button"]


def test_tuya_values_are_tracked_per_device():
    last = {}
    _poll([{"code": "doorcontact_state", "value": False}], last, key="a")
    assert _poll([{"code": "doorcontact_state", "value": True}], last, key="b") == []  # Basis für b
    assert _poll([{"code": "doorcontact_state", "value": True}], last, key="a") == ["door"]


def test_tuya_realtime_always_counts_and_poll_does_not_repeat_it():
    last = {}
    _poll([{"code": "doorcontact_state", "value": False}], last)
    rt = normalize_tuya(
        [{"code": "doorcontact_state", "value": True}], on_threshold_w=10, plug_state={}, key="d", last_values=last
    )
    assert [e.kind for e in rt] == ["door"]
    assert _poll([{"code": "doorcontact_state", "value": True}], last) == []  # schon per Echtzeit gezählt


def test_tuya_smoke_alarm_keeps_reporting_on_every_poll():
    last = {}
    for _ in range(3):
        assert _poll([{"code": "smoke_sensor_state", "value": "alarm"}], last) == ["smoke"]
