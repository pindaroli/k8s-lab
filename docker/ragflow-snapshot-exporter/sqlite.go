package main

import (
	"context"
	"database/sql"
	"encoding/binary"
	"fmt"
	"math"
	"os"
	"strconv"
	"time"

	_ "github.com/asg017/sqlite-vec-go-bindings/ncruces"
	_ "github.com/ncruces/go-sqlite3/driver"
)

const snapshotSchemaVersion = "1"

type SnapshotStats struct {
	DatasetCount  int
	DocumentCount int
	ChunkCount    int
	VecCount      int
	GeneratedAt   string
}

func encodeFloat32LE(vec []float32) []byte {
	buf := make([]byte, len(vec)*4)
	for i, f := range vec {
		binary.LittleEndian.PutUint32(buf[i*4:], math.Float32bits(f))
	}
	return buf
}

func buildSQLiteSnapshot(
	ctx context.Context,
	outputPath string,
	pg *PGSource,
	chunks []Chunk,
	ragflowVersion string,
	infinityVersion string,
	embedModel string,
) (*SnapshotStats, error) {
	_ = os.Remove(outputPath)

	dsn := "file:" + outputPath + "?_pragma=journal_mode(DELETE)&_pragma=synchronous(OFF)"
	db, err := sql.Open("sqlite3", dsn)
	if err != nil {
		return nil, fmt.Errorf("open sqlite %s: %w", outputPath, err)
	}
	defer db.Close()

	db.SetMaxOpenConns(1)

	schema := `
CREATE TABLE snapshot_meta (
	key TEXT PRIMARY KEY,
	value TEXT
);

CREATE TABLE datasets (
	id TEXT PRIMARY KEY,
	name TEXT NOT NULL,
	description TEXT,
	embd_id TEXT,
	chunk_num INTEGER,
	doc_num INTEGER,
	create_time INTEGER,
	update_time INTEGER
);

CREATE TABLE documents (
	id TEXT PRIMARY KEY,
	dataset_id TEXT NOT NULL,
	name TEXT NOT NULL,
	size INTEGER,
	chunk_num INTEGER,
	run TEXT,
	create_time INTEGER,
	update_time INTEGER
);

CREATE TABLE chunks (
	rowid INTEGER PRIMARY KEY,
	id TEXT UNIQUE NOT NULL,
	dataset_id TEXT NOT NULL,
	document_id TEXT NOT NULL,
	document_name TEXT NOT NULL,
	content TEXT NOT NULL,
	important_keywords TEXT,
	page_num TEXT,
	positions TEXT,
	available INTEGER NOT NULL DEFAULT 1
);

CREATE VIRTUAL TABLE chunks_fts USING fts5(
	content,
	important_keywords,
	document_name,
	content='chunks',
	content_rowid='rowid',
	tokenize='unicode61 remove_diacritics 2'
);

CREATE VIRTUAL TABLE chunks_vec USING vec0(
	chunk_rowid INTEGER PRIMARY KEY,
	embedding float[1024] distance_metric=cosine
);

CREATE INDEX idx_documents_dataset_id ON documents(dataset_id);
CREATE INDEX idx_chunks_dataset_doc ON chunks(dataset_id, document_id);
CREATE INDEX idx_datasets_name_lower ON datasets(lower(name));
`
	if _, err := db.ExecContext(ctx, schema); err != nil {
		return nil, fmt.Errorf("create schema: %w", err)
	}

	tx, err := db.BeginTx(ctx, nil)
	if err != nil {
		return nil, fmt.Errorf("begin tx: %w", err)
	}
	defer tx.Rollback()

	dsStmt, err := tx.PrepareContext(ctx, `
		INSERT INTO datasets (id, name, description, embd_id, chunk_num, doc_num, create_time, update_time)
		VALUES (?, ?, ?, ?, ?, ?, ?, ?)
	`)
	if err != nil {
		return nil, fmt.Errorf("prepare dataset insert: %w", err)
	}

	for _, ds := range pg.Datasets {
		if _, err := dsStmt.ExecContext(ctx, ds.ID, ds.Name, ds.Description, ds.EmbdID, ds.ChunkNum, ds.DocNum, ds.CreateTime, ds.UpdateTime); err != nil {
			dsStmt.Close()
			return nil, fmt.Errorf("insert dataset %s: %w", ds.Name, err)
		}
	}
	dsStmt.Close()

	docStmt, err := tx.PrepareContext(ctx, `
		INSERT INTO documents (id, dataset_id, name, size, chunk_num, run, create_time, update_time)
		VALUES (?, ?, ?, ?, ?, ?, ?, ?)
	`)
	if err != nil {
		return nil, fmt.Errorf("prepare document insert: %w", err)
	}

	for _, doc := range pg.Documents {
		if _, err := docStmt.ExecContext(ctx, doc.ID, doc.DatasetID, doc.Name, doc.Size, doc.ChunkNum, doc.Run, doc.CreateTime, doc.UpdateTime); err != nil {
			docStmt.Close()
			return nil, fmt.Errorf("insert document %s: %w", doc.ID, err)
		}
	}
	docStmt.Close()

	chunkStmt, err := tx.PrepareContext(ctx, `
		INSERT INTO chunks (id, dataset_id, document_id, document_name, content, important_keywords, page_num, positions, available)
		VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
	`)
	if err != nil {
		return nil, fmt.Errorf("prepare chunk insert: %w", err)
	}

	vecStmt, err := tx.PrepareContext(ctx, `
		INSERT INTO chunks_vec (chunk_rowid, embedding)
		VALUES (?, ?)
	`)
	if err != nil {
		chunkStmt.Close()
		return nil, fmt.Errorf("prepare vec insert: %w", err)
	}

	for _, ch := range chunks {
		res, err := chunkStmt.ExecContext(
			ctx,
			ch.ID,
			ch.DatasetID,
			ch.DocumentID,
			ch.DocumentName,
			ch.Content,
			ch.ImportantKeywords,
			ch.PageNum,
			ch.Positions,
			ch.Available,
		)
		if err != nil {
			chunkStmt.Close()
			vecStmt.Close()
			return nil, fmt.Errorf("insert chunk %s: %w", ch.ID, err)
		}
		rowid, err := res.LastInsertId()
		if err != nil {
			chunkStmt.Close()
			vecStmt.Close()
			return nil, fmt.Errorf("last insert id for chunk %s: %w", ch.ID, err)
		}
		if _, err := vecStmt.ExecContext(ctx, rowid, encodeFloat32LE(ch.Embedding)); err != nil {
			chunkStmt.Close()
			vecStmt.Close()
			return nil, fmt.Errorf("insert vec for chunk %s: %w", ch.ID, err)
		}
	}
	chunkStmt.Close()
	vecStmt.Close()

	if _, err := tx.ExecContext(ctx, `INSERT INTO chunks_fts(chunks_fts) VALUES('rebuild')`); err != nil {
		return nil, fmt.Errorf("rebuild fts5: %w", err)
	}

	generatedAt := time.Now().UTC().Format(time.RFC3339)
	metaEntries := [][2]string{
		{"schema_version", snapshotSchemaVersion},
		{"generated_at", generatedAt},
		{"source_ragflow_version", ragflowVersion},
		{"source_infinity_version", infinityVersion},
		{"embed_model", embedModel},
		{"embed_dim", strconv.Itoa(embedDim)},
		{"dataset_count", strconv.Itoa(len(pg.Datasets))},
		{"document_count", strconv.Itoa(len(pg.Documents))},
		{"chunk_count", strconv.Itoa(len(chunks))},
	}

	metaStmt, err := tx.PrepareContext(ctx, `INSERT INTO snapshot_meta (key, value) VALUES (?, ?)`)
	if err != nil {
		return nil, fmt.Errorf("prepare meta insert: %w", err)
	}

	for _, kv := range metaEntries {
		if _, err := metaStmt.ExecContext(ctx, kv[0], kv[1]); err != nil {
			metaStmt.Close()
			return nil, fmt.Errorf("insert meta %s: %w", kv[0], err)
		}
	}
	metaStmt.Close()

	if err := tx.Commit(); err != nil {
		return nil, fmt.Errorf("commit sqlite tx: %w", err)
	}
	if err := db.Close(); err != nil {
		return nil, fmt.Errorf("close write db: %w", err)
	}

	// Open a fresh connection for final optimization, integrity check, and parity counts.
	checkDB, err := sql.Open("sqlite3", "file:"+outputPath+"?_pragma=journal_mode(DELETE)")
	if err != nil {
		return nil, fmt.Errorf("reopen sqlite for check: %w", err)
	}
	defer checkDB.Close()
	checkDB.SetMaxOpenConns(1)

	if _, err := checkDB.ExecContext(ctx, `PRAGMA optimize`); err != nil {
		return nil, fmt.Errorf("optimize: %w", err)
	}

	var integrity string
	if err := checkDB.QueryRowContext(ctx, `PRAGMA integrity_check`).Scan(&integrity); err != nil {
		return nil, fmt.Errorf("integrity_check query: %w", err)
	}
	if integrity != "ok" {
		return nil, fmt.Errorf("sqlite integrity_check failed: %s", integrity)
	}

	stats := &SnapshotStats{GeneratedAt: generatedAt}
	if err := checkDB.QueryRowContext(ctx, `SELECT count(*) FROM datasets`).Scan(&stats.DatasetCount); err != nil {
		return nil, fmt.Errorf("count datasets: %w", err)
	}
	if err := checkDB.QueryRowContext(ctx, `SELECT count(*) FROM documents`).Scan(&stats.DocumentCount); err != nil {
		return nil, fmt.Errorf("count documents: %w", err)
	}
	if err := checkDB.QueryRowContext(ctx, `SELECT count(*) FROM chunks`).Scan(&stats.ChunkCount); err != nil {
		return nil, fmt.Errorf("count chunks: %w", err)
	}
	if err := checkDB.QueryRowContext(ctx, `SELECT count(*) FROM chunks_vec`).Scan(&stats.VecCount); err != nil {
		return nil, fmt.Errorf("count chunks_vec: %w", err)
	}

	return stats, nil
}

func verifyParity(pg *PGSource, stats *SnapshotStats) error {
	if stats.DatasetCount != len(pg.Datasets) {
		return fmt.Errorf("dataset count mismatch: sqlite=%d postgres=%d", stats.DatasetCount, len(pg.Datasets))
	}
	if stats.DocumentCount != len(pg.Documents) {
		return fmt.Errorf("document count mismatch: sqlite=%d postgres=%d", stats.DocumentCount, len(pg.Documents))
	}
	if stats.ChunkCount != pg.TotalChunkCount {
		return fmt.Errorf("chunk count mismatch: sqlite=%d postgres=%d", stats.ChunkCount, pg.TotalChunkCount)
	}
	if stats.VecCount != stats.ChunkCount {
		return fmt.Errorf("vector count mismatch: chunks_vec=%d chunks=%d", stats.VecCount, stats.ChunkCount)
	}
	return nil
}
