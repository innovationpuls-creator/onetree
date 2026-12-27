"""Searches textbook sections by meaning and fills gaps by matching words."""

from __future__ import annotations

import logging
import re

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from app.models import Textbook
from app.services.embedding_client import EmbeddingClient, EmbeddingUnavailable
from app.services.section_index_service import INDEX_VERSION
from app.services.textbook_reading_service import chapter_label, textbook_chapters

logger = logging.getLogger("app.section_search")

BACK_MATTER_WEIGHT = 0.8
"""Exercises, footnotes and references rank lower. Chosen on the dev split."""
SNIPPET_CHARS = 200
MAX_QUERY_CHARS = 500
_EXTENSION = "vector"
_CHINESE_RUN = re.compile(r"[\u3400-\u9fff]+")

_LIVE_CHUNKS = """
    FROM textbooksectionindex i
    JOIN textbooksectioncontent c USING (textbook_id, section_id)
"""
_BOOKS = f"""
    SELECT t.textbook_id,
           EXISTS (SELECT 1 {_LIVE_CHUNKS}
                   WHERE i.textbook_id = s.textbook_id) AS searchable,
           CASE WHEN s.embedding_model = :model THEN
               EXISTS (SELECT 1 {_LIVE_CHUNKS}
                       WHERE i.textbook_id = s.textbook_id
                         AND i.embedding IS NOT NULL)
               ELSE false
           END AS semantic
    FROM textbook t
    LEFT JOIN textbookindexstate s
        ON s.textbook_id = t.textbook_id AND s.index_version = :version
    WHERE t.student_availability_status = 'published'
"""


def _best_sections(score: str, condition: str) -> str:
    """The best chunk stands for its section."""
    return f"""
        SELECT * FROM (
            SELECT DISTINCT ON (textbook_id, section_id)
                   textbook_id, section_id, content, section_title, score
            FROM (
                SELECT i.textbook_id, i.section_id, i.content, i.chunk_index,
                       c.title AS section_title,
                       ({score})
                       * CASE WHEN i.back_matter THEN :weight ELSE 1 END AS score
                {_LIVE_CHUNKS}
                JOIN books b USING (textbook_id)
                WHERE {condition}
            ) scored
            ORDER BY textbook_id, section_id, score DESC, chunk_index
        ) best
        ORDER BY score DESC, textbook_id, section_id
        LIMIT :limit
    """


def search_sections(
    session: Session, client: EmbeddingClient | None, query: str, limit: int = 10
) -> dict:
    """Search published section indexes using every available retrieval route."""
    # PostgreSQL cannot take a NUL character.
    query = query.replace("\x00", "").strip()[:MAX_QUERY_CHARS]
    if client:
        found = _by_vector(session, client, query, limit)
        if found is not None:
            return found
    return _search_index(session, query, limit)


def _by_vector(
    session: Session, client: EmbeddingClient, query: str, limit: int
) -> dict | None:
    """``None`` when this route cannot be used; the reason is logged."""
    schema = session.execute(
        text(
            "SELECT quote_ident(n.nspname) FROM pg_extension e"
            " JOIN pg_namespace n ON n.oid = e.extnamespace WHERE e.extname = :name"
        ),
        {"name": _EXTENSION},
    ).scalar()
    if schema is None:
        logger.warning("section_search_degraded reason=no_vector_extension")
        return None
    model = client.settings.model_id
    if not session.execute(
        text(f"SELECT EXISTS (SELECT 1 FROM ({_BOOKS}) books WHERE semantic)"),
        {"model": model, "version": INDEX_VERSION},
    ).scalar():
        logger.warning("section_search_degraded reason=no_vectors")
        return None
    session.rollback()  # no pooled connection is held while the model works
    try:
        vector = client.embed_query(query)
    except EmbeddingUnavailable as error:
        logger.warning("section_search_degraded reason=embedding_%s", error)
        return None
    kind = f"{schema}.vector({client.settings.dimensions})"
    distance = (
        f"{schema}.cosine_distance(i.embedding::{kind},"
        f" CAST(CAST(:vector AS real[]) AS {kind}))"
    )
    try:
        with session.begin_nested():
            return _search_index(
                session, query, limit, model=model, vector=vector, distance=distance
            )
    except DBAPIError as error:
        reason = type(error.orig).__name__
        logger.warning("section_search_degraded reason=database_%s", reason)
        return None


