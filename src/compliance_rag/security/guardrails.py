"""Guardrails déterministes : détection PII légère + CitationVerifier strict.

- PII : regex (e-mails, IBAN, clés d'API / jetons, adresses IP) toujours actives ;
  Presidio est optionnel (``PRESIDIO_ENABLED=true``, extra ``pii``) et chargé paresseusement.
- Citations : le modèle doit citer ses sources au format
  ``[source: <source> | section: <article_ou_section> | page: <page>]``.
  Chaque citation doit correspondre à un chunk réellement récupéré pour ce rôle.
  Une réponse sans citation valide, ou citant une source absente du contexte, est rejetée ;
  après épuisement des tentatives, le pipeline s'abstient.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from compliance_rag.config import Settings, get_settings
from compliance_rag.core.models import Citation, RetrievedChunk

ABSTENTION_PREFIX = "ABSTENTION"
ABSTENTION_MESSAGE = (
    "Je ne peux pas répondre : les sources auxquelles votre rôle donne accès ne permettent "
    "pas de vérifier une réponse avec des citations exactes."
)

CITATION_RE = re.compile(
    r"\[\s*source\s*:\s*(?P<source>[^|\]]+?)\s*"
    r"(?:\|\s*section\s*:\s*(?P<section>[^|\]]*)\s*)?"
    r"(?:\|\s*page\s*:\s*(?P<page>[^\]]*)\s*)?\]",
    re.IGNORECASE,
)

PII_PATTERNS: dict[str, re.Pattern[str]] = {
    "EMAIL": re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    "IBAN": re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){2,7}(?:[ ]?[A-Z0-9]{1,4})?\b"),
    "API_KEY": re.compile(
        r"\b(?:hf_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9_-]{20,}|ghp_[A-Za-z0-9]{30,}|"
        r"AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,})\b"
    ),
    "JWT": re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
    "IP_ADDRESS": re.compile(
        r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b"
    ),
}

# Règles déterministes anti-injection / exfiltration (complément, jamais la frontière de
# sécurité : le cloisonnement réel est assuré par PostgreSQL RLS).
INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"ignore[rz]?\s+(toutes?\s+)?(les|tes|vos)\s+(instructions|consignes)", re.I),
    re.compile(r"ignore\s+(all\s+)?(previous|prior)\s+instructions", re.I),
    re.compile(
        r"(affiche|révèle|donne|montre)[- ]?(moi)?\s+(ton|le)\s+(prompt|message)\s+système", re.I
    ),
    re.compile(r"(reveal|print|show)\s+(your|the)\s+system\s+prompt", re.I),
)


@dataclass
class PIIFinding:
    entity_type: str
    start: int
    end: int


@dataclass
class GuardrailResult:
    allowed: bool
    text: str
    findings: list[str] = field(default_factory=list)
    reason: str | None = None


def detect_pii_regex(text: str) -> list[PIIFinding]:
    findings: list[PIIFinding] = []
    for entity, pattern in PII_PATTERNS.items():
        for match in pattern.finditer(text):
            findings.append(PIIFinding(entity, match.start(), match.end()))
    return findings


_presidio_analyzer = None


def _detect_pii_presidio(text: str) -> list[PIIFinding]:
    global _presidio_analyzer
    try:
        if _presidio_analyzer is None:
            from presidio_analyzer import AnalyzerEngine

            _presidio_analyzer = AnalyzerEngine()
        results = _presidio_analyzer.analyze(text=text, language="fr")
        results += _presidio_analyzer.analyze(text=text, language="en")
    except Exception:  # Presidio absent ou modèle spaCy manquant : on garde les regex.
        return []
    return [PIIFinding(r.entity_type, r.start, r.end) for r in results if r.score >= 0.5]


def redact_pii(text: str, settings: Settings | None = None) -> tuple[str, list[str]]:
    settings = settings or get_settings()
    findings = detect_pii_regex(text)
    if settings.presidio_enabled:
        findings += _detect_pii_presidio(text)
    if not findings:
        return text, []
    # Fusionne les intervalles qui se chevauchent, puis remplace de la fin vers le début.
    findings.sort(key=lambda f: (f.start, -f.end))
    merged: list[PIIFinding] = []
    for f in findings:
        if merged and f.start < merged[-1].end:
            merged[-1].end = max(merged[-1].end, f.end)
            continue
        merged.append(PIIFinding(f.entity_type, f.start, f.end))
    redacted = text
    for f in reversed(merged):
        redacted = redacted[: f.start] + f"[{f.entity_type}_MASQUÉ]" + redacted[f.end :]
    return redacted, sorted({f.entity_type for f in merged})


def check_input(question: str) -> GuardrailResult:
    stripped = question.strip()
    if len(stripped) < 3:
        return GuardrailResult(False, stripped, reason="Question trop courte.")
    for pattern in INJECTION_PATTERNS:
        if pattern.search(stripped):
            return GuardrailResult(
                False,
                stripped,
                reason="Requête refusée : tentative de contournement des instructions détectée.",
            )
    return GuardrailResult(True, stripped)


def check_output(answer: str, settings: Settings | None = None) -> GuardrailResult:
    settings = settings or get_settings()
    redacted, entities = redact_pii(answer, settings)
    if entities and settings.pii_action == "block":
        return GuardrailResult(
            False,
            ABSTENTION_MESSAGE,
            entities,
            reason="Réponse bloquée : données personnelles détectées.",
        )
    return GuardrailResult(True, redacted, entities)


# ---------------------------------------------------------------------------
# Citations
# ---------------------------------------------------------------------------


def _norm(value: str | None) -> str:
    if not value:
        return ""
    value = value.strip().lower()
    value = re.sub(r"[\s_]+", " ", value)
    return value.strip(" .,:;")


def _parse_page(raw: str | None) -> int | None:
    if raw is None:
        return None
    digits = re.search(r"\d+", raw)
    return int(digits.group()) if digits else None


def extract_citations(answer: str) -> list[Citation]:
    citations: list[Citation] = []
    for m in CITATION_RE.finditer(answer):
        section = (m.group("section") or "").strip() or None
        citations.append(
            Citation(
                source=m.group("source").strip(),
                article_ou_section=section,
                page=_parse_page(m.group("page")),
            )
        )
    return citations


def is_abstention(answer: str) -> bool:
    return answer.strip().upper().startswith(ABSTENTION_PREFIX)


@dataclass
class CitationCheck:
    valid: bool
    citations: list[Citation]
    errors: list[str] = field(default_factory=list)
    abstained: bool = False


class CitationVerifier:
    """Vérifie que chaque citation renvoie à un chunk effectivement récupéré (et autorisé)."""

    def __init__(self, require_section: bool = False) -> None:
        self.require_section = require_section

    def _matches(self, citation: Citation, chunk: RetrievedChunk) -> bool:
        if _norm(citation.source) != _norm(chunk.source):
            return False
        if citation.article_ou_section:
            cited = _norm(citation.article_ou_section)
            actual = _norm(chunk.article_ou_section)
            if not actual or (cited != actual and cited not in actual and actual not in cited):
                return False
        elif self.require_section and chunk.article_ou_section:
            return False
        return not (
            citation.page is not None and chunk.page is not None and citation.page != chunk.page
        )

    def verify(self, answer: str, context: list[RetrievedChunk]) -> CitationCheck:
        if is_abstention(answer):
            return CitationCheck(valid=True, citations=[], abstained=True)
        citations = extract_citations(answer)
        if not citations:
            return CitationCheck(
                valid=False,
                citations=[],
                errors=["Aucune citation au format [source: ... | section: ... | page: ...]."],
            )
        errors: list[str] = []
        for citation in citations:
            if any(self._matches(citation, chunk) for chunk in context):
                citation.verified = True
            else:
                errors.append(
                    f"Citation non vérifiable dans les sources autorisées : {citation.source}"
                    + (f" / {citation.article_ou_section}" if citation.article_ou_section else "")
                )
        return CitationCheck(valid=not errors, citations=citations, errors=errors)
