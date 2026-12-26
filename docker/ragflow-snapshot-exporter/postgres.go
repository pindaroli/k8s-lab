package main

import (
	"context"
	"fmt"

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

type PGSource struct {
	Datasets        []Dataset
	Documents       []Document
	ValidDocIDs     map[string]struct{}
	TotalChunkCount int
}

func fetchPostgresMetadata(ctx context.Context, dsn string) (*PGSource, error) {
	conn, err := pgx.Connect(ctx, dsn)
	if err != nil {
		return nil, fmt.Errorf("connect postgres: %w", err)
	}
	defer conn.Close(ctx)

	src := &PGSource{
		ValidDocIDs: make(map[string]struct{}),
	}

	kbRows, err := conn.Query(ctx, `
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
	defer kbRows.Close()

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
			return nil, fmt.Errorf("scan knowledgebase: %w", err)
		}
		src.Datasets = append(src.Datasets, ds)
		activeKBs[ds.ID] = struct{}{}
		src.TotalChunkCount += ds.ChunkNum
	}
	if err := kbRows.Err(); err != nil {
		return nil, fmt.Errorf("iterate knowledgebase: %w", err)
	}

	docRows, err := conn.Query(ctx, `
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
	defer docRows.Close()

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
			return nil, fmt.Errorf("scan document: %w", err)
		}
		if _, ok := activeKBs[doc.DatasetID]; !ok {
			continue
		}
		src.Documents = append(src.Documents, doc)
		src.ValidDocIDs[doc.ID] = struct{}{}
	}
	if err := docRows.Err(); err != nil {
		return nil, fmt.Errorf("iterate document: %w", err)
	}

	return src, nil
}
