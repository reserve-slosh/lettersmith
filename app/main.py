import re
import unicodedata
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

import anthropic
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, field_validator

from app.catalog import build_catalog
from app.config import settings
from app.knowledge_adapter import KnowledgeAdapter
from app.pii_gate import PIIGate
from app.sonnet_client import (
    LetterGenerationError,
    SonnetClient,
    ToolCallError,
)
from app.template_renderer import CompilationError, RenderContext, TemplateRenderer


def slugify(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    text = text.encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^\w\s-]", "", text).strip().lower()
    text = re.sub(r"[\s_-]+", "_", text)
    return text[:60]


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.knowledge_adapter = KnowledgeAdapter(
        settings.knowledge_store_path, settings.encryption_key
    )
    app.state.pii_gate = PIIGate()
    app.state.sonnet_client = SonnetClient(
        anthropic_client=anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key),
        knowledge_adapter=app.state.knowledge_adapter,
    )
    app.state.renderer = TemplateRenderer(
        templates_dir=Path("templates"),
        output_dir=settings.output_dir,
    )
    yield


app = FastAPI(title="lettersmith", lifespan=lifespan)
app.mount("/static", StaticFiles(directory="static"), name="static")
app.mount("/output", StaticFiles(directory=str(settings.output_dir)), name="output")


@app.exception_handler(LetterGenerationError)
async def letter_error_handler(request: Request, exc: LetterGenerationError):
    return JSONResponse(status_code=500, content={"error": str(exc)})


@app.exception_handler(ToolCallError)
async def tool_call_error_handler(request: Request, exc: ToolCallError):
    return JSONResponse(status_code=500, content={"error": str(exc)})


@app.exception_handler(CompilationError)
async def compile_error_handler(request: Request, exc: CompilationError):
    return JSONResponse(
        status_code=500,
        content={"error": "LaTeX compilation failed", "detail": exc.stderr},
    )


# ---------------------------------------------------------------------------
# GET /
# ---------------------------------------------------------------------------

@app.get("/", include_in_schema=False)
async def index():
    return FileResponse("static/index.html")


# ---------------------------------------------------------------------------
# GET /api/templates
# ---------------------------------------------------------------------------

@app.get("/api/templates")
async def get_templates() -> list[str]:
    templates_dir = Path("templates")
    return [p.name.removesuffix(".tex.j2") for p in sorted(templates_dir.glob("*.tex.j2"))]


# ---------------------------------------------------------------------------
# GET /api/entries
# ---------------------------------------------------------------------------

class EntryResponse(BaseModel):
    id: str
    domain: str
    tags: list[str]
    display_name: str
    fuzzy_match: bool


@app.get("/api/entries")
async def get_entries(
    request: Request,
    tags: str | None = Query(default=None),
) -> list[EntryResponse]:
    adapter: KnowledgeAdapter = request.app.state.knowledge_adapter
    tag_list = [t.strip() for t in tags.split(",")] if tags else None

    if tag_list:
        entries = adapter.list_entries(tags=tag_list)
        fuzzy = False
        if not entries:
            # Fall back to fuzzy suggestions
            suggestions = adapter.suggest_entries(" ".join(tag_list))
            return [
                EntryResponse(
                    id=e.id,
                    domain=e.domain,
                    tags=e.tags,
                    display_name=e.fields.get("name") or e.id,
                    fuzzy_match=True,
                )
                for e, _ in suggestions
            ]
        return [
            EntryResponse(
                id=e.id,
                domain=e.domain,
                tags=e.tags,
                display_name=e.fields.get("name") or e.id,
                fuzzy_match=fuzzy,
            )
            for e in entries
        ]
    else:
        entries = adapter.list_entries()
        return [
            EntryResponse(
                id=e.id,
                domain=e.domain,
                tags=e.tags,
                display_name=e.fields.get("name") or e.id,
                fuzzy_match=False,
            )
            for e in entries
        ]


