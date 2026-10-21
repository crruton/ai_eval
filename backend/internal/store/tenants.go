package store

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
)

// ErrLastAdmin — нельзя убрать последнего админа тенанта.
var ErrLastAdmin = errors.New("cannot remove the last admin of a tenant")

// Tenant — команда: граница доступа к прогонам.
type Tenant struct {
	ID          string    `json:"id"`
	Name        string    `json:"name"`
	CreatedAt   time.Time `json:"created_at"`
	MemberCount int       `json:"member_count"`
	MyRole      string    `json:"my_role"`
}

// Member — участник тенанта с ролью внутри него.
type Member struct {
	Email     string    `json:"email"`
	Role      string    `json:"role"`
	CreatedAt time.Time `json:"created_at"`
}

// CreateTenant создаёт тенант и сразу делает создателя его админом.
func (s *Store) CreateTenant(ctx context.Context, name, adminEmail string) (string, error) {
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return "", err
	}
	defer func() { _ = tx.Rollback(ctx) }()

	var id string
	if err := tx.QueryRow(ctx, `INSERT INTO tenants (name) VALUES ($1) RETURNING id::text`, name).Scan(&id); err != nil {
		return "", err
	}
	if _, err := tx.Exec(ctx, `INSERT INTO tenant_members (tenant_id, email, role) VALUES ($1::uuid, $2, 'admin')`,
		id, adminEmail); err != nil {
		return "", err
	}
	return id, tx.Commit(ctx)
}

// ListTenants возвращает тенанты, где пользователь участник, с его ролью в каждом.
func (s *Store) ListTenants(ctx context.Context, email string) ([]Tenant, error) {
	rows, err := s.pool.Query(ctx, `
		SELECT t.id::text, t.name, t.created_at, m.role,
		       (SELECT count(*) FROM tenant_members x WHERE x.tenant_id = t.id) AS member_count
		FROM tenants t
		JOIN tenant_members m ON m.tenant_id = t.id AND m.email = $1
		ORDER BY t.created_at`, email)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	var out []Tenant
	for rows.Next() {
		var t Tenant
		if err := rows.Scan(&t.ID, &t.Name, &t.CreatedAt, &t.MyRole, &t.MemberCount); err != nil {
			return nil, err
		}
		out = append(out, t)
	}
	return out, rows.Err()
}

// GetTenantRole возвращает роль пользователя в тенанте. ErrNotFound — не участник.
func (s *Store) GetTenantRole(ctx context.Context, tenantID, email string) (string, error) {
	var role string
	err := s.pool.QueryRow(ctx,
		`SELECT role FROM tenant_members WHERE tenant_id = $1::uuid AND email = $2`, tenantID, email).Scan(&role)
	if errors.Is(err, pgx.ErrNoRows) {
		return "", ErrNotFound
	}
	return role, err
}

// TenantExists проверяет, что тенант есть.
func (s *Store) TenantExists(ctx context.Context, tenantID string) (bool, error) {
	var ok bool
	err := s.pool.QueryRow(ctx, `SELECT EXISTS(SELECT 1 FROM tenants WHERE id = $1::uuid)`, tenantID).Scan(&ok)
	return ok, err
}

// AddMember добавляет или обновляет участника тенанта.
func (s *Store) AddMember(ctx context.Context, tenantID, email, role string) error {
	_, err := s.pool.Exec(ctx, `
		INSERT INTO tenant_members (tenant_id, email, role) VALUES ($1::uuid, $2, $3)
		ON CONFLICT (tenant_id, email) DO UPDATE SET role = EXCLUDED.role`,
		tenantID, email, role)
	return err
}

// RemoveMember убирает участника. Последнего админа убрать нельзя: тенант остался бы без управления.
func (s *Store) RemoveMember(ctx context.Context, tenantID, email string) error {
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return err
	}
	defer func() { _ = tx.Rollback(ctx) }()

	var role string
	err = tx.QueryRow(ctx,
		`SELECT role FROM tenant_members WHERE tenant_id = $1::uuid AND email = $2`, tenantID, email).Scan(&role)
	if errors.Is(err, pgx.ErrNoRows) {
		return ErrNotFound
	}
	if err != nil {
		return err
	}
	if role == RoleAdmin {
		var admins int
		if err := tx.QueryRow(ctx,
			`SELECT count(*) FROM tenant_members WHERE tenant_id = $1::uuid AND role = 'admin'`, tenantID).Scan(&admins); err != nil {
			return err
		}
		if admins <= 1 {
			return ErrLastAdmin
		}
	}
	if _, err := tx.Exec(ctx, `DELETE FROM tenant_members WHERE tenant_id = $1::uuid AND email = $2`, tenantID, email); err != nil {
		return err
	}
	return tx.Commit(ctx)
}

// ListMembers возвращает участников тенанта.
func (s *Store) ListMembers(ctx context.Context, tenantID string) ([]Member, error) {
	rows, err := s.pool.Query(ctx,
		`SELECT email, role, created_at FROM tenant_members WHERE tenant_id = $1::uuid ORDER BY created_at`, tenantID)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	var out []Member
	for rows.Next() {
		var m Member
		if err := rows.Scan(&m.Email, &m.Role, &m.CreatedAt); err != nil {
			return nil, err
		}
		out = append(out, m)
	}
	return out, rows.Err()
}

// UserWithTenants — пользователь и число его команд (для списка пользователей).
type UserWithTenants struct {
	Email       string    `json:"email"`
	TenantCount int       `json:"tenant_count"`
	CreatedAt   time.Time `json:"created_at"`
}

// ListUsersWithTenants — все пользователи с числом команд (админ платформы).
func (s *Store) ListUsersWithTenants(ctx context.Context) ([]UserWithTenants, error) {
	rows, err := s.pool.Query(ctx, `
		SELECT u.email, u.created_at,
		       (SELECT count(*) FROM tenant_members m WHERE m.email = u.email) AS tenant_count
		FROM users u ORDER BY u.created_at`)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	var out []UserWithTenants
	for rows.Next() {
		var u UserWithTenants
		if err := rows.Scan(&u.Email, &u.CreatedAt, &u.TenantCount); err != nil {
			return nil, err
		}
		out = append(out, u)
	}
	return out, rows.Err()
}
