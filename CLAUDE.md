# CLAUDE.md — lettersmith

This file provides guidance to Claude Code when working on the `lettersmith` project.
Read this file completely before writing any code.

---

## Project Overview

A self-hosted web service running on an HP T630 homeserver (Ubuntu 24.04, Docker).
Users open a local web page (Tailscale access only), describe what they want in a letter,
select a recipient, and receive a compiled DIN 5008 PDF + .tex source.

Sonnet generates the letter body using Tool Use — it sees which Knowledge Store fields
are available (never their values) and requests what it needs. Values are resolved
locally and injected after the API call. KS values never leave the server.

Related project: `fridolin` (Telegram bot assistant on the same server).
lettersmith shares fridolin's encrypted Knowledge Store — read-only.

Full design rationale is in `docs/design.md`. Read it before making architecture decisions.

---

## Session 5 Scope
 
1. `Dockerfile`
2. `docker-compose.yml`
3. `tests/test_integration.py` — end-to-end with real components (no real API calls)
4. `README.md` — setup instructions
5. Final tag: `v0.1.0`
 
---

## Non-Negotiable Rules

### Security
- `ENCRYPTION_KEY` is shared with fridolin — never generate a new one, never hardcode it.
- All secrets come from `.env` / environment variables only.
- `.env` is never committed. `.env.example` with placeholder values is committed.
- `KnowledgeAdapter` is always read-only. It must never write to KS files under any circumstance.

### PII
- KS values never leave the server and never reach any external API.
  The catalog sent to Sonnet contains `"[vorhanden]"` or `null` — never actual values.
  This is enforced in `catalog.py`, not left to the caller.

### Code style
- Python 3.11+, PEP 8, type hints everywhere, no bare `except:`.
- Pydantic v2 for settings and data models.
- Explicit exception handling on all filesystem and crypto operations.
- No sync blocking calls in async contexts (tectonic subprocess comes later — not in scope now).

---

## Architecture (full, for context)

```
Browser (Tailscale)
        │
        ▼
FastAPI + HTML/JS                          ← Session 4
        │
        ├── KnowledgeAdapter               ← Session 1 (this session)
        │       ├── Tag filter (exact)
        │       └── rapidfuzz fallback
        │
        ├── catalog.py                     ← Session 1 (this session)
        │       └── {id.field → [vorhanden] | null}
        │
        ├── PII Gate (Presidio)            ← Session 3
        │
        ├── Sonnet Tool Use                ← Session 3
        │       ├── sees: Entry IDs + tags + field availability
        │       ├── tool: get_fields(keys) → resolved locally
        │       └── output: body text + field dict
        │
        ├── TemplateRenderer (Jinja2)      ← Session 2
        │
        └── tectonic Compiler              ← Session 2
```

---

## Repository Structure

Create exactly this structure. Do not add extra files.

```
lettersmith/
├── CLAUDE.md
├── docker-compose.yml          ← stub only in Session 1
├── Dockerfile                  ← stub only in Session 1
├── .env.example
├── docs/
│   └── design.md               ← copy of the design decisions (see below)
├── app/
│   ├── main.py                 ← stub only: FastAPI app with no routes yet
│   ├── knowledge_adapter.py    ← implement fully
│   ├── catalog.py              ← implement fully
│   └── config.py               ← implement fully
├── templates/                  ← empty dir, .gitkeep
├── static/                     ← empty dir, .gitkeep
├── output/                     ← gitignored
└── tests/
    ├── conftest.py
    ├── test_knowledge_adapter.py
    └── test_catalog.py
```

---

## Settings (`app/config.py`)

Use Pydantic `BaseSettings`. Load from environment / `.env` file.

```python
class Settings(BaseSettings):
    # Shared with fridolin
    encryption_key: str          # Fernet key (base64)
    knowledge_store_path: Path   # path to fridolin's knowledge_store/ dir

    # Anthropic (not used in Session 1, but declare now)
    anthropic_api_key: str = ""

    # App
    output_dir: Path = Path("/output")
    host: str = "0.0.0.0"
    port: int = 8080

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
```

Instantiate once: `settings = Settings()` at module level. Import from here everywhere.

---

## `.env.example`

```bash
# Shared with fridolin — use the same key, never generate a new one
ENCRYPTION_KEY=your-fernet-key-here

# Path to fridolin's knowledge_store directory (bind-mounted in Docker)
KNOWLEDGE_STORE_PATH=/knowledge_store

# Anthropic (needed from Session 3 onwards)
ANTHROPIC_API_KEY=sk-ant-...

# App
OUTPUT_DIR=/output
PORT=8080
```

---

## KnowledgeAdapter (`app/knowledge_adapter.py`)

### Responsibilities
- Read and decrypt fridolin's encrypted JSON files (Fernet, same schema)
- Filter entries by tags
- Fuzzy fallback when no exact tag match
- Field access by `entry_id.field_name`

### Fridolin's Knowledge Store schema (for reference)

Fridolin stores entries in two schemas. Both are encrypted JSON with this outer structure:

```json
{"entries": [ { ...entry fields... } ]}
```

**ContactEntry fields:** `id`, `name`, `phone`, `email`, `address`, `notes`, `last_updated`
**MedicalEntry fields:** `id`, `name`, `specialty`, `phone`, `email`, `address`,
  `booking_url`, `notes`, `last_updated`

