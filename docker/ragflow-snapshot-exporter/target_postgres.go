package main

import (
	"context"
	"encoding/binary"
	"errors"
	"fmt"
	"math"
	"strconv"
	"time"

	"github.com/jackc/pgx/v5"
)

// Fixed session-level advisory lock ID to serialize scheduled CronJobs and manual Jobs.
const exporterAdvisoryLockID int64 = 7420918451234567

var errExporterLockBusy = errors.New("another exporter run in progress")

// encodePGVectorBinary encodes a float32 slice into pgvector's wire binary format
// (int16 dim, int16 unused=0, followed by big-endian IEEE-754 float32 values),
// required by pgx v5 CopyFrom binary protocol.
func encodePGVectorBinary(vec []float32) []byte {
	if len(vec) == 0 {
		return nil
	}
	buf := make([]byte, 4+4*len(vec))
	binary.BigEndian.PutUint16(buf[0:2], uint16(len(vec)))
	binary.BigEndian.PutUint16(buf[2:4], 0)
	for i, v := range vec {
		binary.BigEndian.PutUint32(buf[4+4*i:8+4*i], math.Float32bits(v))
	}
	return buf
}

func tryAcquireAdvisoryLock(ctx context.Context, conn *pgx.Conn) (bool, error) {
	var locked bool
	if err := conn.QueryRow(ctx, `SELECT pg_try_advisory_lock($1)`, exporterAdvisoryLockID).Scan(&locked); err != nil {
		return false, fmt.Errorf("pg_try_advisory_lock: %w", err)
	}
	return locked, nil
}

func acquireAdvisoryLock(ctx context.Context, conn *pgx.Conn, wait bool, waitTimeout time.Duration) error {
	deadline := time.Now().Add(waitTimeout)
	for {
		locked, err := tryAcquireAdvisoryLock(ctx, conn)
		if err != nil {
			return err
		}
		if locked {
			return nil
		}
		if !wait || time.Now().After(deadline) {
			return errExporterLockBusy
		}
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-time.After(2 * time.Second):
		}
	}
}

func fetchTargetFingerprint(ctx context.Context, conn *pgx.Conn) (string, error) {
	var regclass *string
	if err := conn.QueryRow(ctx, `SELECT to_regclass('snapshot_meta')::text`).Scan(&regclass); err != nil {
		return "", fmt.Errorf("check snapshot_meta existence: %w", err)
	}
	if regclass == nil || *regclass == "" {
		return "", nil
	}
	var fp string
	err := conn.QueryRow(ctx, `SELECT value FROM snapshot_meta WHERE key = 'source_fingerprint'`).Scan(&fp)
	if errors.Is(err, pgx.ErrNoRows) {
		return "", nil
	}
	if err != nil {
		return "", fmt.Errorf("read source_fingerprint: %w", err)
	}
	return fp, nil
}

func writePostgresSnapshot(
	ctx context.Context,
	targetDSN string,
	pg *PGSource,
	chunks []Chunk,
	ragflowVersion string,
	infinityVersion string,
	embedModel string,
) (*SnapshotStats, error) {
	conn, err := pgx.Connect(ctx, targetDSN)
	if err != nil {
		return nil, fmt.Errorf("connect target postgres: %w", err)
	}
	defer conn.Close(ctx)
	return writePostgresSnapshotWithConn(ctx, conn, pg, chunks, ragflowVersion, infinityVersion, embedModel)
}

