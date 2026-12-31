package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"sort"
	"time"

	"github.com/jackc/pgx/v5"
)

type Dataset struct {
	ID          string
	TenantID    string
	Name        string
	Description string
	EmbdID      string
	ChunkNum    int
	DocNum      int
	CreateTime  int64
	UpdateTime  int64
}

type Document struct {
	ID         string
	DatasetID  string
	Name       string
	Size       int64
	ChunkNum   int
	Run        string
	CreateTime int64
	UpdateTime int64
}

type ActivityState struct {
	ActiveParsingCount int
	ActiveDocNames     []string
	LastActivityUTC    time.Time
}

type PGSource struct {
	Datasets          []Dataset
	Documents         []Document
	ValidDocIDs       map[string]struct{}
	TotalChunkCount   int
	SourceFingerprint string
	ActiveParsing     int
	ActiveDocNames    []string
	LastActivityUTC   time.Time
}

// computeSourceFingerprint builds a deterministic SHA-256 digest covering only
// the scope exported into ragflow_ro (active knowledgebases and run='3' active documents).
func computeSourceFingerprint(datasets []Dataset, docs []Document) string {
	dsSorted := make([]Dataset, len(datasets))
	copy(dsSorted, datasets)
	sort.Slice(dsSorted, func(i, j int) bool {
		return dsSorted[i].ID < dsSorted[j].ID
	})

	docSorted := make([]Document, len(docs))
	copy(docSorted, docs)
	sort.Slice(docSorted, func(i, j int) bool {
		if docSorted[i].DatasetID != docSorted[j].DatasetID {
			return docSorted[i].DatasetID < docSorted[j].DatasetID
		}
		return docSorted[i].ID < docSorted[j].ID
	})

	h := sha256.New()
	for _, ds := range dsSorted {
		fmt.Fprintf(h, "KB|%s|%s|%s|%s|%d|%d|%d\n",
			ds.ID, ds.Name, ds.Description, ds.EmbdID, ds.ChunkNum, ds.DocNum, ds.UpdateTime)
	}
	for _, doc := range docSorted {
		fmt.Fprintf(h, "DOC|%s|%s|%s|%d|%d|%d\n",
			doc.ID, doc.DatasetID, doc.Name, doc.Size, doc.ChunkNum, doc.UpdateTime)
	}
	return hex.EncodeToString(h.Sum(nil))
}

func queryActivityState(ctx context.Context, q interface {
	QueryRow(context.Context, string, ...any) pgx.Row
	Query(context.Context, string, ...any) (pgx.Rows, error)
}) (*ActivityState, error) {
	state := &ActivityState{}
	recentCutoffMs := time.Now().UTC().Add(-24 * time.Hour).UnixMilli()

	var docRunning, taskRunningJoin, taskKBActive int
	if err := q.QueryRow(ctx, `
		SELECT
			(SELECT count(*) FROM document WHERE status = '1' AND run IN ('1', '5')),
			(SELECT count(*) FROM task t JOIN document d ON d.id = t.doc_id
			  WHERE d.status = '1' AND d.run IN ('1', '5')
			    AND t.progress >= 0 AND t.progress < 1),
			(SELECT count(*) FROM task
			  WHERE COALESCE(task_type, '') <> ''
			    AND progress >= 0 AND progress < 1
			    AND COALESCE(update_time, 0) >= $1)
	`, recentCutoffMs).Scan(&docRunning, &taskRunningJoin, &taskKBActive); err != nil {
		return nil, fmt.Errorf("query quiescence counts: %w", err)
	}
	state.ActiveParsingCount = docRunning + taskRunningJoin + taskKBActive

	if docRunning > 0 {
		rows, err := q.Query(ctx, `
			SELECT id, COALESCE(name, ''), COALESCE(run, '')
			FROM document
			WHERE status = '1' AND run IN ('1', '5')
			ORDER BY update_time DESC
			LIMIT 10
		`)
		if err == nil {
			defer rows.Close()
			for rows.Next() {
				var id, name, run string
				if scanErr := rows.Scan(&id, &name, &run); scanErr == nil {
					state.ActiveDocNames = append(state.ActiveDocNames, fmt.Sprintf("%s (%s, run=%s)", name, id, run))
				}
			}
		}
	}

	var maxUpdateMs int64
	if err := q.QueryRow(ctx, `
		SELECT GREATEST(
			COALESCE((SELECT max(update_time) FROM knowledgebase), 0),
			COALESCE((SELECT max(update_time) FROM document), 0),
			COALESCE((SELECT max(update_time) FROM task), 0),
			COALESCE((SELECT max(update_time) FROM file), 0),
			COALESCE((SELECT max(update_time) FROM conversation), 0)
		)
	`).Scan(&maxUpdateMs); err != nil {
		return nil, fmt.Errorf("query max activity timestamp: %w", err)
	}
	if maxUpdateMs > 0 {
		state.LastActivityUTC = time.UnixMilli(maxUpdateMs).UTC()
	}

	return state, nil
}