# ---------------------------------------------------------------------------
# POST /api/generate
# ---------------------------------------------------------------------------

class GenerateRequest(BaseModel):
    intent: str
    template_name: str
    recipient_id: str | None = None
    recipient_free: str | None = None

    @field_validator("intent")
    @classmethod
    def intent_not_empty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("intent must not be empty")
        return v

    @field_validator("recipient_free")
    @classmethod
    def validate_recipient(cls, v, info):
        # Both None check is done in the route handler after all fields are present
        return v


class GenerateResponse(BaseModel):
    tex_url: str
    pdf_url: str
    missing_fields: list[str]
    subject: str
    pii_entities_found: int


@app.post("/api/generate")
async def generate(request: Request, body: GenerateRequest) -> GenerateResponse:
    if body.recipient_id is None and body.recipient_free is None:
        raise HTTPException(status_code=422, detail="recipient_id or recipient_free required")

    adapter: KnowledgeAdapter = request.app.state.knowledge_adapter
    pii_gate: PIIGate = request.app.state.pii_gate
    sonnet: SonnetClient = request.app.state.sonnet_client
    renderer: TemplateRenderer = request.app.state.renderer

    # 1. Anonymize intent
    anon_result = pii_gate.anonymize(body.intent)

    # 2. Build catalog
    all_entries = adapter.list_entries()
    catalog = build_catalog(all_entries)

    # 3. Generate letter
    letter = await sonnet.generate_letter(
        intent=anon_result.anonymized_text,
        catalog=catalog,
        recipient_entry_id=body.recipient_id,
    )

    # 4. Build RenderContext
    # Sender always comes from KS entry "sender"
    try:
        sender_name = adapter.get_field("sender", "name") or ""
        sender_address = adapter.get_field("sender", "address") or ""
        sender_phone = adapter.get_field("sender", "phone")
        sender_email = adapter.get_field("sender", "email")
    except KeyError:
        sender_name = ""
        sender_address = ""
        sender_phone = None
        sender_email = None

    if body.recipient_id:
        try:
            recipient_name = adapter.get_field(body.recipient_id, "name") or body.recipient_id
            recipient_address = adapter.get_field(body.recipient_id, "address") or ""
        except KeyError:
            recipient_name = body.recipient_id
            recipient_address = ""
    else:
        # recipient_free: "Name\nStraße\nPLZ Ort"
        lines = (body.recipient_free or "").strip().splitlines()
        recipient_name = lines[0] if lines else ""
        recipient_address = "\n".join(lines[1:]) if len(lines) > 1 else ""

    context = RenderContext(
        sender_name=sender_name,
        sender_address=sender_address,
        sender_phone=sender_phone,
        sender_email=sender_email,
        recipient_name=recipient_name,
        recipient_address=recipient_address,
        subject=letter.subject,
        body=letter.body,
    )

    # 5. Output stem
    output_stem = f"{date.today().isoformat()}_{slugify(body.intent[:40])}"

    # 6. Validate template exists
    template_path = Path("templates") / f"{body.template_name}.tex.j2"
    if not template_path.exists():
        raise HTTPException(status_code=404, detail=f"Template '{body.template_name}' not found")

    # Render and compile
    _tex_str, tex_path, pdf_path = renderer.render_and_compile(
        body.template_name + ".tex.j2", context, output_stem
    )

    return GenerateResponse(
        tex_url=f"/output/{tex_path.name}",
        pdf_url=f"/output/{pdf_path.name}",
        missing_fields=letter.missing_keys,
        subject=letter.subject,
        pii_entities_found=anon_result.entity_count,
    )


# ---------------------------------------------------------------------------
# GET /api/preview-pii
# ---------------------------------------------------------------------------

@app.get("/api/preview-pii")
async def preview_pii(request: Request, text: str = Query(default="")) -> dict:
    pii_gate: PIIGate = request.app.state.pii_gate
    return {"anonymized": pii_gate.preview(text)}
