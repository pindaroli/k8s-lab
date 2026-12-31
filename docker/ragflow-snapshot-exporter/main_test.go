package main

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"math"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"reflect"
	"strings"
	"sync"
	"testing"
	"time"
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

func TestComputeSourceFingerprintDeterministic(t *testing.T) {
	dsA := []Dataset{
		{ID: "kb-2", Name: "truenas", ChunkNum: 10, DocNum: 2, UpdateTime: 100},
		{ID: "kb-1", Name: "opnsense", ChunkNum: 5, DocNum: 1, UpdateTime: 200},
	}
	dsB := []Dataset{dsA[1], dsA[0]}

	docsA := []Document{
		{ID: "d2", DatasetID: "kb-1", Name: "b.md", Size: 20, ChunkNum: 2, UpdateTime: 201},
		{ID: "d1", DatasetID: "kb-1", Name: "a.md", Size: 10, ChunkNum: 3, UpdateTime: 200},
	}
	docsB := []Document{docsA[1], docsA[0]}

	fp1 := computeSourceFingerprint(dsA, docsA)
	fp2 := computeSourceFingerprint(dsB, docsB)
	if fp1 == "" || fp1 != fp2 {
		t.Fatalf("expected identical deterministic fingerprint, got %q vs %q", fp1, fp2)
	}

	docsModified := []Document{docsA[0], docsA[1]}
	docsModified[0].UpdateTime = 999
	fp3 := computeSourceFingerprint(dsA, docsModified)
	if fp3 == fp1 {
		t.Fatalf("expected fingerprint to change when document update_time changes")
	}
}

func TestEmptyDatasetWithoutInfinityTable(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/databases/default_db/tables" {
			_ = json.NewEncoder(w).Encode(map[string]any{"error_code": 0, "table_names": []string{}})
			return
		}
		http.NotFound(w, r)
	}))
	defer srv.Close()

	// Empty dataset (chunk_num == 0) must be skipped cleanly
	pgEmpty := &PGSource{
		Datasets: []Dataset{{ID: "kb-empty", TenantID: "t1", Name: "empty_kb", ChunkNum: 0}},
	}
	chunks, err := fetchAllInfinityChunks(context.Background(), srv.Client(), srv.URL, pgEmpty)
	if err != nil {
		t.Fatalf("expected empty dataset to be skipped, got err: %v", err)
	}
	if len(chunks) != 0 {
		t.Fatalf("expected 0 chunks, got %d", len(chunks))
	}

	// Non-empty dataset (chunk_num > 0) without table MUST fail
	pgNonEmpty := &PGSource{
		Datasets: []Dataset{{ID: "kb-missing", TenantID: "t1", Name: "broken_kb", ChunkNum: 5}},
	}
	if _, err := fetchAllInfinityChunks(context.Background(), srv.Client(), srv.URL, pgNonEmpty); err == nil {
		t.Fatalf("expected error for missing Infinity table when chunk_num > 0")
	}
}

type fakeK8s struct {
	state       *StackState
	stateErr    error
	shutdowns   int
	shutdownErr error
	lastCJ      string
}

func (f *fakeK8s) GetStackState(_ context.Context) (*StackState, error) {
	return f.state, f.stateErr
}

func (f *fakeK8s) ShutdownStackOrdered(_ context.Context, cronJobName string) error {
	f.shutdowns++
	f.lastCJ = cronJobName
	return f.shutdownErr
}

func TestRunExporterDirtyCheckHitAndMiss(t *testing.T) {
	fetchCalled := 0
	writeCalled := 0
	pg := &PGSource{
		SourceFingerprint: "abc123",
		LastActivityUTC:   time.Now().UTC(),
	}

	// Dirty-check HIT
	code, err := runExporter(context.Background(), exporterConfig{
		TargetMode:  "postgres",
		OnlyIfDirty: true,
	}, exporterDeps{
		FetchSource:   func(context.Context) (*PGSource, error) { return pg, nil },
		FetchTargetFP: func(context.Context) (string, error) { return "abc123", nil },
		FetchChunks: func(context.Context, *PGSource) ([]Chunk, error) {
			fetchCalled++
			return nil, nil
		},
		WriteSnapshot: func(context.Context, *PGSource, []Chunk) (*SnapshotStats, error) {
			writeCalled++
			return &SnapshotStats{}, nil
		},
	})
	if err != nil || code != 0 || fetchCalled != 0 || writeCalled != 0 {
		t.Fatalf("expected clean dirty-check hit skip, got code=%d err=%v fetch=%d write=%d", code, err, fetchCalled, writeCalled)
	}

	// Dirty-check MISS
	code, err = runExporter(context.Background(), exporterConfig{
		TargetMode:  "postgres",
		OnlyIfDirty: true,
	}, exporterDeps{
		FetchSource:   func(context.Context) (*PGSource, error) { return pg, nil },
		FetchTargetFP: func(context.Context) (string, error) { return "different", nil },
		FetchChunks: func(context.Context, *PGSource) ([]Chunk, error) {
			fetchCalled++
			return nil, nil
		},
		WriteSnapshot: func(context.Context, *PGSource, []Chunk) (*SnapshotStats, error) {
			writeCalled++
			return &SnapshotStats{}, nil
		},
	})
	if err != nil || code != 0 || fetchCalled != 1 || writeCalled != 1 {
		t.Fatalf("expected dirty-check miss to fetch & write, got code=%d err=%v fetch=%d write=%d", code, err, fetchCalled, writeCalled)
	}
}