def _search_index(
    session: Session,
    query: str,
    limit: int,
    *,
    model: str | None = None,
    vector: list[float] | None = None,
    distance: str | None = None,
) -> dict:
    any_word = (
        "replace(plainto_tsquery('english', :query)::text, ' & ', ' | ')::tsquery"
    )
    score = f"ts_rank(i.search_vector, {any_word})"
    matches = f"i.search_vector @@ {any_word}"
    parameters = {
        "query": query,
        "model": model,
        "version": INDEX_VERSION,
        "weight": BACK_MATTER_WEIGHT,
        "limit": limit,
    }
    if pieces := _chinese_pieces(query):
        found = (
            "(SELECT count(*) FROM unnest(CAST(:pieces AS text[])) AS piece"
            " WHERE strpos(i.content, piece) > 0)"
        )
        score = f"{found} + {score}"
        matches = f"({matches} OR {found} > 0)"
        parameters["pieces"] = pieces
    words = _best_sections(score, f"b.searchable AND NOT b.semantic AND {matches}")
    ranked = """
        SELECT hits.*, row_number() OVER (ORDER BY score DESC, textbook_id, section_id)
            AS position, {priority} AS priority
        FROM ({hits}) hits
    """
    results = ranked.format(hits=words, priority=1)
    if distance is not None:
        vectors = _best_sections(
            f"1 - {distance}", "b.semantic AND i.embedding IS NOT NULL"
        )
        results += " UNION ALL " + ranked.format(hits=vectors, priority=0)
        parameters["vector"] = vector

    # Coverage and both lists use one snapshot. The book sets are disjoint, and
    # _best_sections deduplicates chunks within each set. Interleave by rank so
    # both lists get a slot when both have hits and there is room for two.
    statement = f"""
        WITH books AS ({_BOOKS}),
        coverage AS (
            SELECT count(*) AS published_total,
                   count(*) FILTER (WHERE searchable) AS searchable_total,
                   count(*) FILTER (WHERE semantic) AS semantic_total
            FROM books
        ),
        hits AS (
            {results}
            ORDER BY position, priority
            LIMIT :limit
        )
        SELECT coverage.*, hits.*
        FROM coverage LEFT JOIN hits ON true
        ORDER BY position, priority
    """
    rows = session.execute(text(statement), parameters).all()
    published, searchable, semantic = rows[0][:3]
    mode = "full_text"
    if semantic > 0:
        mode = "hybrid" if semantic < searchable else "vector"
    return {
        "mode": mode,
        "results": _describe(
            session, [row for row in rows if row.textbook_id is not None]
        ),
        "published_total": published,
        "searchable_total": searchable,
        "semantic_total": semantic,
    }


def _chinese_pieces(query: str) -> list[str]:
    """Overlapping pairs of characters, or the character when it stands alone.

    The ``english`` configuration reads a run of Chinese as one word, which only
    matches a body with the very same run.
    """
    pieces = (
        run[start : start + 2]
        for run in _CHINESE_RUN.findall(query)
        for start in range(max(1, len(run) - 1))
    )
    return list(dict.fromkeys(pieces))


def _describe(session: Session, rows: list) -> list[dict]:
    books = {}
    for textbook_id in {row.textbook_id for row in rows}:
        textbook = session.get(Textbook, textbook_id)
        chapters = textbook_chapters(textbook)
        books[textbook_id] = (
            textbook.title,
            {sid: chapter for chapter in chapters for sid in chapter.section_ids},
        )
    described = []
    for row in rows:
        title, chapter_of = books[row.textbook_id]
        chapter = chapter_of.get(row.section_id)
        described.append(
            {
                "textbook_id": row.textbook_id,
                "textbook_title": title,
                "chapter": chapter.number if chapter else None,
                "chapter_label": chapter_label(chapter) if chapter else "",
                "section_id": row.section_id,
                "section_title": row.section_title,
                "snippet": " ".join(row.content.split())[:SNIPPET_CHARS],
                "score": round(float(row.score), 4),
            }
        )
    return described
