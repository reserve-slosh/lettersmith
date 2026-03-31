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
pytest tests/ -v                                     # all tests
pytest tests/ -m "not slow and not integration"      # fast only
pytest tests/ -v --cov=app --cov-report=term-missing
```

## Adding templates

Drop a `*.tex.j2` file into `templates/`. Use `<< variable >>` for Jinja2 variables.
Available variables: see `app/template_renderer.py` → `RenderContext`.

## Knowledge Store

lettersmith reads fridolin's Knowledge Store read-only.
To add/update contacts, use fridolin's Telegram bot interface.
The `sender` entry (id: "sender") is used as the letter sender — keep it up to date.