Files are named by domain: `contacts.json`, `doctors.json`, `dentists.json`, etc.

### Class interface

```python
@dataclass
class KSEntry:
    id: str
    domain: str          # filename stem, e.g. "doctors"
    tags: list[str]      # from entry's "tags" field, may be empty
    fields: dict[str, str | None]  # all fields except "id", "last_updated"


class KnowledgeAdapter:
    def __init__(self, store_path: Path, encryption_key: str) -> None: ...

    def list_entries(self, tags: list[str] | None = None) -> list[KSEntry]:
        """
        Return all entries. If tags provided, filter to entries where
        any of the entry's tags match any of the requested tags (exact, case-insensitive).
        If no exact match found and tags were provided, fall back to fuzzy matching.
        """

    def suggest_entries(self, query: str, limit: int = 3) -> list[tuple[KSEntry, int]]:
        """
        Fuzzy match query against entry IDs and tags.
        Returns (entry, score) tuples, score 0–100, sorted descending.
        Only returns entries with score >= 85.
        Uses rapidfuzz.process.extract on a combined string: f"{entry.id} {' '.join(entry.tags)}"
        """

    def get_field(self, entry_id: str, field_name: str) -> str | None:
        """
        Look up a single field value by entry ID and field name.
        Returns None if entry not found or field is null/missing.
        Raises KeyError if entry_id is completely unknown.
        """

    def _load_all(self) -> list[KSEntry]:
        """Load and decrypt all .json files in store_path. Cache result."""
```

### Tag handling note

Fridolin's existing KS entries may not have a `tags` field (it was added in this project).
Handle missing `tags` gracefully: treat as empty list `[]`. Do not crash on old entries.

### Fuzzy matching

Use `rapidfuzz`. Threshold: **85**. Match against `f"{entry.id} {' '.join(entry.tags)}"`.

```python
from rapidfuzz import process, fuzz
```

---

## Catalog (`app/catalog.py`)

### Responsibility

Build the key catalog that will be sent to Sonnet: entry IDs + tags + which fields
are available. **Values are never included.** This is a hard invariant.

### Output format

```python
@dataclass
class CatalogEntry:
    entry_id: str
    domain: str
    tags: list[str]
    available_fields: list[str]    # fields where value is not None
    missing_fields: list[str]      # fields where value is None


def build_catalog(entries: list[KSEntry]) -> list[CatalogEntry]: ...


def format_for_prompt(catalog: list[CatalogEntry]) -> str:
    """
    Format catalog as a readable string for the Sonnet system prompt.
    Example output:

      telekom_mobil (contacts) [tags: telekom, mobilfunk, verträge]
        available: name, phone, kundennummer
        missing:   email, vertragsnummer

      sender (contacts) [tags: sender]
        available: name, address, phone, email
        missing:   —

    Keys to request follow the pattern: <entry_id>.<field_name>
    Example: telekom_mobil.kundennummer, sender.name
    """
```

### Invariant test

`test_catalog.py` must include a test that verifies no actual field value appears
anywhere in the output of `format_for_prompt()`. Build this test before the implementation.

---

## Test Requirements

### General
- All tests use pytest + pytest-asyncio.
- No real filesystem writes — use `tmp_path` fixture for any file operations.
- No real Anthropic API calls — not needed in Session 1.
- Run with: `pytest tests/ -v --cov=app --cov-report=term-missing`
- All tests must pass before session is considered done.

### `tests/conftest.py`

Provide a `ks_fixture` fixture that creates a temporary knowledge store directory
with two encrypted JSON files:

**contacts.json** (3 entries):
```python
[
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
```

**doctors.json** (1 entry):
```python
[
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
```

Encrypt both files with Fernet before writing. Expose `adapter` and `encryption_key`
as separate fixtures so tests can construct adapters independently.

### `tests/test_knowledge_adapter.py`

```python
# Exact tag filter
- list_entries(tags=["telekom"]) → returns only telekom_mobil
- list_entries(tags=["arzt"]) → returns only zahnarzt_koeln
- list_entries(tags=["sender", "vermieter"]) → returns sender + vermieter
- list_entries(tags=None) → returns all 4 entries
- list_entries(tags=["nichtexistent"]) → triggers fuzzy fallback, returns [] if no match ≥85

# Fuzzy fallback
- list_entries(tags=["telekm"]) → fuzzy match → returns telekom_mobil (typo tolerance)
- list_entries(tags=["t-mobile"]) → score likely below 85 → returns []
- suggest_entries("zahnarzt") → returns zahnarzt_koeln with score ≥85
- suggest_entries("xyz_unknown") → returns []

# Field access
- get_field("telekom_mobil", "phone") → "0800-3301000"
- get_field("telekom_mobil", "email") → None  (field is null)
- get_field("zahnarzt_koeln", "booking_url") → None
- get_field("sender", "name") → "Flemming Muster"
- get_field("unknown_id", "name") → raises KeyError

# Missing tags field (backward compat)
- entry without "tags" key → treated as tags=[], does not crash
- list_entries(tags=["something"]) with untagged entries → untagged entries excluded from exact filter

# Read-only guarantee
- KnowledgeAdapter has no method that writes to any file
  (verify by inspecting public methods — none should accept data to persist)
```

