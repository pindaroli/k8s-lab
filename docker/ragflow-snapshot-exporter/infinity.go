package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"math"
	"net/http"
	"strconv"
	"strings"
)

const embedDim = 1024

var infinityColumns = []string{
	"id",
	"doc_id",
	"kb_id",
	"docnm",
	"content",
	"important_keywords",
	"page_num_int",
	"position_int",
	"available_int",
	"q_1024_vec",
	"knowledge_graph_kwd",
}

type Chunk struct {
	ID                string
	DatasetID         string
	DocumentID        string
	DocumentName      string
	Content           string
	ImportantKeywords string
	PageNum           string
	Positions         string
	Available         int
	Embedding         []float32
}

type infinityTablesResp struct {
	ErrorCode  int      `json:"error_code"`
	ErrorMsg   string   `json:"error_msg"`
	TableNames []string `json:"table_names"`
}

type infinityDocsReq struct {
	Output []string `json:"output"`
	Filter string   `json:"filter"`
	Limit  string   `json:"limit"`
	Offset string   `json:"offset"`
}

type infinityDocsResp struct {
	ErrorCode int                   `json:"error_code"`
	ErrorMsg  string                `json:"error_msg"`
	Output    [][]map[string]any    `json:"output"`
}

func listInfinityTables(ctx context.Context, client *http.Client, baseURL string) ([]string, error) {
	url := strings.TrimRight(baseURL, "/") + "/databases/default_db/tables"
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, url, nil)
	if err != nil {
		return nil, fmt.Errorf("build tables request: %w", err)
	}
	resp, err := client.Do(req)
	if err != nil {
		return nil, fmt.Errorf("list infinity tables: %w", err)
	}
	defer resp.Body.Close()

	body, err := io.ReadAll(resp.Body)
	if err != nil {
		return nil, fmt.Errorf("read tables response: %w", err)
	}
	if resp.StatusCode != http.StatusOK {
		return nil, fmt.Errorf("list tables HTTP %d: %s", resp.StatusCode, string(body))
	}

	var parsed infinityTablesResp
	if err := json.Unmarshal(body, &parsed); err != nil {
		return nil, fmt.Errorf("decode tables response: %w", err)
	}
	if parsed.ErrorCode != 0 {
		return nil, fmt.Errorf("infinity tables error %d: %s", parsed.ErrorCode, parsed.ErrorMsg)
	}
	return parsed.TableNames, nil
}

func fetchInfinityTableChunks(
	ctx context.Context,
	client *http.Client,
	baseURL string,
	tableName string,
	validDocIDs map[string]struct{},
	pageSize int,
) ([]Chunk, int, int, error) {
	if pageSize <= 0 {
		pageSize = 500
	}
	url := strings.TrimRight(baseURL, "/") + "/databases/default_db/tables/" + tableName + "/docs"
	seen := make(map[string]struct{})
	var chunks []Chunk
	skippedTombstones := 0
	skippedDupes := 0
	offset := 0

	for {
		payload := infinityDocsReq{
			Output: infinityColumns,
			Filter: "available_int >= 0",
			Limit:  strconv.Itoa(pageSize),
			Offset: strconv.Itoa(offset),
		}
		reqBody, err := json.Marshal(payload)
		if err != nil {
			return nil, 0, 0, fmt.Errorf("marshal infinity query: %w", err)
		}

		// Infinity HTTP REST API expects GET with JSON body for /docs queries.
		req, err := http.NewRequestWithContext(ctx, http.MethodGet, url, bytes.NewReader(reqBody))
		if err != nil {
			return nil, 0, 0, fmt.Errorf("build docs request: %w", err)
		}
		req.Header.Set("Content-Type", "application/json")

		resp, err := client.Do(req)
		if err != nil {
			return nil, 0, 0, fmt.Errorf("query infinity table %s offset %d: %w", tableName, offset, err)
		}
		body, readErr := io.ReadAll(resp.Body)
		resp.Body.Close()
		if readErr != nil {
			return nil, 0, 0, fmt.Errorf("read infinity docs response: %w", readErr)
		}
		if resp.StatusCode != http.StatusOK {
			return nil, 0, 0, fmt.Errorf("infinity docs HTTP %d on %s: %s", resp.StatusCode, tableName, string(body))
		}

		var parsed infinityDocsResp
		if err := json.Unmarshal(body, &parsed); err != nil {
			return nil, 0, 0, fmt.Errorf("decode infinity docs response: %w", err)
		}
		if parsed.ErrorCode != 0 {
			return nil, 0, 0, fmt.Errorf("infinity docs error %d on %s: %s", parsed.ErrorCode, tableName, parsed.ErrorMsg)
		}

		if len(parsed.Output) == 0 {
			break
		}

		for _, rawRow := range parsed.Output {
			chunk, skip, err := parseInfinityRow(rawRow, validDocIDs)
			if err != nil {
				return nil, 0, 0, fmt.Errorf("table %s: %w", tableName, err)
			}
			if skip {
				skippedTombstones++
				continue
			}
			if _, exists := seen[chunk.ID]; exists {
				skippedDupes++
				continue
			}
			seen[chunk.ID] = struct{}{}
			chunks = append(chunks, chunk)
		}

		offset += len(parsed.Output)
		if len(parsed.Output) < pageSize {
			break
		}
	}

	return chunks, skippedTombstones, skippedDupes, nil
}

