package store

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
)

// Роли пользователей.
const (
	RoleAdmin = "admin"
	RoleUser  = "user"
)

// ErrCodeInvalid — код входа не найден.
var ErrCodeInvalid = errors.New("invalid code")

// ErrCodeExpired — код просрочен или число попыток исчерпано.
var ErrCodeExpired = errors.New("code expired")

// User — пользователь: почта и роль.
type User struct {
	Email     string    `json:"email"`
	Role      string    `json:"role"`
	CreatedAt time.Time `json:"created_at"`
}

// UpsertUser создаёт пользователя или обновляет роль (решение принимает вызывающий).
func (s *Store) UpsertUser(ctx context.Context, email, role string) error {
	_, err := s.pool.Exec(ctx, `
		INSERT INTO users (email, role) VALUES ($1, $2)
		ON CONFLICT (email) DO UPDATE SET role = EXCLUDED.role`,
		email, role,
	)
	return err
}

// GetUser возвращает пользователя по почте.
func (s *Store) GetUser(ctx context.Context, email string) (*User, error) {
	var u User
	err := s.pool.QueryRow(ctx, `SELECT email, role, created_at FROM users WHERE email = $1`, email).
		Scan(&u.Email, &u.Role, &u.CreatedAt)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, ErrNotFound
	}
	return &u, err
}

// ListUsers возвращает всех пользователей (админу — для управления).
func (s *Store) ListUsers(ctx context.Context) ([]User, error) {
	rows, err := s.pool.Query(ctx, `SELECT email, role, created_at FROM users ORDER BY created_at`)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var out []User
	for rows.Next() {
		var u User
		if err := rows.Scan(&u.Email, &u.Role, &u.CreatedAt); err != nil {
			return nil, err
		}
		out = append(out, u)
	}
	return out, rows.Err()
}

// SaveLoginCode сохраняет хеш одноразового кода для почты.
func (s *Store) SaveLoginCode(ctx context.Context, codeHash, email string, expiresAt time.Time) error {
	_, err := s.pool.Exec(ctx, `INSERT INTO login_codes (code_hash, email, expires_at) VALUES ($1, $2, $3)`,
		codeHash, email, expiresAt)
	return err
}

// ConsumeLoginCode проверяет одноразовый код и возвращает почту.
// Неизвестный код — ErrCodeInvalid, просроченный или использованный — ErrCodeExpired.
// Код одноразовый: повторное использование невозможно.
func (s *Store) ConsumeLoginCode(ctx context.Context, codeHash string) (string, error) {
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return "", err
	}
	defer func() { _ = tx.Rollback(ctx) }()

	var email string
	var expiresAt time.Time
	var consumedAt *time.Time
	err = tx.QueryRow(ctx, `SELECT email, expires_at, consumed_at FROM login_codes
		WHERE code_hash = $1 FOR UPDATE`, codeHash).Scan(&email, &expiresAt, &consumedAt)
	if errors.Is(err, pgx.ErrNoRows) {
		return "", ErrCodeInvalid
	}
	if err != nil {
		return "", err
	}
	if consumedAt != nil || time.Now().After(expiresAt) {
		return "", ErrCodeExpired
	}
	if _, err := tx.Exec(ctx, `UPDATE login_codes SET consumed_at = now() WHERE code_hash = $1`, codeHash); err != nil {
		return "", err
	}
	return email, tx.Commit(ctx)
}

// SaveSession сохраняет хеш токена сессии.
func (s *Store) SaveSession(ctx context.Context, tokenHash, email, role string, expiresAt time.Time) error {
	_, err := s.pool.Exec(ctx, `INSERT INTO sessions (token_hash, email, role, expires_at) VALUES ($1, $2, $3, $4)`,
		tokenHash, email, role, expiresAt)
	return err
}

// GetSession возвращает пользователя по хешу токена сессии (если сессия жива).
func (s *Store) GetSession(ctx context.Context, tokenHash string) (*User, error) {
	var u User
	err := s.pool.QueryRow(ctx, `
		SELECT u.email, s.role, u.created_at FROM sessions s
		JOIN users u ON u.email = s.email
		WHERE s.token_hash = $1 AND s.expires_at > now()`, tokenHash).
		Scan(&u.Email, &u.Role, &u.CreatedAt)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, ErrNotFound
	}
	return &u, err
}

// DeleteSession удаляет сессию (выход).
func (s *Store) DeleteSession(ctx context.Context, tokenHash string) error {
	_, err := s.pool.Exec(ctx, `DELETE FROM sessions WHERE token_hash = $1`, tokenHash)
	return err
}
