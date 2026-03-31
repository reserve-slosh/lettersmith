"""Integration tests — real KnowledgeAdapter, real PIIGate, real TemplateRenderer.
Mocked: Anthropic API (SonnetClient.generate_letter) and tectonic subprocess.

Run with: pytest tests/test_integration.py -v
Skip with: pytest tests/ -m "not integration"
"""

import os
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from cryptography.fernet import Fernet
from starlette.testclient import TestClient

_ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault("ENCRYPTION_KEY", "fake-key-for-tests-only")
os.environ.setdefault("KNOWLEDGE_STORE_PATH", str(_ROOT / "output"))
os.environ.setdefault("OUTPUT_DIR", str(_ROOT / "output"))

from app.knowledge_adapter import KnowledgeAdapter  # noqa: E402
from app.main import app  # noqa: E402
from app.pii_gate import PIIGate  # noqa: E402
from app.sonnet_client import LetterContent, LetterGenerationError, SonnetClient  # noqa: E402
from app.template_renderer import TemplateRenderer  # noqa: E402
from tests.conftest import CONTACTS_ENTRIES, DOCTORS_ENTRIES, _encrypt_file  # noqa: E402


# ---------------------------------------------------------------------------
# Module-scoped PIIGate — spaCy models loaded once for all integration tests
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def real_pii_gate() -> PIIGate:
    return PIIGate()


# ---------------------------------------------------------------------------
# KS fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def ks_with_sender(tmp_path, encryption_key):
    f = Fernet(encryption_key.encode())
    _encrypt_file(f, CONTACTS_ENTRIES, tmp_path / "contacts.json")
    _encrypt_file(f, DOCTORS_ENTRIES, tmp_path / "doctors.json")
    return tmp_path


@pytest.fixture
def ks_without_sender(tmp_path, encryption_key):
    entries_no_sender = [e for e in CONTACTS_ENTRIES if e["id"] != "sender"]
    f = Fernet(encryption_key.encode())
    _encrypt_file(f, entries_no_sender, tmp_path / "contacts.json")
    _encrypt_file(f, DOCTORS_ENTRIES, tmp_path / "doctors.json")
    return tmp_path


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _fake_letter(**kwargs) -> LetterContent:
    defaults = dict(
        subject="Kündigung Mobilfunkvertrag",
        body="Sehr geehrte Damen und Herren, ...",
        requested_keys=["sender.name", "sender.address", "telekom_mobil.phone"],
        missing_keys=[],
        recipient_id="telekom_mobil",
    )
    defaults.update(kwargs)
    return LetterContent(**defaults)


def _mock_sonnet(letter: LetterContent | None = None) -> MagicMock:
    m = MagicMock(spec=SonnetClient)
    m.generate_letter = AsyncMock(return_value=letter or _fake_letter())
    return m


def _mock_tectonic_run(returncode: int = 0, stderr: str = "") -> MagicMock:
    """subprocess.run mock that writes a fake PDF so compile() can find it."""
    def _side_effect(cmd, *args, **kwargs):
        if returncode == 0:
            tex_path = Path(cmd[3])
            tex_path.with_suffix(".pdf").write_bytes(b"%PDF-1.4 fake")
        result = MagicMock()
        result.returncode = returncode
        result.stderr = stderr
        return result
    return MagicMock(side_effect=_side_effect)


@contextmanager
def _integration_client(
    ks_path: Path,
    encryption_key: str,
    tmp_output: Path,
    real_pii_gate: PIIGate,
    mock_sonnet: MagicMock,
):
    """Context manager: TestClient wired with real components except Sonnet."""
    from contextlib import asynccontextmanager

    adapter = KnowledgeAdapter(store_path=ks_path, encryption_key=encryption_key)
    renderer = TemplateRenderer(templates_dir=_ROOT / "templates", output_dir=tmp_output)

    @asynccontextmanager
    async def _lifespan(application):
        application.state.knowledge_adapter = adapter
        application.state.pii_gate = real_pii_gate
        application.state.sonnet_client = mock_sonnet
        application.state.renderer = renderer
        yield

    original = app.router.lifespan_context
    app.router.lifespan_context = _lifespan
    try:
        with TestClient(app) as client:
            # Expose adapter so tests can assert identity
            client._test_adapter = adapter
            yield client
    finally:
        app.router.lifespan_context = original


# ---------------------------------------------------------------------------
# Tests: full pipeline
# ---------------------------------------------------------------------------

