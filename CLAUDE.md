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

## Session 1 Scope

Build and test:
1. Project scaffold (repo structure, settings, .env.example)
2. `KnowledgeAdapter` — read-only access to fridolin's encrypted KS + tag filtering + fuzzy fallback
3. `catalog.py` — builds the key catalog sent to Sonnet (IDs + availability, no values)

Do not implement anything outside this scope. No FastAPI routes, no Sonnet client,
no template renderer. Those come in later sessions.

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
