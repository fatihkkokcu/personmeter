// Command personmeter is the whole application in one binary.
//
//	personmeter serve              run the web server (default)
//	personmeter migrate up|status  apply or inspect database migrations
//	personmeter migrate reset      roll back every migration (development only)
//	personmeter healthcheck        exit 0 if the local server answers /healthz (Docker HEALTHCHECK)
//	personmeter version
package main

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/fatihkkokcu/personmeter/internal/assets"
	"github.com/fatihkkokcu/personmeter/internal/config"
	"github.com/fatihkkokcu/personmeter/internal/db"
	"github.com/fatihkkokcu/personmeter/internal/db/dbgen"
	"github.com/fatihkkokcu/personmeter/internal/server"
	"github.com/fatihkkokcu/personmeter/web"
)

// version is set at build time: -ldflags "-X main.version=<git sha>".
var version = "dev"

func main() {
	os.Exit(run(os.Args[1:]))
}

func run(args []string) int {
	cmd := "serve"
	if len(args) > 0 {
		cmd, args = args[0], args[1:]
	}

	switch cmd {
	case "version":
		fmt.Println(version)
		return 0
	case "healthcheck":
		return healthcheck()
	}

	cfg, err := config.Load(os.Getenv)
	if err != nil {
		fmt.Fprintf(os.Stderr, "invalid configuration:\n%v\n", err)
		return 2
	}
	logger := newLogger(cfg)
	slog.SetDefault(logger)

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()

	switch cmd {
	case "serve":
		err = serve(ctx, cfg, logger)
	case "migrate":
		err = migrate(ctx, cfg, args)
	default:
		fmt.Fprintf(os.Stderr, "unknown command %q (serve, migrate, healthcheck, version)\n", cmd)
		return 2
	}
	if err != nil {
		logger.Error("fatal", "command", cmd, "error", err)
		return 1
	}
	return 0
}

func newLogger(cfg config.Config) *slog.Logger {
	opts := &slog.HandlerOptions{Level: cfg.LogLevel}
	if cfg.IsProduction() {
		return slog.New(slog.NewJSONHandler(os.Stdout, opts))
	}
	return slog.New(slog.NewTextHandler(os.Stdout, opts))
}

// connect retries for up to a minute: on Coolify the app and database containers can start
// in either order, and failing fast would just make the orchestrator restart us.
func connect(ctx context.Context, url string, logger *slog.Logger) (*pgxpool.Pool, error) {
	deadline := time.Now().Add(time.Minute)
	for {
		pool, err := db.Open(ctx, url)
		if err == nil {
			return pool, nil
		}
		if time.Now().After(deadline) || ctx.Err() != nil {
			return nil, err
		}
		logger.Warn("database not ready, retrying", "error", err)
		select {
		case <-ctx.Done():
			return nil, ctx.Err()
		case <-time.After(2 * time.Second):
		}
	}
}

func serve(ctx context.Context, cfg config.Config, logger *slog.Logger) error {
	logger.Info("starting personmeter", "version", version, "env", cfg.Env)

	pool, err := connect(ctx, cfg.DatabaseURL, logger)
	if err != nil {
		return err
	}
	defer pool.Close()

	if cfg.RunMigrations {
		m, err := db.NewMigrator(pool)
		if err != nil {
			return err
		}
		err = m.Up(ctx)
		_ = m.Close()
		if err != nil {
			return err
		}
	}

	static, err := assets.New(web.Static())
	if err != nil {
		return err
	}

	srv := server.New(server.Deps{
		Config: cfg,
		Store:  dbgen.New(pool),
		DB:     pool,
		Assets: static,
		Logger: logger,
	})
	return server.Run(ctx, cfg, srv.Handler(), logger)
}

func migrate(ctx context.Context, cfg config.Config, args []string) error {
	action := "up"
	if len(args) > 0 {
		action = args[0]
	}
	pool, err := connect(ctx, cfg.DatabaseURL, slog.Default())
	if err != nil {
		return err
	}
	defer pool.Close()
	m, err := db.NewMigrator(pool)
	if err != nil {
		return err
	}
	defer m.Close()

	switch action {
	case "up":
		return m.Up(ctx)
	case "status":
		statuses, err := m.Status(ctx)
		if err != nil {
			return err
		}
		for _, s := range statuses {
			applied := "pending"
			if s.State == "applied" {
				applied = "applied " + s.AppliedAt.Format(time.RFC3339)
			}
			fmt.Printf("%05d  %-40s %s\n", s.Source.Version, s.Source.Path, applied)
		}
		return nil
	case "reset":
		if cfg.IsProduction() {
			return errors.New("migrate reset is disabled in production")
		}
		return m.DownTo(ctx, 0)
	}
	return fmt.Errorf("unknown migrate action %q (up, status, reset)", action)
}

// healthcheck lets the Docker HEALTHCHECK work without curl/wget in the image.
func healthcheck() int {
	port := os.Getenv("PORT")
	if port == "" {
		port = "8080"
	}
	client := http.Client{Timeout: 3 * time.Second}
	resp, err := client.Get("http://127.0.0.1:" + port + "/healthz")
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		fmt.Fprintln(os.Stderr, "unhealthy:", resp.Status)
		return 1
	}
	return 0
}