### `tests/test_catalog.py`

```python
# build_catalog
- All 4 fixture entries → 4 CatalogEntry objects
- telekom_mobil: email in missing_fields, phone in available_fields
- zahnarzt_koeln: booking_url in missing_fields
- entry_id, domain, tags preserved correctly

# format_for_prompt
- Output contains "telekom_mobil"
- Output contains "zahnarzt_koeln"
- Output contains "available:" and "missing:" sections
- INVARIANT: output does not contain any actual field value from the fixture
  (check against: "Flemming Muster", "0800-3301000", "praxis@dr-mueller.de", etc.)
- Empty catalog → returns empty string or clear "no entries" message, does not crash

# key format hint
- format_for_prompt output contains the string "entry_id.field_name" or similar
  instruction so Sonnet knows the key format
```

---

## Commit Plan for Session 1

```
Initial commit:  "chore: project scaffold, settings, .env.example"
After adapter:   "feat: knowledge adapter (read-only KS access + fuzzy tag filter)"
After catalog:   "feat: catalog builder (key availability for Sonnet, no values)"
After tests:     "test: knowledge adapter + catalog, all passing"
Final:           "chore: session 1 complete — X tests passing"
```

Commit after each step. Do not bundle everything into one commit.

---

## What NOT to Do in This Session

- Do not implement FastAPI routes
- Do not implement the Sonnet client or any Anthropic API calls
- Do not implement the template renderer or tectonic
- Do not implement Presidio / PII gate
- Do not modify fridolin's knowledge store files in any way
- Do not add dependencies beyond: `fastapi`, `pydantic-settings`, `cryptography`,
  `rapidfuzz`, `pytest`, `pytest-cov`, `pytest-asyncio`

---

## docs/design.md Content

Create this file with the following content so future sessions have context:

```markdown
# lettersmith — Design Decisions

## What it does
Local web service: user describes a letter → Sonnet generates body + selects fields
from Knowledge Store → Jinja2 fills DIN 5008 LaTeX template → tectonic compiles PDF.

## Key architectural decisions

### Shared Knowledge Store (read-only)
Shares fridolin's encrypted KS. Same ENCRYPTION_KEY. lettersmith never writes.
Rationale: single source of truth for contacts, doctors, etc. Adding a contact
in fridolin immediately available here.

### KS values never reach the API
Sonnet sees only entry IDs, tags, and field availability ([vorhanden]/null).
Values are resolved locally after the tool call and injected into the template.
No PII ever leaves the server via the Anthropic API channel.

### Tag filter + fuzzy fallback
Exact tag match first. rapidfuzz (threshold 85) as fallback.
If still no match → UI shows top-3 candidates for user to pick.
Rationale: keeps Sonnet out of the fuzzy-matching logic.

### Sonnet Tool Use for field selection
Sonnet receives the catalog (IDs + availability) and the user's intent.
It calls get_fields(keys) to request what it needs, then generates the letter body.
Graceful degradation: null fields → Sonnet writes around them naturally.

### Jinja2 with << >> delimiters
Avoids conflict with LaTeX {{ }} syntax.

### tectonic over TeX Live
Self-contained binary, small Docker image, no package manager.

## Tag conventions
- "sender" tag: reserved for the user's own address entry (id must be "sender")
- Domain naming: <provider>_<category> e.g. telekom_mobil, zahnarzt_koeln
- Tags are lowercase, no spaces, umlauts allowed
```

## DIN 5008 Template (`templates/din5008_formal.tex.j2`)
 
Use the `scrlttr2` document class — the standard for DIN 5008 in LaTeX.
Jinja2 delimiters: `<<` / `>>` for variables, `<%` / `%>` for blocks.
This avoids all conflicts with LaTeX `{}` and `%` syntax.
 
Required Jinja2 variables (all strings, may be None — handle gracefully):
 
```
sender.name          Absender vollständiger Name
sender.address       Straße, PLZ Ort (may contain newlines → use \\ in LaTeX)
sender.phone         optional
sender.email         optional
 
recipient.name       Empfänger Name / Firma
recipient.address    Straße, PLZ Ort
 
date                 Datum als String, e.g. "31. März 2026"
                     Default: today if not provided
 
subject              Betreffzeile
 
body                 Fließtext des Briefes (may contain \n — convert to \\ \n in LaTeX)
 
closing              Grußformel, e.g. "Mit freundlichen Grüßen"
                     Default: "Mit freundlichen Grüßen"
```
 
Null/None handling in template:
- `sender.phone` and `sender.email` → only render the line if value is not None
- `date` → default to today's date (formatted German-style) if not provided
- `closing` → default to "Mit freundlichen Grüßen" if not provided
 
The template must produce valid LaTeX that compiles without errors when all required
fields are present.
 
---
 
## TemplateRenderer (`app/template_renderer.py`)
 