func TestRunExporterQuiescenceBusy(t *testing.T) {
	fk := &fakeK8s{state: &StackState{Replicas: 1, ReadyReplicas: 1, HasPod: true, PodLastStart: time.Now().Add(-4 * time.Hour)}}
	pg := &PGSource{ActiveParsing: 2, ActiveDocNames: []string{"doc.pdf (id1, run=1)"}, LastActivityUTC: time.Now().Add(-4 * time.Hour)}

	// CronJob mode: exit 0 skip, no shutdown
	code, err := runExporter(context.Background(), exporterConfig{
		TargetMode:       "postgres",
		SkipIfDown:       true,
		FailIfBusy:       false,
		AutoShutdownIdle: 2 * time.Hour,
	}, exporterDeps{
		K8s:         fk,
		FetchSource: func(context.Context) (*PGSource, error) { return pg, nil },
	})
	if err != nil || code != 0 || fk.shutdowns != 0 {
		t.Fatalf("expected exit 0 skip when busy, got code=%d err=%v shutdowns=%d", code, err, fk.shutdowns)
	}

	// Manual mode: exit 3
	code, err = runExporter(context.Background(), exporterConfig{
		TargetMode: "postgres",
		FailIfBusy: true,
	}, exporterDeps{
		FetchSource: func(context.Context) (*PGSource, error) { return pg, nil },
	})
	if err == nil || code != exitCodeBusy {
		t.Fatalf("expected exit code 3 with --fail-if-busy, got code=%d err=%v", code, err)
	}
}

func TestRunExporterAdvisoryLockBusy(t *testing.T) {
	sourceCalled := false
	code, err := runExporter(context.Background(), exporterConfig{
		TargetMode: "postgres",
	}, exporterDeps{
		AcquireLock: func(context.Context) (func(), error) {
			return nil, errExporterLockBusy
		},
		FetchSource: func(context.Context) (*PGSource, error) {
			sourceCalled = true
			return &PGSource{}, nil
		},
	})
	if err != nil || code != 0 || sourceCalled {
		t.Fatalf("expected clean skip on busy advisory lock, got code=%d err=%v sourceCalled=%v", code, err, sourceCalled)
	}
}

