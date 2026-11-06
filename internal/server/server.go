// Package server wires HTTP routes, middleware and page rendering.
package server

import (
	"bytes"
	"context"
	"errors"
	"log/slog"
	"net"
	"net/http"
	"time"

	"github.com/a-h/templ"
	"github.com/klauspost/compress/gzhttp"

	"github.com/fatihkkokcu/personmeter/internal/assets"
	"github.com/fatihkkokcu/personmeter/internal/config"
	"github.com/fatihkkokcu/personmeter/internal/db/dbgen"
	"github.com/fatihkkokcu/personmeter/internal/i18n"
	"github.com/fatihkkokcu/personmeter/internal/views"
)

// Store is the subset of generated queries the handlers use; tests substitute a fake.
type Store interface {
	SiteStats(ctx context.Context) (dbgen.SiteStatsRow, error)
	ListCategoriesWithVisibleCounts(ctx context.Context) ([]dbgen.ListCategoriesWithVisibleCountsRow, error)
}

type Pinger interface {
	Ping(ctx context.Context) error
}

type Deps struct {
	Config config.Config
	Store  Store
	DB     Pinger
	Assets *assets.Assets
	Logger *slog.Logger
	Now    func() time.Time // defaults to time.Now
}

type Server struct {
	Deps
	site *views.Site
}

func New(d Deps) *Server {
	if d.Now == nil {
		d.Now = time.Now
	}
	site := &views.Site{Assets: d.Assets, BaseURL: d.Config.BaseURL}
	if d.Config.UmamiEnabled() {
		site.Umami = &views.Umami{ScriptURL: d.Config.UmamiScriptURL.String(), WebsiteID: d.Config.UmamiWebsiteID}
	}
	return &Server{Deps: d, site: site}
}

// Handler returns the complete HTTP handler: routes wrapped in the middleware chain.
func (s *Server) Handler() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", s.healthz)
	mux.Handle("GET "+assets.Prefix, s.Assets)
	mux.HandleFunc("GET /robots.txt", s.robots)
	mux.HandleFunc("GET /{$}", s.home)
	mux.HandleFunc("GET /", s.notFound) // other methods on unknown paths get the mux's 405

	umamiOrigin := ""
	if s.Config.UmamiEnabled() {
		u := *s.Config.UmamiScriptURL
		umamiOrigin = u.Scheme + "://" + u.Host
	}

	// Cross-origin protection rejects state-changing requests that browsers mark as cross-site
	// (Sec-Fetch-Site / Origin), which replaces token-based CSRF for every form on the site.
	csrf := http.NewCrossOriginProtection()

	return chain(mux,
		requestID,
		realIP(s.Config.TrustedProxies),
		accessLog(s.Logger),
		securityHeaders(s.Config.IsProduction(), umamiOrigin),
		recoverer(s.Logger, s.serverError),
		func(h http.Handler) http.Handler { return gzhttp.GzipHandler(h) },
		csrf.Handler,
		withLocale,
	)
}

func withLocale(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		next.ServeHTTP(w, r.WithContext(i18n.WithLocale(r.Context(), i18n.Default)))
	})
}

// page builds the layout data shared by every HTML response.
func (s *Server) page(r *http.Request, title string) views.Page {
	return views.Page{
		Site:  s.site,
		Title: title,
		Path:  r.URL.Path,
		Nonce: nonceFrom(r.Context()),
		Query: r.URL.Query().Get("q"),
		Year:  s.Now().Year(),
	}
}

// render buffers the whole page before writing, so a template error becomes a clean 500
// instead of a half-written 200.
func (s *Server) render(w http.ResponseWriter, r *http.Request, status int, c templ.Component) {
	var buf bytes.Buffer
	if err := c.Render(r.Context(), &buf); err != nil {
		s.Logger.ErrorContext(r.Context(), "render failed", "error", err, "request_id", requestIDFrom(r.Context()))
		s.serverError(w, r)
		return
	}
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.WriteHeader(status)
	_, _ = w.Write(buf.Bytes())
}

func (s *Server) serverError(w http.ResponseWriter, r *http.Request) {
	p := s.page(r, i18n.T(r.Context(), "error.500_title"))
	p.NoIndex = true
	var buf bytes.Buffer
	if err := views.ServerError(p).Render(r.Context(), &buf); err != nil {
		http.Error(w, http.StatusText(http.StatusInternalServerError), http.StatusInternalServerError)
		return
	}
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(http.StatusInternalServerError)
	_, _ = w.Write(buf.Bytes())
}

func (s *Server) fail(w http.ResponseWriter, r *http.Request, msg string, err error) {
	s.Logger.ErrorContext(r.Context(), msg, "error", err, "request_id", requestIDFrom(r.Context()))
	s.serverError(w, r)
}

// Run serves until ctx is cancelled, then drains in-flight requests for up to cfg.ShutdownTimeout.
func Run(ctx context.Context, cfg config.Config, h http.Handler, logger *slog.Logger) error {
	srv := &http.Server{
		Addr:              cfg.Addr,
		Handler:           h,
		ReadHeaderTimeout: 5 * time.Second,
		ReadTimeout:       30 * time.Second,
		WriteTimeout:      30 * time.Second,
		IdleTimeout:       120 * time.Second,
		MaxHeaderBytes:    1 << 20,
		ErrorLog:          slog.NewLogLogger(logger.Handler(), slog.LevelWarn),
		BaseContext:       func(net.Listener) context.Context { return ctx },
	}

	errc := make(chan error, 1)
	go func() {
		logger.Info("http server listening", "addr", cfg.Addr)
		errc <- srv.ListenAndServe()
	}()

	select {
	case err := <-errc:
		return err
	case <-ctx.Done():
	}

	logger.Info("shutting down", "timeout", cfg.ShutdownTimeout)
	shutdownCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), cfg.ShutdownTimeout)
	defer cancel()
	if err := srv.Shutdown(shutdownCtx); err != nil {
		return err
	}
	if err := <-errc; !errors.Is(err, http.ErrServerClosed) {
		return err
	}
	return nil
}