```python
from dataclasses import dataclass
from pathlib import Path
 
@dataclass
class RenderContext:
    # Sender (from Knowledge Store — injected locally, never from API)
    sender_name: str
    sender_address: str
    sender_phone: str | None
    sender_email: str | None
 
    # Recipient
    recipient_name: str
    recipient_address: str
 
    # Letter content (from Sonnet)
    subject: str
    body: str
 
    # Optional
    date: str | None = None        # defaults to today if None
    closing: str | None = None     # defaults to "Mit freundlichen Grüßen"
 
 
class TemplateRenderer:
    def __init__(self, templates_dir: Path, output_dir: Path) -> None: ...
 
    def render(self, template_name: str, context: RenderContext) -> str:
        """
        Load template_name from templates_dir, render with Jinja2.
        Returns the rendered .tex string.
        Raises FileNotFoundError if template does not exist.
        Raises jinja2.TemplateError on render failure.
        """
 
    def compile(self, tex_source: str, output_stem: str) -> tuple[Path, Path]:
        """
        Write tex_source to output_dir/<output_stem>.tex
        Run tectonic on it.
        Returns (tex_path, pdf_path).
        Raises CompilationError if tectonic exits non-zero or times out.
        Timeout: 30 seconds.
        output_stem naming: YYYY-MM-DD_<slug> (caller provides this)
        """
 
    def render_and_compile(
        self, template_name: str, context: RenderContext, output_stem: str
    ) -> tuple[str, Path, Path]:
        """
        Convenience: render → compile → return (tex_source, tex_path, pdf_path).
        """
 
 
class CompilationError(Exception):
    """Raised when tectonic exits non-zero or times out."""
    def __init__(self, message: str, stderr: str = "") -> None: ...
```
 
### Jinja2 configuration
 
```python
import jinja2
 
env = jinja2.Environment(
    loader=jinja2.FileSystemLoader(str(templates_dir)),
    variable_start_string="<<",
    variable_end_string=">>",
    block_start_string="<%",
    block_end_string="%>",
    comment_start_string="<#",
    comment_end_string="#>",
    autoescape=False,   # LaTeX — never HTML-escape
    undefined=jinja2.StrictUndefined,  # fail loudly on missing variables
)
```
 
### tectonic invocation
 
```python
import subprocess
 
result = subprocess.run(
    ["tectonic", "-X", "compile", str(tex_path), "--outdir", str(output_dir)],
    capture_output=True,
    text=True,
    timeout=30,
)
if result.returncode != 0:
    raise CompilationError(f"tectonic failed", stderr=result.stderr)
```
 
tectonic is assumed to be on PATH. In Docker it will be installed in the Dockerfile.
In tests, tectonic is mocked — do not require a real tectonic binary for tests to pass.
 
---
 
## Test Requirements (`tests/test_template_renderer.py`)
 
### Setup
- Use `tmp_path` for both templates_dir and output_dir.
- Copy `templates/din5008_formal.tex.j2` into tmp templates_dir in the fixture.
- Mock `subprocess.run` to simulate tectonic — do not require real binary.
- Provide a `full_context` fixture with all fields populated.
- Provide a `minimal_context` fixture with only required fields (phone/email None, date None).
 
### Test cases
 
```python
# Rendering
- render() with full_context → output contains sender_name
- render() with full_context → output contains recipient_name
- render() with full_context → output contains subject
- render() with full_context → output contains body
- render() with minimal_context (phone=None) → phone line not in output
- render() with minimal_context (email=None) → email line not in output
- render() with date=None → output contains today's year (at minimum)
- render() with closing=None → output contains "Mit freundlichen Grüßen"
- render() with nonexistent template → raises FileNotFoundError
- render() body containing newlines → output is valid (no crash)
 
# Compilation (tectonic mocked)
- compile() calls subprocess.run with "tectonic" in args
- compile() passes --outdir correctly
- compile() returns (tex_path, pdf_path) with correct stems
- compile() with returncode != 0 → raises CompilationError
- compile() with CompilationError → stderr is preserved in exception
- compile() with timeout → raises CompilationError (mock subprocess.TimeoutExpired)
- tex file written to output_dir before subprocess.run is called
 
# render_and_compile
- returns (tex_str, tex_path, pdf_path)
- tex_str matches what render() would return
 
# Output naming
- output_stem "2026-03-31_kuendigung_telekom" → tex file named accordingly
- output files land in output_dir, not in templates_dir
```
 
### Important: do NOT test LaTeX validity
Do not try to parse or validate the LaTeX output syntactically. Test only:
- presence of expected strings
- absence of strings that should be omitted (e.g. phone line when phone=None)
- correct file paths returned
- correct exception types raised
 
---
 
## PII Gate (`app/pii_gate.py`)
 
Thin wrapper around Presidio. Identical in purpose to fridolin's `anonymizer.py`,
but scoped to lettersmith's use case: sanitize the user's free-text intent before
it reaches the Anthropic API.
 
### What gets anonymized
- User's free-text intent field (the "what do I want in this letter" textarea)
- Nothing else — KS values never reach the API at all (they are injected locally)
 
### Interface
 
```python
from dataclasses import dataclass
 
@dataclass
class AnonymizationResult:
    anonymized_text: str
    entity_count: int          # how many entities were replaced
    entity_types: list[str]    # e.g. ["PERSON", "PHONE_NUMBER"]
 
 
class PIIGate:
    def __init__(self) -> None:
        # Load presidio-analyzer + presidio-anonymizer
        # Load spacy models: de_core_news_lg + en_core_web_lg
        # Supported languages: ["de", "en"]
        ...
 
    def anonymize(self, text: str) -> AnonymizationResult:
        """
        Detect language (use langdetect or simple heuristic).
        Run presidio-analyzer for detected language.
        Replace entities with typed placeholders: <PERSON_1>, <PHONE_NUMBER_1>, etc.
        Returns AnonymizationResult.
        Empty string input → returns AnonymizationResult("", 0, [])
        """
 
    def preview(self, text: str) -> str:
        """
        Returns the anonymized text as a human-readable string.
        Convenience wrapper around anonymize() for the /preview endpoint (Session 4).
        """
```
 
