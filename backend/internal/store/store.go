// Package store — хранилище прогонов и результатов (PostgreSQL) и очередь задач для worker-ов.
package store

import (
	"context"
	"encoding/json"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	_ "embed"
)

//go:embed schema.sql
var schema string

// ErrNotFound — запись не найдена.
var ErrNotFound = errors.New("not found")

// Run — прогон набора.
type Run struct {
	ID          string          `json:"id"`
	SuiteID     string          `json:"suite_id"`
	TenantID    string          `json:"tenant_id"`
	Status      string          `json:"status"`
	OwnerEmail  string          `json:"owner_email"`
	Pipelines   []string        `json:"pipelines"`
	CaseNumbers []int           `json:"case_numbers"`
	Model       string          `json:"model"`
	EmbedModel  string          `json:"embed_model"`
	Repeats     int             `json:"repeats"`
	Seed        int             `json:"seed"`
	CreatedAt   time.Time       `json:"created_at"`
	StartedAt   *time.Time      `json:"started_at,omitempty"`
	FinishedAt  *time.Time      `json:"finished_at,omitempty"`
	Summary     json.RawMessage `json:"summary,omitempty"`
	Error       string          `json:"error,omitempty"`
}

// Result — результат одного исполнения кейса на одном пайплайне.
type Result struct {
	ID            string          `json:"id"`
	RunID         string          `json:"run_id"`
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

// Store — обёртка над пулом соединений.
type Store struct {
	pool *pgxpool.Pool
}

// Open создаёт пул и проверяет соединение.
func Open(ctx context.Context, dsn string) (*Store, error) {
	pool, err := pgxpool.New(ctx, dsn)
	if err != nil {
		return nil, err
	}
	if err := pool.Ping(ctx); err != nil {
		pool.Close()
		return nil, err
	}
	return &Store{pool: pool}, nil
}

// Close закрывает пул.
func (s *Store) Close() { s.pool.Close() }

// Migrate применяет схему (идемпотентно). Владеет схемой api-сервис.
func (s *Store) Migrate(ctx context.Context) error {
	_, err := s.pool.Exec(ctx, schema)
	return err
}

// CreateRun ставит прогон в очередь со статусом queued и возвращает его id.
func (s *Store) CreateRun(ctx context.Context, r Run) (string, error) {
	var id string
	err := s.pool.QueryRow(ctx, `
		INSERT INTO runs (suite_id, tenant_id, status, owner_email, pipelines, case_numbers, model, embed_model, repeats, seed)
		VALUES ($1, $2::uuid, 'queued', $3, $4, $5, $6, $7, $8, $9)
		RETURNING id::text`,
		r.SuiteID, r.TenantID, r.OwnerEmail, r.Pipelines, toInt32s(r.CaseNumbers), r.Model, r.EmbedModel, r.Repeats, r.Seed,
	).Scan(&id)
	return id, err
}

// GetRun возвращает прогон по id.
func (s *Store) GetRun(ctx context.Context, id string) (*Run, error) {
	row := s.pool.QueryRow(ctx, runColumns+` WHERE id = $1::uuid`, id)
	r, err := scanRun(row)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, ErrNotFound
	}
	return r, err
}

// ListRuns возвращает прогоны тенантов, где пользователь участник.
// tenantID пустой — все его тенанты; платформенный админ (platformAdmin) видит всё.
func (s *Store) ListRuns(ctx context.Context, email, tenantID string, platformAdmin bool, limit int) ([]Run, error) {
	// Фильтр tenant_id применяется ТОЛЬКО внутри членства: без проверки membership
	// любой пользователь мог читать runs чужой команды (см. arch_docs/analysis).
	query := runColumns + ` WHERE (
		$4::boolean
		OR tenant_id IN (SELECT tenant_id FROM tenant_members WHERE email = $1)
	) AND ($3 = '' OR tenant_id = NULLIF($3, '')::uuid)
	ORDER BY created_at DESC LIMIT $2`
	rows, err := s.pool.Query(ctx, query, email, limit, tenantID, platformAdmin)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var out []Run
	for rows.Next() {
		r, err := scanRun(rows)
		if err != nil {
			return nil, err
		}
		out = append(out, *r)
	}
	return out, rows.Err()
}

// ClaimRun атомарно берёт самый старый queued-прогон в running. nil, если очередь пуста.
// FOR UPDATE SKIP LOCKED позволяет запускать любое число worker-реплик без двойной обработки.
func (s *Store) ClaimRun(ctx context.Context) (*Run, error) {
	row := s.pool.QueryRow(ctx, `
		UPDATE runs SET status = 'running', started_at = now()
		WHERE id = (
			SELECT id FROM runs WHERE status = 'queued'
			ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1
		)
		RETURNING id::text, suite_id, COALESCE(tenant_id::text, ''), status, owner_email, pipelines, case_numbers, model, embed_model,
		          repeats, seed, created_at, started_at, finished_at, summary, COALESCE(error, '')`)
	r, err := scanRun(row)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, nil
	}
	return r, err
}

