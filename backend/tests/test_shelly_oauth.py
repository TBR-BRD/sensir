"""Shelly-OAuth: Anmeldung, Token-Erneuerung, Serverwechsel, WebSocket-Nachrichten."""

import base64
import datetime as dt
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import connectivity, shelly_oauth  # noqa: E402
from app.config import settings  # noqa: E402
from app.ingest import shelly  # noqa: E402
from app.models import Household  # noqa: E402

OLD = "https://shelly-129-eu.shelly.cloud"
NEW = "https://shelly-334-eu.shelly.cloud"


def _jwt(claims: dict) -> str:
    part = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"eyJhbGciOiJIUzI1NiJ9.{part}.signature"


class _Resp:
    def __init__(self, body, status=200):
        self._body, self.status_code = body, status

    def json(self):
        return self._body


@pytest.fixture()
def cloud(monkeypatch):
    """Nachgebaute Shelly-Cloud. `cloud["host"]` = Server, den neue Tokens nennen."""
    state = {"host": OLD, "calls": [], "refresh_ok": True}

    def fake_post(url, data=None, headers=None, timeout=None):
        state["calls"].append((url, dict(data or {})))
        if url == shelly_oauth.LOGIN_URL:
            if data["password"] != shelly_oauth.sha1_password("geheim"):
                return _Resp({"isok": False, "errors": {"wrong_credentials": "x"}}, 401)
            return _Resp({"isok": True, "data": {"code": _jwt({"user_api_url": state["host"]})}})
        if url.endswith("/oauth/auth"):
            if data.get("grant_type") == "refresh_token" and not state["refresh_ok"]:
                return _Resp({"isok": False, "errors": {"invalid_token": "x"}}, 401)
            return _Resp({
                "access_token": _jwt({"user_api_url": state["host"], "exp": 4102444800}),
                "refresh_token": "refresh-1",
                "expires_in": 43200,
            })
        raise AssertionError(url)

    monkeypatch.setattr(shelly_oauth.httpx, "post", fake_post)
    return state


def test_jwt_claims_and_host_normalizing():
    assert shelly_oauth.jwt_claims(_jwt({"user_api_url": "shelly-1-eu.shelly.cloud"})) == {
        "user_api_url": "shelly-1-eu.shelly.cloud"
    }
    assert shelly_oauth.jwt_claims("kein-jwt") == {}
    assert shelly_oauth.normalize_host("shelly-1-eu.shelly.cloud/") == "https://shelly-1-eu.shelly.cloud"


def test_login_sends_sha1_never_the_password(cloud):
    code = shelly_oauth.login("oma@example.org", "geheim")
    token = shelly_oauth.exchange_code(code)
    login_call = cloud["calls"][0][1]
    assert login_call["password"] == shelly_oauth.sha1_password("geheim") != "geheim"
    assert login_call["client_id"] == "shelly-diy"
    assert cloud["calls"][1][0] == f"{OLD}/oauth/auth"  # Tausch beim Server aus dem Code
    assert token["user_api_url"] == OLD and token["refresh_token"] == "refresh-1"


def test_wrong_password_raises(cloud):
    with pytest.raises(shelly_oauth.ShellyAuthError):
        shelly_oauth.login("oma@example.org", "falsch")


def test_refresh_follows_server_change(cloud):
    auth = shelly_oauth.auth
    auth.store_login("oma@example.org", shelly_oauth.exchange_code(shelly_oauth.login("oma@example.org", "geheim")))
    assert auth.host() == OLD
    assert shelly.api_host() == OLD

    cloud["host"] = NEW  # Shelly verschiebt das Konto
    later = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=12)
    auth.access_token(now=later)
    assert auth.host() == NEW
    assert shelly.api_host() == NEW
    assert auth.server_change == (OLD, NEW)


def test_token_is_reused_until_shortly_before_expiry(cloud):
    auth = shelly_oauth.auth
    auth.store_login("oma@example.org", shelly_oauth.exchange_code(shelly_oauth.login("oma@example.org", "geheim")))
    calls = len(cloud["calls"])
    auth.access_token()
    auth.access_token()
    assert len(cloud["calls"]) == calls  # kein unnötiges Erneuern


def test_without_login_falls_back_to_env_host(monkeypatch):
    monkeypatch.setattr(settings, "shelly_api_host", "https://shelly-59-eu.shelly.cloud/")
    assert shelly_oauth.auth.access_token() is None
    assert shelly.api_host() == "https://shelly-59-eu.shelly.cloud"