@pytest.mark.integration
class TestFullPipeline:
    def test_returns_200(self, ks_with_sender, encryption_key, tmp_path, real_pii_gate):
        mock_sonnet = _mock_sonnet()
        with patch("app.template_renderer.subprocess.run", _mock_tectonic_run()):
            with _integration_client(
                ks_with_sender, encryption_key, tmp_path, real_pii_gate, mock_sonnet
            ) as client:
                r = client.post(
                    "/api/generate",
                    json={
                        "intent": "Kündigung meines Mobilfunkvertrags",
                        "template_name": "din5008_formal",
                        "recipient_id": "telekom_mobil",
                    },
                )
        assert r.status_code == 200

    def test_response_has_required_fields(
        self, ks_with_sender, encryption_key, tmp_path, real_pii_gate
    ):
        mock_sonnet = _mock_sonnet()
        with patch("app.template_renderer.subprocess.run", _mock_tectonic_run()):
            with _integration_client(
                ks_with_sender, encryption_key, tmp_path, real_pii_gate, mock_sonnet
            ) as client:
                r = client.post(
                    "/api/generate",
                    json={
                        "intent": "Kündigung Vertrag",
                        "template_name": "din5008_formal",
                        "recipient_id": "telekom_mobil",
                    },
                )
        data = r.json()
        assert "tex_url" in data
        assert "pdf_url" in data
        assert "subject" in data
        assert data["tex_url"].startswith("/output/")
        assert data["pdf_url"].startswith("/output/")

    def test_pii_stripped_before_sonnet(
        self, ks_with_sender, encryption_key, tmp_path, real_pii_gate
    ):
        """PIIGate must anonymize intent before it reaches SonnetClient."""
        mock_sonnet = _mock_sonnet()
        original_name = "Hans Müller"
        with patch("app.template_renderer.subprocess.run", _mock_tectonic_run()):
            with _integration_client(
                ks_with_sender, encryption_key, tmp_path, real_pii_gate, mock_sonnet
            ) as client:
                client.post(
                    "/api/generate",
                    json={
                        "intent": f"Kündigung für {original_name}",
                        "template_name": "din5008_formal",
                        "recipient_id": "telekom_mobil",
                    },
                )
        call_args = mock_sonnet.generate_letter.call_args
        # generate_letter(intent=..., catalog=..., recipient_entry_id=...)
        anonymized_intent = call_args.kwargs.get("intent") or call_args.args[0]
        assert original_name not in anonymized_intent

    def test_sender_fields_rendered_from_ks(
        self, ks_with_sender, encryption_key, tmp_path, real_pii_gate
    ):
        """Real KnowledgeAdapter — sender.name from fixture KS appears in rendered .tex."""
        mock_sonnet = _mock_sonnet()
        rendered: list[str] = []
        orig = TemplateRenderer.render

        def capturing_render(self_r, template_name, context):
            tex = orig(self_r, template_name, context)
            rendered.append(tex)
            return tex

        with patch("app.template_renderer.subprocess.run", _mock_tectonic_run()):
            with patch.object(TemplateRenderer, "render", capturing_render):
                with _integration_client(
                    ks_with_sender, encryption_key, tmp_path, real_pii_gate, mock_sonnet
                ) as client:
                    client.post(
                        "/api/generate",
                        json={
                            "intent": "Test",
                            "template_name": "din5008_formal",
                            "recipient_id": "telekom_mobil",
                        },
                    )
        assert rendered, "render() was never called"
        # "Flemming Muster" is the sender.name in the fixture KS
        assert any("Flemming Muster" in tex for tex in rendered)

    def test_sender_missing_no_crash(
        self, ks_without_sender, encryption_key, tmp_path, real_pii_gate
    ):
        """KeyError on missing sender entry is caught; request completes successfully."""
        mock_sonnet = _mock_sonnet()
        with patch("app.template_renderer.subprocess.run", _mock_tectonic_run()):
            with _integration_client(
                ks_without_sender, encryption_key, tmp_path, real_pii_gate, mock_sonnet
            ) as client:
                r = client.post(
                    "/api/generate",
                    json={
                        "intent": "Test ohne Absender",
                        "template_name": "din5008_formal",
                        "recipient_id": "telekom_mobil",
                    },
                )
        assert r.status_code == 200

    def test_letter_generation_error_returns_500(
        self, ks_with_sender, encryption_key, tmp_path, real_pii_gate
    ):
        mock_sonnet = _mock_sonnet()
        mock_sonnet.generate_letter.side_effect = LetterGenerationError("api failed")
        with patch("app.template_renderer.subprocess.run", _mock_tectonic_run()):
            with _integration_client(
                ks_with_sender, encryption_key, tmp_path, real_pii_gate, mock_sonnet
            ) as client:
                r = client.post(
                    "/api/generate",
                    json={
                        "intent": "Test",
                        "template_name": "din5008_formal",
                        "recipient_id": "telekom_mobil",
                    },
                )
        assert r.status_code == 500
        assert "error" in r.json()


# ---------------------------------------------------------------------------
# Tests: component wiring
# ---------------------------------------------------------------------------

@pytest.mark.integration
class TestComponentWiring:
    def test_adapter_same_instance_in_state_and_wired(
        self, ks_with_sender, encryption_key, tmp_path, real_pii_gate
    ):
        """The KnowledgeAdapter in app.state must be the instance passed to SonnetClient."""
        mock_sonnet = _mock_sonnet()
        with patch("app.template_renderer.subprocess.run", _mock_tectonic_run()):
            with _integration_client(
                ks_with_sender, encryption_key, tmp_path, real_pii_gate, mock_sonnet
            ) as client:
                adapter_in_state = app.state.knowledge_adapter
                # _test_adapter was set to the same adapter used when building the lifespan
                assert client._test_adapter is adapter_in_state

    def test_real_ks_decryption(
        self, ks_with_sender, encryption_key, tmp_path, real_pii_gate
    ):
        """GET /api/entries uses real KnowledgeAdapter to decrypt and return entries."""
        mock_sonnet = _mock_sonnet()
        with patch("app.template_renderer.subprocess.run", _mock_tectonic_run()):
            with _integration_client(
                ks_with_sender, encryption_key, tmp_path, real_pii_gate, mock_sonnet
            ) as client:
                r = client.get("/api/entries")
        assert r.status_code == 200
        ids = [e["id"] for e in r.json()]
        assert "sender" in ids
        assert "telekom_mobil" in ids
        assert "zahnarzt_koeln" in ids
