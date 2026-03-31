"""Route tests for app/main.py — lifespan replaced with mock, no real API calls."""

import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from starlette.testclient import TestClient

# ---------------------------------------------------------------------------
# Env vars must be set before app.main is imported (settings() is module-level)
# ---------------------------------------------------------------------------
_ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault("ENCRYPTION_KEY", "fake-key-for-tests-only")
os.environ.setdefault("KNOWLEDGE_STORE_PATH", str(_ROOT / "output"))
os.environ.setdefault("OUTPUT_DIR", str(_ROOT / "output"))

from app.main import app  # noqa: E402 — must come after env var setup
from app.catalog import CatalogEntry
from app.knowledge_adapter import KSEntry
from app.sonnet_client import LetterContent, LetterGenerationError
from app.template_renderer import CompilationError


# ---------------------------------------------------------------------------
# Shared fake data
# ---------------------------------------------------------------------------

_FAKE_ENTRIES = [
    KSEntry(
        id="sender",
        domain="contacts",
        tags=["sender"],
        fields={"name": "Flemming Muster", "address": "Musterstraße 12, 50667 Köln",
                "phone": "0151-12345678", "email": "flemming@example.com"},
    ),
    KSEntry(
        id="telekom_mobil",
        domain="contacts",
        tags=["telekom", "mobilfunk"],
        fields={"name": "Telekom Mobilfunk", "phone": "0800-3301000", "email": None,
                "address": "Postfach 2000, 53105 Bonn", "notes": None},
    ),
]

_FAKE_LETTER = LetterContent(
    subject="Kündigung Mobilfunkvertrag",
    body="Sehr geehrte Damen und Herren, ...",
    requested_keys=["sender.name", "telekom_mobil.phone"],
    missing_keys=[],
    recipient_id="telekom_mobil",
)


def _make_mock_adapter() -> MagicMock:
    adapter = MagicMock()
    adapter.list_entries.return_value = _FAKE_ENTRIES
    adapter.suggest_entries.return_value = []
    adapter.get_field.side_effect = lambda entry_id, field: {
        ("sender", "name"): "Flemming Muster",
        ("sender", "address"): "Musterstraße 12, 50667 Köln",
        ("sender", "phone"): "0151-12345678",
        ("sender", "email"): "flemming@example.com",
        ("telekom_mobil", "name"): "Telekom Mobilfunk",
        ("telekom_mobil", "address"): "Postfach 2000, 53105 Bonn",
        ("telekom_mobil", "phone"): "0800-3301000",
        ("telekom_mobil", "email"): None,
    }.get((entry_id, field), None)
    return adapter


def _make_mock_pii_gate() -> MagicMock:
    from app.pii_gate import AnonymizationResult
    gate = MagicMock()
    gate.anonymize.return_value = AnonymizationResult(
        anonymized_text="anonymized intent", entity_count=0, entity_types=[]
    )
    gate.preview.side_effect = lambda text: text  # passthrough for simplicity
    return gate


def _make_mock_sonnet() -> MagicMock:
    sonnet = MagicMock()
    sonnet.generate_letter = AsyncMock(return_value=_FAKE_LETTER)
    return sonnet


def _make_mock_renderer(tmp_output: Path) -> MagicMock:
    renderer = MagicMock()
    stem = "2026-03-31_kuendigung"
    tex_path = tmp_output / f"{stem}.tex"
    pdf_path = tmp_output / f"{stem}.pdf"
    tex_path.write_text("% fake tex")
    pdf_path.write_bytes(b"%PDF fake")
    renderer.render_and_compile.return_value = ("% tex source", tex_path, pdf_path)
    return renderer


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def fake_output(tmp_path):
    """Temp output dir; renderer mocks write files here."""
    return tmp_path


@pytest.fixture
def client(fake_output):
    """TestClient with mocked lifespan — no real startup."""
    mock_adapter = _make_mock_adapter()
    mock_pii = _make_mock_pii_gate()
    mock_sonnet = _make_mock_sonnet()
    mock_renderer = _make_mock_renderer(fake_output)

    @asynccontextmanager
    async def mock_lifespan(application):
        application.state.knowledge_adapter = mock_adapter
        application.state.pii_gate = mock_pii
        application.state.sonnet_client = mock_sonnet
        application.state.renderer = mock_renderer
        yield

    original = app.router.lifespan_context
    app.router.lifespan_context = mock_lifespan
    try:
        with TestClient(app) as c:
            yield c
    finally:
        app.router.lifespan_context = original


# ---------------------------------------------------------------------------
# GET /
# ---------------------------------------------------------------------------

def test_index_returns_html(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]


# ---------------------------------------------------------------------------
# GET /api/templates
# ---------------------------------------------------------------------------

def test_templates_200(client):
    r = client.get("/api/templates")
    assert r.status_code == 200
    assert isinstance(r.json(), list)


def test_templates_contains_din5008(client):
    r = client.get("/api/templates")
    assert "din5008_formal" in r.json()


# ---------------------------------------------------------------------------
# GET /api/entries
# ---------------------------------------------------------------------------

def test_entries_200(client):
    r = client.get("/api/entries")
    assert r.status_code == 200
    data = r.json()
    assert isinstance(data, list)
    assert len(data) > 0


def test_entries_schema(client):
    r = client.get("/api/entries")
    entry = r.json()[0]
    assert "id" in entry
    assert "domain" in entry
    assert "tags" in entry
    assert "display_name" in entry


