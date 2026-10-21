package store

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
)

// CustomSuitePrefix — префикс id пользовательских наборов. Встроенные наборы живут в suite-сервисе.
const CustomSuitePrefix = "c-"

// IsCustomSuiteID сообщает, относится ли id к пользовательскому набору.
func IsCustomSuiteID(id string) bool {
	return len(id) > len(CustomSuitePrefix) && id[:len(CustomSuitePrefix)] == CustomSuitePrefix
}

// CustomSuite — метаданные пользовательского набора.
type CustomSuite struct {
	ID         string    `json:"id"`
	TenantID   string    `json:"tenant_id"`
	OwnerEmail string    `json:"owner_email"`
	Name       string    `json:"name"`
	CaseCount  int       `json:"case_count"`
	KGCases    int       `json:"kg_cases"`
	CreatedAt  time.Time `json:"created_at"`
}

// NewCustomSuiteID создаёт случайный id набора.
func NewCustomSuiteID() (string, error) {
	b := make([]byte, 12)
	if _, err := rand.Read(b); err != nil {
		return "", err
	}
	return CustomSuitePrefix + hex.EncodeToString(b), nil
}

// CreateCustomSuite сохраняет набор. body — JSON набора.
func (s *Store) CreateCustomSuite(ctx context.Context, cs CustomSuite, body []byte) error {
	_, err := s.pool.Exec(ctx, `
		INSERT INTO custom_suites (id, tenant_id, owner_email, name, cases_count, kg_cases, body)
		VALUES ($1, $2::uuid, $3, $4, $5, $6, $7::jsonb)`,
		cs.ID, cs.TenantID, cs.OwnerEmail, cs.Name, cs.CaseCount, cs.KGCases, body)
	return err
}

// ListCustomSuites возвращает наборы команд, в которых состоит пользователь (платформенный админ — все).
func (s *Store) ListCustomSuites(ctx context.Context, email string, platformAdmin bool) ([]CustomSuite, error) {
	rows, err := s.pool.Query(ctx, `
		SELECT id, tenant_id::text, owner_email, name, cases_count, kg_cases, created_at
		FROM custom_suites
		WHERE $2::boolean OR tenant_id IN (SELECT tenant_id FROM tenant_members WHERE email = $1)
		ORDER BY created_at DESC`, email, platformAdmin)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var out []CustomSuite
	for rows.Next() {
		var cs CustomSuite
		if err := rows.Scan(&cs.ID, &cs.TenantID, &cs.OwnerEmail, &cs.Name, &cs.CaseCount, &cs.KGCases, &cs.CreatedAt); err != nil {
			return nil, err
		}
		out = append(out, cs)
	}
	return out, rows.Err()
}

// GetCustomSuite возвращает метаданные и JSON тела набора; ErrNotFound, если набора нет.
func (s *Store) GetCustomSuite(ctx context.Context, id string) (CustomSuite, []byte, error) {
	var cs CustomSuite
	var body []byte
	err := s.pool.QueryRow(ctx, `
		SELECT id, tenant_id::text, owner_email, name, cases_count, kg_cases, created_at, body::text
		FROM custom_suites WHERE id = $1`, id).
		Scan(&cs.ID, &cs.TenantID, &cs.OwnerEmail, &cs.Name, &cs.CaseCount, &cs.KGCases, &cs.CreatedAt, &body)
	if errors.Is(err, pgx.ErrNoRows) {
		return CustomSuite{}, nil, ErrNotFound
	}
	return cs, body, err
}

// DeleteCustomSuite удаляет набор. Прогоны, созданные по нему, остаются с результатами.
func (s *Store) DeleteCustomSuite(ctx context.Context, id string) error {
	tag, err := s.pool.Exec(ctx, `DELETE FROM custom_suites WHERE id = $1`, id)
	if err != nil {
		return err
	}
	if tag.RowsAffected() == 0 {
		return ErrNotFound
	}
	return nil
}
