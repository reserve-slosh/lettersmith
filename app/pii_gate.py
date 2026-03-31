from dataclasses import dataclass, field

from presidio_analyzer import AnalyzerEngine
from presidio_analyzer.nlp_engine import NlpEngineProvider
from presidio_anonymizer import AnonymizerEngine
from presidio_anonymizer.entities import OperatorConfig


_GERMAN_WORDS = frozenset(
    ["ich", "sie", "mein", "bitte", "mit", "für", "dass", "und", "die", "der", "das"]
)


def _detect_language(text: str) -> str:
    words = set(text.lower().split())
    return "de" if words & _GERMAN_WORDS else "en"


@dataclass
class AnonymizationResult:
    anonymized_text: str
    entity_count: int
    entity_types: list[str] = field(default_factory=list)


class PIIGate:
    def __init__(self) -> None:
        nlp_configuration = {
            "nlp_engine_name": "spacy",
            "models": [
                {"lang_code": "de", "model_name": "de_core_news_lg"},
                {"lang_code": "en", "model_name": "en_core_web_lg"},
            ],
        }
        provider = NlpEngineProvider(nlp_configuration=nlp_configuration)
        nlp_engine = provider.create_engine()
        self._analyzer = AnalyzerEngine(
            nlp_engine=nlp_engine, supported_languages=["de", "en"]
        )
        self._anonymizer = AnonymizerEngine()

    def anonymize(self, text: str) -> AnonymizationResult:
        if not text:
            return AnonymizationResult("", 0, [])

        lang = _detect_language(text)
        results = self._analyzer.analyze(text=text, language=lang)

        if not results:
            return AnonymizationResult(text, 0, [])

        # Build per-type counters for placeholder numbering
        counters: dict[str, int] = {}
        operators: dict[str, OperatorConfig] = {}

        # Collect unique entity types for the result
        entity_types_seen: list[str] = []
        for r in results:
            et = r.entity_type
            if et not in counters:
                counters[et] = 0
                entity_types_seen.append(et)

        # Use a simple replace operator with a fixed placeholder per entity type.
        # Presidio's built-in "replace" operator accepts a `new_value`.
        # We number each occurrence by running anonymize once per type — simpler:
        # just use "<TYPE>" as the placeholder (Presidio deduplicates automatically).
        for et in counters:
            operators[et] = OperatorConfig("replace", {"new_value": f"<{et}>"})

        anonymized = self._anonymizer.anonymize(
            text=text,
            analyzer_results=results,
            operators=operators,
        )

        return AnonymizationResult(
            anonymized_text=anonymized.text,
            entity_count=len(results),
            entity_types=entity_types_seen,
        )

    def preview(self, text: str) -> str:
        return self.anonymize(text).anonymized_text
