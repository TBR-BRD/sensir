"""Shelly-Polling darf aus einem eingefrorenen Cloud-Status keine Ereignisse machen.

Nachgestellt: Shelly-Cloud-Störung am 2026-12-11. Die Cloud meldete die
Geräte als offline, lieferte aber weiter den letzten Status mit
`motion: true` - bisher wurde daraus bei jedem Poll ein Bewegungsereignis.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.ingest import shelly  # noqa: E402

MOTION_ID = "XB211299197531638"


class _Response:
    status_code = 200

    def __init__(self, body):
        self._body = body

    def raise_for_status(self):
        return None

    def json(self):
        return self._body


@pytest.fixture()
def poll(monkeypatch):
    """Liefert (source, set_cloud, recorded): set_cloud(online, updated) legt
    fest, was die Cloud antwortet; recorded sammelt die erzeugten Ereignisse."""
    cloud = {"online": True, "updated": "2026-12-11 10:31:38"}
    recorded: list[str] = []

    def fake_post(url, data, timeout, headers=None):
        return _Response({
            "isok": True,
            "data": {
                "online": cloud["online"],
                "device_status": {"_updated": cloud["updated"], "motion:0": {"id": 0, "motion": True}},
            },
        })

    monkeypatch.setattr(shelly.httpx, "post", fake_post)
    monkeypatch.setattr(shelly, "record_online_status", lambda *a: None)
    monkeypatch.setattr(
        shelly, "record_events",
        lambda kind, ext_id, events, raw: recorded.extend(e.kind for e in events),
    )
    clock = {"now": 1000.0}
    monkeypatch.setattr(
        shelly, "time",
        SimpleNamespace(monotonic=lambda: clock["now"], sleep=lambda s: clock.__setitem__("now", clock["now"] + s)),
    )
    monkeypatch.setattr(shelly.settings, "shelly_auth_key", "key")
    source = shelly.ShellySource()
    source.clock = clock
    sensor = SimpleNamespace(external_id=MOTION_ID, config={})
    monkeypatch.setattr(source, "_shelly_sensors", lambda: [sensor])

    def set_cloud(online, updated):
        cloud["online"], cloud["updated"] = online, updated

    return source, set_cloud, recorded


def test_offline_device_frozen_motion_creates_no_events(poll):
    source, set_cloud, recorded = poll
    set_cloud(False, "2026-12-11 10:31:38")
    for _ in range(5):
        source.poll_once()
    assert recorded == []


def test_unchanged_status_counts_once_new_report_counts_again(poll):
    source, set_cloud, recorded = poll
    set_cloud(True, "2026-12-11 10:31:38")
    source.poll_once()
    source.poll_once()
    source.poll_once()
    assert recorded == ["motion"]

    source.clock["now"] += 120  # nächster Poll-Zyklus
    set_cloud(True, "2026-12-11 10:40:02")  # neue Meldung vom Gerät
    source.poll_once()
    assert recorded == ["motion", "motion"]
