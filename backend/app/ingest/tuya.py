"""Tuya-Cloud-Quelle: Status-Polling + Pulsar-Echtzeit-Stream."""

from __future__ import annotations

import json
import logging
import threading

from sqlalchemy import select

from app.config import settings
from app.connectivity import record_online_status
from app.db import session_scope
from app.ingest.base import PollingSource
from app.ingest.normalize import normalize_tuya
from app.ingest.sink import record_events
from app.models import Household, Sensor, SensorKind

logger = logging.getLogger(__name__)

# Online-Status etwa alle 10 Minuten abfragen (siehe poll_once).
ONLINE_CHECK_EVERY_N_POLLS = max(1, round(600 / max(settings.source_poll_interval_seconds, 1)))

try:
    from tuya_connector import TuyaOpenAPI, TuyaOpenPulsar, TuyaCloudPulsarTopic
except ImportError:  # pragma: no cover
    TuyaOpenAPI = TuyaOpenPulsar = TuyaCloudPulsarTopic = None  # type: ignore


class TuyaSource(PollingSource):
    name = "tuya"

    def __init__(self) -> None:
        super().__init__()
        self.poll_interval = float(settings.source_poll_interval_seconds)
        self._api = None
        self._pulsar = None
        self._plug_state: dict[str, bool] = {}
        self._last_values: dict[tuple[str, str], object] = {}
        self._state_lock = threading.Lock()  # Poll- und Pulsar-Thread teilen den Zustand
        self._poll_count = 0

    # -- Verbindung ---------------------------------------------------
    def connect(self) -> None:
        if TuyaOpenAPI is None:
            raise RuntimeError("tuya-connector-python nicht installiert")
        self._api = TuyaOpenAPI(
            settings.tuya_api_base, settings.tuya_access_id, settings.tuya_access_secret
        )
        self._api.connect()
        logger.info("Tuya-API verbunden (%s)", settings.tuya_api_base)

    def start(self) -> None:
        super().start()
        if settings.tuya_pulsar_enabled and TuyaOpenPulsar is not None:
            self._start_pulsar()

    def stop(self) -> None:
        super().stop()
        if self._pulsar is not None:
            try:
                self._pulsar.stop()
            except Exception:  # noqa: BLE001
                pass

    # -- Polling ------------------------------------------------------
    def _tuya_sensors(self) -> list[Sensor]:
        with session_scope() as session:
            return list(
                session.execute(
                    select(Sensor)
                    .join(Household, Household.id == Sensor.household_id)
                    .where(
                        Sensor.kind == SensorKind.tuya,
                        Sensor.is_active.is_(True),
                        Sensor.is_archived.is_(False),
                        Household.is_active.is_(True),
                    )
                ).scalars().all()
            )

    def poll_once(self) -> None:
        if self._api is None:
            return
        # Der Online-Status steckt nicht in /status, sondern in den
        # Geräteinfos - die kosten einen eigenen API-Call, daher nur etwa
        # alle 10 Minuten statt bei jeder Abfrage (Tuya-Kontingent).
        self._poll_count += 1
        check_online = self._poll_count % ONLINE_CHECK_EVERY_N_POLLS == 1
        for sensor in self._tuya_sensors():
            if not sensor.external_id:
                continue
            if check_online:
                info = self._api.get(f"/v1.0/devices/{sensor.external_id}")
                if info.get("success"):
                    record_online_status(
                        SensorKind.tuya, str(sensor.external_id), (info.get("result") or {}).get("online")
                    )
            resp = self._api.get(f"/v1.0/devices/{sensor.external_id}/status")
            if not resp.get("success"):
                logger.debug("Tuya-Status %s: %s", sensor.external_id, resp.get("msg"))
                continue
            status_list = resp.get("result", [])
            self._ingest(sensor, status_list, {"source": "poll", "status": status_list})

    def _ingest(self, sensor: Sensor, status_list: list[dict], raw: dict) -> None:
        threshold = float((sensor.config or {}).get("on_threshold_w", 10.0))
        with self._state_lock:
            events = normalize_tuya(
                status_list,
                on_threshold_w=threshold,
                plug_state=self._plug_state,
                key=str(sensor.external_id),
                last_values=self._last_values,
                changes_only=True,  # Abfrage: nur geänderte Zustände zählen
            )
        if events:
            record_events(SensorKind.tuya, str(sensor.external_id), events, raw)

    # -- Pulsar-Stream --------------------------------------------------
    def _start_pulsar(self) -> None:
        self._pulsar = TuyaOpenPulsar(
            settings.tuya_access_id,
            settings.tuya_access_secret,
            settings.tuya_pulsar_url,
            TuyaCloudPulsarTopic.PROD,
        )
        self._pulsar.add_message_listener(self._on_pulsar)
        threading.Thread(target=self._pulsar.start, name="tuya-pulsar", daemon=True).start()
        logger.info("Tuya-Pulsar-Stream gestartet")

    def _on_pulsar(self, msg) -> None:
        try:
            payload = msg if isinstance(msg, dict) else json.loads(msg)
            # Zwei Nachrichtenformen live beobachtet (2026-09-25):
            #  - älteres "data"/"status"-Format: [{code, value}, ...]
            #  - aktuelles "bizData"/"properties"-Format (u. a. für IPC-Kamera-
            #    Bewegungsalarme, code "movement_detect_pic"): [{code, dpId,
            #    time, value}, ...] - value bei Kameras ein base64-JSON-Blob
            #    mit dem Snapshot-Pfad, fürs Ereignis selbst irrelevant.
            # Beide auf dieselbe {code, value}-Form für normalize_tuya() gebracht.
            data = payload.get("bizData") or payload.get("data", payload)
            dev_id = data.get("devId") or data.get("device_id")
            raw_items = data.get("status") or data.get("properties") or []
            status = [{"code": item.get("code"), "value": item.get("value")} for item in raw_items]
            if not dev_id:
                return
            with session_scope() as session:
                sensor = session.execute(
                    select(Sensor)
                    .join(Household, Household.id == Sensor.household_id)
                    .where(
                        Sensor.kind == SensorKind.tuya,
                        Sensor.external_id == str(dev_id),
                        Sensor.is_active.is_(True),
                        Sensor.is_archived.is_(False),
                        Household.is_active.is_(True),
                    )
                ).scalar_one_or_none()
                threshold = float((sensor.config or {}).get("on_threshold_w", 10.0)) if sensor else 10.0
            with self._state_lock:
                events = normalize_tuya(
                    status,
                    on_threshold_w=threshold,
                    plug_state=self._plug_state,
                    key=str(dev_id),
                    last_values=self._last_values,  # Echtzeit zählt immer, setzt aber den Vergleichswert
                )
            if events:
                record_events(SensorKind.tuya, str(dev_id), events, payload)
        except Exception:  # noqa: BLE001
            logger.debug("Tuya-Pulsar-Nachricht nicht verwertbar", exc_info=True)