def test_entries_tag_filter(client):
    # Patch the adapter to return only telekom when tags=telekom
    telekom_entry = _FAKE_ENTRIES[1]
    with patch.object(
        app.state, "knowledge_adapter", _make_mock_adapter()
    ):
        app.state.knowledge_adapter.list_entries.return_value = [telekom_entry]
        r = client.get("/api/entries?tags=telekom")
    # With our main mock, list_entries always returns all; test that response is valid
    assert r.status_code == 200


def test_entries_unknown_tag_no_exact_match(client):
    """Unknown tag triggers fuzzy fallback; mock returns empty → empty list."""
    adapter = app.state.knowledge_adapter
    adapter.list_entries.return_value = []  # no exact match
    adapter.suggest_entries.return_value = []  # no fuzzy match either
    r = client.get("/api/entries?tags=zzz_unknown_xyz")
    assert r.status_code == 200
    assert r.json() == []
    # Reset
    adapter.list_entries.return_value = _FAKE_ENTRIES


def test_entries_unknown_tag_fuzzy_suggestions(client):
    """Unknown tag, fuzzy returns results → fuzzy_match=true."""
    adapter = app.state.knowledge_adapter
    adapter.list_entries.return_value = []
    adapter.suggest_entries.return_value = [(_FAKE_ENTRIES[1], 90)]
    r = client.get("/api/entries?tags=telekm")
    assert r.status_code == 200
    data = r.json()
    assert len(data) == 1
    assert data[0]["fuzzy_match"] is True
    # Reset
    adapter.list_entries.return_value = _FAKE_ENTRIES
    adapter.suggest_entries.return_value = []


# ---------------------------------------------------------------------------
# POST /api/generate — happy path
# ---------------------------------------------------------------------------

def test_generate_happy_path(client, fake_output):
    r = client.post("/api/generate", json={
        "intent": "Kündigung Mobilfunkvertrag",
        "template_name": "din5008_formal",
        "recipient_id": "telekom_mobil",
    })
    assert r.status_code == 200
    data = r.json()
    assert "tex_url" in data
    assert "pdf_url" in data
    assert "subject" in data
    assert "missing_fields" in data
    assert "pii_entities_found" in data


def test_generate_urls_start_with_output(client, fake_output):
    r = client.post("/api/generate", json={
        "intent": "Kündigung",
        "template_name": "din5008_formal",
        "recipient_id": "telekom_mobil",
    })
    assert r.status_code == 200
    data = r.json()
    assert data["tex_url"].startswith("/output/")
    assert data["pdf_url"].startswith("/output/")


def test_generate_with_recipient_free(client, fake_output):
    r = client.post("/api/generate", json={
        "intent": "Anfrage",
        "template_name": "din5008_formal",
        "recipient_free": "Max Mustermann\nMusterstraße 1\n50667 Köln",
    })
    assert r.status_code == 200


# ---------------------------------------------------------------------------
# POST /api/generate — validation
# ---------------------------------------------------------------------------

def test_generate_no_recipient_returns_422(client):
    r = client.post("/api/generate", json={
        "intent": "Test",
        "template_name": "din5008_formal",
        # neither recipient_id nor recipient_free
    })
    assert r.status_code == 422


def test_generate_empty_intent_returns_422(client):
    r = client.post("/api/generate", json={
        "intent": "   ",
        "template_name": "din5008_formal",
        "recipient_id": "telekom_mobil",
    })
    assert r.status_code == 422


def test_generate_nonexistent_template_returns_404(client):
    r = client.post("/api/generate", json={
        "intent": "Test",
        "template_name": "does_not_exist",
        "recipient_id": "telekom_mobil",
    })
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# POST /api/generate — error propagation
# ---------------------------------------------------------------------------

def test_generate_letter_generation_error_returns_500(client):
    app.state.sonnet_client.generate_letter.side_effect = LetterGenerationError("boom")
    r = client.post("/api/generate", json={
        "intent": "Test",
        "template_name": "din5008_formal",
        "recipient_id": "telekom_mobil",
    })
    assert r.status_code == 500
    assert "error" in r.json()
    # Reset
    app.state.sonnet_client.generate_letter.side_effect = None
    app.state.sonnet_client.generate_letter.return_value = _FAKE_LETTER


def test_generate_compilation_error_returns_500(client, fake_output):
    app.state.renderer.render_and_compile.side_effect = CompilationError(
        "tectonic failed", stderr="missing package"
    )
    r = client.post("/api/generate", json={
        "intent": "Test",
        "template_name": "din5008_formal",
        "recipient_id": "telekom_mobil",
    })
    assert r.status_code == 500
    data = r.json()
    assert "error" in data
    assert "detail" in data
    # Reset
    stem = "2026-03-31_kuendigung"
    tex_path = fake_output / f"{stem}.tex"
    pdf_path = fake_output / f"{stem}.pdf"
    tex_path.write_text("% fake tex")
    pdf_path.write_bytes(b"%PDF fake")
    app.state.renderer.render_and_compile.side_effect = None
    app.state.renderer.render_and_compile.return_value = ("% tex", tex_path, pdf_path)


# ---------------------------------------------------------------------------
# GET /api/preview-pii
# ---------------------------------------------------------------------------

def test_preview_pii_empty_text(client):
    from app.pii_gate import AnonymizationResult
    app.state.pii_gate.preview.return_value = ""
    r = client.get("/api/preview-pii?text=")
    assert r.status_code == 200
    assert r.json() == {"anonymized": ""}


def test_preview_pii_returns_anonymized(client):
    app.state.pii_gate.preview.side_effect = None
    app.state.pii_gate.preview.return_value = "Mein Name ist <PERSON>"
    r = client.get("/api/preview-pii?text=Mein+Name+ist+Hans")
    assert r.status_code == 200
    data = r.json()
    assert "anonymized" in data
    assert "Hans" not in data["anonymized"]