func fetchPostgresMetadata(ctx context.Context, dsn string) (*PGSource, error) {
	conn, err := pgx.Connect(ctx, dsn)
	if err != nil {
		return nil, fmt.Errorf("connect postgres: %w", err)
	}
	defer conn.Close(ctx)

	tx, err := conn.BeginTx(ctx, pgx.TxOptions{
		IsoLevel:   pgx.RepeatableRead,
		AccessMode: pgx.ReadOnly,
	})
	if err != nil {
		return nil, fmt.Errorf("begin read-only tx: %w", err)
	}
	defer tx.Rollback(ctx)

	src := &PGSource{
		ValidDocIDs: make(map[string]struct{}),
	}

	kbRows, err := tx.Query(ctx, `
		SELECT
			id,
			tenant_id,
			name,
			COALESCE(description, ''),
			COALESCE(embd_id, ''),
			chunk_num,
			doc_num,
			COALESCE(create_time, 0),
			COALESCE(update_time, 0)
		FROM knowledgebase
		WHERE status = '1'
		ORDER BY name
	`)
	if err != nil {
		return nil, fmt.Errorf("query knowledgebase: %w", err)
	}

	activeKBs := make(map[string]struct{})
	for kbRows.Next() {
		var ds Dataset
		if err := kbRows.Scan(
			&ds.ID,
			&ds.TenantID,
			&ds.Name,
			&ds.Description,
			&ds.EmbdID,
			&ds.ChunkNum,
			&ds.DocNum,
			&ds.CreateTime,
			&ds.UpdateTime,
		); err != nil {
			kbRows.Close()
			return nil, fmt.Errorf("scan knowledgebase: %w", err)
		}
		src.Datasets = append(src.Datasets, ds)
		activeKBs[ds.ID] = struct{}{}
		src.TotalChunkCount += ds.ChunkNum
	}
	kbRows.Close()
	if err := kbRows.Err(); err != nil {
		return nil, fmt.Errorf("iterate knowledgebase: %w", err)
	}

	docRows, err := tx.Query(ctx, `
		SELECT
			id,
			kb_id,
			COALESCE(name, ''),
			size,
			chunk_num,
			COALESCE(run, ''),
			COALESCE(create_time, 0),
			COALESCE(update_time, 0)
		FROM document
		WHERE status = '1' AND run = '3'
		ORDER BY kb_id, id
	`)
	if err != nil {
		return nil, fmt.Errorf("query document: %w", err)
	}

	for docRows.Next() {
		var doc Document
		if err := docRows.Scan(
			&doc.ID,
			&doc.DatasetID,
			&doc.Name,
			&doc.Size,
			&doc.ChunkNum,
			&doc.Run,
			&doc.CreateTime,
			&doc.UpdateTime,
		); err != nil {
			docRows.Close()
			return nil, fmt.Errorf("scan document: %w", err)
		}
		if _, ok := activeKBs[doc.DatasetID]; !ok {
			continue
		}
		src.Documents = append(src.Documents, doc)
		src.ValidDocIDs[doc.ID] = struct{}{}
	}
	docRows.Close()
	if err := docRows.Err(); err != nil {
		return nil, fmt.Errorf("iterate document: %w", err)
	}

	activity, err := queryActivityState(ctx, tx)
	if err != nil {
		return nil, err
	}
	src.ActiveParsing = activity.ActiveParsingCount
	src.ActiveDocNames = activity.ActiveDocNames
	src.LastActivityUTC = activity.LastActivityUTC
	src.SourceFingerprint = computeSourceFingerprint(src.Datasets, src.Documents)

	if err := tx.Commit(ctx); err != nil {
		return nil, fmt.Errorf("commit read-only tx: %w", err)
	}

	return src, nil
}

// fetchActivityAndQuiescence performs a lightweight anti-TOCTOU re-check immediately
// before shutting down the RAGFlow stack.
func fetchActivityAndQuiescence(ctx context.Context, dsn string) (*ActivityState, error) {
	conn, err := pgx.Connect(ctx, dsn)
	if err != nil {
		return nil, fmt.Errorf("connect postgres for re-check: %w", err)
	}
	defer conn.Close(ctx)

	tx, err := conn.BeginTx(ctx, pgx.TxOptions{
		IsoLevel:   pgx.RepeatableRead,
		AccessMode: pgx.ReadOnly,
	})
	if err != nil {
		return nil, fmt.Errorf("begin re-check tx: %w", err)
	}
	defer tx.Rollback(ctx)

	state, err := queryActivityState(ctx, tx)
	if err != nil {
		return nil, err
	}
	if err := tx.Commit(ctx); err != nil {
		return nil, fmt.Errorf("commit re-check tx: %w", err)
	}
	return state, nil
}
