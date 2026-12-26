"""Unit tests for LocalSQLiteRAGFlowClient and server integration."""

import json
import os
import sqlite3
import struct
import time
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
import sqlite_vec

from ragflow_claude_mcp import server
from ragflow_claude_mcp.client.local_sqlite import LocalSQLiteRAGFlowClient


def _vec(seed: float, dim: int = 1024) -> list[float]:
    return [seed + i * 0.0001 for i in range(dim)]


def _pack(v: list[float]) -> bytes:
    return struct.pack(f"<{len(v)}f", *v)


def _create_snapshot(path: Path, generated_at: str = "2026-12-26T00:00:00Z") -> None:
    if path.exists():
        path.unlink()
    conn = sqlite3.connect(str(path))
    conn.enable_load_extension(True)
    sqlite_vec.load(conn)
    conn.enable_load_extension(False)

    conn.executescript(
        """
        CREATE TABLE snapshot_meta (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE datasets (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT, embd_id TEXT,
            chunk_num INTEGER, doc_num INTEGER, create_time INTEGER, update_time INTEGER
        );
        CREATE TABLE documents (
            id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL, name TEXT NOT NULL, size INTEGER,
            chunk_num INTEGER, run TEXT, create_time INTEGER, update_time INTEGER
        );
        CREATE TABLE chunks (
            rowid INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, dataset_id TEXT NOT NULL,
            document_id TEXT NOT NULL, document_name TEXT NOT NULL, content TEXT NOT NULL,
            important_keywords TEXT, page_num TEXT, positions TEXT, available INTEGER NOT NULL DEFAULT 1
        );
        CREATE VIRTUAL TABLE chunks_fts USING fts5(
            content, important_keywords, document_name,
            content='chunks', content_rowid='rowid',
            tokenize='unicode61 remove_diacritics 2'
        );
        CREATE VIRTUAL TABLE chunks_vec USING vec0(
            chunk_rowid INTEGER PRIMARY KEY,
            embedding float[1024] distance_metric=cosine
        );
        """
    )

    conn.execute(
        "INSERT INTO datasets VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        ("ds1", "opnsense", "OPNsense docs", "bge-m3", 2, 2, 1, 1),
    )
    conn.execute(
        "INSERT INTO documents VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        ("doc1", "ds1", "unbound.md", 512, 1, "3", 1, 1),
    )
    conn.execute(
        "INSERT INTO documents VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        ("doc2", "ds1", "wireguard.md", 512, 1, "3", 1, 1),
    )
    conn.execute(
        "INSERT INTO chunks VALUES (1, 'c1', 'ds1', 'doc1', 'unbound.md', 'Unbound DNS host override configuration', 'unbound dns', '1', '1', 1)"
    )
    conn.execute(
        "INSERT INTO chunks VALUES (2, 'c2', 'ds1', 'doc2', 'wireguard.md', 'WireGuard VPN tunnel peer setup', 'wireguard vpn', '1', '1', 1)"
    )
    conn.execute("INSERT INTO chunks_vec VALUES (1, ?)", (_pack(_vec(0.01)),))
    conn.execute("INSERT INTO chunks_vec VALUES (2, ?)", (_pack(_vec(0.90)),))
    conn.execute("INSERT INTO chunks_fts(chunks_fts) VALUES('rebuild')")
    meta = [
        ("schema_version", "1"),
        ("generated_at", generated_at),
        ("embed_model", "bge-m3"),
        ("embed_dim", "1024"),
        ("dataset_count", "1"),
        ("document_count", "2"),
        ("chunk_count", "2"),
    ]
    conn.executemany("INSERT INTO snapshot_meta VALUES (?, ?)", meta)
    conn.commit()
    conn.close()


