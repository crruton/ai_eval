package store

import (
	"context"
	"encoding/json"
	"errors"
	"time"
)

// TransferBundle — формат передачи данных между стендами: один тенант, его прогоны
// и результаты. Переносится как есть, без повторного запуска моделей.
type TransferBundle struct {
	Version  int           `json:"version"`
	TenantID string        `json:"tenant_id"`
	Tenant   string        `json:"tenant_name"`
	Runs     []TransferRun `json:"runs"`
}

// TransferRun — прогон вместе с результатами.
type TransferRun struct {
	ID          string          `json:"id"`
	SuiteID     string          `json:"suite_id"`
	Status      string          `json:"status"`
	OwnerEmail  string          `json:"owner_email"`
	Pipelines   []string        `json:"pipelines"`
	CaseNumbers []int           `json:"case_numbers"`
	Model       string          `json:"model"`
	EmbedModel  string          `json:"embed_model"`
	Repeats     int             `json:"repeats"`
	Seed        int             `json:"seed"`
	CreatedAt   string          `json:"created_at"`
	StartedAt   string          `json:"started_at,omitempty"`
	FinishedAt  string          `json:"finished_at,omitempty"`
	Summary     json.RawMessage `json:"summary,omitempty"`
	Error       string          `json:"error,omitempty"`
	Results     []TransferRes   `json:"results"`
}

// TransferRes — результат одного исполнения кейса.
type TransferRes struct {
	ID            string          `json:"id"`
	CaseNumber    int             `json:"case_number"`
	Pipeline      string          `json:"pipeline"`
	RepeatIdx     int             `json:"repeat_idx"`
	Answer        string          `json:"answer"`
	Retrieved     json.RawMessage `json:"retrieved,omitempty"`
	GraphResult   json.RawMessage `json:"graph_result,omitempty"`
	FactRecall    float64         `json:"fact_recall"`
	ForbiddenHits int             `json:"forbidden_hits"`
	Passed        bool            `json:"passed"`
	ContextRecall *float64        `json:"context_recall,omitempty"`
	LatencyMs     int64           `json:"latency_ms"`
	Error         string          `json:"error,omitempty"`
}

// ImportReport — что произошло при импорте.
type ImportReport struct {
	Imported int      `json:"imported"`
	Skipped  []string `json:"skipped,omitempty"`
	Failed   []string `json:"failed,omitempty"`
}

// ExportTenant собирает тенант целиком: прогоны и результаты.
func (s *Store) ExportTenant(ctx context.Context, tenantID string) (*TransferBundle, error) {
	var name string
	if err := s.pool.QueryRow(ctx, `SELECT name FROM tenants WHERE id = $1::uuid`, tenantID).Scan(&name); err != nil {
		return nil, err
	}

	rows, err := s.pool.Query(ctx, runColumns+` WHERE tenant_id = $1::uuid ORDER BY created_at`, tenantID)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	runs := []TransferRun{}
	for rows.Next() {
		r, err := scanRun(rows)
		if err != nil {
			return nil, err
		}
		tr := TransferRun{
			ID: r.ID, SuiteID: r.SuiteID, Status: r.Status, OwnerEmail: r.OwnerEmail,
			Pipelines: r.Pipelines, CaseNumbers: r.CaseNumbers, Model: r.Model,
			EmbedModel: r.EmbedModel, Repeats: r.Repeats, Seed: r.Seed,
			CreatedAt: r.CreatedAt.Format(time.RFC3339Nano), Summary: r.Summary, Error: r.Error,
		}
		if r.StartedAt != nil {
			tr.StartedAt = r.StartedAt.Format(time.RFC3339Nano)
		}
		if r.FinishedAt != nil {
			tr.FinishedAt = r.FinishedAt.Format(time.RFC3339Nano)
		}

		resRows, err := s.pool.Query(ctx, resultColumns+` WHERE run_id = $1::uuid ORDER BY case_number, pipeline, repeat_idx`, r.ID)
		if err != nil {
			return nil, err
		}
		for resRows.Next() {
			res, err := scanResult(resRows)
			if err != nil {
				resRows.Close()
				return nil, err
			}
			tr.Results = append(tr.Results, TransferRes{
				ID: res.ID, CaseNumber: res.CaseNumber, Pipeline: res.Pipeline, RepeatIdx: res.RepeatIdx,
				Answer: res.Answer, Retrieved: res.Retrieved, GraphResult: res.GraphResult,
				FactRecall: res.FactRecall, ForbiddenHits: res.ForbiddenHits, Passed: res.Passed,
				ContextRecall: res.ContextRecall, LatencyMs: res.LatencyMs, Error: res.Error,
			})
		}
		resRows.Close()
		if err := resRows.Err(); err != nil {
			return nil, err
		}
		runs = append(runs, tr)
	}
	if err := rows.Err(); err != nil {
		return nil, err
	}

	return &TransferBundle{Version: 1, TenantID: tenantID, Tenant: name, Runs: runs}, nil
}

