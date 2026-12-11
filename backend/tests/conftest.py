"""Gemeinsame Test-Einstellungen.

Die Shelly-OAuth-Anmeldung (app/shelly_oauth.py) liest ihre Zeile über
session_scope() aus der echten Datenbank. In Tests bekommt sie stattdessen
eine eigene In-Memory-SQLite-DB, die zu Beginn leer ist (= nicht angemeldet).
"""

import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import shelly_oauth  # noqa: E402
from app.db import Base  # noqa: E402


@pytest.fixture(autouse=True)
def oauth_db(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(shelly_oauth, "session_scope", factory)
    fresh = shelly_oauth.ShellyAuth()
    monkeypatch.setattr(shelly_oauth, "auth", fresh)
    import app.ingest.shelly as shelly_source

    monkeypatch.setattr(shelly_source, "shelly_auth", fresh)
    return factory