### Language detection
 
Use a simple heuristic first (cheap, no extra dependency):
- If text contains common German words ("ich", "Sie", "mein", "bitte", "mit", "für",
  "dass", "und", "die", "der", "das") → "de"
- Otherwise → "en"
 
Do NOT add `langdetect` as a dependency — the heuristic is sufficient for this use case.
 
### Presidio configuration
 
```python
from presidio_analyzer import AnalyzerEngine
from presidio_analyzer.nlp_engine import NlpEngineProvider
from presidio_anonymizer import AnonymizerEngine
 
# Support both German and English
nlp_configuration = {
    "nlp_engine_name": "spacy",
    "models": [
        {"lang_code": "de", "model_name": "de_core_news_lg"},
        {"lang_code": "en", "model_name": "en_core_web_lg"},
    ],
}
provider = NlpEngineProvider(nlp_configuration=nlp_configuration)
nlp_engine = provider.create_engine()
analyzer = AnalyzerEngine(nlp_engine=nlp_engine, supported_languages=["de", "en"])
anonymizer = AnonymizerEngine()
```
 
### PII Gate invariant (critical)
The same invariant as in fridolin: if a text contains known PII, the anonymized output
must not contain the original PII values. This must be tested explicitly.
 
---
 
## Sonnet Client (`app/sonnet_client.py`)
 
This is the core of lettersmith. Sonnet receives the user's intent + the key catalog,
selects which fields it needs via Tool Use, receives the resolved values, then generates
the letter body and subject line.
 
### Data flow
 
```
1. Caller provides: intent (anonymized), catalog (CatalogEntry list)
2. SonnetClient builds system prompt with catalog (format_for_prompt)
3. First API call → Sonnet returns tool_use block: get_fields(keys=[...])
4. SonnetClient resolves keys locally via KnowledgeAdapter.get_field()
5. Second API call → tool_result → Sonnet generates LetterContent
6. Return LetterContent to caller
```
 
### Tool definition
 
```python
GET_FIELDS_TOOL = {
    "name": "get_knowledge_fields",
    "description": (
        "Request specific field values from the Knowledge Store. "
        "Use entry_id.field_name format. Only request fields listed as available. "
        "You will receive the actual values for available fields and null for missing ones."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "keys": {
                "type": "array",
                "items": {"type": "string"},
                "description": "List of keys in entry_id.field_name format",
            }
        },
        "required": ["keys"],
    },
}
```
 
### Output schema
 
```python
@dataclass
class LetterContent:
    subject: str                   # Betreffzeile
    body: str                      # Fließtext, ready for template injection
    requested_keys: list[str]      # keys Sonnet requested via tool call
    missing_keys: list[str]        # keys that resolved to None
    recipient_id: str | None       # entry_id Sonnet chose for recipient, if any
```
 
### Interface
 
```python
class SonnetClient:
    def __init__(
        self,
        anthropic_client,          # injected — anthropic.AsyncAnthropic or mock
        knowledge_adapter: KnowledgeAdapter,
    ) -> None: ...
 
    async def generate_letter(
        self,
        intent: str,               # already anonymized by PIIGate
        catalog: list[CatalogEntry],
        recipient_entry_id: str | None = None,  # pre-selected recipient, or None
    ) -> LetterContent:
        """
        Full Tool Use loop:
        1. Build messages + system prompt
        2. First call → extract tool_use block
        3. Resolve keys via knowledge_adapter
        4. Second call with tool_result → extract LetterContent
        """
```
 
### System prompt (implement exactly)
 
```python
SYSTEM_PROMPT = """Du bist ein präziser Briefassistent. Du schreibst formelle deutsche Briefe
nach DIN 5008.
 
Verfügbare Knowledge Store Einträge:
{catalog_str}
 
Schlüssel-Format: entry_id.field_name
Beispiel: sender.name, telekom_mobil.kundennummer
 
Vorgehen:
1. Rufe get_knowledge_fields auf mit den Schlüsseln, die du für den Brief benötigst.
2. Schreibe nach Erhalt der Feldwerte den Brief.
 
Für fehlende Felder (null): Formuliere den Brief so, dass das Fehlen der Information
natürlich wirkt. Beispiel: "Die Vertragsnummer liegt mir derzeit nicht vor."
 
Antworte nach dem Tool Call ausschließlich im folgenden JSON-Format (kein Markdown, kein
Fließtext darum herum):
{{
  "subject": "Betreffzeile",
  "body": "Vollständiger Brieftext",
  "recipient_entry_id": "entry_id des Empfängers oder null"
}}"""
```
 
### Model
Use `claude-sonnet-4-6`. Inject the client — never hardcode.
 
### Tool Use loop implementation note
 
The Anthropic SDK's response when Sonnet calls a tool has `stop_reason == "tool_use"`.
Extract the tool_use block from `response.content`, resolve the keys, then send a
follow-up message with `role: "user"` containing the `tool_result`.
 
