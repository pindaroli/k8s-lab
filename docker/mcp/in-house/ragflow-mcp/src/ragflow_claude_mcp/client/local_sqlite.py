"""Read-only SQLite (sqlite-vec + FTS5) backend client for ragflow-mcp.

Provides H24 retrieval independent of RAGFlow on Kubernetes:
- Hybrid search (bge-m3 query embedding + sqlite-vec cosine + FTS5 BM25) when the
  embedding endpoint is reachable.
- Automatic BM25-only fallback when the embedding endpoint is unreachable (e.g.
  overnight when Mac Studio is powered off).
- Transparent auto-reopen whenever the underlying SQLite file inode or mtime
  changes (atomic swap via ForceCommand push).
"""

import logging
import os
import re
import sqlite3
import struct
from typing import Any, Dict, List, Optional, Tuple

import aiohttp
import sqlite_vec

from ..common.exceptions import (
    ConfigurationError,
    DatasetNotFoundError,
    RAGFlowAPIError,
)
from ..common.validation import (
    validate_dataset_id,
    validate_dataset_ids,
    validate_dataset_name,
    validate_dataset_names,
    validate_deepening_level,
    validate_document_id,
    validate_document_name,
    validate_pagination_params,
    validate_query,
    validate_similarity_threshold,
    validate_top_k,
)

logger = logging.getLogger("ragflow-mcp")

_FTS_TOKEN_RE = re.compile(r"[\w]+", re.UNICODE)


def _serialize_f32(vec: List[float]) -> bytes:
    return struct.pack(f"<{len(vec)}f", *vec)


def _build_fts_query(raw_query: str) -> str:
    tokens = [t for t in _FTS_TOKEN_RE.findall(raw_query.lower()) if len(t) > 1]
    if not tokens:
        return ""
    # OR query lets BM25 rank chunks matching more terms highest.
    return " OR ".join(f'"{t}"' for t in tokens[:32])


def _normalize_bm25_scores(rows: List[Tuple[int, float]]) -> Dict[int, float]:
    """Convert SQLite FTS5 bm25() values (negative, more negative = better) to (0, 1]."""
    if not rows:
        return {}
    magnitudes = {rowid: max(0.0, -float(score)) for rowid, score in rows}
    max_mag = max(magnitudes.values()) if magnitudes else 0.0
    if max_mag <= 0.0:
        return {rowid: 0.5 for rowid in magnitudes}
    # Blend relative rank with absolute magnitude so strong hits clearly pass threshold=0.2.
    return {
        rowid: round(min(1.0, 0.25 + 0.75 * (mag / max_mag)), 6)
        for rowid, mag in magnitudes.items()
    }


