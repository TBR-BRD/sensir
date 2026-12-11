"""Shelly-Cloud-Quelle: Status-Polling + Cloud-WebSocket-Echtzeit.

Shelly-Cloud-Konto -> Einstellungen -> "Autorisierungs-Cloud-Key". Dort steht
auch der Server-Host (z. B. https://shelly-59-eu.shelly.cloud) fuer
SHELLY_API_HOST.

Mit OAuth-Anmeldung (Weboberfläche /shelly, siehe app/shelly_oauth.py) nimmt
SensIR den Server aus dem Token statt SHELLY_API_HOST und folgt so einem
Serverwechsel; außerdem läuft dann der Echtzeit-WebSocket.
"""

from __future__ import annotations

import json
import logging
import threading
import time

import httpx
from sqlalchemy import func, select

from app.config import settings
from app.db import session_scope
from app.ingest.base import PollingSource
from app.connectivity import parse_online, record_online_status
from app.ingest.normalize import normalize_shelly
from app.ingest.sink import record_events
from app.models import Household, Sensor, SensorKind
from app.shelly_oauth import ShellyAuthError
from app.shelly_oauth import auth as shelly_auth

logger = logging.getLogger(__name__)


# Ein Bewegungsmelder meldet eine Bewegung unter Umständen doppelt: per
# Echtzeit-WebSocket und beim nächsten Poll. Innerhalb dieses Abstands zählt
# sie nur einmal.
MOTION_DEDUPE = 60.0

WS_PORT = 6113
WS_PATH = "/shelly/wss/hk_sock"
WS_HEARTBEAT = 30.0        # Shellys Relay trennt sonst stille Verbindungen
WS_BACKOFF_MIN = 1.0
WS_BACKOFF_MAX = 60.0
WS_WAIT_FOR_LOGIN = 300.0  # ohne OAuth-Anmeldung alle 5 min erneut schauen


def api_host() -> str:
    """Server für Abfragen: laut OAuth-Token, sonst SHELLY_API_HOST."""
    try:
        host = shelly_auth.host()
    except Exception:  # noqa: BLE001 - DB-Aussetzer: dann wie ohne OAuth
        logger.warning("Shelly-OAuth-Server nicht lesbar", exc_info=True)
        host = None
    return (host or settings.shelly_api_host).rstrip("/")


def normalize_device_id(value) -> str:
    """Geräte-IDs vereinheitlichen: Shelly schickt MACs teils dezimal."""
    if isinstance(value, int) or (isinstance(value, str) and value.isdigit() and len(value) > 12):
        return format(int(value), "012x")
    return str(value or "")


def credentials() -> tuple[dict, dict]:
    """(Formularfelder, Header) für die Abfrage.

    Mit auth_key wie bisher (auf dem Server laut Token erprobt); ohne
    auth_key mit dem OAuth-Token. Das Token wird hier auch regelmäßig
    erneuert - so merkt SensIR einen Serverwechsel.
    """
    token = None
    try:
        token = shelly_auth.access_token()
    except ShellyAuthError as exc:
        logger.warning("Shelly-OAuth: %s", exc)
    except Exception:  # noqa: BLE001 - DB-Aussetzer: mit auth_key weiter abfragen
        logger.warning("Shelly-OAuth nicht lesbar", exc_info=True)
    if settings.shelly_auth_key:
        return {"auth_key": settings.shelly_auth_key}, {}
    if token:
        return {}, {"Authorization": f"Bearer {token}"}
    return {}, {}


