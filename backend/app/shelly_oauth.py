"""Shelly-Cloud-Anmeldung per OAuth (Client-ID `shelly-diy`).

Wozu: Shelly verschiebt Konten ohne Hinweis auf andere Cloud-Server (am
2026-12-11 von shelly-129-eu auf shelly-334-eu). Der alte Server liefert
danach still einen eingefrorenen Stand. Jedes OAuth-Token nennt aber den
aktuellen Server im Claim `user_api_url`. SensIR erneuert das Token
regelmäßig und fragt immer diesen Server ab. Außerdem braucht der
Echtzeit-WebSocket (`hk_sock`) ein OAuth-Token; mit dem auth_key geht er nicht.

Ablauf (offizielle Doku "work in progress", Details aus Shellys
Referenz-Implementierung ushelly und dem Community-Projekt
shelly-cloud-diy-ha, beide live gegen die Cloud getestet):

1. POST https://api.shelly.cloud/oauth/login mit email, password=sha1(Passwort),
   client_id=shelly-diy -> data.code (JWT mit user_api_url)
2. POST <user_api_url>/oauth/auth mit client_id, grant_type=code, code
   -> access_token (JWT, ~12 h), refresh_token
3. Erneuern: POST <user_api_url>/oauth/auth mit grant_type=refresh_token

Gespeichert wird nur das Refresh-Token (Tabelle shelly_oauth), nie das
Passwort. Schlägt das Erneuern fehl, muss man sich in der Weboberfläche
(/shelly) neu anmelden; bis dahin arbeitet SensIR wie ohne OAuth weiter.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import logging
import threading

import httpx

from app.db import session_scope
from app.models import ShellyOAuth

logger = logging.getLogger(__name__)

CLIENT_ID = "shelly-diy"
LOGIN_URL = "https://api.shelly.cloud/oauth/login"
REFRESH_MARGIN = dt.timedelta(minutes=5)
FALLBACK_TTL = dt.timedelta(hours=1)  # falls weder expires_in noch exp lesbar sind


class ShellyAuthError(Exception):
    """Anmeldung abgelehnt oder Token nicht mehr erneuerbar."""


def sha1_password(password: str) -> str:
    return hashlib.sha1(password.encode("utf-8")).hexdigest()


def jwt_claims(token: str) -> dict:
    """Claims eines JWT lesen, ohne Signaturprüfung (nur für Host und Ablauf)."""
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        claims = json.loads(base64.urlsafe_b64decode(payload))
        return claims if isinstance(claims, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def normalize_host(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    if url and not url.startswith(("http://", "https://")):
        url = "https://" + url
    return url


def _post(url: str, data: dict) -> dict:
    try:
        r = httpx.post(url, data=data, timeout=20.0)
    except httpx.HTTPError as exc:
        raise ShellyAuthError(f"Shelly-Cloud nicht erreichbar: {exc}") from exc
    try:
        body = r.json()
    except ValueError:
        body = {}
    if r.status_code >= 400 or body.get("isok") is False:
        errors = body.get("errors") or body.get("error") or r.status_code
        raise ShellyAuthError(f"Shelly-Cloud lehnt ab: {errors}")
    return body


def login(email: str, password: str) -> str:
    """E-Mail + Passwort gegen einen Autorisierungscode tauschen."""
    body = _post(
        LOGIN_URL,
        {"email": email.strip(), "password": sha1_password(password), "client_id": CLIENT_ID},
    )
    code = (body.get("data") or {}).get("code")
    if not code:
        raise ShellyAuthError("Shelly-Cloud hat keinen Code geliefert")
    return code


def _token_from_response(body: dict, fallback_host: str, old_refresh: str | None = None) -> dict:
    data = body.get("data") if isinstance(body.get("data"), dict) else body
    access = data.get("access_token")
    if not access:
        raise ShellyAuthError("Shelly-Cloud hat kein access_token geliefert")
    claims = jwt_claims(access)
    now = dt.datetime.now(dt.timezone.utc)
    if data.get("expires_in"):
        expires_at = now + dt.timedelta(seconds=float(data["expires_in"]))
    elif claims.get("exp"):
        expires_at = dt.datetime.fromtimestamp(float(claims["exp"]), dt.timezone.utc)
    else:
        expires_at = now + FALLBACK_TTL
    return {
        "access_token": access,
        "refresh_token": data.get("refresh_token") or old_refresh,
        "expires_at": expires_at,
        "user_api_url": normalize_host(claims.get("user_api_url") or fallback_host),
    }


def exchange_code(code: str) -> dict:
    host = normalize_host(jwt_claims(code).get("user_api_url", ""))
    if not host:
        raise ShellyAuthError("Code enthält keinen Server (user_api_url)")
    body = _post(f"{host}/oauth/auth", {"client_id": CLIENT_ID, "grant_type": "code", "code": code})
    return _token_from_response(body, host)


def refresh(host: str, refresh_token: str) -> dict:
    body = _post(
        f"{host}/oauth/auth",
        {"client_id": CLIENT_ID, "grant_type": "refresh_token", "refresh_token": refresh_token},
    )
    return _token_from_response(body, host, old_refresh=refresh_token)


# -- Speicher + laufender Zustand ----------------------------------------
class ShellyAuth:
    """Hält das aktuelle Token, erneuert es rechtzeitig und merkt Serverwechsel.

    Thread-sicher: Poll-Thread, WebSocket-Thread und Scheduler fragen parallel.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._access: str | None = None
        self._expires_at: dt.datetime | None = None
        # Vom Scheduler abgeholt und per Telegram gemeldet:
        self.server_change: tuple[str, str] | None = None
        self.auth_error: str | None = None

    def _load(self, session) -> ShellyOAuth | None:
        return session.get(ShellyOAuth, 1)

    def status(self) -> dict | None:
        with session_scope() as session:
            row = self._load(session)
            if row is None:
                return None
            return {
                "email": row.email,
                "user_api_url": row.user_api_url,
                "updated_at": row.updated_at,
                "last_error": row.last_error,
            }

    def configured(self) -> bool:
        with session_scope() as session:
            row = self._load(session)
            return bool(row and row.refresh_token)

    def store_login(self, email: str, token: dict) -> None:
        with self._lock:
            with session_scope() as session:
                row = self._load(session) or ShellyOAuth(id=1)
                old_host = row.user_api_url
                row.email = email.strip()
                self._apply(row, token)
                session.add(row)
                session.commit()
            self.auth_error = None
            if old_host and old_host != token["user_api_url"]:
                self.server_change = (old_host, token["user_api_url"])

    def logout(self) -> None:
        with self._lock:
            with session_scope() as session:
                row = self._load(session)
                if row is not None:
                    session.delete(row)
                    session.commit()
            self._access = None
            self._expires_at = None

    def _apply(self, row: ShellyOAuth, token: dict) -> None:
        row.refresh_token = token["refresh_token"]
        row.user_api_url = token["user_api_url"]
        row.updated_at = dt.datetime.now(dt.timezone.utc)
        row.last_error = None
        self._access = token["access_token"]
        self._expires_at = token["expires_at"]

    def host(self) -> str | None:
        """Aktueller Server laut Token; None ohne OAuth-Anmeldung."""
        with session_scope() as session:
            row = self._load(session)
            return row.user_api_url if row and row.refresh_token else None

    def access_token(self, now: dt.datetime | None = None) -> str | None:
        """Gültiges Access-Token, bei Bedarf erneuert; None ohne Anmeldung.

        Wirft ShellyAuthError, wenn das Erneuern scheitert.
        """
        now = now or dt.datetime.now(dt.timezone.utc)
        with self._lock:
            if self._access and self._expires_at and now < self._expires_at - REFRESH_MARGIN:
                return self._access
            with session_scope() as session:
                row = self._load(session)
                if row is None or not row.refresh_token:
                    return None
                old_host = row.user_api_url
                try:
                    token = refresh(old_host, row.refresh_token)
                except ShellyAuthError as exc:
                    row.last_error = str(exc)[:300]
                    session.commit()
                    self._access = None
                    self.auth_error = str(exc)
                    raise
                self._apply(row, token)
                session.commit()
            self.auth_error = None
            if token["user_api_url"] != old_host:
                logger.warning("Shelly-Server gewechselt: %s -> %s", old_host, token["user_api_url"])
                self.server_change = (old_host, token["user_api_url"])
            return self._access


auth = ShellyAuth()
