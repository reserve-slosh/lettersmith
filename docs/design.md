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
