"""Read-only PostgreSQL (pgvector + tsvector) backend client for ragflow-mcp.

Provides H24 retrieval backed by CNPG postgres-main (talos-fw, 10.10.20.57:5432/ragflow_ro):
- Hybrid search (bge-m3 query embedding + pgvector cosine HNSW + tsvector GIN) when the
  embedding endpoint is reachable.
- Automatic lexical tsvector fallback when the embedding endpoint is unreachable (e.g.
  overnight when Mac Studio is powered off).
- Least-privilege read-only role (ragflow_reader) with lightweight connection pool.
"""

import logging
from typing import Any, Dict, List, Optional, Tuple

import aiohttp
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from ..common.exceptions import (
    ConfigurationError,
    DatasetNotFoundError,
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


def _format_pgvector(vec: List[float]) -> str:
    return "[" + ",".join(f"{float(x):.7g}" for x in vec) + "]"


def _normalize_ts_ranks(rows: List[Tuple[str, float]]) -> Dict[str, float]:
    """Normalize PostgreSQL ts_rank_cd scores to (0, 1]."""
    if not rows:
        return {}
    max_score = max(max(0.0, float(score)) for _, score in rows)
    if max_score <= 0.0:
        return {cid: 0.5 for cid, _ in rows}
    return {
        cid: round(min(1.0, 0.25 + 0.75 * (max(0.0, float(score)) / max_score)), 6)
        for cid, score in rows
    }


class PostgresPGVectorRAGFlowClient:
    """Drop-in read-only PostgreSQL + pgvector implementation matching LocalSQLiteRAGFlowClient."""

    def __init__(
        self,
        dsn: str,
        embed_url: Optional[str] = None,
        embed_model: str = "bge-m3",
        embed_timeout: float = 2.5,
        pool_max_size: int = 4,
    ):
        if not dsn:
            raise ConfigurationError("RAGFLOW_PG_DSN is required for RAGFLOW_BACKEND_MODE=postgres")
        self.dsn = dsn
        self.embed_url = embed_url.rstrip("/") if embed_url else ""
        self.embed_model = embed_model
        self.embed_timeout = max(0.2, float(embed_timeout))
        self.pool_max_size = max(1, int(pool_max_size))

        self.active_sessions: Dict[str, str] = {}
        self._pool: Optional[ConnectionPool] = None
        self._session: Optional[aiohttp.ClientSession] = None
        self._meta_cache: Dict[str, str] = {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.close_session()

    def _get_pool(self) -> ConnectionPool:
        if self._pool is None:
            self._pool = ConnectionPool(
                conninfo=self.dsn,
                min_size=1,
                max_size=self.pool_max_size,
                timeout=3.0,
                check=ConnectionPool.check_connection,
                kwargs={"row_factory": dict_row, "connect_timeout": 3},
                open=True,
            )
        return self._pool

    def _refresh_meta(self, conn) -> None:
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT key, value FROM snapshot_meta")
                self._meta_cache = {str(r["key"]): str(r["value"]) for r in cur.fetchall()}
        except Exception as e:
            logger.warning("Could not read snapshot_meta from postgres: %s", e)

    async def close_session(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()
            self._session = None
        if self._pool is not None:
            try:
                self._pool.close()
            except Exception:
                pass
            self._pool = None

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
            "backend": "postgres_pgvector",
            "search_mode": search_mode,
            "snapshot_generated_at": self._meta_cache.get("generated_at", ""),
            "embed_model": self._meta_cache.get("embed_model", self.embed_model),
        }
        if fallback_reason:
            meta["embed_fallback_reason"] = fallback_reason
        return meta

    async def list_datasets(self) -> Dict[str, Any]:
        with self._get_pool().connection() as conn:
            self._refresh_meta(conn)
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, name, description, embd_id, chunk_num, doc_num, create_time, update_time
                    FROM datasets
                    ORDER BY name
                    """
                )
                rows = cur.fetchall()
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
        with self._get_pool().connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT id FROM datasets WHERE lower(name) = lower(%s) LIMIT 1",
                    (name,),
                )
                row = cur.fetchone()
                if not row:
                    cur.execute("SELECT name FROM datasets ORDER BY name")
                    all_names = [r["name"] for r in cur.fetchall()]
                    raise DatasetNotFoundError(
                        f"Dataset '{name}' not found. Available datasets: {', '.join(all_names)}"
                    )
                return str(row["id"])

    async def find_datasets_by_names(self, dataset_names: List[str]) -> List[str]:
        names = validate_dataset_names(dataset_names)
        return [await self.find_dataset_by_name(n) for n in names]

    async def list_documents(self, dataset_id: str) -> Dict[str, Any]:
        ds_id = validate_dataset_id(dataset_id)
        with self._get_pool().connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, dataset_id, name, size, chunk_num, run, create_time, update_time
                    FROM documents
                    WHERE dataset_id = %s
                    ORDER BY name
                    """,
                    (ds_id,),
                )
                rows = cur.fetchall()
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
        with self._get_pool().connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, dataset_id, document_id, document_name, content, important_keywords, page_num, positions, available
                    FROM chunks
                    WHERE dataset_id = %s AND document_id = %s
                    ORDER BY id
                    """,
                    (ds_id, doc_id),
                )
                rows = cur.fetchall()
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

    def _resolve_document_ids(self, conn, dataset_ids: List[str], document_name: str) -> List[str]:
        needle = document_name.lower()
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, name FROM documents WHERE dataset_id = ANY(%s)",
                (dataset_ids,),
            )
            rows = cur.fetchall()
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

        query_vec, fallback_reason = await self._embed_query(query)
        cand_limit = min(max(top_k, 200), 500)

        with self._get_pool().connection() as conn:
            self._refresh_meta(conn)
            doc_ids: Optional[List[str]] = None
            if document_name:
                doc_ids = self._resolve_document_ids(conn, dataset_ids, document_name)
                if not doc_ids:
                    return {
                        "code": 0,
                        "data": {"chunks": [], "doc_aggs": [], "total": 0},
                        "metadata": self._base_metadata("hybrid" if query_vec is not None else "tsvector_fallback", fallback_reason),
                    }

            where_sql = "dataset_id = ANY(%s) AND available = 1"
            where_params: List[Any] = [dataset_ids]
            if doc_ids is not None:
                where_sql += " AND document_id = ANY(%s)"
                where_params.append(doc_ids)

            with conn.cursor() as cur:
                # 1. Lexical tsvector search
                cur.execute(
                    f"""
                    SELECT id, ts_rank_cd(fts_doc, websearch_to_tsquery('simple', unaccent(%s))) AS score
                    FROM chunks
                    WHERE {where_sql}
                      AND fts_doc @@ websearch_to_tsquery('simple', unaccent(%s))
                    ORDER BY score DESC
                    LIMIT %s
                    """,
                    [query, *where_params, query, cand_limit],
                )
                fts_rows = [(str(r["id"]), float(r["score"])) for r in cur.fetchall()]
                fts_scores = _normalize_ts_ranks(fts_rows)

                # 2. Vector similarity search (pgvector cosine HNSW)
                vec_scores: Dict[str, float] = {}
                if query_vec is not None:
                    search_mode = "hybrid"
                    vec_lit = _format_pgvector(query_vec)
                    cur.execute(
                        f"""
                        SELECT id, 1.0 - (embedding <=> %s::vector) AS sim
                        FROM chunks
                        WHERE {where_sql} AND embedding IS NOT NULL
                        ORDER BY embedding <=> %s::vector
                        LIMIT %s
                        """,
                        [vec_lit, *where_params, vec_lit, cand_limit],
                    )
                    for r in cur.fetchall():
                        vec_scores[str(r["id"])] = max(0.0, min(1.0, float(r["sim"])))
                else:
                    search_mode = "tsvector_fallback"
                    logger.info("Using PostgreSQL tsvector fallback (reason: %s)", fallback_reason)

                combined: Dict[str, Tuple[float, float, float]] = {}
                if query_vec is not None:
                    for cid in set(vec_scores.keys()) | set(fts_scores.keys()):
                        vs = vec_scores.get(cid, 0.0)
                        fs = fts_scores.get(cid, 0.0)
                        if cid in vec_scores and cid in fts_scores:
                            score = 0.75 * vs + 0.25 * fs
                        elif cid in vec_scores:
                            score = 0.75 * vs
                        else:
                            score = 0.25 * fs
                        if score >= similarity_threshold:
                            combined[cid] = (score, vs, fs)
                else:
                    for cid, fs in fts_scores.items():
                        if fs >= similarity_threshold:
                            combined[cid] = (fs, 0.0, fs)

                ranked = sorted(combined.items(), key=lambda kv: kv[1][0], reverse=True)
                total = len(ranked)
                offset = (page - 1) * page_size
                page_slice = ranked[offset : offset + page_size]

                chunks_out: List[Dict[str, Any]] = []
                doc_agg_counts: Dict[str, Dict[str, Any]] = {}
                if page_slice:
                    ids = [cid for cid, _ in page_slice]
                    cur.execute(
                        """
                        SELECT id, dataset_id, document_id, document_name, content, important_keywords, page_num, positions
                        FROM chunks
                        WHERE id = ANY(%s)
                        """,
                        (ids,),
                    )
                    detail_map = {str(r["id"]): r for r in cur.fetchall()}

                    for cid, (final_score, vec_sim, fts_sim) in page_slice:
                        r = detail_map.get(cid)
                        if r is None:
                            continue
                        doc_id = str(r["document_id"])
                        doc_name = str(r["document_name"])
                        chunks_out.append(
                            {
                                "id": cid,
                                "content": str(r["content"]),
                                "document_id": doc_id,
                                "document_keyword": doc_name,
                                "dataset_id": str(r["dataset_id"]),
                                "similarity": round(final_score, 6),
                                "vector_similarity": round(vec_sim, 6),
                                "term_similarity": round(fts_sim, 6),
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
        _ = validate_deepening_level(deepening_level)
        result = await self.retrieval_query(
            dataset_ids=dataset_ids,
            query=query,
            document_name=document_name,
            **kwargs,
        )
        if deepening_level and deepening_level > 0:
            result.setdefault("metadata", {})["deepening_skipped"] = "postgres_pgvector_mode"
        return result
