"""Ingestion hors ligne : parsing structuré, chunking par article/section, embeddings, chargement.

Usage :
    python -m compliance_rag.ingestion.parse_and_load --manifest data/corpus/manifest.yaml
    make ingest

- Parseur principal : Docling (Markdown structuré, tableaux, numéros de page via la provenance).
- Fallback : PyMuPDF4LLM (Markdown par page).
- Fichiers Markdown / texte : lus directement (documents internes du dépôt).
- Métadonnées conservées pour chaque chunk : ``source``, ``article_ou_section``, ``page``,
  ``access_level`` (déclaré dans le manifeste, jamais deviné).
- Écriture avec ``ADMIN_DATABASE_URL`` (rôle propriétaire). L'API n'a que le droit SELECT.

Ce module n'est jamais importé par ``compliance_rag.api`` ni par le runtime MCP.
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

logger = logging.getLogger("ingestion")

MAX_CHUNK_CHARS = 1800
MIN_CHUNK_CHARS = 80

HEADING_RE = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")
ARTICLE_RE = re.compile(
    r"^(?:\*\*)?\s*(article\s+(?:premier|\d+[a-z]?)|annexe\s+[IVXLC]+|mesure\s+\d+|"
    r"\d+(?:\.\d+){0,3}\.?\s+[A-ZÉÈÀÂÎÔÛÇ].{0,120}|(?:GOVERN|MAP|MEASURE|MANAGE)\s+\d+(?:\.\d+)*)",
    re.IGNORECASE,
)
PAGE_MARKER_RE = re.compile(r"<!--\s*page\s*:\s*(\d+)\s*-->")


@dataclass
class SourceSpec:
    source: str
    title: str
    path: Path
    access_level: str
    uri: str | None = None


@dataclass
class Block:
    text: str
    article_ou_section: str | None
    page: int | None


@dataclass
class Chunk:
    content: str
    source: str
    article_ou_section: str | None
    page: int | None
    access_level: str
    chunk_index: int = 0
    embedding: list[float] | None = field(default=None, repr=False)


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def _docling_markdown(path: Path) -> str | None:
    try:
        from docling.document_converter import DocumentConverter
    except ImportError:
        return None
    try:
        doc = DocumentConverter().convert(str(path)).document
    except Exception as exc:
        logger.warning("Docling a échoué sur %s : %s", path, exc)
        return None
    # Insère des marqueurs de page à partir de la provenance des éléments.
    parts: list[str] = []
    current_page: int | None = None
    try:
        for item, _level in doc.iterate_items():
            prov = getattr(item, "prov", None) or []
            page = getattr(prov[0], "page_no", None) if prov else None
            if page is not None and page != current_page:
                current_page = page
                parts.append(f"<!-- page: {page} -->")
            text = getattr(item, "text", None)
            if text:
                label = str(getattr(item, "label", ""))
                if "section_header" in label or "title" in label:
                    level = int(getattr(item, "level", 1) or 1)
                    parts.append(f"{'#' * max(1, min(level, 6))} {text}")
                else:
                    parts.append(text)
            elif hasattr(item, "export_to_markdown"):
                try:
                    parts.append(item.export_to_markdown(doc))
                except TypeError:
                    parts.append(item.export_to_markdown())
    except Exception as exc:
        logger.warning("Parcours Docling impossible (%s), export Markdown global.", exc)
        return str(doc.export_to_markdown())
    return "\n\n".join(parts) if parts else str(doc.export_to_markdown())


def _pymupdf4llm_markdown(path: Path) -> str | None:
    try:
        import pymupdf4llm
    except ImportError:
        return None
    pages = pymupdf4llm.to_markdown(str(path), page_chunks=True)
    return "\n\n".join(
        f"<!-- page: {p.get('metadata', {}).get('page', i + 1)} -->\n\n{p.get('text', '')}"
        for i, p in enumerate(pages)
    )


def parse_document(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in {".md", ".markdown", ".txt"}:
        return path.read_text(encoding="utf-8")
    if suffix in {".html", ".htm"}:
        html = path.read_text(encoding="utf-8", errors="replace")
        return re.sub(r"<[^>]+>", " ", html)
    md = _docling_markdown(path)
    if md is None:
        logger.info("Docling indisponible, fallback PyMuPDF4LLM pour %s", path.name)
        md = _pymupdf4llm_markdown(path)
    if md is None:
        raise RuntimeError(
            f"Aucun parseur PDF disponible pour {path}. Installez l'extra : pip install '.[ingest]'"
        )
    return md


# ---------------------------------------------------------------------------
# Chunking structurel
# ---------------------------------------------------------------------------


def split_into_blocks(markdown: str) -> list[Block]:
    blocks: list[Block] = []
    section: str | None = None
    page: int | None = None
    buffer: list[str] = []

    def flush() -> None:
        text = "\n".join(buffer).strip()
        if text:
            blocks.append(Block(text=text, article_ou_section=section, page=page))
        buffer.clear()

    for line in markdown.splitlines():
        marker = PAGE_MARKER_RE.search(line)
        if marker:
            flush()
            page = int(marker.group(1))
            continue
        heading = HEADING_RE.match(line)
        article = ARTICLE_RE.match(line.strip()) if not heading else None
        if heading or article:
            flush()
            section = (heading.group(2) if heading else line.strip().strip("*")).strip()[:200]
            continue
        buffer.append(line)
    flush()
    return blocks


def chunk_blocks(blocks: list[Block], spec: SourceSpec) -> list[Chunk]:
    chunks: list[Chunk] = []
    for block in blocks:
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", block.text) if p.strip()]
        current = ""
        pieces: list[str] = []
        for para in paragraphs:
            if current and len(current) + len(para) + 2 > MAX_CHUNK_CHARS:
                pieces.append(current)
                current = para
            else:
                current = f"{current}\n\n{para}" if current else para
        if current:
            pieces.append(current)
        # Fusionne un dernier morceau trop court avec le précédent de la même section.
        if len(pieces) > 1 and len(pieces[-1]) < MIN_CHUNK_CHARS:
            pieces[-2] = pieces[-2] + "\n\n" + pieces[-1]
            pieces.pop()
        for piece in pieces:
            chunks.append(
                Chunk(
                    content=piece,
                    source=spec.source,
                    article_ou_section=block.article_ou_section,
                    page=block.page,
                    access_level=spec.access_level,
                    chunk_index=len(chunks),
                )
            )
    return chunks


# ---------------------------------------------------------------------------
# Manifeste & chargement
# ---------------------------------------------------------------------------


def load_manifest(path: Path) -> list[SourceSpec]:
    data: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    root = path.parent
    specs: list[SourceSpec] = []
    for entry in data.get("sources", []):
        level = entry["access_level"]
        if level not in {"public", "restricted"}:
            raise ValueError(f"{entry.get('source')}: access_level invalide {level!r}")
        p = Path(entry["path"])
        specs.append(
            SourceSpec(
                source=entry["source"],
                title=entry.get("title", entry["source"]),
                path=p if p.is_absolute() else (root / p).resolve(),
                access_level=level,
                uri=entry.get("uri"),
            )
        )
    return specs


def load_into_db(spec: SourceSpec, chunks: list[Chunk], sha256: str, admin_url: str) -> None:
    import psycopg

    from compliance_rag.core.retrieval import vector_literal

    with psycopg.connect(admin_url) as conn, conn.transaction():
        row = conn.execute(
            """
            INSERT INTO documents (source, title, uri, access_level, sha256, ingested_at)
            VALUES (%s, %s, %s, %s, %s, now())
            ON CONFLICT (source) DO UPDATE
              SET title = EXCLUDED.title, uri = EXCLUDED.uri,
                  access_level = EXCLUDED.access_level, sha256 = EXCLUDED.sha256,
                  ingested_at = now()
            RETURNING id
            """,
            (spec.source, spec.title, spec.uri, spec.access_level, sha256),
        ).fetchone()
        assert row is not None
        document_id = row[0]
        conn.execute("DELETE FROM chunks WHERE document_id = %s", (document_id,))
        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO chunks (document_id, chunk_index, content, embedding, source,
                                    article_ou_section, page, access_level)
                VALUES (%s, %s, %s, %s::vector, %s, %s, %s, %s)
                """,
                [
                    (
                        document_id,
                        c.chunk_index,
                        c.content,
                        vector_literal(c.embedding) if c.embedding else None,
                        c.source,
                        c.article_ou_section,
                        c.page,
                        c.access_level,
                    )
                    for c in chunks
                ],
            )


