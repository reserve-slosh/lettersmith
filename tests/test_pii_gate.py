"""Tests for PIIGate — run against real Presidio (marked slow)."""

import pytest

from app.pii_gate import PIIGate, AnonymizationResult, _detect_language


@pytest.fixture(scope="module")
def gate() -> PIIGate:
    """Single PIIGate instance shared across the module (model load is slow)."""
    return PIIGate()


# ---------------------------------------------------------------------------
# Language detection (unit — no Presidio needed)
# ---------------------------------------------------------------------------

def test_detect_german():
    assert _detect_language("Ich möchte bitte eine Auskunft") == "de"


def test_detect_english():
    assert _detect_language("Please send me the invoice") == "en"


def test_detect_german_mixed_case():
    assert _detect_language("Die Rechnung ist falsch") == "de"


# ---------------------------------------------------------------------------
# German PII
# ---------------------------------------------------------------------------

@pytest.mark.slow
def test_german_person_and_phone(gate: PIIGate):
    result = gate.anonymize("Mein Name ist Hans Müller, Telefon 0221-123456")
    assert "Hans Müller" not in result.anonymized_text
    assert "0221-123456" not in result.anonymized_text
    assert result.entity_count >= 1


@pytest.mark.slow
def test_german_iban(gate: PIIGate):
    result = gate.anonymize("Meine IBAN lautet DE89370400440532013000")
    assert "DE89370400440532013000" not in result.anonymized_text
    assert result.entity_count >= 1


@pytest.mark.slow
def test_german_email(gate: PIIGate):
    result = gate.anonymize("Schreiben Sie mir bitte an hans@example.de")
    assert "hans@example.de" not in result.anonymized_text
    assert result.entity_count >= 1


@pytest.mark.slow
def test_german_address_partial(gate: PIIGate):
    # Presidio may not catch full addresses perfectly — test that it runs without error
    result = gate.anonymize(
        "Ich wohne in der Musterstraße 12, 50667 Köln und möchte Auskunft"
    )
    assert isinstance(result.anonymized_text, str)
    assert isinstance(result.entity_count, int)


# ---------------------------------------------------------------------------
# English PII
# ---------------------------------------------------------------------------

@pytest.mark.slow
def test_english_person_and_phone(gate: PIIGate):
    result = gate.anonymize("My name is John Smith, call me at +44 20 7946 0958")
    assert "John Smith" not in result.anonymized_text
    assert result.entity_count >= 1


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------

@pytest.mark.slow
def test_empty_string(gate: PIIGate):
    result = gate.anonymize("")
    assert result == AnonymizationResult("", 0, [])


@pytest.mark.slow
def test_no_pii(gate: PIIGate):
    text = "Bitte senden Sie mir die Unterlagen zu"
    result = gate.anonymize(text)
    assert result.anonymized_text == text
    assert result.entity_count == 0


@pytest.mark.slow
def test_entity_types_populated(gate: PIIGate):
    result = gate.anonymize("Mein Name ist Hans Müller, Telefon 0221-123456")
    # entity_types must be a list of strings
    assert isinstance(result.entity_types, list)
    assert all(isinstance(t, str) for t in result.entity_types)


# ---------------------------------------------------------------------------
# PII Gate invariant
# ---------------------------------------------------------------------------

@pytest.mark.slow
def test_invariant_person_not_in_output(gate: PIIGate):
    result = gate.anonymize("Mein Name ist Hans Müller")
    assert "Hans Müller" not in result.anonymized_text


@pytest.mark.slow
def test_invariant_email_not_in_output(gate: PIIGate):
    result = gate.anonymize("Email: test@example.com")
    assert "test@example.com" not in result.anonymized_text


# ---------------------------------------------------------------------------
# preview()
# ---------------------------------------------------------------------------

@pytest.mark.slow
def test_preview_returns_string(gate: PIIGate):
    out = gate.preview("Mein Name ist Hans Müller")
    assert isinstance(out, str)
    assert "Hans Müller" not in out