@pytest.mark.asyncio
async def test_local_sqlite_hybrid_and_metadata(tmp_path: Path):
    db_path = tmp_path / "ragflow.db"
    _create_snapshot(db_path)

    client = LocalSQLiteRAGFlowClient(str(db_path), embed_url="http://fake:8081/v1")
    with patch.object(client, "_embed_query", new=AsyncMock(return_value=(_vec(0.01), None))):
        ds = await client.list_datasets()
        assert ds["code"] == 0 and ds["total"] == 1
        assert ds["data"][0]["name"] == "opnsense"

        ds_id = await client.find_dataset_by_name("opnsense")
        assert ds_id == "ds1"

        docs = await client.list_documents(ds_id)
        assert docs["data"]["total"] == 2

        chunks = await client.get_document_chunks(ds_id, "doc1")
        assert chunks["data"]["total"] == 1

        res = await client.retrieval_query([ds_id], "Unbound DNS override", page=1, page_size=5)
        assert res["code"] == 0
        assert res["metadata"]["backend"] == "local_sqlite"
        assert res["metadata"]["search_mode"] == "hybrid"
        assert res["data"]["chunks"][0]["document_keyword"] == "unbound.md"

        filtered = await client.retrieval_query(
            [ds_id], "configuration", document_name="wireguard", similarity_threshold=0.0
        )
        assert all(c["document_id"] == "doc2" for c in filtered["data"]["chunks"])

    await client.close_session()


@pytest.mark.asyncio
async def test_local_sqlite_bm25_fallback(tmp_path: Path):
    db_path = tmp_path / "ragflow.db"
    _create_snapshot(db_path)

    client = LocalSQLiteRAGFlowClient(str(db_path), embed_url="http://127.0.0.1:1/v1", embed_timeout=0.3)
    res = await client.retrieval_query(["ds1"], "wireguard tunnel", page=1, page_size=5)
    assert res["code"] == 0
    assert res["metadata"]["search_mode"] == "bm25_fallback"
    assert res["metadata"].get("embed_fallback_reason")
    assert res["data"]["total"] >= 1
    assert res["data"]["chunks"][0]["document_keyword"] == "wireguard.md"
    await client.close_session()


@pytest.mark.asyncio
async def test_local_sqlite_auto_reopen_on_atomic_swap(tmp_path: Path):
    db_path = tmp_path / "ragflow.db"
    _create_snapshot(db_path, generated_at="2026-12-26T01:00:00Z")

    client = LocalSQLiteRAGFlowClient(str(db_path), embed_url="")
    r1 = await client.retrieval_query(["ds1"], "unbound", page_size=5)
    assert r1["metadata"]["snapshot_generated_at"] == "2026-12-26T01:00:00Z"

    # Atomic swap via temp file + os.replace (new inode)
    tmp_new = tmp_path / "ragflow.db.new"
    _create_snapshot(tmp_new, generated_at="2026-12-26T02:00:00Z")
    os.replace(tmp_new, db_path)

    r2 = await client.retrieval_query(["ds1"], "unbound", page_size=5)
    assert r2["metadata"]["snapshot_generated_at"] == "2026-12-26T02:00:00Z"
    await client.close_session()


@pytest.mark.asyncio
async def test_server_dispatch_local_mode_all_tools(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "ragflow.db"
    _create_snapshot(db_path)

    monkeypatch.setenv("RAGFLOW_BACKEND_MODE", "local")
    monkeypatch.setenv("RAGFLOW_SQLITE_PATH", str(db_path))
    monkeypatch.setenv("RAGFLOW_EMBED_URL", "")
    server._ragflow_client = None

    try:
        out = await server.handle_call_tool("ragflow_list_datasets", {})
        assert json.loads(out[0].text)["data"][0]["name"] == "opnsense"

        out = await server.handle_call_tool("ragflow_list_documents", {"dataset_id": "ds1"})
        assert json.loads(out[0].text)["data"]["total"] == 2

        out = await server.handle_call_tool("ragflow_list_documents_by_name", {"dataset_name": "opnsense"})
        assert json.loads(out[0].text)["documents"]["data"]["total"] == 2

        out = await server.handle_call_tool("ragflow_get_chunks", {"dataset_id": "ds1", "document_id": "doc1"})
        assert json.loads(out[0].text)["data"]["total"] == 1

        out = await server.handle_call_tool(
            "ragflow_retrieval_by_name",
            {"dataset_names": ["opnsense"], "query": "unbound dns", "page_size": 5},
        )
        parsed = json.loads(out[0].text)
        assert parsed["retrieval_result"]["metadata"]["search_mode"] == "bm25_fallback"
        assert parsed["retrieval_result"]["data"]["chunks"][0]["document_keyword"] == "unbound.md"

        out = await server.handle_call_tool("ragflow_list_sessions", {})
        assert json.loads(out[0].text) == {}

        out = await server.handle_call_tool("ragflow_reset_session", {"dataset_id": "ds1"})
        assert "No active session" in out[0].text
    finally:
        if server._ragflow_client is not None:
            await server._ragflow_client.close_session()
        server._ragflow_client = None
