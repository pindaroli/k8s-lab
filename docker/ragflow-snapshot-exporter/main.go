package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"log"
	"net/http"
	"net/url"
	"os"
	"strconv"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
)

const exitCodeBusy = 3

type exporterConfig struct {
	DryRun           bool
	TargetMode       string
	OutputPath       string
	SkipIfDown       bool
	OnlyIfDirty      bool
	FailIfBusy       bool
	AutoShutdownIdle time.Duration
	WaitLock         bool
	CronJobName      string
	InfinityURL      string
	RagflowVersion   string
	InfinityVersion  string
	EmbedModel       string
	TargetPGDSN      string
	TargetSSHHost    string
	SSHKeyPath       string
	SourceDSN        string
}

type exporterDeps struct {
	Now                  func() time.Time
	K8s                  K8sAPI
	FetchSource          func(ctx context.Context) (*PGSource, error)
	ReCheckActivity      func(ctx context.Context) (*ActivityState, error)
	AcquireLock          func(ctx context.Context) (func(), error)
	FetchTargetFP        func(ctx context.Context) (string, error)
	FetchChunks          func(ctx context.Context, pg *PGSource) ([]Chunk, error)
	WriteSnapshot        func(ctx context.Context, pg *PGSource, chunks []Chunk) (*SnapshotStats, error)
}

func envOrDefault(key, def string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return def
}

func envBoolOrDefault(key string, def bool) bool {
	v := strings.TrimSpace(os.Getenv(key))
	if v == "" {
		return def
	}
	b, err := strconv.ParseBool(v)
	if err != nil {
		return def
	}
	return b
}