Handle edge cases:
- Sonnet requests a key that doesn't exist in any entry → resolve to None, include in missing_keys
- Sonnet skips the tool call entirely (stop_reason != "tool_use") → raise `ToolCallError`
- Second response is not valid JSON → raise `LetterGenerationError`
- Any `anthropic.APIError` → re-raise as `LetterGenerationError`
 
```python
class ToolCallError(Exception):
    """Raised when Sonnet does not make the expected tool call."""
 
class LetterGenerationError(Exception):
    """Raised when letter generation fails (bad JSON, API error, etc.)."""
```
 
---
 
## Test Requirements
 
### `tests/test_pii_gate.py`
 
Load the real spaCy models — these tests run against actual Presidio.
Mark the class with `@pytest.mark.slow` so they can be skipped in fast runs.
 
```python
# German PII
- "Mein Name ist Hans Müller, Telefon 0221-123456" → PERSON + PHONE replaced
- German IBAN "DE89370400440532013000" → replaced
- German address "Musterstraße 12, 50667 Köln" → replaced (partial ok — Presidio isn't perfect)
- Email "hans@example.de" in German text → replaced
 
# English PII
- "My name is John Smith, call me at +44 20 7946 0958" → PERSON + PHONE replaced
 
# Edge cases
- Empty string → AnonymizationResult("", 0, [])
- Text with no PII → anonymized_text == original, entity_count == 0
- entity_types list contains detected entity type names
 
# PII Gate invariant
- Text "Mein Name ist Hans Müller" → anonymized output does not contain "Hans Müller"
- Text "Email: test@example.com" → anonymized output does not contain "test@example.com"
 
# Language detection
- German text → detected as "de"
- English text → detected as "en"
```
 
### `tests/test_sonnet_client.py`
 
Mock the Anthropic client entirely — no real API calls.
Use `unittest.mock.AsyncMock` or build a minimal fake response factory.
 
```python
# Full happy path
- generate_letter() with mocked two-call tool use loop → returns LetterContent
- requested_keys populated from Sonnet's tool call
- missing_keys populated for keys that resolved to None in KnowledgeAdapter
- subject and body extracted from final JSON response
 
# Tool call resolution
- Sonnet requests "sender.name" → KnowledgeAdapter.get_field("sender", "name") called
- Sonnet requests "telekom_mobil.email" (null in fixture) → resolves to None, in missing_keys
- Sonnet requests unknown key "xyz.abc" → resolves to None, in missing_keys
 
# Error handling
- Sonnet skips tool call (stop_reason="end_turn") → raises ToolCallError
- Final response is not valid JSON → raises LetterGenerationError
- anthropic.APIError → raises LetterGenerationError
- Empty catalog → still makes the API call (Sonnet handles empty catalog)
 
# recipient_entry_id
- If Sonnet returns "recipient_entry_id": "telekom_mobil" → set in LetterContent
- If Sonnet returns "recipient_entry_id": null → LetterContent.recipient_id is None
```
 
**Mock response factory** — implement in conftest.py:
 
```python
def make_tool_use_response(keys: list[str]):
    """Returns a mock Anthropic response with stop_reason=tool_use."""
    ...
 
def make_final_response(subject: str, body: str, recipient_id: str | None = None):
    """Returns a mock Anthropic response with JSON letter content."""
    ...
```
 
---
 
## New dependencies
 
```
presidio-analyzer
presidio-anonymizer
spacy
# spaCy models (download in Dockerfile later, install now for tests):
# python -m spacy download de_core_news_lg
# python -m spacy download en_core_web_lg
anthropic
```
 
Run in venv:
```bash
pip install presidio-analyzer presidio-anonymizer spacy anthropic
python -m spacy download de_core_news_lg
python -m spacy download en_core_web_lg
```
 
---
 
## Commit Plan for Session 3
 
```
"feat: pii gate (presidio de/en, language heuristic)"
"test: pii gate — german/english PII, invariant"
"feat: sonnet client (tool use loop, letter generation)"
"test: sonnet client — mocked api, tool resolution, error cases"
"chore: session 3 complete — X tests passing"
```
 
---
 
## What NOT to Do in Session 3
 
- Do not wire PIIGate or SonnetClient into any route or handler yet
- Do not add FastAPI routes
- Do not touch KnowledgeAdapter or TemplateRenderer
- Do not make real Anthropic API calls in tests
 
 ---
 
## FastAPI App (`app/main.py`)
 
### Lifespan: initialise all components once at startup
 
```python
from contextlib import asynccontextmanager
from fastapi import FastAPI
 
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
```
 
### Routes
 
#### `GET /`
Returns `static/index.html`.
 
#### `GET /api/templates`
Lists available templates. Scan `templates/` for `*.tex.j2`, strip suffix.
 
Response: `["din5008_formal"]`
 
#### `GET /api/entries`
Returns KS entries for the recipient dropdown.
Query param: `tags` (optional, comma-separated).
 
Response:
```json
[
  {
    "id": "telekom_mobil",
    "domain": "contacts",
    "tags": ["telekom", "mobilfunk"],
    "display_name": "Telekom Mobilfunk",
    "fuzzy_match": false
  }
]
```
 
