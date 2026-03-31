import json
import os
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

# Must be set before app.config is imported anywhere — Settings() is called at
# module level in config.py, which is imported transitively by app.main.
_ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault("ENCRYPTION_KEY", "fake-key-for-tests-only")
os.environ.setdefault("KNOWLEDGE_STORE_PATH", str(_ROOT / "output"))
os.environ.setdefault("OUTPUT_DIR", str(_ROOT / "output"))

from app.knowledge_adapter import KnowledgeAdapter


CONTACTS_ENTRIES = [
    {
        "id": "sender",
        "name": "Flemming Muster",
        "phone": "0151-12345678",
        "email": "flemming@example.com",
        "address": "Musterstraße 12, 50667 Köln",
        "notes": None,
        "last_updated": "2026-03-01",
        "tags": ["sender"],
    },
    {
        "id": "telekom_mobil",
        "name": "Telekom Mobilfunk",
        "phone": "0800-3301000",
        "email": None,
        "address": "Postfach 2000, 53105 Bonn",
        "notes": None,
        "last_updated": "2026-03-01",
        "tags": ["telekom", "mobilfunk", "verträge"],
    },
    {
        "id": "vermieter",
        "name": "Hausverwaltung Mustermann GmbH",
        "phone": "0221-9876543",
        "email": "kontakt@hv-mustermann.de",
        "address": "Domstraße 5, 50668 Köln",
        "notes": "Nur Mo–Fr 9–17 Uhr erreichbar",
        "last_updated": "2026-03-01",
        "tags": ["vermieter", "wohnung"],
    },
]

DOCTORS_ENTRIES = [
    {
        "id": "zahnarzt_koeln",
        "name": "Dr. Max Müller",
        "specialty": "Zahnarzt",
        "phone": "0221-123456",
        "email": "praxis@dr-mueller.de",
        "address": "Hahnenstraße 4, 50667 Köln",
        "booking_url": None,
        "notes": None,
        "last_updated": "2026-03-01",
        "tags": ["zahnarzt", "arzt", "köln"],
    }
]

# All actual field values used in fixtures — for invariant checking
ALL_FIXTURE_VALUES = [
    "Flemming Muster",
    "0151-12345678",
    "flemming@example.com",
    "Musterstraße 12, 50667 Köln",
    "Telekom Mobilfunk",
    "0800-3301000",
    "Postfach 2000, 53105 Bonn",
    "Hausverwaltung Mustermann GmbH",
    "0221-9876543",
    "kontakt@hv-mustermann.de",
    "Domstraße 5, 50668 Köln",
    "Nur Mo–Fr 9–17 Uhr erreichbar",
    "Dr. Max Müller",
    "Zahnarzt",
    "0221-123456",
    "praxis@dr-mueller.de",
    "Hahnenstraße 4, 50667 Köln",
]


def _encrypt_file(fernet: Fernet, entries: list[dict], path) -> None:
    payload = json.dumps({"entries": entries}).encode()
    encrypted = fernet.encrypt(payload)
    path.write_bytes(encrypted)


@pytest.fixture
def encryption_key() -> str:
    return Fernet.generate_key().decode()


@pytest.fixture
def ks_fixture(tmp_path, encryption_key):
    f = Fernet(encryption_key.encode())
    _encrypt_file(f, CONTACTS_ENTRIES, tmp_path / "contacts.json")
    _encrypt_file(f, DOCTORS_ENTRIES, tmp_path / "doctors.json")
    return tmp_path


@pytest.fixture
def adapter(ks_fixture, encryption_key):
    return KnowledgeAdapter(store_path=ks_fixture, encryption_key=encryption_key)
