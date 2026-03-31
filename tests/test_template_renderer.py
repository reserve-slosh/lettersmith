"""Tests for TemplateRenderer — Session 2."""
import subprocess
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from app.template_renderer import CompilationError, RenderContext, TemplateRenderer

TEMPLATE_NAME = "din5008_formal.tex.j2"

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

REAL_TEMPLATE = (
    Path(__file__).parent.parent / "templates" / TEMPLATE_NAME
)


@pytest.fixture()
def templates_dir(tmp_path: Path) -> Path:
    tdir = tmp_path / "templates"
    tdir.mkdir()
    src = REAL_TEMPLATE
    (tdir / TEMPLATE_NAME).write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    return tdir


@pytest.fixture()
def output_dir(tmp_path: Path) -> Path:
    odir = tmp_path / "output"
    odir.mkdir()
    return odir


@pytest.fixture()
def renderer(templates_dir: Path, output_dir: Path) -> TemplateRenderer:
    return TemplateRenderer(templates_dir=templates_dir, output_dir=output_dir)


@pytest.fixture()
def full_context() -> RenderContext:
    return RenderContext(
        sender_name="Flemming Muster",
        sender_address="Musterstraße 12, 50667 Köln",
        sender_phone="0151-12345678",
        sender_email="flemming@example.com",
        recipient_name="Telekom Mobilfunk",
        recipient_address="Postfach 2000, 53105 Bonn",
        subject="Kündigung Mobilfunkvertrag",
        body="Hiermit kündige ich meinen Mobilfunkvertrag fristgerecht.",
        date="31. März 2026",
        closing="Mit freundlichen Grüßen",
    )


@pytest.fixture()
def minimal_context() -> RenderContext:
    return RenderContext(
        sender_name="Flemming Muster",
        sender_address="Musterstraße 12, 50667 Köln",
        sender_phone=None,
        sender_email=None,
        recipient_name="Telekom Mobilfunk",
        recipient_address="Postfach 2000, 53105 Bonn",
        subject="Kündigung Mobilfunkvertrag",
        body="Hiermit kündige ich meinen Mobilfunkvertrag fristgerecht.",
        date=None,
        closing=None,
    )


# ---------------------------------------------------------------------------
# Rendering tests
# ---------------------------------------------------------------------------


def test_render_contains_sender_name(renderer: TemplateRenderer, full_context: RenderContext) -> None:
    result = renderer.render(TEMPLATE_NAME, full_context)
    assert "Flemming Muster" in result


def test_render_contains_recipient_name(renderer: TemplateRenderer, full_context: RenderContext) -> None:
    result = renderer.render(TEMPLATE_NAME, full_context)
    assert "Telekom Mobilfunk" in result


def test_render_contains_subject(renderer: TemplateRenderer, full_context: RenderContext) -> None:
    result = renderer.render(TEMPLATE_NAME, full_context)
    assert "Kündigung Mobilfunkvertrag" in result


def test_render_contains_body(renderer: TemplateRenderer, full_context: RenderContext) -> None:
    result = renderer.render(TEMPLATE_NAME, full_context)
    assert "Hiermit kündige ich meinen Mobilfunkvertrag fristgerecht." in result


def test_render_minimal_no_phone(renderer: TemplateRenderer, minimal_context: RenderContext) -> None:
    result = renderer.render(TEMPLATE_NAME, minimal_context)
    assert "0151-12345678" not in result


def test_render_minimal_no_email(renderer: TemplateRenderer, minimal_context: RenderContext) -> None:
    result = renderer.render(TEMPLATE_NAME, minimal_context)
    assert "flemming@example.com" not in result


def test_render_date_none_contains_current_year(renderer: TemplateRenderer, minimal_context: RenderContext) -> None:
    result = renderer.render(TEMPLATE_NAME, minimal_context)
    assert str(date.today().year) in result


def test_render_closing_none_uses_default(renderer: TemplateRenderer, minimal_context: RenderContext) -> None:
    result = renderer.render(TEMPLATE_NAME, minimal_context)
    assert "Mit freundlichen Grüßen" in result


def test_render_nonexistent_template_raises(renderer: TemplateRenderer, full_context: RenderContext) -> None:
    with pytest.raises(FileNotFoundError):
        renderer.render("nonexistent_template.tex.j2", full_context)


def test_render_body_with_newlines(renderer: TemplateRenderer, full_context: RenderContext) -> None:
    full_context.body = "Erste Zeile.\nZweite Zeile.\nDritte Zeile."
    result = renderer.render(TEMPLATE_NAME, full_context)
    assert result  # no crash, output is non-empty


# ---------------------------------------------------------------------------
# Compilation tests (tectonic mocked)
# ---------------------------------------------------------------------------


def _mock_run_success(*args: object, **kwargs: object) -> MagicMock:
    mock = MagicMock()
    mock.returncode = 0
    mock.stdout = ""
    mock.stderr = ""
    return mock


