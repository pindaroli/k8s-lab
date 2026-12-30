package main

import (
	"context"
	"flag"
	"fmt"
	"log"
	"net/http"
	"net/url"
	"os"
	"time"
)

func envOrDefault(key, def string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return def
}

func buildPostgresDSN() (string, error) {
	if dsn := os.Getenv("POSTGRES_DSN"); dsn != "" {
		return dsn, nil
	}
	host := os.Getenv("POSTGRES_HOST")
	port := envOrDefault("POSTGRES_PORT", "5432")
	user := os.Getenv("POSTGRES_USER")
	pass := os.Getenv("POSTGRES_PASSWORD")
	dbName := envOrDefault("POSTGRES_DBNAME", "rag_flow")
	if host == "" || user == "" || pass == "" {
		return "", fmt.Errorf("POSTGRES_HOST, POSTGRES_USER and POSTGRES_PASSWORD are required")
	}
	u := &url.URL{
		Scheme: "postgres",
		User:   url.UserPassword(user, pass),
		Host:   host + ":" + port,
		Path:   dbName,
	}
	q := u.Query()
	q.Set("sslmode", envOrDefault("POSTGRES_SSLMODE", "disable"))
	u.RawQuery = q.Encode()
	return u.String(), nil
}

func main() {
	dryRun := flag.Bool("dry-run", false, "Build and verify snapshot locally without SSH push (sqlite mode only)")
	targetMode := flag.String("target-mode", envOrDefault("TARGET_MODE", "sqlite"), "Target snapshot backend: sqlite or postgres")
	outputPath := flag.String("output", envOrDefault("OUTPUT_PATH", "/tmp/ragflow.db"), "Output path for generated SQLite snapshot")
	flag.Parse()

	start := time.Now()
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Minute)
	defer cancel()

	dsn, err := buildPostgresDSN()
	if err != nil {
		log.Fatalf("config error: %v", err)
	}
	infinityURL := envOrDefault("INFINITY_URL", "http://ragflow-infinity.ragflow-system.svc.cluster.local:23820")
	ragflowVersion := envOrDefault("SOURCE_RAGFLOW_VERSION", "v0.27.1")
	infinityVersion := envOrDefault("SOURCE_INFINITY_VERSION", "v0.7.3-x64-v3")
	embedModel := envOrDefault("EMBED_MODEL", "bge-m3")

	log.Printf("Fetching metadata from Postgres...")
	pg, err := fetchPostgresMetadata(ctx, dsn)
	if err != nil {
		log.Fatalf("postgres fetch failed: %v", err)
	}
	log.Printf("Postgres: datasets=%d documents=%d expected_chunks=%d", len(pg.Datasets), len(pg.Documents), pg.TotalChunkCount)

	httpClient := &http.Client{Timeout: 60 * time.Second}
	tables, err := listInfinityTables(ctx, httpClient, infinityURL)
	if err != nil {
		log.Fatalf("infinity list tables failed: %v", err)
	}
	tableSet := make(map[string]struct{}, len(tables))
	for _, t := range tables {
		tableSet[t] = struct{}{}
	}

	var allChunks []Chunk
	for _, ds := range pg.Datasets {
		tbl := fmt.Sprintf("ragflow_%s_%s", ds.TenantID, ds.ID)
		if _, ok := tableSet[tbl]; !ok {
			log.Fatalf("missing Infinity table %s for dataset %s", tbl, ds.Name)
		}
		chunks, skippedTombstones, skippedDupes, err := fetchInfinityTableChunks(ctx, httpClient, infinityURL, tbl, pg.ValidDocIDs, 500)
		if err != nil {
			log.Fatalf("fetch table %s (%s) failed: %v", tbl, ds.Name, err)
		}
		log.Printf("Infinity %s (%s): chunks=%d skipped_tombstones=%d skipped_dupes=%d (pg_expected=%d)",
			ds.Name, tbl, len(chunks), skippedTombstones, skippedDupes, ds.ChunkNum)
		if len(chunks) != ds.ChunkNum {
			log.Fatalf("per-dataset chunk count mismatch for %s: infinity=%d postgres=%d", ds.Name, len(chunks), ds.ChunkNum)
		}
		allChunks = append(allChunks, chunks...)
	}

	if *targetMode == "postgres" {
		targetDSN := os.Getenv("TARGET_PG_DSN")
		if targetDSN == "" {
			log.Fatalf("TARGET_PG_DSN is required when --target-mode=postgres")
		}
		log.Printf("Writing atomic pgvector+tsvector snapshot to target Postgres...")
		stats, err := writePostgresSnapshot(ctx, targetDSN, pg, allChunks, ragflowVersion, infinityVersion, embedModel)
		if err != nil {
			log.Fatalf("write postgres snapshot failed: %v", err)
		}
		log.Printf("Parity gate PASSED (postgres): datasets=%d documents=%d chunks=%d vec=%d elapsed=%s",
			stats.DatasetCount, stats.DocumentCount, stats.ChunkCount, stats.VecCount, time.Since(start).Round(time.Millisecond))
		return
	}

	log.Printf("Building SQLite snapshot at %s...", *outputPath)
	stats, err := buildSQLiteSnapshot(ctx, *outputPath, pg, allChunks, ragflowVersion, infinityVersion, embedModel)
	if err != nil {
		log.Fatalf("build sqlite snapshot failed: %v", err)
	}

	if err := verifyParity(pg, stats); err != nil {
		log.Fatalf("parity gate FAILED: %v", err)
	}

	fi, err := os.Stat(*outputPath)
	if err != nil {
		log.Fatalf("stat output failed: %v", err)
	}
	sha, err := fileSHA256(*outputPath)
	if err != nil {
		log.Fatalf("sha256 failed: %v", err)
	}

	log.Printf("Parity gate PASSED: datasets=%d documents=%d chunks=%d vec=%d size_bytes=%d sha256=%s elapsed=%s",
		stats.DatasetCount, stats.DocumentCount, stats.ChunkCount, stats.VecCount, fi.Size(), sha, time.Since(start).Round(time.Millisecond))

	if *dryRun {
		log.Printf("Dry-run mode enabled: skipping SSH push.")
		return
	}

	targetHost := envOrDefault("TARGET_SSH_HOST", "olindo@10.10.20.10")
	keyPath := os.Getenv("SSH_KEY_PATH")
	if keyPath == "" {
		log.Fatalf("SSH_KEY_PATH is required when not running with --dry-run")
	}

	log.Printf("Pushing snapshot to %s via SSH ForceCommand...", targetHost)
	if err := pushSnapshotSSH(ctx, *outputPath, sha, targetHost, keyPath); err != nil {
		log.Fatalf("ssh push failed: %v", err)
	}
	log.Printf("Snapshot push completed successfully in %s.", time.Since(start).Round(time.Millisecond))
}
