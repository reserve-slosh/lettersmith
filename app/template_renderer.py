"""Jinja2 template rendering and tectonic LaTeX compilation."""
import subprocess
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Optional

import jinja2

# German month names for date formatting
_MONTHS_DE = {
    1: "Januar", 2: "Februar", 3: "März", 4: "April",
    5: "Mai", 6: "Juni", 7: "Juli", 8: "August",
    9: "September", 10: "Oktober", 11: "November", 12: "Dezember",
}


def _today_german() -> str:
    today = date.today()
    return f"{today.day}. {_MONTHS_DE[today.month]} {today.year}"


@dataclass
class RenderContext:
    # Sender (from Knowledge Store — injected locally, never from API)
    sender_name: str
    sender_address: str
    sender_phone: Optional[str]
    sender_email: Optional[str]

    # Recipient
    recipient_name: str
    recipient_address: str

    # Letter content (from Sonnet)
    subject: str
    body: str

    # Optional
    date: Optional[str] = field(default=None)    # defaults to today if None
    closing: Optional[str] = field(default=None) # defaults to "Mit freundlichen Grüßen"


class CompilationError(Exception):
    """Raised when tectonic exits non-zero or times out."""

    def __init__(self, message: str, stderr: str = "") -> None:
        super().__init__(message)
        self.stderr = stderr


class TemplateRenderer:
    def __init__(self, templates_dir: Path, output_dir: Path) -> None:
        self._templates_dir = templates_dir
        self._output_dir = output_dir
        self._env = jinja2.Environment(
            loader=jinja2.FileSystemLoader(str(templates_dir)),
            variable_start_string="<<",
            variable_end_string=">>",
            block_start_string="<%",
            block_end_string="%>",
            comment_start_string="<#",
            comment_end_string="#>",
            autoescape=False,
            undefined=jinja2.StrictUndefined,
        )

    def render(self, template_name: str, context: RenderContext) -> str:
        """Load template_name from templates_dir, render with Jinja2.

        Returns the rendered .tex string.
        Raises FileNotFoundError if template does not exist.
        Raises jinja2.TemplateError on render failure.
        """
        template_path = self._templates_dir / template_name
        if not template_path.exists():
            raise FileNotFoundError(f"Template not found: {template_path}")

        tmpl = self._env.get_template(template_name)

        resolved_date = context.date if context.date is not None else _today_german()
        resolved_closing = context.closing if context.closing is not None else "Mit freundlichen Grüßen"

        class _Obj:
            def __init__(self, **kwargs: object) -> None:
                for k, v in kwargs.items():
                    setattr(self, k, v)

        sender = _Obj(
            name=context.sender_name,
            address=context.sender_address,
            phone=context.sender_phone,
            email=context.sender_email,
        )
        recipient = _Obj(
            name=context.recipient_name,
            address=context.recipient_address,
        )

        return tmpl.render(
            sender=sender,
            recipient=recipient,
            subject=context.subject,
            body=context.body,
            date=resolved_date,
            closing=resolved_closing,
        )

    def compile(self, tex_source: str, output_stem: str) -> tuple[Path, Path]:
        """Write tex_source to output_dir/<output_stem>.tex, run tectonic.

        Returns (tex_path, pdf_path).
        Raises CompilationError if tectonic exits non-zero or times out.
        Timeout: 30 seconds.
        """
        tex_path = self._output_dir / f"{output_stem}.tex"
        pdf_path = self._output_dir / f"{output_stem}.pdf"

        tex_path.write_text(tex_source, encoding="utf-8")

        try:
            result = subprocess.run(
                ["tectonic", "-X", "compile", str(tex_path), "--outdir", str(self._output_dir)],
                capture_output=True,
                text=True,
                timeout=30,
            )
        except subprocess.TimeoutExpired as exc:
            raise CompilationError("tectonic timed out", stderr="") from exc

        if result.returncode != 0:
            raise CompilationError("tectonic failed", stderr=result.stderr)

        return tex_path, pdf_path

    def render_and_compile(
        self, template_name: str, context: RenderContext, output_stem: str
    ) -> tuple[str, Path, Path]:
        """Convenience: render → compile → return (tex_source, tex_path, pdf_path)."""
        tex_source = self.render(template_name, context)
        tex_path, pdf_path = self.compile(tex_source, output_stem)
        return tex_source, tex_path, pdf_path