`display_name` = `entry.fields.get("name") or entry.id`
 
If tags provided but no exact match: run `suggest_entries` and return results with `"fuzzy_match": true`.
 
#### `POST /api/generate`
Main generation endpoint.
 
Request:
```python
class GenerateRequest(BaseModel):
    intent: str                        # min_length=1
    template_name: str
    recipient_id: str | None = None
    recipient_free: str | None = None  # "Name\nStraße\nPLZ Ort"
```
 
Validation: both recipient fields None → 422.
 
Pipeline:
1. Anonymize intent via PIIGate
2. Build catalog (all entries)
3. SonnetClient.generate_letter(anonymized_intent, catalog, recipient_id)
4. Build RenderContext (sender from KS entry "sender", recipient from KS or freetext)
5. output_stem = `f"{date.today().isoformat()}_{slugify(intent[:40])}"`
6. TemplateRenderer.render_and_compile(template_name, context, output_stem)
 
Response:
```python
class GenerateResponse(BaseModel):
    tex_url: str
    pdf_url: str
    missing_fields: list[str]
    subject: str
    pii_entities_found: int
```
 
#### `GET /api/preview-pii`
Query param: `text`. Returns `{"anonymized": "..."}`.
 
### Slugify helper (no extra dependency)
 
```python
import re, unicodedata
 
def slugify(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    text = text.encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^\w\s-]", "", text).strip().lower()
    text = re.sub(r"[\s_-]+", "_", text)
    return text[:60]
```
 
### Error handling
 
```python
@app.exception_handler(LetterGenerationError)
async def letter_error_handler(request, exc):
    return JSONResponse(status_code=500, content={"error": str(exc)})
 
@app.exception_handler(CompilationError)
async def compile_error_handler(request, exc):
    return JSONResponse(status_code=500, content={"error": "LaTeX compilation failed", "detail": exc.stderr})
```
 
---
 
## Web UI (`static/index.html`)
 
Single HTML file, vanilla JS, no framework, no build step.
Functional and clean — personal tool, not a product.
 
Layout:
```
Template     [din5008_formal ▼]
 
Empfänger
○ Aus Kontakten   ○ Freitext
[dropdown or name+address fields]
 
Was soll der Brief sagen?
[textarea]
 
[PII-Vorschau]  [Brief generieren]
 
──────────────────────────────────
Betreff: ...
Fehlende Felder: ... (yellow, if any)
[.tex herunterladen]  [.pdf öffnen]
```
 
Behaviour:
- On load: fetch `/api/templates` + `/api/entries` → populate dropdowns
- PII-Vorschau: GET `/api/preview-pii?text=...` → show inline
- Generieren: POST `/api/generate` → show subject + download links
- Disable button + show spinner while in flight
- Inline errors, never `alert()`
 
---
 
## Test Requirements (`tests/test_routes.py`)
 
Use FastAPI `TestClient`. Patch lifespan components via `unittest.mock.patch`
or set `app.state` directly in fixtures before `with TestClient(app) as client`.
 
```python
# GET /api/templates
- 200, list contains "din5008_formal"
 
# GET /api/entries
- 200, entries have id/domain/tags/display_name
- ?tags=telekom → only matching entries
- unknown tag → empty list or fuzzy suggestions with fuzzy_match=true
 
# POST /api/generate — happy path
- 200, response has tex_url, pdf_url, subject, missing_fields, pii_entities_found
- tex_url and pdf_url start with "/output/"
 
# POST /api/generate — validation
- recipient_id=None and recipient_free=None → 422
- empty intent → 422
- nonexistent template → 422 or 404
 
# POST /api/generate — error propagation
- LetterGenerationError → 500 JSON
- CompilationError → 500 JSON with detail field
 
# GET /api/preview-pii
- PII in text → anonymized output lacks original value
- empty text → {"anonymized": ""}
 
# GET /
- 200, HTML response
```
 
---
 
## New dependencies
 
```bash
pip install "fastapi" "uvicorn[standard]" python-multipart
```
 
---
 
## Commit Plan for Session 4
 
```
"feat: fastapi routes (templates, entries, generate, preview-pii)"
"feat: web ui (single-page, vanilla js)"
"test: route tests (testclient, mocked components)"
"chore: session 4 complete — X tests passing"
```
 
---
 
## What NOT to Do in Session 4
 
- Do not implement Docker or Dockerfile
- Do not make real Anthropic API calls in tests
- Do not add CSS frameworks or JS bundlers
- Do not add authentication (Tailscale handles this)
 
 
 ## Dockerfile
 
```dockerfile
FROM python:3.11-slim
 
# tectonic binary
RUN apt-get update && apt-get install -y curl && \
    curl -L https://github.com/tectonic-typesetting/tectonic/releases/download/tectonic%400.15.0/tectonic-0.15.0-x86_64-unknown-linux-musl.tar.gz \
    | tar xz -C /usr/local/bin && \
    apt-get remove -y curl && apt-get autoclean && rm -rf /var/lib/apt/lists/*
 
WORKDIR /app
 
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
 
# spaCy models
RUN python -m spacy download de_core_news_lg && \
    python -m spacy download en_core_web_lg
 
COPY . .
 
RUN mkdir -p /output
 
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
```
 