def test_failed_refresh_keeps_last_host_and_is_reported_once(cloud, monkeypatch, oauth_db):
    auth = shelly_oauth.auth
    auth.store_login("oma@example.org", shelly_oauth.exchange_code(shelly_oauth.login("oma@example.org", "geheim")))
    cloud["refresh_ok"] = False
    later = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=12)
    with pytest.raises(shelly_oauth.ShellyAuthError):
        auth.access_token(now=later)
    assert shelly.api_host() == OLD  # weiter der zuletzt bekannte Server
    assert auth.status()["last_error"]

    sent = []
    monkeypatch.setattr(connectivity, "send_telegram_message", lambda chat, text, **kw: sent.append(text) or True)
    monkeypatch.setattr(connectivity, "_oauth_error_notified", False)
    session = oauth_db()
    session.add(Household(name="Familie Test", timezone="UTC"))
    session.commit()
    assert connectivity.notify_shelly_oauth(session, "999") == 1
    assert connectivity.notify_shelly_oauth(session, "999") == 0  # nur einmal
    assert "neu anmelden" in sent[0]


def test_server_change_message(cloud, monkeypatch, oauth_db):
    sent = []
    monkeypatch.setattr(connectivity, "send_telegram_message", lambda chat, text, **kw: sent.append(text) or True)
    session = oauth_db()
    session.add(Household(name="Familie Test", timezone="UTC"))
    session.commit()
    shelly_oauth.auth.server_change = (OLD, NEW)
    assert connectivity.notify_shelly_oauth(session, "999") == 1
    assert "shelly-129-eu.shelly.cloud → shelly-334-eu.shelly.cloud" in sent[0]
    assert shelly_oauth.auth.server_change is None


# -- WebSocket-Nachrichten -------------------------------------------------
@pytest.fixture()
def ws_source(monkeypatch):
    recorded, online = [], []
    sensor = SimpleNamespace(external_id="8cbfeaa49818", config={})
    monkeypatch.setattr(shelly, "record_events", lambda kind, ext, events, raw: recorded.extend((ext, e.kind) for e in events))
    monkeypatch.setattr(shelly, "record_online_status", lambda kind, ext, value: online.append((ext, value)))
    source = shelly.ShellySource()
    monkeypatch.setattr(
        source, "_find_sensor",
        lambda dev_id: sensor if dev_id.lower() in ("8cbfeaa49818", "xb211299197531638") else None,
    )
    return source, recorded, online


def test_ws_status_change_creates_events(ws_source):
    source, recorded, _ = ws_source
    source._on_ws_message(json.dumps({
        "event": "Shelly:StatusOnChange",
        "device": {"id": "8CBFEAA49818", "code": "S3PL-00112EU", "gen": "G3"},
        "status": {"switch:0": {"apower": 58.8}},
    }))
    assert recorded == [("8cbfeaa49818", "appliance_on")]


def test_ws_decimal_mac_and_online_event(ws_source):
    source, _, online = ws_source
    decimal_mac = str(int("8cbfeaa49818", 16))
    source._on_ws_message(json.dumps({"event": "Shelly:Online", "device": {"id": decimal_mac}, "online": 0}))
    assert online == [("8cbfeaa49818", 0)]


def test_ws_ignores_unknown_devices_and_events(ws_source):
    source, recorded, online = ws_source
    source._on_ws_message(json.dumps({"event": "Shelly:StatusOnChange", "device": {"id": "fremd"}, "status": {"x": 1}}))
    source._on_ws_message(json.dumps({"event": "Shelly:Unbekannt", "device": {"id": "8cbfeaa49818"}}))
    source._on_ws_message("kein json")
    assert recorded == [] and online == []


def test_motion_from_ws_and_poll_counts_once(ws_source, monkeypatch):
    source, recorded, _ = ws_source
    clock = {"now": 1000.0}
    monkeypatch.setattr(shelly, "time", SimpleNamespace(monotonic=lambda: clock["now"], sleep=lambda s: None))
    status = {"motion:0": {"id": 0, "motion": True}}
    source._ingest("XB211299197531638", status, None, {})  # per WebSocket
    clock["now"] += 30
    source._ingest("XB211299197531638", status, None, {})  # beim Poll kurz danach
    clock["now"] += 90
    source._ingest("XB211299197531638", status, None, {})  # neue Bewegung
    assert [k for _, k in recorded] == ["motion", "motion"]
