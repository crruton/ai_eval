package store

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
	"golang.org/x/crypto/bcrypt"
)

// AllowedEmail — запись белого списка: почта, кто добавил и зачем.
type AllowedEmail struct {
	Email     string    `json:"email"`
	AddedBy   string    `json:"added_by"`
	Note      string    `json:"note"`
	CreatedAt time.Time `json:"created_at"`
}

// EnsureUser создаёт пользователя при первом входе, не затирая существующий хеш пароля.
func (s *Store) EnsureUser(ctx context.Context, email, role string) error {
	_, err := s.pool.Exec(ctx, `
		INSERT INTO users (email, role) VALUES ($1, $2)
		ON CONFLICT (email) DO UPDATE SET role = EXCLUDED.role`,
		email, role)
	return err
}

// SetPasswordHash сохраняет хеш пароля (null разрешён — сброс).
func (s *Store) SetPasswordHash(ctx context.Context, email string, hash []byte) error {
	var value any
	if len(hash) > 0 {
		value = hash
	}
	_, err := s.pool.Exec(ctx, `UPDATE users SET password_hash = $2 WHERE email = $1`, email, value)
	return err
}

// GetUserByEmail возвращает пользователя с хешем пароля.
func (s *Store) GetUserByEmail(ctx context.Context, email string) (*User, []byte, error) {
	var (
		u    User
		hash []byte
	)
	err := s.pool.QueryRow(ctx,
		`SELECT email, role, created_at, password_hash FROM users WHERE email = $1`, email).
		Scan(&u.Email, &u.Role, &u.CreatedAt, &hash)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, nil, ErrNotFound
	}
	return &u, hash, err
}

// AddAllowedEmail добавляет почту в белый список.
func (s *Store) AddAllowedEmail(ctx context.Context, email, addedBy, note string) error {
	_, err := s.pool.Exec(ctx, `
		INSERT INTO allowed_emails (email, added_by, note) VALUES ($1, $2, $3)
		ON CONFLICT (email) DO UPDATE SET note = EXCLUDED.note`,
		email, addedBy, note)
	return err
}

// RemoveAllowedEmail убирает почту из белого списка.
func (s *Store) RemoveAllowedEmail(ctx context.Context, email string) error {
	tag, err := s.pool.Exec(ctx, `DELETE FROM allowed_emails WHERE email = $1`, email)
	if err != nil {
		return err
	}
	if tag.RowsAffected() == 0 {
		return ErrNotFound
	}
	return s.SetPasswordHash(ctx, email, nil)
}

// IsAllowedEmail — есть ли почта в белом списке.
func (s *Store) IsAllowedEmail(ctx context.Context, email string) (bool, error) {
	var ok bool
	err := s.pool.QueryRow(ctx,
		`SELECT EXISTS(SELECT 1 FROM allowed_emails WHERE email = $1)`, email).Scan(&ok)
	return ok, err
}

// ListAllowedEmails — весь белый список.
func (s *Store) ListAllowedEmails(ctx context.Context) ([]AllowedEmail, error) {
	rows, err := s.pool.Query(ctx,
		`SELECT email, added_by, note, created_at FROM allowed_emails ORDER BY created_at`)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	out := []AllowedEmail{}
	for rows.Next() {
		var a AllowedEmail
		if err := rows.Scan(&a.Email, &a.AddedBy, &a.Note, &a.CreatedAt); err != nil {
			return nil, err
		}
		out = append(out, a)
	}
	return out, rows.Err()
}

// HashPassword — bcrypt-хеш пароля (растровые издержки по умолчанию).
func HashPassword(password string) ([]byte, error) {
	return bcrypt.GenerateFromPassword([]byte(password), bcrypt.DefaultCost)
}

// CheckPassword сверяет пароль с хешем.
func CheckPassword(hash []byte, password string) bool {
	return bcrypt.CompareHashAndPassword(hash, []byte(password)) == nil
}
