import pytest

from app.catalog import build_catalog, format_for_prompt
from tests.conftest import ALL_FIXTURE_VALUES


# ---------------------------------------------------------------------------
# build_catalog
# ---------------------------------------------------------------------------

def test_build_catalog_returns_all_entries(adapter):
    entries = adapter.list_entries()
    catalog = build_catalog(entries)
    assert len(catalog) == 4


def test_build_catalog_telekom_fields(adapter):
    entries = adapter.list_entries()
    catalog = build_catalog(entries)
    telekom = next(c for c in catalog if c.entry_id == "telekom_mobil")
    assert "phone" in telekom.available_fields
    assert "email" in telekom.missing_fields


def test_build_catalog_zahnarzt_booking_url_missing(adapter):
    entries = adapter.list_entries()
    catalog = build_catalog(entries)
    zahnarzt = next(c for c in catalog if c.entry_id == "zahnarzt_koeln")
    assert "booking_url" in zahnarzt.missing_fields


def test_build_catalog_preserves_metadata(adapter):
    entries = adapter.list_entries()
    catalog = build_catalog(entries)
    sender = next(c for c in catalog if c.entry_id == "sender")
    assert sender.domain == "contacts"
    assert "sender" in sender.tags


def test_build_catalog_zahnarzt_tags(adapter):
    entries = adapter.list_entries()
    catalog = build_catalog(entries)
    zahnarzt = next(c for c in catalog if c.entry_id == "zahnarzt_koeln")
    assert zahnarzt.domain == "doctors"
    assert "zahnarzt" in zahnarzt.tags
    assert "arzt" in zahnarzt.tags


# ---------------------------------------------------------------------------
# format_for_prompt
# ---------------------------------------------------------------------------

def test_format_contains_entry_ids(adapter):
    catalog = build_catalog(adapter.list_entries())
    output = format_for_prompt(catalog)
    assert "telekom_mobil" in output
    assert "zahnarzt_koeln" in output


def test_format_contains_sections(adapter):
    catalog = build_catalog(adapter.list_entries())
    output = format_for_prompt(catalog)
    assert "available:" in output
    assert "missing:" in output


def test_format_contains_key_format_hint(adapter):
    catalog = build_catalog(adapter.list_entries())
    output = format_for_prompt(catalog)
    # Must contain an instruction showing the <entry_id>.<field_name> pattern
    assert "entry_id.field_name" in output or ".<field_name>" in output or ".field_name" in output


def test_format_empty_catalog():
    output = format_for_prompt([])
    # Must not crash and return a string
    assert isinstance(output, str)


# ---------------------------------------------------------------------------
# INVARIANT: no actual field values in prompt output
# ---------------------------------------------------------------------------

def test_format_no_actual_values_in_output(adapter):
    """Hard invariant: format_for_prompt must never leak actual KS values."""
    catalog = build_catalog(adapter.list_entries())
    output = format_for_prompt(catalog)
    for value in ALL_FIXTURE_VALUES:
        assert value not in output, (
            f"PII invariant violated: actual value {value!r} found in prompt output"
        )
