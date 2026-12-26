package main

import (
	"context"
	"database/sql"
	"encoding/json"
	"math"
	"path/filepath"
	"testing"
)

func makeTestVec(seed float32) []float32 {
	v := make([]float32, embedDim)
	for i := range v {
		v[i] = seed + float32(i)*0.0001
	}
	return v
}

func TestParseInfinityRowAndFilters(t *testing.T) {
	vec := makeTestVec(0.01)
	vecJSON, err := json.Marshal(vec)
	if err != nil {
		t.Fatal(err)
	}

	validDocs := map[string]struct{}{"doc-1": {}}

	// Normal row
	row := []map[string]any{
		{"id": "chk-1"},
		{"doc_id": "doc-1"},
		{"kb_id": "kb-1"},
		{"docnm": "manual.md"},
		{"content": "Unbound DNS host override"},
		{"important_keywords": "unbound dns"},
		{"page_num_int": "00000001"},
		{"position_int": "00000001_00000000"},
		{"available_int": float64(1)},
		{"q_1024_vec": string(vecJSON)},
		{"knowledge_graph_kwd": ""},
	}
	ch, skip, err := parseInfinityRow(row, validDocs)
	if err != nil || skip {
		t.Fatalf("expected valid row, got skip=%v err=%v", skip, err)
	}
	if ch.ID != "chk-1" || len(ch.Embedding) != embedDim {
		t.Fatalf("unexpected chunk parsed: id=%s dim=%d", ch.ID, len(ch.Embedding))
	}

	// Tombstone row (empty doc_id + doc_deleted)
	tombstone := []map[string]any{
		{"id": "tomb-1"},
		{"doc_id": ""},
		{"knowledge_graph_kwd": "doc_deleted"},
	}
	_, skip, err = parseInfinityRow(tombstone, validDocs)
	if err != nil || !skip {
		t.Fatalf("expected tombstone skip=true err=nil, got skip=%v err=%v", skip, err)
	}

	// Invalid NaN vector
	if _, err := parseEmbedding([]any{math.NaN()}); err == nil {
		t.Fatalf("expected error on invalid vector")
	}

	// Wrong dimension vector
	if _, err := parseEmbedding("[0.1, 0.2, 0.3]"); err == nil {
		t.Fatalf("expected error on wrong vector dimension")
	}
}

func TestBuildSQLiteSnapshotAndParity(t *testing.T) {
	dir := t.TempDir()
	dbPath := filepath.Join(dir, "ragflow.db")

	pg := &PGSource{
		Datasets: []Dataset{
			{ID: "kb-1", TenantID: "t-1", Name: "opnsense", Description: "OPNsense docs", EmbdID: "bge-m3", ChunkNum: 2, DocNum: 1},
		},
		Documents: []Document{
			{ID: "doc-1", DatasetID: "kb-1", Name: "unbound.md", Size: 1024, ChunkNum: 2, Run: "3"},
		},
		ValidDocIDs:     map[string]struct{}{"doc-1": {}},
		TotalChunkCount: 2,
	}

	chunks := []Chunk{
		{
			ID: "c1", DatasetID: "kb-1", DocumentID: "doc-1", DocumentName: "unbound.md",
			Content: "Configure Unbound DNS host override in OPNsense", ImportantKeywords: "unbound dns",
			PageNum: "1", Positions: "1", Available: 1, Embedding: makeTestVec(0.01),
		},
		{
			ID: "c2", DatasetID: "kb-1", DocumentID: "doc-1", DocumentName: "zfs.md",
			Content: "ZFS snapshot replication task schedule", ImportantKeywords: "zfs snapshot",
			PageNum: "2", Positions: "2", Available: 1, Embedding: makeTestVec(0.50),
		},
	}

	stats, err := buildSQLiteSnapshot(context.Background(), dbPath, pg, chunks, "v0.27.1", "v0.7.3", "bge-m3")
	if err != nil {
		t.Fatalf("buildSQLiteSnapshot failed: %v", err)
	}
	if err := verifyParity(pg, stats); err != nil {
		t.Fatalf("verifyParity failed: %v", err)
	}

	// Verify parity failure detection
	badStats := *stats
	badStats.ChunkCount = 1
	if err := verifyParity(pg, &badStats); err == nil {
		t.Fatalf("expected parity error when chunk counts differ")
	}

	// Verify FTS5 & sqlite-vec queries work
	db, err := sql.Open("sqlite3", "file:"+dbPath+"?mode=ro")
	if err != nil {
		t.Fatalf("open ro db: %v", err)
	}
	defer db.Close()

	var ftsHits int
	if err := db.QueryRow(`SELECT count(*) FROM chunks_fts WHERE chunks_fts MATCH 'unbound'`).Scan(&ftsHits); err != nil || ftsHits != 1 {
		t.Fatalf("expected 1 fts hit for 'unbound', got %d (err=%v)", ftsHits, err)
	}

	var matchedRowID int64
	var dist float64
	err = db.QueryRow(
		`SELECT chunk_rowid, distance FROM chunks_vec WHERE embedding MATCH ? ORDER BY distance LIMIT 1`,
		encodeFloat32LE(makeTestVec(0.01)),
	).Scan(&matchedRowID, &dist)
	if err != nil {
		t.Fatalf("vec query failed: %v", err)
	}
	if matchedRowID != 1 || dist > 1e-4 {
		t.Fatalf("unexpected top vec match: rowid=%d dist=%f", matchedRowID, dist)
	}
}