class ShellySource(PollingSource):
    name = "shelly"

    def __init__(self) -> None:
        super().__init__()
        self.poll_interval = float(settings.source_poll_interval_seconds)
        self._plug_state: dict[str, bool] = {}
        self._last_updated: dict[str, str] = {}
        self._last_motion: dict[str, float] = {}
        self._ingest_lock = threading.Lock()
        self._ws_thread: threading.Thread | None = None
        self._ws_stop = threading.Event()

    def start(self) -> None:
        super().start()
        if settings.shelly_ws_enabled:
            self._ws_stop.clear()
            self._ws_thread = threading.Thread(
                target=self._ws_loop, name="shelly-ws", daemon=True
            )
            self._ws_thread.start()

    def stop(self) -> None:
        super().stop()
        self._ws_stop.set()

    # -- Polling ------------------------------------------------------
    def _shelly_sensors(self) -> list[Sensor]:
        with session_scope() as session:
            return list(
                session.execute(
                    select(Sensor)
                    .join(Household, Household.id == Sensor.household_id)
                    .where(
                        Sensor.kind == SensorKind.shelly,
                        Sensor.is_active.is_(True),
                        Sensor.is_archived.is_(False),
                        Household.is_active.is_(True),
                    )
                ).scalars().all()
            )

    def poll_once(self) -> None:
        fields, headers = credentials()
        if not fields and not headers:
            return
        url = f"{api_host()}/device/status"
        for i, sensor in enumerate(self._shelly_sensors()):
            if not sensor.external_id:
                continue
            if i:
                # Shellys Cloud-API limitiert Requests pro Sekunde recht knapp;
                # ohne Pause zwischen den Sensoren kommen sofortige 429er.
                # 0.5s reichte im Live-Test nicht zuverlässig, 1.1s schon.
                time.sleep(1.1)
            data_fields = {"id": sensor.external_id, **fields}
            try:
                r = httpx.post(url, data=data_fields, headers=headers, timeout=15.0)
                if r.status_code == 429:
                    # Einmaliger Retry nach kurzer Pause statt den Sensor für
                    # diesen ganzen Poll-Zyklus zu überspringen.
                    time.sleep(2.0)
                    r = httpx.post(url, data=data_fields, headers=headers, timeout=15.0)
                r.raise_for_status()
                body = r.json()
            except Exception as exc:  # noqa: BLE001
                logger.debug("Shelly-Status %s: %s", sensor.external_id, exc)
                continue
            data = body.get("data") or {}
            external_id = str(sensor.external_id)
            record_online_status(SensorKind.shelly, external_id, data.get("online"))
            status = data.get("device_status") or {}
            if not self._is_fresh(external_id, data.get("online"), status):
                continue
            self._ingest(external_id, status, sensor, body)

    def _is_fresh(self, external_id: str, online_value, status: dict) -> bool:
        """Nur neue Gerätemeldungen auswerten, keinen eingefrorenen Cloud-Stand.

        Ist ein Gerät offline, liefert die Shelly-Cloud weiter seinen letzten
        Status - etwa `motion: true` vom Moment des Ausfalls. Ohne diese
        Prüfung wurde daraus bei jedem Poll ein neues Bewegungsereignis
        (Shelly-Cloud-Störung 2026-12-11: ~28 Phantom-Ereignisse pro Stunde,
        der Haushalt galt als "Alles in Ordnung"). Deshalb: offline gemeldete
        Geräte überspringen und einen unveränderten `_updated`-Zeitstempel
        nur einmal auswerten.
        """
        if parse_online(online_value) is False:
            return False
        updated = status.get("_updated") if isinstance(status, dict) else None
        if updated is None:
            return True
        if self._last_updated.get(external_id) == updated:
            return False
        self._last_updated[external_id] = updated
        return True

    def _ingest(self, external_id: str, status: dict, sensor: Sensor | None, raw: dict) -> None:
        threshold = float((sensor.config or {}).get("on_threshold_w", 10.0)) if sensor else 10.0
        with self._ingest_lock:  # Poll- und WebSocket-Thread teilen den Zustand
            events = normalize_shelly(
                status, on_threshold_w=threshold, plug_state=self._plug_state, key=external_id
            )
            now = time.monotonic()
            kept = []
            for event in events:
                if event.kind == "motion":
                    last = self._last_motion.get(external_id)
                    if last is not None and now - last < MOTION_DEDUPE:
                        continue
                    self._last_motion[external_id] = now
                kept.append(event)
        if kept:
            record_events(SensorKind.shelly, external_id, kept, raw)

    # -- Echtzeit-WebSocket (braucht OAuth) ----------------------------
    def _ws_loop(self) -> None:
        try:
            import websocket  # websocket-client
        except ImportError:
            logger.info("websocket-client fehlt – Shelly nur per Polling")
            return
        backoff = WS_BACKOFF_MIN
        while not self._ws_stop.is_set():
            try:
                token = shelly_auth.access_token()
                host = shelly_auth.host()
            except Exception as exc:  # noqa: BLE001 - auch DB-Aussetzer
                logger.warning("Shelly-WebSocket: Anmeldung nicht verfügbar: %s", exc)
                token = host = None
            if not token or not host:
                # Ohne OAuth-Anmeldung kein Echtzeit-Stream; Polling läuft weiter.
                self._ws_stop.wait(WS_WAIT_FOR_LOGIN)
                continue
            ws_host = host.replace("https://", "").replace("http://", "")
            url = f"wss://{ws_host}:{WS_PORT}{WS_PATH}?t={token}"
            started = time.monotonic()
            try:
                ws = websocket.create_connection(url, timeout=WS_HEARTBEAT)
                logger.info("Shelly-Echtzeit-WebSocket verbunden (%s)", ws_host)
                while not self._ws_stop.is_set():
                    try:
                        raw = ws.recv()
                    except websocket.WebSocketTimeoutException:
                        ws.ping()
                        continue
                    if not raw:
                        break
                    self._on_ws_message(raw)
                ws.close()
            except Exception as exc:  # noqa: BLE001
                logger.info("Shelly-WebSocket getrennt: %s", exc)
            if time.monotonic() - started > 60:
                backoff = WS_BACKOFF_MIN
            self._ws_stop.wait(backoff)
            backoff = min(backoff * 2, WS_BACKOFF_MAX)

    def _find_sensor(self, dev_id: str) -> Sensor | None:
        with session_scope() as session:
            return session.execute(
                select(Sensor)
                .join(Household, Household.id == Sensor.household_id)
                .where(
                    Sensor.kind == SensorKind.shelly,
                    func.lower(Sensor.external_id) == dev_id.lower(),
                    Sensor.is_active.is_(True),
                    Sensor.is_archived.is_(False),
                    Household.is_active.is_(True),
                )
            ).scalar_one_or_none()

    def _on_ws_message(self, raw: str) -> None:
        """Shelly:StatusOnChange -> Ereignisse, Shelly:Online -> Erreichbarkeit."""
        try:
            msg = json.loads(raw)
            if not isinstance(msg, dict):
                return
            event = msg.get("event")
            device = msg.get("device") or {}
            dev_id = normalize_device_id(device.get("id") or msg.get("deviceId"))
            if not dev_id or event not in ("Shelly:StatusOnChange", "Shelly:Online"):
                return
            sensor = self._find_sensor(dev_id)
            if sensor is None:
                return
            external_id = str(sensor.external_id)
            if event == "Shelly:Online":
                record_online_status(SensorKind.shelly, external_id, msg.get("online"))
                return
            status = msg.get("status") or {}
            if isinstance(status, dict) and status:
                self._ingest(external_id, status, sensor, msg)
        except Exception:  # noqa: BLE001
            logger.debug("Shelly-WS-Nachricht nicht verwertbar", exc_info=True)


# -- Discovery-Helfer -------------------------------------------------
def list_cloud_devices() -> list[dict]:
    url = f"{api_host()}/interface/device/list"
    fields, headers = credentials()
    r = httpx.post(url, data=fields, headers=headers, timeout=20.0)
    r.raise_for_status()
    body = r.json()
    devices = (body.get("data") or {}).get("devices") or body.get("devices") or {}
    if isinstance(devices, dict):
        items = [{"external_id": k, **(v if isinstance(v, dict) else {})} for k, v in devices.items()]
    else:
        items = list(devices)
    return [
        {
            "external_id": d.get("external_id") or d.get("id"),
            "name": d.get("name") or d.get("label"),
            "type": d.get("type") or d.get("cloud_type"),
            # Die Geräteliste nennt das Feld "cloud_online", nicht "online".
            "online": d.get("online", d.get("cloud_online")),
        }
        for d in items
    ]
