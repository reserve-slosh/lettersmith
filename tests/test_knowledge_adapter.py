import inspect
import json

import pytest
from cryptography.fernet import Fernet

from app.knowledge_adapter import KnowledgeAdapter


# ---------------------------------------------------------------------------
# Exact tag filter
# ---------------------------------------------------------------------------

def test_exact_tag_telekom(adapter):
    results = adapter.list_entries(tags=["telekom"])
    assert len(results) == 1
    assert results[0].id == "telekom_mobil"


def test_exact_tag_arzt(adapter):
    results = adapter.list_entries(tags=["arzt"])
    assert len(results) == 1
    assert results[0].id == "zahnarzt_koeln"


def test_exact_tag_multiple(adapter):
    results = adapter.list_entries(tags=["sender", "vermieter"])
    ids = {e.id for e in results}
    assert ids == {"sender", "vermieter"}


def test_list_all_entries(adapter):
    results = adapter.list_entries(tags=None)
    assert len(results) == 4


def test_nonexistent_tag_triggers_fuzzy_fallback_no_match(adapter):
    # "nichtexistent" has no fuzzy match above threshold
    results = adapter.list_entries(tags=["nichtexistent"])
    assert results == []


# ---------------------------------------------------------------------------
# Fuzzy fallback
# ---------------------------------------------------------------------------

def test_fuzzy_typo_telekm(adapter):
    results = adapter.list_entries(tags=["telekm"])
    assert len(results) >= 1
    assert any(e.id == "telekom_mobil" for e in results)


def test_fuzzy_tmobile_no_match(adapter):
    results = adapter.list_entries(tags=["t-mobile"])
    assert results == []


def test_suggest_zahnarzt(adapter):
    results = adapter.suggest_entries("zahnarzt")
    assert len(results) >= 1
    entry, score = results[0]
    assert entry.id == "zahnarzt_koeln"
    assert score >= 85


def test_suggest_unknown_returns_empty(adapter):
    results = adapter.suggest_entries("xyz_unknown")
    assert results == []


# ---------------------------------------------------------------------------
# Field access
# ---------------------------------------------------------------------------

def test_get_field_phone(adapter):
    assert adapter.get_field("telekom_mobil", "phone") == "0800-3301000"


def test_get_field_null_email(adapter):
    assert adapter.get_field("telekom_mobil", "email") is None


def test_get_field_null_booking_url(adapter):
    assert adapter.get_field("zahnarzt_koeln", "booking_url") is None


def test_get_field_sender_name(adapter):
    assert adapter.get_field("sender", "name") == "Flemming Muster"


def test_get_field_unknown_id_raises(adapter):
    with pytest.raises(KeyError):
        adapter.get_field("unknown_id", "name")


# ---------------------------------------------------------------------------
# Missing tags field (backward compatibility)
# ---------------------------------------------------------------------------

def test_entry_without_tags_does_not_crash(tmp_path, encryption_key):
    """Entry missing the 'tags' key should be treated as tags=[]."""
    f = Fernet(encryption_key.encode())
    entries = [
        {
            "id": "old_entry",
            "name": "Old Contact",
            "phone": "0123-456789",
            "email": None,
            "address": None,
            "notes": None,
            "last_updated": "2025-01-01",
            # no "tags" key
        }
    ]
    payload = json.dumps({"entries": entries}).encode()
    (tmp_path / "legacy.json").write_bytes(f.encrypt(payload))

    adapter = KnowledgeAdapter(store_path=tmp_path, encryption_key=encryption_key)
    results = adapter.list_entries()
    assert len(results) == 1
    assert results[0].tags == []


def test_untagged_entries_excluded_from_exact_filter(tmp_path, encryption_key):
    """Untagged entries must not appear in an exact tag filter result."""
    f = Fernet(encryption_key.encode())
    entries = [
        {
            "id": "untagged",
            "name": "No Tags",
            "phone": None,
            "last_updated": "2025-01-01",
            # no "tags" key
        }
    ]
    payload = json.dumps({"entries": entries}).encode()
    (tmp_path / "misc.json").write_bytes(f.encrypt(payload))

    adapter = KnowledgeAdapter(store_path=tmp_path, encryption_key=encryption_key)
    results = adapter.list_entries(tags=["something"])
    # No exact match and fuzzy shouldn't match "something" against "untagged "
    assert not any(e.id == "untagged" for e in results)


# ---------------------------------------------------------------------------
# Read-only guarantee
# ---------------------------------------------------------------------------

def test_no_write_methods(adapter):
    """KnowledgeAdapter must expose no public method that writes to files."""
    public_methods = [
        name for name, _ in inspect.getmembers(adapter, predicate=inspect.ismethod)
        if not name.startswith("_")
    ]
    # None of the public methods should be named in a write-suggestive way
    write_keywords = {"write", "save", "create", "update", "delete", "put", "post", "persist", "store"}
    for method_name in public_methods:
        for keyword in write_keywords:
            assert keyword not in method_name.lower(), (
                f"KnowledgeAdapter has a potentially write-capable public method: {method_name!r}"
            )