class LocalSQLiteRAGFlowClient:
    """Drop-in read-only local SQLite implementation matching RAGFlowMCPServer's API."""

    def __init__(
        self,
        db_path: str,
        embed_url: Optional[str] = None,
        embed_model: str = "bge-m3",
        embed_timeout: float = 2.5,
    ):
        self.db_path = db_path
        self.embed_url = embed_url.rstrip("/") if embed_url else ""
        self.embed_model = embed_model
        self.embed_timeout = max(0.2, float(embed_timeout))

        self.active_sessions: Dict[str, str] = {}
        self._conn: Optional[sqlite3.Connection] = None
        self._db_sig: Optional[Tuple[int, int]] = None
        self._session: Optional[aiohttp.ClientSession] = None
        self._meta_cache: Dict[str, str] = {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.close_session()

    async def close_session(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()
            self._session = None
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None
            self._db_sig = None

    def _get_conn(self) -> sqlite3.Connection:
        """Return a read-only SQLite connection, transparently reopening on inode/mtime change."""
        try:
            st = os.stat(self.db_path)
        except OSError as e:
            raise ConfigurationError(f"SQLite snapshot not accessible at {self.db_path}: {e}")

        sig = (st.st_ino, st.st_mtime_ns)
        if self._conn is not None and self._db_sig == sig:
            return self._conn

        if self._conn is not None:
            logger.info(
                "Detected snapshot update at %s (inode/mtime changed), reopening read-only handle.",
                self.db_path,
            )
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None

        conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)

        try:
            meta_rows = conn.execute("SELECT key, value FROM snapshot_meta").fetchall()
            self._meta_cache = {str(r["key"]): str(r["value"]) for r in meta_rows}
        except sqlite3.Error as e:
            logger.warning("Could not read snapshot_meta: %s", e)
            self._meta_cache = {}

        self._conn = conn
        self._db_sig = sig
        return conn

    async def _get_http_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    async def _embed_query(self, query: str) -> Tuple[Optional[List[float]], Optional[str]]:
        if not self.embed_url:
            return None, "RAGFLOW_EMBED_URL not configured"

        url = f"{self.embed_url}/embeddings"
        timeout = aiohttp.ClientTimeout(
            total=self.embed_timeout,
            connect=min(self.embed_timeout, 1.5),
        )
        try:
            session = await self._get_http_session()
            async with session.post(
                url,
                json={"model": self.embed_model, "input": query},
                timeout=timeout,
            ) as resp:
                if resp.status != 200:
                    body = (await resp.text())[:200]
                    return None, f"embed HTTP {resp.status}: {body}"
                payload = await resp.json()
                data = payload.get("data") or []
                if not data or "embedding" not in data[0]:
                    return None, "embed response missing data[0].embedding"
                vec = data[0]["embedding"]
                expected_dim = int(self._meta_cache.get("embed_dim", "1024"))
                if len(vec) != expected_dim:
                    return None, f"embed dim mismatch: got {len(vec)}, expected {expected_dim}"
                return [float(x) for x in vec], None
        except Exception as e:
            return None, f"{type(e).__name__}: {e}"

    def _base_metadata(self, search_mode: str, fallback_reason: Optional[str] = None) -> Dict[str, Any]:
        meta: Dict[str, Any] = {
            "backend": "local_sqlite",
            "search_mode": search_mode,
            "snapshot_generated_at": self._meta_cache.get("generated_at", ""),
            "embed_model": self._meta_cache.get("embed_model", self.embed_model),
        }
        if fallback_reason:
            meta["embed_fallback_reason"] = fallback_reason
        return meta

    async def list_datasets(self) -> Dict[str, Any]:
        conn = self._get_conn()
        rows = conn.execute(
            """
            SELECT id, name, description, embd_id, chunk_num, doc_num, create_time, update_time
            FROM datasets
            ORDER BY name
            """
        ).fetchall()
        data = [
            {
                "id": r["id"],
                "name": r["name"],
                "description": r["description"] or "",
                "embedding_model": r["embd_id"] or "",
                "chunk_count": int(r["chunk_num"] or 0),
                "document_count": int(r["doc_num"] or 0),
                "create_time": r["create_time"],
                "update_time": r["update_time"],
                "status": "1",
            }
            for r in rows
        ]
        return {
            "code": 0,
            "data": data,
            "total": len(data),
            "metadata": self._base_metadata("metadata"),
        }

    async def find_dataset_by_name(self, dataset_name: str) -> str:
        name = validate_dataset_name(dataset_name)
        conn = self._get_conn()
        row = conn.execute(
            "SELECT id FROM datasets WHERE lower(name) = lower(?) LIMIT 1",
            (name,),
        ).fetchone()
        if not row:
            all_names = [r["name"] for r in conn.execute("SELECT name FROM datasets ORDER BY name").fetchall()]
            raise DatasetNotFoundError(
                f"Dataset '{name}' not found. Available datasets: {', '.join(all_names)}"
            )
        return str(row["id"])

    async def find_datasets_by_names(self, dataset_names: List[str]) -> List[str]:
        names = validate_dataset_names(dataset_names)
        return [await self.find_dataset_by_name(n) for n in names]

    async def list_documents(self, dataset_id: str) -> Dict[str, Any]:
        ds_id = validate_dataset_id(dataset_id)
        conn = self._get_conn()
        rows = conn.execute(
            """
            SELECT id, dataset_id, name, size, chunk_num, run, create_time, update_time
            FROM documents
            WHERE dataset_id = ?
            ORDER BY name
            """,
            (ds_id,),
        ).fetchall()
        docs = [
            {
                "id": r["id"],
                "dataset_id": r["dataset_id"],
                "name": r["name"],
                "size": int(r["size"] or 0),
                "chunk_count": int(r["chunk_num"] or 0),
                "run": r["run"],
                "create_time": r["create_time"],
                "update_time": r["update_time"],
                "status": "1",
            }
            for r in rows
        ]
        return {
            "code": 0,
            "data": {"docs": docs, "total": len(docs)},
            "metadata": self._base_metadata("metadata"),
        }

    async def get_document_chunks(self, dataset_id: str, document_id: str) -> Dict[str, Any]:
        ds_id = validate_dataset_id(dataset_id)
        doc_id = validate_document_id(document_id)
        conn = self._get_conn()
        rows = conn.execute(
            """
            SELECT id, dataset_id, document_id, document_name, content, important_keywords, page_num, positions, available
            FROM chunks
            WHERE dataset_id = ? AND document_id = ?
            ORDER BY rowid
            """,
            (ds_id, doc_id),
        ).fetchall()
        chunks = [
            {
                "id": r["id"],
                "dataset_id": r["dataset_id"],
                "document_id": r["document_id"],
                "document_keyword": r["document_name"],
                "content": r["content"],
                "important_keywords": r["important_keywords"] or "",
                "page_num": r["page_num"] or "",
                "positions": r["positions"] or "",
                "available": int(r["available"]),
            }
            for r in rows
        ]
        return {
            "code": 0,
            "data": {"chunks": chunks, "total": len(chunks)},
            "metadata": self._base_metadata("metadata"),
        }

    def _resolve_document_ids(self, conn: sqlite3.Connection, dataset_ids: List[str], document_name: str) -> List[str]:
        placeholders = ",".join("?" for _ in dataset_ids)
        needle = document_name.lower()
        rows = conn.execute(
            f"SELECT id, name FROM documents WHERE dataset_id IN ({placeholders})",
            tuple(dataset_ids),
        ).fetchall()
        exact = [str(r["id"]) for r in rows if (r["name"] or "").lower() == needle]
        if exact:
            return exact
        return [str(r["id"]) for r in rows if needle in (r["name"] or "").lower()]

    async def retrieval_query(
        self,
        dataset_ids: List[str],
        query: str,
        top_k: int = 1024,
        similarity_threshold: float = 0.2,
        page: int = 1,
        page_size: int = 10,
        use_rerank: bool = False,
        document_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        dataset_ids = validate_dataset_ids(dataset_ids)
        query = validate_query(query)
        top_k = validate_top_k(top_k) or 1024
        similarity_threshold = validate_similarity_threshold(similarity_threshold)
        if similarity_threshold is None:
            similarity_threshold = 0.2
        pagination = validate_pagination_params(page, page_size)
        page = pagination.get("page", 1)
        page_size = pagination.get("page_size", 10)
        if document_name:
            document_name = validate_document_name(document_name)

        conn = self._get_conn()
        doc_ids: Optional[List[str]] = None
        if document_name:
            doc_ids = self._resolve_document_ids(conn, dataset_ids, document_name)
            if not doc_ids:
                return {
                    "code": 0,
                    "data": {"chunks": [], "doc_aggs": [], "total": 0},
                    "metadata": self._base_metadata("hybrid" if self.embed_url else "bm25_fallback"),
                }

        # Filter clause for candidate chunks
        ds_placeholders = ",".join("?" for _ in dataset_ids)
        where_parts = [f"c.dataset_id IN ({ds_placeholders})", "c.available = 1"]
        where_params: List[Any] = list(dataset_ids)
        if doc_ids is not None:
            doc_placeholders = ",".join("?" for _ in doc_ids)
            where_parts.append(f"c.document_id IN ({doc_placeholders})")
            where_params.extend(doc_ids)
        where_sql = " AND ".join(where_parts)

        # 1. FTS5 BM25 candidates
        fts_expr = _build_fts_query(query)
        bm25_raw: List[Tuple[int, float]] = []
        if fts_expr:
            try:
                fts_rows = conn.execute(
                    f"""
                    SELECT c.rowid, bm25(chunks_fts) AS score
                    FROM chunks_fts
                    JOIN chunks c ON c.rowid = chunks_fts.rowid
                    WHERE chunks_fts MATCH ? AND {where_sql}
                    ORDER BY score
                    LIMIT ?
                    """,
                    [fts_expr, *where_params, min(top_k, 500)],
                ).fetchall()
                bm25_raw = [(int(r[0]), float(r[1])) for r in fts_rows]
            except sqlite3.Error as e:
                logger.warning("FTS5 query failed for %r: %s", query, e)
        bm25_scores = _normalize_bm25_scores(bm25_raw)

        # 2. Attempt query embedding for hybrid vector + BM25 search
        query_vec, fallback_reason = await self._embed_query(query)

        combined: Dict[int, Tuple[float, float, float]] = {}  # rowid -> (final, vec_sim, bm25_sim)
        if query_vec is not None:
            search_mode = "hybrid"
            # Candidate rowids from filtered datasets (sqlite-vec cosine scan with pre-filter)
            cand_limit = max(top_k, 200)
            vec_rows = conn.execute(
                f"""
                SELECT v.chunk_rowid, v.distance
                FROM chunks_vec v
                WHERE v.embedding MATCH ? AND k = ?
                  AND v.chunk_rowid IN (
                      SELECT c.rowid FROM chunks c WHERE {where_sql}
                  )
                ORDER BY v.distance
                """,
                [_serialize_f32(query_vec), cand_limit, *where_params],
            ).fetchall()
            # If global k was too small for a tiny dataset filter, fallback to direct filtered vector query
            if len(vec_rows) < min(page_size * 5, 50):
                vec_rows = conn.execute(
                    f"""
                    SELECT c.rowid, vec_distance_cosine(v.embedding, ?) AS distance
                    FROM chunks c
                    JOIN chunks_vec v ON v.chunk_rowid = c.rowid
                    WHERE {where_sql}
                    ORDER BY distance
                    LIMIT ?
                    """,
                    [_serialize_f32(query_vec), *where_params, cand_limit],
                ).fetchall()

            vec_scores: Dict[int, float] = {}
            for r in vec_rows:
                dist = float(r[1])
                sim = max(0.0, min(1.0, 1.0 - dist))
                vec_scores[int(r[0])] = sim

            all_rowids = set(vec_scores.keys()) | set(bm25_scores.keys())
            for rid in all_rowids:
                vs = vec_scores.get(rid, 0.0)
                bs = bm25_scores.get(rid, 0.0)
                if rid in vec_scores and rid in bm25_scores:
                    score = 0.75 * vs + 0.25 * bs
                elif rid in vec_scores:
                    score = 0.75 * vs
                else:
                    score = 0.25 * bs
                if score >= similarity_threshold:
                    combined[rid] = (score, vs, bs)
        else:
            search_mode = "bm25_fallback"
            logger.info("Using BM25 fallback (reason: %s)", fallback_reason)
            for rid, bs in bm25_scores.items():
                if bs >= similarity_threshold:
                    combined[rid] = (bs, 0.0, bs)

        ranked = sorted(combined.items(), key=lambda kv: kv[1][0], reverse=True)
        total = len(ranked)
        offset = (page - 1) * page_size
        page_slice = ranked[offset : offset + page_size]

        chunks_out: List[Dict[str, Any]] = []
        doc_agg_counts: Dict[str, Dict[str, Any]] = {}
        if page_slice:
            rowids = [rid for rid, _ in page_slice]
            ph = ",".join("?" for _ in rowids)
            detail_rows = conn.execute(
                f"""
                SELECT rowid, id, dataset_id, document_id, document_name, content, important_keywords, page_num, positions
                FROM chunks
                WHERE rowid IN ({ph})
                """,
                rowids,
            ).fetchall()
            detail_map = {int(r["rowid"]): r for r in detail_rows}

            for rid, (final_score, vec_sim, bm25_sim) in page_slice:
                r = detail_map.get(rid)
                if r is None:
                    continue
                doc_id = str(r["document_id"])
                doc_name = str(r["document_name"])
                chunks_out.append(
                    {
                        "id": str(r["id"]),
                        "content": str(r["content"]),
                        "document_id": doc_id,
                        "document_keyword": doc_name,
                        "dataset_id": str(r["dataset_id"]),
                        "similarity": round(final_score, 6),
                        "vector_similarity": round(vec_sim, 6),
                        "term_similarity": round(bm25_sim, 6),
                        "important_keywords": r["important_keywords"] or "",
                        "positions": r["positions"] or "",
                        "page_num": r["page_num"] or "",
                    }
                )
                agg = doc_agg_counts.setdefault(doc_id, {"doc_id": doc_id, "doc_name": doc_name, "count": 0})
                agg["count"] += 1

        return {
            "code": 0,
            "data": {
                "chunks": chunks_out,
                "doc_aggs": sorted(doc_agg_counts.values(), key=lambda x: x["count"], reverse=True),
                "total": total,
            },
            "metadata": self._base_metadata(search_mode, fallback_reason),
        }

    async def retrieval_with_deepening(
        self,
        dataset_ids: List[str],
        query: str,
        deepening_level: int = 0,
        document_name: Optional[str] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        # Local SQLite backend runs fast deterministic retrieval without LLM deepening.
        _ = validate_deepening_level(deepening_level)
        result = await self.retrieval_query(
            dataset_ids=dataset_ids,
            query=query,
            document_name=document_name,
            **kwargs,
        )
        if deepening_level and deepening_level > 0:
            result.setdefault("metadata", {})["deepening_skipped"] = "local_sqlite_mode"
        return result