def ingest(manifest: Path, dry_run: bool = False, only: str | None = None) -> int:
    specs = load_manifest(manifest)
    admin_url = os.getenv("ADMIN_DATABASE_URL", "")
    if not dry_run and not admin_url:
        raise SystemExit("ADMIN_DATABASE_URL est requis pour charger la base.")
    embedder = None
    if not dry_run:
        from compliance_rag.core.embeddings import build_embeddings

        embedder = build_embeddings()

    total = 0
    for spec in specs:
        if only and spec.source != only:
            continue
        if not spec.path.exists():
            logger.warning("Source absente, ignorée : %s (%s)", spec.source, spec.path)
            continue
        markdown = parse_document(spec.path)
        chunks = chunk_blocks(split_into_blocks(markdown), spec)
        sha = hashlib.sha256(spec.path.read_bytes()).hexdigest()
        if embedder is not None:
            vectors = embedder.embed_documents([c.content for c in chunks])
            for c, v in zip(chunks, vectors, strict=True):
                c.embedding = v
            load_into_db(spec, chunks, sha, admin_url)
        total += len(chunks)
        sections = len({c.article_ou_section for c in chunks})
        print(
            f"{spec.source:40s} {spec.access_level:10s} {len(chunks):5d} chunks  "
            f"{sections:4d} sections  sha256={sha[:12]}"
        )
    print(f"Total : {total} chunks{' (dry-run, rien écrit)' if dry_run else ''}")
    return total


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Ingestion hors ligne du corpus de conformité.")
    parser.add_argument("--manifest", type=Path, default=Path("data/corpus/manifest.yaml"))
    parser.add_argument(
        "--dry-run", action="store_true", help="Parse et découpe sans écrire en base."
    )
    parser.add_argument("--only", default=None, help="N'ingérer qu'une source (identifiant).")
    args = parser.parse_args(argv)
    ingest(args.manifest, dry_run=args.dry_run, only=args.only)
    return 0


if __name__ == "__main__":
    sys.exit(main())