func TestRunExporterStartupGuardsAndIdleCalculation(t *testing.T) {
	now := time.Date(2026, 12, 31, 16, 0, 0, 0, time.UTC)

	// Pod pending / readyReplicas == 0 -> skip, no shutdown
	fkPending := &fakeK8s{state: &StackState{Replicas: 1, ReadyReplicas: 0, HasPod: true, PodLastStart: time.Time{}}}
	code, err := runExporter(context.Background(), exporterConfig{
		TargetMode:       "postgres",
		SkipIfDown:       true,
		AutoShutdownIdle: 2 * time.Hour,
	}, exporterDeps{
		Now: func() time.Time { return now },
		K8s: fkPending,
	})
	if err != nil || code != 0 || fkPending.shutdowns != 0 {
		t.Fatalf("expected startup fail-safe skip, got code=%d err=%v shutdowns=%d", code, err, fkPending.shutdowns)
	}

	// Docs 3 days old, but pod started 5m ago -> max(podStart, dbActivity) keeps it alive!
	fkFreshPod := &fakeK8s{state: &StackState{Replicas: 1, ReadyReplicas: 1, HasPod: true, PodLastStart: now.Add(-5 * time.Minute)}}
	code, err = runExporter(context.Background(), exporterConfig{
		TargetMode:       "postgres",
		OnlyIfDirty:      true,
		AutoShutdownIdle: 2 * time.Hour,
	}, exporterDeps{
		Now: func() time.Time { return now },
		K8s: fkFreshPod,
		FetchSource: func(context.Context) (*PGSource, error) {
			return &PGSource{SourceFingerprint: "fp1", LastActivityUTC: now.Add(-72 * time.Hour)}, nil
		},
		FetchTargetFP: func(context.Context) (string, error) { return "fp1", nil },
	})
	if err != nil || code != 0 || fkFreshPod.shutdowns != 0 {
		t.Fatalf("expected no shutdown for recently booted pod, got code=%d err=%v shutdowns=%d", code, err, fkFreshPod.shutdowns)
	}

	// Re-check anti-TOCTOU detects fresh activity -> abort shutdown
	fkIdle := &fakeK8s{state: &StackState{Replicas: 1, ReadyReplicas: 1, HasPod: true, PodLastStart: now.Add(-3 * time.Hour)}}
	code, err = runExporter(context.Background(), exporterConfig{
		TargetMode:       "postgres",
		OnlyIfDirty:      true,
		AutoShutdownIdle: 2 * time.Hour,
		CronJobName:      "ragflow-snapshot-exporter",
	}, exporterDeps{
		Now: func() time.Time { return now },
		K8s: fkIdle,
		FetchSource: func(context.Context) (*PGSource, error) {
			return &PGSource{SourceFingerprint: "fp1", LastActivityUTC: now.Add(-3 * time.Hour)}, nil
		},
		FetchTargetFP: func(context.Context) (string, error) { return "fp1", nil },
		ReCheckActivity: func(context.Context) (*ActivityState, error) {
			return &ActivityState{ActiveParsingCount: 0, LastActivityUTC: now.Add(-10 * time.Second)}, nil
		},
	})
	if err != nil || code != 0 || fkIdle.shutdowns != 0 {
		t.Fatalf("expected TOCTOU abort, got code=%d err=%v shutdowns=%d", code, err, fkIdle.shutdowns)
	}

	// Sync failure -> MUST NOT shut down
	fkSyncFail := &fakeK8s{state: &StackState{Replicas: 1, ReadyReplicas: 1, HasPod: true, PodLastStart: now.Add(-3 * time.Hour)}}
	code, err = runExporter(context.Background(), exporterConfig{
		TargetMode:       "postgres",
		OnlyIfDirty:      true,
		AutoShutdownIdle: 2 * time.Hour,
	}, exporterDeps{
		Now: func() time.Time { return now },
		K8s: fkSyncFail,
		FetchSource: func(context.Context) (*PGSource, error) {
			return &PGSource{SourceFingerprint: "fp-new", LastActivityUTC: now.Add(-3 * time.Hour)}, nil
		},
		FetchTargetFP: func(context.Context) (string, error) { return "fp-old", nil },
		FetchChunks:   func(context.Context, *PGSource) ([]Chunk, error) { return nil, nil },
		WriteSnapshot: func(context.Context, *PGSource, []Chunk) (*SnapshotStats, error) {
			return nil, errors.New("db write failed")
		},
	})
	if err == nil || code == 0 || fkSyncFail.shutdowns != 0 {
		t.Fatalf("expected error and no shutdown on sync failure, got code=%d err=%v shutdowns=%d", code, err, fkSyncFail.shutdowns)
	}
}

func TestShutdownStackOrderedCalls(t *testing.T) {
	var mu sync.Mutex
	var calls []string
	podPollCount := 0

	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		calls = append(calls, r.Method+" "+r.URL.Path)
		mu.Unlock()

		switch {
		case r.Method == http.MethodGet && strings.HasSuffix(r.URL.Path, "/pods"):
			podPollCount++
			if podPollCount == 1 {
				_ = json.NewEncoder(w).Encode(map[string]any{"items": []map[string]any{{"metadata": map[string]any{"name": "ragflow-abc"}}}})
			} else {
				_ = json.NewEncoder(w).Encode(map[string]any{"items": []map[string]any{}})
			}
		case r.Method == http.MethodPatch:
			w.WriteHeader(http.StatusOK)
			_, _ = w.Write([]byte(`{}`))
		default:
			http.NotFound(w, r)
		}
	}))
	defer srv.Close()

	client := newK8sClient(srv.URL, "ragflow-system", "test-token", srv.Client())
	client.waitTimeout = 5 * time.Second
	client.pollInterval = 10 * time.Millisecond

	if err := client.ShutdownStackOrdered(context.Background(), "ragflow-snapshot-exporter"); err != nil {
		t.Fatalf("ShutdownStackOrdered failed: %v", err)
	}

	want := []string{
		"PATCH /apis/apps/v1/namespaces/ragflow-system/deployments/ragflow/scale",
		"GET /api/v1/namespaces/ragflow-system/pods",
		"GET /api/v1/namespaces/ragflow-system/pods",
		"PATCH /apis/apps/v1/namespaces/ragflow-system/statefulsets/ragflow-infinity/scale",
		"PATCH /apis/apps/v1/namespaces/ragflow-system/statefulsets/ragflow-redis/scale",
		"PATCH /apis/batch/v1/namespaces/ragflow-system/cronjobs/ragflow-snapshot-exporter",
	}
	if !reflect.DeepEqual(calls, want) {
		t.Fatalf("unexpected K8s call order:\ngot:  %v\nwant: %v", calls, want)
	}
}