# -- Discovery-Helfer für die API -------------------------------------
def list_cloud_devices() -> list[dict]:
    """Listet alle dem Projekt zugeordneten Geräte (Live-Test 2026-09-24).

    Die naheliegende `/v1.0/users/{uid}/devices` (Geräte eines verknüpften
    App-Kontos) existiert für neuere Tuya-Projekte nicht mehr im "Space"-
    Berechtigungsmodell und antwortet mit `code 1106 "permission deny"`,
    selbst mit korrekter UID (per Tuya-API-Explorer verifiziert). Der
    heute funktionierende Ersatz ist die projektbezogene
    `/v2.0/cloud/thing/device` - braucht keine App-Account-UID mehr,
    seitdem ist `TUYA_APP_ACCOUNT_UID` nur noch für die QR-Code-Verknüpfung
    beim Einrichten relevant, nicht mehr fürs Geräte-Listing.
    """
    if TuyaOpenAPI is None:
        raise RuntimeError("tuya-connector-python nicht installiert")
    api = TuyaOpenAPI(
        settings.tuya_api_base, settings.tuya_access_id, settings.tuya_access_secret
    )
    api.connect()
    devices: list[dict] = []
    last_id = ""
    page_size = 20  # groessere page_size liefert "code 40000904 param size too much"
    for _ in range(50):  # hartes Limit gegen Endlosschleife bei unerwarteter Paginierung
        # WICHTIG: Query-Parameter müssen über das params-Dict von .get()
        # übergeben werden, nicht manuell an den Pfad angehängt - sonst
        # stimmt bei >1 Parametern Tuyas Signaturprüfung nicht mehr
        # ("code 1004 sign invalid", live beobachtet beim zweiten Poll).
        params: dict[str, str] = {"page_size": str(page_size)}
        if last_id:
            params["last_id"] = last_id
        resp = api.get("/v2.0/cloud/thing/device", params)
        if not resp.get("success"):
            break
        page = resp.get("result", [])
        devices.extend(page)
        if len(page) < page_size:
            break
        last_id = page[-1].get("id", "")
        if not last_id:
            break
    return [
        {
            "external_id": d.get("id"),
            "name": d.get("customName") or d.get("name"),
            "category": d.get("category"),
            "product_name": d.get("productName"),
            "online": d.get("isOnline"),
        }
        for d in devices
    ]