// ImportRuns переносит прогоны из бандла в тенант targetTenantID.
// Каждый прогон импортируется в своей транзакции: частичный сбой не оставляет мусор.
// Существующий id прогона не перезаписывается — такой прогон попадает в Skipped.
func (s *Store) ImportRuns(ctx context.Context, targetTenantID string, b *TransferBundle) (*ImportReport, error) {
	report := &ImportReport{}
	for _, tr := range b.Runs {
		if err := s.importOne(ctx, targetTenantID, tr); err != nil {
			if errors.Is(err, ErrRunExists) {
				report.Skipped = append(report.Skipped, tr.ID)
				continue
			}
			report.Failed = append(report.Failed, tr.ID+": "+err.Error())
			continue
		}
		report.Imported++
	}
	return report, nil
}

// ErrRunExists — прогон с таким id уже есть в базе.
var ErrRunExists = errors.New("run already exists")

func (s *Store) importOne(ctx context.Context, tenantID string, tr TransferRun) error {
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return err
	}
	defer func() { _ = tx.Rollback(ctx) }()

	var exists bool
	if err := tx.QueryRow(ctx, `SELECT EXISTS(SELECT 1 FROM runs WHERE id = $1::uuid)`, tr.ID).Scan(&exists); err != nil {
		return err
	}
	if exists {
		return ErrRunExists
	}

	created := parseTime(tr.CreatedAt)
	started := parseTimePtr(tr.StartedAt)
	finished := parseTimePtr(tr.FinishedAt)
	if tr.Status == "" {
		tr.Status = "done"
	}
	if tr.OwnerEmail == "" {
		tr.OwnerEmail = "imported"
	}

	if _, err := tx.Exec(ctx, `
		INSERT INTO runs (id, suite_id, tenant_id, status, owner_email, pipelines, case_numbers,
		                  model, embed_model, repeats, seed, created_at, started_at, finished_at, summary, error)
		VALUES ($1::uuid, $2, $3::uuid, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, NULLIF($16, ''))`,
		tr.ID, tr.SuiteID, tenantID, tr.Status, tr.OwnerEmail, tr.Pipelines, toInt32s(tr.CaseNumbers),
		tr.Model, tr.EmbedModel, tr.Repeats, tr.Seed, created, started, finished,
		nullJSON(tr.Summary), tr.Error,
	); err != nil {
		return err
	}

	for _, res := range tr.Results {
		if _, err := tx.Exec(ctx, `
			INSERT INTO case_results (run_id, case_number, pipeline, repeat_idx, answer, retrieved, graph_result,
			                          fact_recall, forbidden_hits, passed, context_recall, latency_ms, error)
			VALUES ($1::uuid, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, NULLIF($13, ''))`,
			tr.ID, res.CaseNumber, res.Pipeline, res.RepeatIdx, res.Answer,
			nullJSON(res.Retrieved), nullJSON(res.GraphResult), res.FactRecall, res.ForbiddenHits,
			res.Passed, res.ContextRecall, res.LatencyMs, res.Error,
		); err != nil {
			return err
		}
	}
	return tx.Commit(ctx)
}

func parseTime(v string) time.Time {
	if t, err := time.Parse(time.RFC3339Nano, v); err == nil {
		return t
	}
	return time.Now()
}

func parseTimePtr(v string) *time.Time {
	if v == "" {
		return nil
	}
	t := parseTime(v)
	return &t
}