func parseInfinityRow(rawRow []map[string]any, validDocIDs map[string]struct{}) (Chunk, bool, error) {
	fields := make(map[string]any, len(rawRow))
	for _, entry := range rawRow {
		for k, v := range entry {
			fields[k] = v
		}
	}

	docID := asString(fields["doc_id"])
	kgKwd := asString(fields["knowledge_graph_kwd"])
	if docID == "" || kgKwd != "" {
		return Chunk{}, true, nil
	}
	if validDocIDs != nil {
		if _, ok := validDocIDs[docID]; !ok {
			return Chunk{}, true, nil
		}
	}

	chunkID := asString(fields["id"])
	if chunkID == "" {
		return Chunk{}, false, fmt.Errorf("chunk row missing id")
	}

	vec, err := parseEmbedding(fields["q_1024_vec"])
	if err != nil {
		return Chunk{}, false, fmt.Errorf("chunk %s invalid q_1024_vec: %w", chunkID, err)
	}

	avail := 1
	if v, ok := fields["available_int"]; ok && v != nil {
		avail = asInt(v, 1)
	}

	return Chunk{
		ID:                chunkID,
		DatasetID:         asString(fields["kb_id"]),
		DocumentID:        docID,
		DocumentName:      asString(fields["docnm"]),
		Content:           asString(fields["content"]),
		ImportantKeywords: asString(fields["important_keywords"]),
		PageNum:           asString(fields["page_num_int"]),
		Positions:         asString(fields["position_int"]),
		Available:         avail,
		Embedding:         vec,
	}, false, nil
}

func parseEmbedding(raw any) ([]float32, error) {
	if raw == nil {
		return nil, fmt.Errorf("nil vector")
	}

	var vec []float32
	switch v := raw.(type) {
	case string:
		trimmed := strings.TrimSpace(v)
		if trimmed == "" || trimmed == "null" || trimmed == "Null" {
			return nil, fmt.Errorf("empty vector string")
		}
		if err := json.Unmarshal([]byte(trimmed), &vec); err != nil {
			return nil, fmt.Errorf("unmarshal vector string: %w", err)
		}
	case []any:
		vec = make([]float32, len(v))
		for i, elem := range v {
			f, ok := elem.(float64)
			if !ok {
				return nil, fmt.Errorf("vector element %d is not numeric", i)
			}
			vec[i] = float32(f)
		}
	default:
		return nil, fmt.Errorf("unsupported vector type %T", raw)
	}

	if len(vec) != embedDim {
		return nil, fmt.Errorf("expected %d dims, got %d", embedDim, len(vec))
	}
	for i, f := range vec {
		if math.IsNaN(float64(f)) || math.IsInf(float64(f), 0) {
			return nil, fmt.Errorf("vector element %d is NaN/Inf", i)
		}
	}
	return vec, nil
}

func asString(v any) string {
	if v == nil {
		return ""
	}
	switch val := v.(type) {
	case string:
		return val
	case float64:
		return strconv.FormatFloat(val, 'f', -1, 64)
	case bool:
		return strconv.FormatBool(val)
	default:
		return fmt.Sprintf("%v", val)
	}
}

func asInt(v any, fallback int) int {
	switch val := v.(type) {
	case float64:
		return int(val)
	case int:
		return val
	case string:
		if n, err := strconv.Atoi(strings.TrimSpace(val)); err == nil {
			return n
		}
	}
	return fallback
}
