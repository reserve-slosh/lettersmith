from __future__ import annotations

from dataclasses import dataclass

from app.knowledge_adapter import KSEntry


@dataclass
class CatalogEntry:
    entry_id: str
    domain: str
    tags: list[str]
    available_fields: list[str]   # fields where value is not None
    missing_fields: list[str]     # fields where value is None


def build_catalog(entries: list[KSEntry]) -> list[CatalogEntry]:
    """Convert KSEntry list into CatalogEntry list (availability only, no values)."""
    result: list[CatalogEntry] = []
    for entry in entries:
        available = [k for k, v in entry.fields.items() if v is not None]
        missing = [k for k, v in entry.fields.items() if v is None]
        result.append(
            CatalogEntry(
                entry_id=entry.id,
                domain=entry.domain,
                tags=list(entry.tags),
                available_fields=available,
                missing_fields=missing,
            )
        )
    return result


def format_for_prompt(catalog: list[CatalogEntry]) -> str:
    """
    Format catalog as a readable string for the Sonnet system prompt.
    No actual field values are included — only field names and availability.

    Keys to request follow the pattern: entry_id.field_name
    Example: telekom_mobil.phone, sender.name
    """
    if not catalog:
        return ""

    lines: list[str] = [
        "Knowledge Store entries available to you.",
        "Keys to request follow the pattern: entry_id.field_name",
        "Example: telekom_mobil.phone, sender.name",
        "",
    ]

    for entry in catalog:
        tags_str = ", ".join(entry.tags) if entry.tags else "—"
        lines.append(f"  {entry.entry_id} ({entry.domain}) [tags: {tags_str}]")

        available_str = ", ".join(entry.available_fields) if entry.available_fields else "—"
        lines.append(f"    available: {available_str}")

        missing_str = ", ".join(entry.missing_fields) if entry.missing_fields else "—"
        lines.append(f"    missing:   {missing_str}")
        lines.append("")

    return "\n".join(lines)