// InsertResult сохраняет результат исполнения кейса.
func (s *Store) InsertResult(ctx context.Context, runID string, r Result) error {
	_, err := s.pool.Exec(ctx, `
		INSERT INTO case_results (run_id, case_number, pipeline, repeat_idx, answer, retrieved, graph_result,
		                          fact_recall, forbidden_hits, passed, context_recall, latency_ms, error)
		VALUES ($1::uuid, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, NULLIF($13, ''))`,
		runID, r.CaseNumber, r.Pipeline, r.RepeatIdx, r.Answer, nullJSON(r.Retrieved), nullJSON(r.GraphResult),
		r.FactRecall, r.ForbiddenHits, r.Passed, r.ContextRecall, r.LatencyMs, r.Error,
	)
	return err
}

// FinishRun завершает прогон с сводкой.
func (s *Store) FinishRun(ctx context.Context, id string, summary any) error {
	data, err := json.Marshal(summary)
	if err != nil {
		return err
	}
	_, err = s.pool.Exec(ctx,
		`UPDATE runs SET status = 'done', summary = $2, finished_at = now() WHERE id = $1::uuid`, id, data)
	return err
}

// FailRun завершает прогон с ошибкой.
func (s *Store) FailRun(ctx context.Context, id, msg string) error {
	_, err := s.pool.Exec(ctx,
		`UPDATE runs SET status = 'failed', error = $2, finished_at = now() WHERE id = $1::uuid`, id, msg)
	return err
}

// ListResults возвращает результаты прогона; pipeline — фильтр (пустой — все).
func (s *Store) ListResults(ctx context.Context, runID, pipeline string) ([]Result, error) {
	rows, err := s.pool.Query(ctx, resultColumns+` WHERE run_id = $1::uuid AND ($2 = '' OR pipeline = $2)
		ORDER BY case_number, pipeline, repeat_idx`, runID, pipeline)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var out []Result
	for rows.Next() {
		r, err := scanResult(rows)
		if err != nil {
			return nil, err
		}
		out = append(out, *r)
	}
	return out, rows.Err()
}

// GetResult возвращает один результат в рамках прогона.
func (s *Store) GetResult(ctx context.Context, runID, resultID string) (*Result, error) {
	row := s.pool.QueryRow(ctx, resultColumns+` WHERE run_id = $1::uuid AND id = $2::uuid`, runID, resultID)
	r, err := scanResult(row)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, ErrNotFound
	}
	return r, err
}

const runColumns = `SELECT id::text, suite_id, COALESCE(tenant_id::text, ''), status, owner_email, pipelines, case_numbers, model, embed_model,
	repeats, seed, created_at, started_at, finished_at, summary, COALESCE(error, '') FROM runs`

const resultColumns = `SELECT id::text, run_id::text, case_number, pipeline, repeat_idx, answer, retrieved, graph_result,
	fact_recall, forbidden_hits, passed, context_recall, latency_ms, COALESCE(error, '') FROM case_results`

type scanner interface {
	Scan(dest ...any) error
}

func scanRun(row scanner) (*Run, error) {
	var (
		r       Run
		cases   []int32
		summary []byte
	)
	err := row.Scan(&r.ID, &r.SuiteID, &r.TenantID, &r.Status, &r.OwnerEmail, &r.Pipelines, &cases, &r.Model, &r.EmbedModel,
		&r.Repeats, &r.Seed, &r.CreatedAt, &r.StartedAt, &r.FinishedAt, &summary, &r.Error)
	if err != nil {
		return nil, err
	}
	r.CaseNumbers = toInts(cases)
	r.Summary = summary
	return &r, nil
}

func scanResult(row scanner) (*Result, error) {
	var (
		r                   Result
		retrieved, graphRes []byte
	)
	err := row.Scan(&r.ID, &r.RunID, &r.CaseNumber, &r.Pipeline, &r.RepeatIdx, &r.Answer, &retrieved, &graphRes,
		&r.FactRecall, &r.ForbiddenHits, &r.Passed, &r.ContextRecall, &r.LatencyMs, &r.Error)
	if err != nil {
		return nil, err
	}
	r.Retrieved = retrieved
	r.GraphResult = graphRes
	return &r, nil
}

func nullJSON(raw json.RawMessage) any {
	if len(raw) == 0 {
		return nil
	}
	return []byte(raw)
}

func toInt32s(in []int) []int32 {
	out := make([]int32, len(in))
	for i, v := range in {
		out[i] = int32(v)
	}
	return out
}

func toInts(in []int32) []int {
	out := make([]int, len(in))
	for i, v := range in {
		out[i] = int(v)
	}
	return out
}
