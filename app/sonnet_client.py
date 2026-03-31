import json
from dataclasses import dataclass, field

import anthropic

from app.catalog import CatalogEntry, format_for_prompt
from app.knowledge_adapter import KnowledgeAdapter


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


@dataclass
class LetterContent:
    subject: str
    body: str
    requested_keys: list[str] = field(default_factory=list)
    missing_keys: list[str] = field(default_factory=list)
    recipient_id: str | None = None


class ToolCallError(Exception):
    """Raised when Sonnet does not make the expected tool call."""


class LetterGenerationError(Exception):
    """Raised when letter generation fails (bad JSON, API error, etc.)."""


class SonnetClient:
    def __init__(
        self,
        anthropic_client: anthropic.AsyncAnthropic,
        knowledge_adapter: KnowledgeAdapter,
    ) -> None:
        self._client = anthropic_client
        self._adapter = knowledge_adapter

    async def generate_letter(
        self,
        intent: str,
        catalog: list[CatalogEntry],
        recipient_entry_id: str | None = None,
    ) -> LetterContent:
        catalog_str = format_for_prompt(catalog)
        system = SYSTEM_PROMPT.format(catalog_str=catalog_str)

        user_message = intent
        if recipient_entry_id:
            user_message = (
                f"{intent}\n\nBevorzugter Empfänger: {recipient_entry_id}"
            )

        messages: list[dict] = [{"role": "user", "content": user_message}]

        # --- First API call ---
        try:
            response = await self._client.messages.create(
                model="claude-sonnet-4-6",
                max_tokens=4096,
                system=system,
                tools=[GET_FIELDS_TOOL],
                messages=messages,
            )
        except anthropic.APIError as exc:
            raise LetterGenerationError(f"Anthropic API error: {exc}") from exc

        if response.stop_reason != "tool_use":
            raise ToolCallError(
                f"Expected tool_use stop_reason, got: {response.stop_reason}"
            )

        # Extract the tool_use block
        tool_use_block = next(
            (b for b in response.content if b.type == "tool_use"), None
        )
        if tool_use_block is None:
            raise ToolCallError("No tool_use block found in response")

        requested_keys: list[str] = tool_use_block.input.get("keys", [])

        # --- Resolve keys locally ---
        resolved: dict[str, str | None] = {}
        missing_keys: list[str] = []
        for key in requested_keys:
            parts = key.split(".", 1)
            if len(parts) != 2:
                resolved[key] = None
                missing_keys.append(key)
                continue
            entry_id, field_name = parts
            try:
                value = self._adapter.get_field(entry_id, field_name)
            except KeyError:
                value = None
            resolved[key] = value
            if value is None:
                missing_keys.append(key)

        # --- Second API call with tool_result ---
        messages.append({"role": "assistant", "content": response.content})
        messages.append(
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": tool_use_block.id,
                        "content": json.dumps(resolved),
                    }
                ],
            }
        )

        try:
            response2 = await self._client.messages.create(
                model="claude-sonnet-4-6",
                max_tokens=4096,
                system=system,
                tools=[GET_FIELDS_TOOL],
                messages=messages,
            )
        except anthropic.APIError as exc:
            raise LetterGenerationError(f"Anthropic API error: {exc}") from exc

        # Extract text block
        text_block = next(
            (b for b in response2.content if b.type == "text"), None
        )
        if text_block is None:
            raise LetterGenerationError("No text block in final response")

        try:
            data = json.loads(text_block.text)
        except json.JSONDecodeError as exc:
            raise LetterGenerationError(
                f"Final response is not valid JSON: {exc}"
            ) from exc

        return LetterContent(
            subject=data["subject"],
            body=data["body"],
            requested_keys=requested_keys,
            missing_keys=missing_keys,
            recipient_id=data.get("recipient_entry_id") or None,
        )