Note: tectonic version pinned — check https://github.com/tectonic-typesetting/tectonic/releases
for the latest stable release and update if the above URL is outdated.
Use the `x86_64-unknown-linux-musl` build (static binary, works on Debian/Ubuntu slim).
 
---
 
## requirements.txt
 
Generate from the venv with `pip freeze > requirements.txt` after all sessions.
Pin all versions. Must include at minimum:
- fastapi
- uvicorn[standard]
- anthropic
- presidio-analyzer
- presidio-anonymizer
- spacy
- jinja2
- cryptography
- rapidfuzz
- python-multipart
- pydantic-settings
 
---
 
## docker-compose.yml
 
lettersmith runs as a standalone stack. It bind-mounts fridolin's knowledge_store
directory read-only.
 
```yaml
services:
  lettersmith:
    build: .
    env_file: .env
    volumes:
      - /opt/fridolin/knowledge_store:/knowledge_store:ro   # read-only KS from fridolin
      - ./output:/output
      - ./templates:/app/templates:ro
    ports:
      - "127.0.0.1:8080:8080"    # Tailscale only — never expose publicly
    restart: unless-stopped
    healthcheck:
      test: ["CMD", "curl", "-f", "http://localhost:8080/api/templates"]
      interval: 30s
      timeout: 5s
      retries: 3
```
 
Adjust `/opt/fridolin/knowledge_store` to match the actual path on the T630.
This path must be documented in README.md.
 
---
 
## Integration Test (`tests/test_integration.py`)
 
End-to-end test through the full stack — real KnowledgeAdapter, real PIIGate,
real TemplateRenderer. Mock only: Anthropic API (SonnetClient) and tectonic subprocess.
 
Purpose: verify that all components wire together correctly via the FastAPI routes,
without requiring external services.
 
```python
# Full pipeline (mocked Sonnet + mocked tectonic)
- POST /api/generate with valid request
  → PIIGate runs on intent (real Presidio)
  → KnowledgeAdapter reads fixture KS (real Fernet decrypt)
  → SonnetClient.generate_letter called with anonymized intent (mock)
  → RenderContext built correctly (sender fields from KS)
  → TemplateRenderer.render called (real Jinja2)
  → tectonic subprocess mocked → returns success
  → Response has tex_url, pdf_url, subject
 
- Sender entry ("sender") missing from KS
  → POST /api/generate still completes (sender fields are None)
  → No crash, response is valid
 
- LetterGenerationError from SonnetClient
  → 500 JSON response, not a raw exception
 
# Component wiring
- KnowledgeAdapter in app.state is the same instance used by SonnetClient
  (verify they share state / same object)
 
# PII flows through correctly
- Intent containing a German name → PIIGate strips it → SonnetClient receives
  anonymized text (assert mock was called with anonymized version, not original)
```
 
Mark with `@pytest.mark.integration`. Exclude from fast runs: `-m "not integration"`.
 
---
 
## README.md
 
```markdown
# lettersmith
 
Local web service for generating DIN 5008 letters from a personal Knowledge Store.
Runs on Docker, accessible via Tailscale.
 
## Prerequisites
 
- Docker + Docker Compose
- fridolin's knowledge_store directory (shared ENCRYPTION_KEY)
- Anthropic API key
 
## Setup
 
1. Copy `.env.example` to `.env` and fill in:
   - `ENCRYPTION_KEY` — same key as fridolin (never generate a new one)
   - `KNOWLEDGE_STORE_PATH` — set to `/knowledge_store` (mapped via Docker volume)
   - `ANTHROPIC_API_KEY`
 
2. Adjust the volume path in `docker-compose.yml`:
   ```yaml
   - /opt/fridolin/knowledge_store:/knowledge_store:ro
   ```
   Replace `/opt/fridolin/knowledge_store` with the actual path on your server.
 
3. Build and start:
   ```bash
   docker compose up -d --build
   ```
 
4. Open in browser (via Tailscale):
   ```
   http://<tailscale-ip>:8080
   ```
 
## Development
 
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m spacy download de_core_news_lg
python -m spacy download en_core_web_lg
uvicorn app.main:app --reload
```
 
## Tests
 
```bash
pytest tests/ -v                          # all tests
pytest tests/ -m "not slow and not integration"  # fast only
pytest tests/ -v --cov=app --cov-report=term-missing
```
 
## Adding templates
 
Drop a `*.tex.j2` file into `templates/`. Use `<< variable >>` for Jinja2 variables.
Available variables: see `app/template_renderer.py` → `RenderContext`.
 
## Knowledge Store
 
lettersmith reads fridolin's Knowledge Store read-only.
To add/update contacts, use fridolin's Telegram bot interface.
The `sender` entry (id: "sender") is used as the letter sender — keep it up to date.
```
 
---
 
## Commit Plan for Session 5
 
```
"feat: dockerfile + requirements.txt"
"feat: docker-compose.yml"
"test: integration tests (real components, mocked api + tectonic)"
"docs: readme with setup instructions"
"chore: session 5 complete — X tests passing"
git tag v0.1.0
```
 
---
 
## What NOT to Do in Session 5
 
- Do not make real Anthropic API calls
- Do not require tectonic to be installed locally for tests
- Do not change any app/ logic — this session is infrastructure only
  (exception: fix genuine bugs discovered by integration tests)
- Do not add new features