func parseIdleDuration(raw string) (time.Duration, error) {
	raw = strings.TrimSpace(raw)
	if raw == "" || raw == "0" {
		return 0, nil
	}
	d, err := time.ParseDuration(raw)
	if err != nil {
		return 0, fmt.Errorf("invalid duration %q: %w", raw, err)
	}
	if d < 0 {
		return 0, fmt.Errorf("duration must be >= 0, got %s", d)
	}
	return d, nil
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

func fetchAllInfinityChunks(ctx context.Context, httpClient *http.Client, infinityURL string, pg *PGSource) ([]Chunk, error) {
	tables, err := listInfinityTables(ctx, httpClient, infinityURL)
	if err != nil {
		return nil, fmt.Errorf("infinity list tables failed: %w", err)
	}
	tableSet := make(map[string]struct{}, len(tables))
	for _, t := range tables {
		tableSet[t] = struct{}{}
	}

	var allChunks []Chunk
	for _, ds := range pg.Datasets {
		tbl := fmt.Sprintf("ragflow_%s_%s", ds.TenantID, ds.ID)
		if _, ok := tableSet[tbl]; !ok {
			if ds.ChunkNum == 0 {
				log.Printf("skipping empty dataset %s (no Infinity table yet)", ds.Name)
				continue
			}
			return nil, fmt.Errorf("missing Infinity table %s for dataset %s (expected %d chunks)", tbl, ds.Name, ds.ChunkNum)
		}
		chunks, skippedTombstones, skippedDupes, err := fetchInfinityTableChunks(ctx, httpClient, infinityURL, tbl, pg.ValidDocIDs, 500)
		if err != nil {
			return nil, fmt.Errorf("fetch table %s (%s) failed: %w", tbl, ds.Name, err)
		}
		log.Printf("Infinity %s (%s): chunks=%d skipped_tombstones=%d skipped_dupes=%d (pg_expected=%d)",
			ds.Name, tbl, len(chunks), skippedTombstones, skippedDupes, ds.ChunkNum)
		if len(chunks) != ds.ChunkNum {
			return nil, fmt.Errorf("per-dataset chunk count mismatch for %s: infinity=%d postgres=%d", ds.Name, len(chunks), ds.ChunkNum)
		}
		allChunks = append(allChunks, chunks...)
	}
	return allChunks, nil
}

func effectiveLastActivity(podStart, dbActivity time.Time) time.Time {
	if dbActivity.After(podStart) {
		return dbActivity
	}
	return podStart
}

func runExporter(ctx context.Context, cfg exporterConfig, deps exporterDeps) (int, error) {
	nowFn := deps.Now
	if nowFn == nil {
		nowFn = time.Now
	}

	var stackState *StackState
	if cfg.SkipIfDown || cfg.AutoShutdownIdle > 0 {
		if deps.K8s == nil {
			return 1, fmt.Errorf("k8s client required when SKIP_IF_DOWN or AUTO_SHUTDOWN_IDLE is enabled")
		}
		st, err := deps.K8s.GetStackState(ctx)
		if err != nil {
			return 1, fmt.Errorf("get stack state: %w", err)
		}
		stackState = st
		if st.Replicas == 0 {
			if cfg.SkipIfDown {
				log.Printf("RAGFlow stack is scaled to 0; nothing to do.")
				return 0, nil
			}
		} else if st.ReadyReplicas == 0 || !st.HasPod || st.PodLastStart.IsZero() {
			log.Printf("RAGFlow stack is starting up (replicas=%d ready=%d hasPod=%v podStart=%v); skipping sync and auto-shutdown.",
				st.Replicas, st.ReadyReplicas, st.HasPod, st.PodLastStart)
			return 0, nil
		}
	}

	if deps.AcquireLock != nil {
		release, err := deps.AcquireLock(ctx)
		if errors.Is(err, errExporterLockBusy) {
			log.Printf("another exporter run in progress; skipping")
			return 0, nil
		}
		if err != nil {
			return 1, fmt.Errorf("acquire lock: %w", err)
		}
		if release != nil {
			defer release()
		}
	}

	log.Printf("Fetching metadata and state from Postgres...")
	pg, err := deps.FetchSource(ctx)
	if err != nil {
		return 1, fmt.Errorf("postgres fetch failed: %w", err)
	}
	log.Printf("Postgres: datasets=%d documents=%d expected_chunks=%d active_parsing=%d last_activity=%s fingerprint=%s",
		len(pg.Datasets), len(pg.Documents), pg.TotalChunkCount, pg.ActiveParsing, pg.LastActivityUTC.Format(time.RFC3339), pg.SourceFingerprint)

	if pg.ActiveParsing > 0 {
		if len(pg.ActiveDocNames) > 0 {
			log.Printf("Active parsing documents: %s", strings.Join(pg.ActiveDocNames, ", "))
		}
		if cfg.FailIfBusy {
			return exitCodeBusy, fmt.Errorf("active parsing in progress (%d); refusing to proceed", pg.ActiveParsing)
		}
		log.Printf("active parsing in progress; skipping sync and auto-shutdown")
		return 0, nil
	}

	dirty := true
	if cfg.OnlyIfDirty && cfg.TargetMode == "postgres" && deps.FetchTargetFP != nil {
		targetFP, err := deps.FetchTargetFP(ctx)
		if err != nil {
			return 1, fmt.Errorf("fetch target fingerprint: %w", err)
		}
		if targetFP != "" && targetFP == pg.SourceFingerprint {
			dirty = false
		}
	}

	if dirty {
		chunks, err := deps.FetchChunks(ctx, pg)
		if err != nil {
			return 1, err
		}
		if _, err := deps.WriteSnapshot(ctx, pg, chunks); err != nil {
			return 1, err
		}
	} else {
		log.Printf("Target snapshot is already in sync (fingerprint=%s); skipping Infinity fetch and write.", pg.SourceFingerprint)
	}

	if cfg.AutoShutdownIdle > 0 && stackState != nil && stackState.Replicas > 0 {
		eff := effectiveLastActivity(stackState.PodLastStart, pg.LastActivityUTC)
		idle := nowFn().UTC().Sub(eff)
		log.Printf("Auto-shutdown idle check: pod_start=%s db_activity=%s effective=%s idle=%s threshold=%s",
			stackState.PodLastStart.Format(time.RFC3339),
			pg.LastActivityUTC.Format(time.RFC3339),
			eff.Format(time.RFC3339),
			idle.Round(time.Second),
			cfg.AutoShutdownIdle)

		if idle >= cfg.AutoShutdownIdle {
			log.Printf("Idle threshold reached; running anti-TOCTOU re-check...")
			fresh, err := deps.ReCheckActivity(ctx)
			if err != nil {
				return 1, fmt.Errorf("anti-TOCTOU re-check failed (aborting shutdown): %w", err)
			}
			freshEff := effectiveLastActivity(stackState.PodLastStart, fresh.LastActivityUTC)
			freshIdle := nowFn().UTC().Sub(freshEff)
			if fresh.ActiveParsingCount > 0 || freshIdle < cfg.AutoShutdownIdle {
				log.Printf("Activity detected during re-check (active_parsing=%d idle=%s); aborting auto-shutdown.",
					fresh.ActiveParsingCount, freshIdle.Round(time.Second))
				return 0, nil
			}
			if err := deps.K8s.ShutdownStackOrdered(ctx, cfg.CronJobName); err != nil {
				return 1, fmt.Errorf("ordered auto-shutdown failed: %w", err)
			}
		}
	}

	return 0, nil
}

func main() {
	dryRun := flag.Bool("dry-run", false, "Build and verify snapshot locally without SSH push (sqlite mode only)")
	targetMode := flag.String("target-mode", envOrDefault("TARGET_MODE", "sqlite"), "Target snapshot backend: sqlite or postgres")
	outputPath := flag.String("output", envOrDefault("OUTPUT_PATH", "/tmp/ragflow.db"), "Output path for generated SQLite snapshot")
	skipIfDown := flag.Bool("skip-if-down", envBoolOrDefault("SKIP_IF_DOWN", false), "Skip cleanly if RAGFlow Deployment replicas is 0")
	onlyIfDirty := flag.Bool("only-if-dirty", envBoolOrDefault("ONLY_IF_DIRTY", false), "Skip Infinity fetch and PG write when source fingerprint matches target")
	failIfBusy := flag.Bool("fail-if-busy", envBoolOrDefault("FAIL_IF_BUSY", false), "Exit with code 3 when active parsing is in progress")
	autoShutdownRaw := flag.String("auto-shutdown-idle", envOrDefault("AUTO_SHUTDOWN_IDLE", "0"), "Idle duration after which to scale down RAGFlow stack (e.g. 2h, 0 to disable)")
	waitLock := flag.Bool("wait-lock", envBoolOrDefault("WAIT_LOCK", false), "Wait up to 60s for advisory lock instead of skipping")
	cronJobName := flag.String("cronjob-name", envOrDefault("CRONJOB_NAME", "ragflow-snapshot-exporter"), "CronJob name to suspend on auto-shutdown")
	flag.Parse()

	autoShutdownIdle, err := parseIdleDuration(*autoShutdownRaw)
	if err != nil {
		log.Fatalf("config error: %v", err)
	}

	start := time.Now()
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Minute)
	defer cancel()

	dsn, err := buildPostgresDSN()
	if err != nil {
		log.Fatalf("config error: %v", err)
	}

	cfg := exporterConfig{
		DryRun:           *dryRun,
		TargetMode:       *targetMode,
		OutputPath:       *outputPath,
		SkipIfDown:       *skipIfDown,
		OnlyIfDirty:      *onlyIfDirty,
		FailIfBusy:       *failIfBusy,
		AutoShutdownIdle: autoShutdownIdle,
		WaitLock:         *waitLock,
		CronJobName:      *cronJobName,
		InfinityURL:      envOrDefault("INFINITY_URL", "http://ragflow-infinity.ragflow-system.svc.cluster.local:23820"),
		RagflowVersion:   envOrDefault("SOURCE_RAGFLOW_VERSION", "v0.27.1"),
		InfinityVersion:  envOrDefault("SOURCE_INFINITY_VERSION", "v0.7.3-x64-v3"),
		EmbedModel:       envOrDefault("EMBED_MODEL", "bge-m3"),
		TargetPGDSN:      os.Getenv("TARGET_PG_DSN"),
		TargetSSHHost:    envOrDefault("TARGET_SSH_HOST", "olindo@10.10.20.10"),
		SSHKeyPath:       os.Getenv("SSH_KEY_PATH"),
		SourceDSN:        dsn,
	}

	var k8sClient K8sAPI
	if cfg.SkipIfDown || cfg.AutoShutdownIdle > 0 {
		kc, err := newInClusterK8sClient()
		if err != nil {
			log.Fatalf("k8s client init failed: %v", err)
		}
		k8sClient = kc
	}

	httpClient := &http.Client{Timeout: 60 * time.Second}
	var targetConn *pgx.Conn

	deps := exporterDeps{
		Now: time.Now,
		K8s: k8sClient,
		FetchSource: func(ctx context.Context) (*PGSource, error) {
			return fetchPostgresMetadata(ctx, cfg.SourceDSN)
		},
		ReCheckActivity: func(ctx context.Context) (*ActivityState, error) {
			return fetchActivityAndQuiescence(ctx, cfg.SourceDSN)
		},
		FetchChunks: func(ctx context.Context, pg *PGSource) ([]Chunk, error) {
			return fetchAllInfinityChunks(ctx, httpClient, cfg.InfinityURL, pg)
		},
	}

	if cfg.TargetMode == "postgres" {
		if cfg.TargetPGDSN == "" {
			log.Fatalf("TARGET_PG_DSN is required when --target-mode=postgres")
		}
		deps.AcquireLock = func(ctx context.Context) (func(), error) {
			conn, err := pgx.Connect(ctx, cfg.TargetPGDSN)
			if err != nil {
				return nil, fmt.Errorf("connect target postgres for lock: %w", err)
			}
			if err := acquireAdvisoryLock(ctx, conn, cfg.WaitLock, 60*time.Second); err != nil {
				conn.Close(ctx)
				return nil, err
			}
			targetConn = conn
			return func() {
				_ = conn.Close(context.Background())
			}, nil
		}
		deps.FetchTargetFP = func(ctx context.Context) (string, error) {
			return fetchTargetFingerprint(ctx, targetConn)
		}
		deps.WriteSnapshot = func(ctx context.Context, pg *PGSource, chunks []Chunk) (*SnapshotStats, error) {
			log.Printf("Writing atomic pgvector+tsvector snapshot to target Postgres...")
			stats, err := writePostgresSnapshotWithConn(ctx, targetConn, pg, chunks, cfg.RagflowVersion, cfg.InfinityVersion, cfg.EmbedModel)
			if err != nil {
				return nil, fmt.Errorf("write postgres snapshot failed: %w", err)
			}
			log.Printf("Parity gate PASSED (postgres): datasets=%d documents=%d chunks=%d vec=%d elapsed=%s",
				stats.DatasetCount, stats.DocumentCount, stats.ChunkCount, stats.VecCount, time.Since(start).Round(time.Millisecond))
			return stats, nil
		}
	} else {
		deps.WriteSnapshot = func(ctx context.Context, pg *PGSource, chunks []Chunk) (*SnapshotStats, error) {
			log.Printf("Building SQLite snapshot at %s...", cfg.OutputPath)
			stats, err := buildSQLiteSnapshot(ctx, cfg.OutputPath, pg, chunks, cfg.RagflowVersion, cfg.InfinityVersion, cfg.EmbedModel)
			if err != nil {
				return nil, fmt.Errorf("build sqlite snapshot failed: %w", err)
			}
			if err := verifyParity(pg, stats); err != nil {
				return nil, fmt.Errorf("parity gate FAILED: %w", err)
			}
			fi, err := os.Stat(cfg.OutputPath)
			if err != nil {
				return nil, fmt.Errorf("stat output failed: %w", err)
			}
			sha, err := fileSHA256(cfg.OutputPath)
			if err != nil {
				return nil, fmt.Errorf("sha256 failed: %w", err)
			}
			log.Printf("Parity gate PASSED: datasets=%d documents=%d chunks=%d vec=%d size_bytes=%d sha256=%s elapsed=%s",
				stats.DatasetCount, stats.DocumentCount, stats.ChunkCount, stats.VecCount, fi.Size(), sha, time.Since(start).Round(time.Millisecond))
			if cfg.DryRun {
				log.Printf("Dry-run mode enabled: skipping SSH push.")
				return stats, nil
			}
			if cfg.SSHKeyPath == "" {
				return nil, fmt.Errorf("SSH_KEY_PATH is required when not running with --dry-run")
			}
			log.Printf("Pushing snapshot to %s via SSH ForceCommand...", cfg.TargetSSHHost)
			if err := pushSnapshotSSH(ctx, cfg.OutputPath, sha, cfg.TargetSSHHost, cfg.SSHKeyPath); err != nil {
				return nil, fmt.Errorf("ssh push failed: %w", err)
			}
			log.Printf("Snapshot push completed successfully in %s.", time.Since(start).Round(time.Millisecond))
			return stats, nil
		}
	}

	code, err := runExporter(ctx, cfg, deps)
	if err != nil {
		log.Printf("exporter error: %v", err)
		os.Exit(code)
	}
	if code != 0 {
		os.Exit(code)
	}
}
