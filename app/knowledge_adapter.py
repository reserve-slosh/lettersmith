from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from rapidfuzz import fuzz, process

_EXCLUDED_FIELDS = {"id", "last_updated"}
_FUZZY_THRESHOLD = 85


@dataclass
class KSEntry:
    id: str
    domain: str          # filename stem, e.g. "doctors"
    tags: list[str]      # from entry's "tags" field, may be empty
    fields: dict[str, str | None]  # all fields except "id", "last_updated"


class KnowledgeAdapter:
    def __init__(self, store_path: Path, encryption_key: str) -> None:
        self._store_path = store_path
        self._fernet = Fernet(encryption_key.encode() if isinstance(encryption_key, str) else encryption_key)
        self._cache: list[KSEntry] | None = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def list_entries(self, tags: list[str] | None = None) -> list[KSEntry]:
        """
        Return all entries. If tags provided, filter to entries where
        any of the entry's tags match any of the requested tags (exact, case-insensitive).
        If no exact match found and tags were provided, fall back to fuzzy matching.
        """
        all_entries = self._load_all()

        if tags is None:
            return list(all_entries)

        normalised_tags = [t.lower() for t in tags]

        exact_matches = [
            e for e in all_entries
            if any(et.lower() in normalised_tags for et in e.tags)
        ]
        if exact_matches:
            return exact_matches

        # Fuzzy fallback: collect unique entries across all tag queries
        seen_ids: set[str] = set()
        results: list[KSEntry] = []
        for tag_query in normalised_tags:
            for entry, score in self.suggest_entries(tag_query):
                if entry.id not in seen_ids:
                    seen_ids.add(entry.id)
                    results.append(entry)
        return results

    def suggest_entries(self, query: str, limit: int = 3) -> list[tuple[KSEntry, int]]:
        """
        Fuzzy match query against entry IDs and tags.
        Returns (entry, score) tuples, score 0–100, sorted descending.
        Only returns entries with score >= 85.
        """
        all_entries = self._load_all()
        choices = {e.id: f"{e.id} {' '.join(e.tags)}" for e in all_entries}
        entry_map = {e.id: e for e in all_entries}

        raw = process.extract(
            query,
            choices,
            scorer=fuzz.partial_ratio,
            limit=limit,
        )
        results: list[tuple[KSEntry, int]] = []
        for _matched_str, score, entry_id in raw:
            if score >= _FUZZY_THRESHOLD:
                results.append((entry_map[entry_id], int(score)))

        results.sort(key=lambda x: x[1], reverse=True)
        return results

    def get_field(self, entry_id: str, field_name: str) -> str | None:
        """
        Look up a single field value by entry ID and field name.
        Returns None if entry not found or field is null/missing.
        Raises KeyError if entry_id is completely unknown.
        """
        entry_map = {e.id: e for e in self._load_all()}
        if entry_id not in entry_map:
            raise KeyError(f"Unknown entry_id: {entry_id!r}")
        return entry_map[entry_id].fields.get(field_name)

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _load_all(self) -> list[KSEntry]:
        """Load and decrypt all .json files in store_path. Cache result."""
        if self._cache is not None:
            return self._cache

        entries: list[KSEntry] = []
        try:
            json_files = list(self._store_path.glob("*.json"))
        except OSError as exc:
            raise OSError(f"Cannot list knowledge store at {self._store_path}: {exc}") from exc

        for file_path in sorted(json_files):
            domain = file_path.stem
            try:
                raw_bytes = file_path.read_bytes()
            except OSError as exc:
                raise OSError(f"Cannot read {file_path}: {exc}") from exc

            try:
                decrypted = self._fernet.decrypt(raw_bytes)
            except InvalidToken as exc:
                raise ValueError(
                    f"Decryption failed for {file_path} — wrong key or corrupted file"
                ) from exc

            try:
                data = json.loads(decrypted)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSON in {file_path} after decryption") from exc

            raw_entries = data.get("entries", [])
            for raw in raw_entries:
                entry_id = raw.get("id", "")
                tags: list[str] = raw.get("tags", []) or []
                fields: dict[str, str | None] = {
                    k: v
                    for k, v in raw.items()
                    if k not in _EXCLUDED_FIELDS
                }
                # Remove tags from fields — it's metadata, not a content field
                fields.pop("tags", None)
                entries.append(KSEntry(id=entry_id, domain=domain, tags=tags, fields=fields))

        self._cache = entries
        return self._cache