def _mock_run_failure(*args: object, **kwargs: object) -> MagicMock:
    mock = MagicMock()
    mock.returncode = 1
    mock.stdout = ""
    mock.stderr = "! LaTeX Error: Something went wrong."
    return mock


def test_compile_calls_tectonic(renderer: TemplateRenderer, output_dir: Path) -> None:
    with patch("subprocess.run", side_effect=_mock_run_success) as mock_run:
        renderer.compile("\\documentclass{scrlttr2}\\begin{document}\\end{document}", "2026-03-31_test")
    cmd = mock_run.call_args[0][0]
    assert "tectonic" in cmd


def test_compile_passes_outdir(renderer: TemplateRenderer, output_dir: Path) -> None:
    with patch("subprocess.run", side_effect=_mock_run_success) as mock_run:
        renderer.compile("\\documentclass{scrlttr2}\\begin{document}\\end{document}", "2026-03-31_test")
    cmd = mock_run.call_args[0][0]
    assert "--outdir" in cmd


def test_compile_returns_correct_stems(renderer: TemplateRenderer, output_dir: Path) -> None:
    with patch("subprocess.run", side_effect=_mock_run_success):
        tex_path, pdf_path = renderer.compile(
            "\\documentclass{scrlttr2}\\begin{document}\\end{document}",
            "2026-03-31_kuendigung",
        )
    assert tex_path.stem == "2026-03-31_kuendigung"
    assert pdf_path.stem == "2026-03-31_kuendigung"
    assert tex_path.suffix == ".tex"
    assert pdf_path.suffix == ".pdf"


def test_compile_nonzero_raises_compilation_error(renderer: TemplateRenderer) -> None:
    with patch("subprocess.run", side_effect=_mock_run_failure):
        with pytest.raises(CompilationError):
            renderer.compile("bad source", "2026-03-31_bad")


def test_compile_error_preserves_stderr(renderer: TemplateRenderer) -> None:
    with patch("subprocess.run", side_effect=_mock_run_failure):
        with pytest.raises(CompilationError) as exc_info:
            renderer.compile("bad source", "2026-03-31_bad")
    assert "LaTeX Error" in exc_info.value.stderr


def test_compile_timeout_raises_compilation_error(renderer: TemplateRenderer) -> None:
    with patch("subprocess.run", side_effect=subprocess.TimeoutExpired(cmd="tectonic", timeout=30)):
        with pytest.raises(CompilationError):
            renderer.compile("source", "2026-03-31_timeout")


def test_compile_tex_written_before_subprocess(renderer: TemplateRenderer, output_dir: Path) -> None:
    written_before: list[bool] = []

    def check_written(*args: object, **kwargs: object) -> MagicMock:
        # By the time subprocess.run is called, the .tex file must already exist
        tex_file = output_dir / "2026-03-31_check.tex"
        written_before.append(tex_file.exists())
        mock = MagicMock()
        mock.returncode = 0
        mock.stderr = ""
        return mock

    with patch("subprocess.run", side_effect=check_written):
        renderer.compile("source content", "2026-03-31_check")

    assert written_before == [True]


# ---------------------------------------------------------------------------
# render_and_compile
# ---------------------------------------------------------------------------


def test_render_and_compile_returns_triple(renderer: TemplateRenderer, full_context: RenderContext) -> None:
    with patch("subprocess.run", side_effect=_mock_run_success):
        tex_str, tex_path, pdf_path = renderer.render_and_compile(
            TEMPLATE_NAME, full_context, "2026-03-31_kuendigung_telekom"
        )
    assert isinstance(tex_str, str)
    assert isinstance(tex_path, Path)
    assert isinstance(pdf_path, Path)


def test_render_and_compile_tex_str_matches_render(
    renderer: TemplateRenderer, full_context: RenderContext
) -> None:
    expected = renderer.render(TEMPLATE_NAME, full_context)
    with patch("subprocess.run", side_effect=_mock_run_success):
        tex_str, _, _ = renderer.render_and_compile(
            TEMPLATE_NAME, full_context, "2026-03-31_kuendigung_telekom"
        )
    assert tex_str == expected


# ---------------------------------------------------------------------------
# Output naming
# ---------------------------------------------------------------------------


def test_output_stem_naming(renderer: TemplateRenderer, output_dir: Path) -> None:
    with patch("subprocess.run", side_effect=_mock_run_success):
        tex_path, pdf_path = renderer.compile("source", "2026-03-31_kuendigung_telekom")
    assert tex_path.name == "2026-03-31_kuendigung_telekom.tex"
    assert pdf_path.name == "2026-03-31_kuendigung_telekom.pdf"


def test_output_files_in_output_dir(renderer: TemplateRenderer, output_dir: Path, templates_dir: Path) -> None:
    with patch("subprocess.run", side_effect=_mock_run_success):
        tex_path, pdf_path = renderer.compile("source", "2026-03-31_test")
    assert tex_path.parent == output_dir
    assert pdf_path.parent == output_dir
    assert tex_path.parent != templates_dir
