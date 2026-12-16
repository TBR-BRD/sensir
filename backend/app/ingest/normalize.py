"""Rohe Gerätestatus -> kanonische Ereignisse (kind, value, safety).

Bewusst grob: es zählt "jemand war aktiv / hat etwas benutzt". Ausnahme
Rauch/Gas -> safety=True (wird ungefiltert weitergereicht).
"""

from __future__ import annotations

from dataclasses import dataclass

# kinds, die als "Person aktiv" gelten (für Fenster-/Inaktivitäts-Logik)
ACTIVITY_KINDS = {
    "ir", "motion", "door", "window", "button", "light", "presence",
}
# Zwischenstecker-Ereignisse (TV) sind KEIN Lebenszeichen: Ein eingeschalteter
# TV darf keinen Alarm verhindern - die Person kann bewusstlos davor liegen.
# Sie werden nur für die TV-Zeiten in Grafiken/Statistik ausgewertet.
NON_ACTIVITY_KINDS = ("appliance_on", "appliance_off")
SAFETY_KINDS = {"smoke", "gas"}


@dataclass(slots=True)
class CanonEvent:
    kind: str
    value: float | None = None
    safety: bool = False


def _f(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _truthy(v, extra: set[str] = frozenset()) -> bool:
    if v is True or v == 1:
        return True
    return str(v).strip().lower() in ({"1", "true", "on", "yes"} | set(extra))


# ---------------------------------------------------------------------------
# Tuya
# ---------------------------------------------------------------------------
_TUYA_MOTION = {"pir", "presence_state", "presence", "occupancy"}
# "wireless_awake": bei batteriebetriebenen/Solar-IPC-Kameras (z. B. "Outdoor
# Battery Solar PTZ Camera") schläft das Gerät meist und wacht nur bei
# PIR-Bewegung auf - "wireless_awake"=True beim Aufwachen ist bei diesem
# Kameratyp das eigentliche Bewegungssignal, nicht "movement_detect_pic"
# (das nutzt ein anderes, dauerhaft aktives Kameramodell, siehe unten).
# Achtung: kann theoretisch auch durch periodische Housekeeping-Wachphasen
# statt echter Bewegung ausgelöst werden - bislang aber die einzige
# verfügbare Näherung für dieses Gerät. Live verifiziert (2026-09-29).
_TUYA_MOTION.add("wireless_awake")
# Event-only-DPs (typisch für Tuya-IPC-Kameras): der Code kommt nur, wenn
# gerade Bewegung erkannt wurde - kein persistenter An/Aus-Wert wie bei
# normalen PIR-Meldern, daher ohne _truthy()-Prüfung behandelt (siehe
# normalize_tuya). value ist ein base64-JSON-Blob mit dem Snapshot-Pfad,
# fürs Ereignis selbst irrelevant. Live gegen eine echte Tuya-IPC-Kamera
# verifiziert (2026-09-25).
_TUYA_MOTION_EVENT = {"movement_detect_pic"}
_TUYA_DOOR = {"doorcontact_state", "door_state", "contact_state"}
_TUYA_WINDOW = {"window_state", "windowcontact_state"}
_TUYA_SMOKE = {"smoke_sensor_state", "smoke_sensor_status", "smoke"}
_TUYA_GAS = {"gas_sensor_state", "gas_sensor_status", "ch4_sensor_state", "co_state"}
_TUYA_BUTTON = {"switch1_value", "switch_value", "click"}
_TUYA_POWER = {"cur_power", "power"}
_TUYA_LIGHT = {"switch_led", "switch", "switch_1", "led_switch"}
_ALARM = {"alarm", "abnormal", "warn", "1", "true"}
# Zustandswerte: Die Tuya-Abfrage liefert sie bei jedem Poll erneut (Tür
# "offen", Licht/Steckdose "an", PIR "pir", letzter Tastendruck). Ohne
# Vergleich mit dem vorigen Poll wurde daraus jedes Mal ein neues Ereignis -
# dieselbe Falle wie der eingefrorene Shelly-Status am 2026-12-11. Rauch/Gas
# bleiben bewusst ausgenommen: Ein anhaltender Alarm soll weiter melden.
_TUYA_STATE_CODES = _TUYA_MOTION | _TUYA_DOOR | _TUYA_WINDOW | _TUYA_BUTTON | _TUYA_LIGHT


def normalize_tuya(
    status_list: list[dict],
    *,
    on_threshold_w: float,
    plug_state: dict,
    key: str,
    last_values: dict | None = None,
    changes_only: bool = False,
) -> list[CanonEvent]:
    """Tuya-Status -> Ereignisse.

    `last_values` merkt sich pro Gerät und Code den letzten Zustandswert.
    Mit `changes_only=True` (Abfrage) zählt ein Zustandswert nur, wenn er sich
    seitdem geändert hat; der erste Wert nach dem Start ist nur die Basis.
    Echtzeit-Meldungen (Pulsar) sind echte Änderungen: `changes_only=False`,
    aber sie setzen den Vergleichswert, damit der nächste Poll sie nicht
    noch einmal zählt.
    """
    out: list[CanonEvent] = []
    for item in status_list or []:
        code = str(item.get("code", "")).lower()
        value = item.get("value")
        if code in _TUYA_STATE_CODES and last_values is not None:
            seen = (key, code) in last_values
            previous = last_values.get((key, code))
            last_values[(key, code)] = value
            if changes_only and (not seen or previous == value):
                continue
        if code in _TUYA_SMOKE and _truthy(value, _ALARM):
            out.append(CanonEvent("smoke", safety=True))
        elif code in _TUYA_GAS and _truthy(value, _ALARM):
            out.append(CanonEvent("gas", safety=True))
        elif code in _TUYA_MOTION and _truthy(value, {"pir", "presence", "motion"}):
            out.append(CanonEvent("motion"))
        elif code in _TUYA_MOTION_EVENT:
            out.append(CanonEvent("motion"))
        elif code in _TUYA_DOOR:
            out.append(CanonEvent("door"))
        elif code in _TUYA_WINDOW:
            out.append(CanonEvent("window"))
        elif code in _TUYA_BUTTON:
            out.append(CanonEvent("button"))
        elif code in _TUYA_LIGHT and _truthy(value):
            out.append(CanonEvent("light"))
        elif code in _TUYA_POWER:
            w = _f(value)
            if w is not None:
                out.extend(_plug_edges(w / 10.0, on_threshold_w, plug_state, key))
    return out


# ---------------------------------------------------------------------------
# Shelly (Gen1 + Gen2)
# ---------------------------------------------------------------------------
def normalize_shelly(status: dict, *, on_threshold_w: float, plug_state: dict, key: str) -> list[CanonEvent]:
    out: list[CanonEvent] = []
    if not isinstance(status, dict):
        return out

    # Gen2: Komponenten "sensor:0", "input:0", "switch:0", "smoke:0", ...
    for comp, data in status.items():
        if not isinstance(data, dict):
            continue
        c = comp.split(":")[0]
        if c in ("sensor", "motion") and (data.get("motion") or data.get("state") == "motion"):
            out.append(CanonEvent("motion"))
        elif c == "smoke" and data.get("alarm"):
            out.append(CanonEvent("smoke", safety=True))
        elif c == "input" and data.get("state") is True:
            out.append(CanonEvent("button"))
        elif c in ("switch", "pm1", "em1"):
            w = _f(data.get("apower", data.get("power")))
            if w is not None:
                out.extend(_plug_edges(w, on_threshold_w, plug_state, key))

    # Gen1: flaches JSON
    if "sensor" in status and isinstance(status["sensor"], dict):
        s = status["sensor"]
        if s.get("motion"):
            out.append(CanonEvent("motion"))
    if isinstance(status.get("meters"), list) and status["meters"]:
        w = _f(status["meters"][0].get("power"))
        if w is not None:
            out.extend(_plug_edges(w, on_threshold_w, plug_state, key))
    for inp in status.get("inputs", []) or []:
        if isinstance(inp, dict) and inp.get("input") == 1:
            out.append(CanonEvent("button"))
    return out


# ---------------------------------------------------------------------------
def _plug_edges(watts: float, threshold: float, plug_state: dict, key: str) -> list[CanonEvent]:
    is_on = watts >= threshold
    was_on = plug_state.get(key, False)
    plug_state[key] = is_on
    if is_on and not was_on:
        return [CanonEvent("appliance_on", value=watts)]
    if was_on and not is_on:
        return [CanonEvent("appliance_off", value=watts)]
    return []