func writePostgresSnapshotWithConn(
	ctx context.Context,
	conn *pgx.Conn,
	pg *PGSource,
	chunks []Chunk,
	ragflowVersion string,
	infinityVersion string,
	embedModel string,
) (*SnapshotStats, error) {
	schemaDDL := `
CREATE TABLE IF NOT EXISTS snapshot_meta (
	key TEXT PRIMARY KEY,
	value TEXT
);

CREATE TABLE IF NOT EXISTS datasets (
	id TEXT PRIMARY KEY,
	name TEXT NOT NULL,
	description TEXT,
	embd_id TEXT,
	chunk_num INTEGER,
	doc_num INTEGER,
	create_time BIGINT,
	update_time BIGINT
);

CREATE TABLE IF NOT EXISTS documents (
	id TEXT PRIMARY KEY,
	dataset_id TEXT NOT NULL,
	name TEXT NOT NULL,
	size BIGINT,
	chunk_num INTEGER,
	run TEXT,
	create_time BIGINT,
	update_time BIGINT
);

CREATE TABLE IF NOT EXISTS chunks (
	id TEXT PRIMARY KEY,
	dataset_id TEXT NOT NULL,
	document_id TEXT NOT NULL,
	document_name TEXT NOT NULL,
	content TEXT NOT NULL,
	important_keywords TEXT,
	page_num TEXT,
	positions TEXT,
	available INTEGER NOT NULL DEFAULT 1,
	embedding vector(1024),
	fts_doc tsvector
);

CREATE INDEX IF NOT EXISTS idx_documents_dataset_id ON documents(dataset_id);
CREATE INDEX IF NOT EXISTS idx_chunks_dataset_doc ON chunks(dataset_id, document_id);
CREATE INDEX IF NOT EXISTS idx_datasets_name_lower ON datasets(lower(name));
CREATE INDEX IF NOT EXISTS idx_chunks_fts_gin ON chunks USING GIN (fts_doc);
CREATE INDEX IF NOT EXISTS idx_chunks_embedding_hnsw ON chunks USING hnsw (embedding vector_cosine_ops);
`
	if _, err := conn.Exec(ctx, schemaDDL); err != nil {
		return nil, fmt.Errorf("ensure target pg schema: %w", err)
	}

	tx, err := conn.Begin(ctx)
	if err != nil {
		return nil, fmt.Errorf("begin target pg tx: %w", err)
	}
	defer tx.Rollback(ctx)

	// NOTE: In PostgreSQL, TRUNCATE TABLE acquires an ACCESS EXCLUSIVE lock for the
	// entire transaction duration (~14-22s, blocking concurrent SELECTs from ragflow-mcp).
	// The dirty-check fast path ensures this lock is only taken when source data actually changed.
	if _, err := tx.Exec(ctx, `TRUNCATE TABLE chunks, documents, datasets, snapshot_meta`); err != nil {
		return nil, fmt.Errorf("truncate target tables: %w", err)
	}

	dsRows := make([][]any, 0, len(pg.Datasets))
	for _, ds := range pg.Datasets {
		dsRows = append(dsRows, []any{ds.ID, ds.Name, ds.Description, ds.EmbdID, ds.ChunkNum, ds.DocNum, ds.CreateTime, ds.UpdateTime})
	}
	if _, err := tx.CopyFrom(
		ctx,
		pgx.Identifier{"datasets"},
		[]string{"id", "name", "description", "embd_id", "chunk_num", "doc_num", "create_time", "update_time"},
		pgx.CopyFromRows(dsRows),
	); err != nil {
		return nil, fmt.Errorf("copy datasets: %w", err)
	}

	docRows := make([][]any, 0, len(pg.Documents))
	for _, doc := range pg.Documents {
		docRows = append(docRows, []any{doc.ID, doc.DatasetID, doc.Name, doc.Size, doc.ChunkNum, doc.Run, doc.CreateTime, doc.UpdateTime})
	}
	if _, err := tx.CopyFrom(
		ctx,
		pgx.Identifier{"documents"},
		[]string{"id", "dataset_id", "name", "size", "chunk_num", "run", "create_time", "update_time"},
		pgx.CopyFromRows(docRows),
	); err != nil {
		return nil, fmt.Errorf("copy documents: %w", err)
	}

	chunkRows := make([][]any, 0, len(chunks))
	for _, ch := range chunks {
		chunkRows = append(chunkRows, []any{
			ch.ID,
			ch.DatasetID,
			ch.DocumentID,
			ch.DocumentName,
			ch.Content,
			ch.ImportantKeywords,
			ch.PageNum,
			ch.Positions,
			ch.Available,
			encodePGVectorBinary(ch.Embedding),
		})
	}
	if _, err := tx.CopyFrom(
		ctx,
		pgx.Identifier{"chunks"},
		[]string{"id", "dataset_id", "document_id", "document_name", "content", "important_keywords", "page_num", "positions", "available", "embedding"},
		pgx.CopyFromRows(chunkRows),
	); err != nil {
		return nil, fmt.Errorf("copy chunks: %w", err)
	}

	// Populate tsvector using simple + unaccent for exact IT/EN lexical parity with FTS5 unicode61 remove_diacritics
	if _, err := tx.Exec(ctx, `
		UPDATE chunks SET fts_doc =
			setweight(to_tsvector('simple', unaccent(coalesce(document_name, ''))), 'A') ||
			setweight(to_tsvector('simple', unaccent(coalesce(important_keywords, ''))), 'B') ||
			setweight(to_tsvector('simple', unaccent(coalesce(content, ''))), 'C')
	`); err != nil {
		return nil, fmt.Errorf("populate fts_doc: %w", err)
	}

	generatedAt := time.Now().UTC().Format(time.RFC3339)
	metaEntries := [][]any{
		{"schema_version", "2-pgvector"},
		{"generated_at", generatedAt},
		{"source_ragflow_version", ragflowVersion},
		{"source_infinity_version", infinityVersion},
		{"embed_model", embedModel},
		{"embed_dim", strconv.Itoa(embedDim)},
		{"dataset_count", strconv.Itoa(len(pg.Datasets))},
		{"document_count", strconv.Itoa(len(pg.Documents))},
		{"chunk_count", strconv.Itoa(len(chunks))},
		{"source_fingerprint", pg.SourceFingerprint},
	}
	if _, err := tx.CopyFrom(
		ctx,
		pgx.Identifier{"snapshot_meta"},
		[]string{"key", "value"},
		pgx.CopyFromRows(metaEntries),
	); err != nil {
		return nil, fmt.Errorf("copy snapshot_meta: %w", err)
	}

	stats := &SnapshotStats{GeneratedAt: generatedAt}
	if err := tx.QueryRow(ctx, `SELECT count(*) FROM datasets`).Scan(&stats.DatasetCount); err != nil {
		return nil, fmt.Errorf("count datasets: %w", err)
	}
	if err := tx.QueryRow(ctx, `SELECT count(*) FROM documents`).Scan(&stats.DocumentCount); err != nil {
		return nil, fmt.Errorf("count documents: %w", err)
	}
	if err := tx.QueryRow(ctx, `SELECT count(*) FROM chunks`).Scan(&stats.ChunkCount); err != nil {
		return nil, fmt.Errorf("count chunks: %w", err)
	}
	if err := tx.QueryRow(ctx, `SELECT count(*) FROM chunks WHERE embedding IS NOT NULL`).Scan(&stats.VecCount); err != nil {
		return nil, fmt.Errorf("count embeddings: %w", err)
	}

	if err := verifyParity(pg, stats); err != nil {
		return nil, fmt.Errorf("in-tx parity gate failed (rolling back): %w", err)
	}

	if err := tx.Commit(ctx); err != nil {
		return nil, fmt.Errorf("commit target pg tx: %w", err)
	}

	_, _ = conn.Exec(ctx, `ANALYZE datasets, documents, chunks, snapshot_meta`)
	return stats, nil
}
