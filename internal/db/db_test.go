package db

import (
	"context"
	"os"
	"testing"

	"github.com/jackc/pgx/v5/pgxpool"
)

// testPool connects to TEST_DATABASE_URL. The database is wiped by the test, so never point it
// at anything you care about. Tests skip when the variable is unset (CI always sets it).
func testPool(t *testing.T) *pgxpool.Pool {
	t.Helper()
	url := os.Getenv("TEST_DATABASE_URL")
	if url == "" {
		t.Skip("TEST_DATABASE_URL not set")
	}
	pool, err := Open(context.Background(), url)
	if err != nil {
		t.Fatalf("open: %v", err)
	}
	t.Cleanup(pool.Close)
	return pool
}

// The Django migrations could not be applied to an empty PostgreSQL (docs/baseline.md §3.1).
// This test guarantees ours always can, and that they roll back cleanly.
func TestMigrationsUpDownUp(t *testing.T) {
	ctx := context.Background()
	pool := testPool(t)
	m, err := NewMigrator(pool)
	if err != nil {
		t.Fatal(err)
	}
	defer m.Close()

	if err := m.DownTo(ctx, 0); err != nil {
		t.Fatalf("initial down: %v", err)
	}
	if err := m.Up(ctx); err != nil {
		t.Fatalf("up: %v", err)
	}
	if err := m.DownTo(ctx, 0); err != nil {
		t.Fatalf("down: %v", err)
	}
	if err := m.Up(ctx); err != nil {
		t.Fatalf("up again: %v", err)
	}
	if err := m.Up(ctx); err != nil {
		t.Fatalf("up must be idempotent: %v", err)
	}
}

func TestCounterTriggers(t *testing.T) {
	ctx := context.Background()
	pool := testPool(t)
	m, err := NewMigrator(pool)
	if err != nil {
		t.Fatal(err)
	}
	defer m.Close()
	if err := m.Up(ctx); err != nil {
		t.Fatal(err)
	}

	tx, err := pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer tx.Rollback(ctx) //nolint:errcheck // test cleanup

	exec := func(sql string, args ...any) {
		t.Helper()
		if _, err := tx.Exec(ctx, sql, args...); err != nil {
			t.Fatalf("%s: %v", sql, err)
		}
	}
	var u1, u2, p1, p2 int64
	if err := tx.QueryRow(ctx, `INSERT INTO users (username, password_hash) VALUES ('alice', 'x') RETURNING id`).Scan(&u1); err != nil {
		t.Fatal(err)
	}
	if err := tx.QueryRow(ctx, `INSERT INTO users (username, password_hash) VALUES ('bob', 'x') RETURNING id`).Scan(&u2); err != nil {
		t.Fatal(err)
	}
	if err := tx.QueryRow(ctx, `INSERT INTO persons (name, slug, description) VALUES ('Ada Lovelace', 'ada-lovelace', 'Mathematician') RETURNING id`).Scan(&p1); err != nil {
		t.Fatal(err)
	}
	if err := tx.QueryRow(ctx, `INSERT INTO persons (name, slug, description) VALUES ('Alan Turing', 'alan-turing', 'Computer scientist') RETURNING id`).Scan(&p2); err != nil {
		t.Fatal(err)
	}

	check := func(id int64, wantCount, wantSum, wantFav int, wantAvg float32) {
		t.Helper()
		var count, sum, fav int
		var avg float32
		if err := tx.QueryRow(ctx, `SELECT ratings_count, ratings_sum, favorites_count, ratings_avg FROM persons WHERE id = $1`, id).
			Scan(&count, &sum, &fav, &avg); err != nil {
			t.Fatal(err)
		}
		if count != wantCount || sum != wantSum || fav != wantFav || avg != wantAvg {
			t.Errorf("person %d: count=%d sum=%d fav=%d avg=%v, want %d %d %d %v",
				id, count, sum, fav, avg, wantCount, wantSum, wantFav, wantAvg)
		}
	}

	exec(`INSERT INTO ratings (person_id, user_id, score) VALUES ($1, $2, 8), ($1, $3, 5)`, p1, u1, u2)
	check(p1, 2, 13, 0, 6.5)

	exec(`UPDATE ratings SET score = 10 WHERE person_id = $1 AND user_id = $2`, p1, u2)
	check(p1, 2, 18, 0, 9)

	exec(`UPDATE ratings SET person_id = $1 WHERE person_id = $2 AND user_id = $3`, p2, p1, u1)
	check(p1, 1, 10, 0, 10)
	check(p2, 1, 8, 0, 8)

	exec(`DELETE FROM ratings WHERE person_id = $1`, p1)
	check(p1, 0, 0, 0, 0)

	exec(`INSERT INTO favorites (user_id, person_id) VALUES ($1, $2), ($3, $2)`, u1, p2, u2)
	check(p2, 1, 8, 2, 8)
	exec(`DELETE FROM favorites WHERE user_id = $1`, u1)
	check(p2, 1, 8, 1, 8)
}

func TestSearchColumnUnaccents(t *testing.T) {
	ctx := context.Background()
	pool := testPool(t)
	m, err := NewMigrator(pool)
	if err != nil {
		t.Fatal(err)
	}
	defer m.Close()
	if err := m.Up(ctx); err != nil {
		t.Fatal(err)
	}

	tx, err := pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer tx.Rollback(ctx) //nolint:errcheck // test cleanup

	if _, err := tx.Exec(ctx, `INSERT INTO persons (name, slug, description) VALUES ('Barış Manço', 'baris-manco', 'Şarkıcı ve söz yazarı')`); err != nil {
		t.Fatal(err)
	}
	var found bool
	if err := tx.QueryRow(ctx, `SELECT EXISTS (SELECT 1 FROM persons WHERE search @@ plainto_tsquery('simple', immutable_unaccent('baris')))`).Scan(&found); err != nil {
		t.Fatal(err)
	}
	if !found {
		t.Error("full-text search for 'baris' should match 'Barış'")
	}
}
