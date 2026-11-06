package server

import (
	"context"
	"errors"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"net/netip"
	"net/url"
	"regexp"
	"strings"
	"testing"
	"time"

	"github.com/fatihkkokcu/personmeter/internal/assets"
	"github.com/fatihkkokcu/personmeter/internal/config"
	"github.com/fatihkkokcu/personmeter/internal/db/dbgen"
	"github.com/fatihkkokcu/personmeter/web"
)

type fakeStore struct {
	stats dbgen.SiteStatsRow
	cats  []dbgen.ListCategoriesWithVisibleCountsRow
	err   error
}

func (f fakeStore) SiteStats(context.Context) (dbgen.SiteStatsRow, error) { return f.stats, f.err }
func (f fakeStore) ListCategoriesWithVisibleCounts(context.Context) ([]dbgen.ListCategoriesWithVisibleCountsRow, error) {
	return f.cats, f.err
}

type fakeDB struct{ err error }

func (f fakeDB) Ping(context.Context) error { return f.err }

func newTestServer(t *testing.T, store Store, db Pinger, mutate ...func(*config.Config)) http.Handler {
	t.Helper()
	a, err := assets.New(web.Static())
	if err != nil {
		t.Fatal(err)
	}
	cfg := config.Config{
		Env:            config.EnvDevelopment,
		BaseURL:        &url.URL{Scheme: "https", Host: "personmeter.test"},
		TrustedProxies: []netip.Prefix{netip.MustParsePrefix("10.0.0.0/8")},
	}
	for _, m := range mutate {
		m(&cfg)
	}
	return New(Deps{
		Config: cfg,
		Store:  store,
		DB:     db,
		Assets: a,
		Logger: slog.New(slog.NewTextHandler(io.Discard, nil)),
		Now:    func() time.Time { return time.Date(2026, 11, 6, 12, 0, 0, 0, time.UTC) },
	}).Handler()
}

func do(h http.Handler, method, target string, headers ...string) *httptest.ResponseRecorder {
	req := httptest.NewRequest(method, target, nil)
	for i := 0; i+1 < len(headers); i += 2 {
		req.Header.Set(headers[i], headers[i+1])
	}
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	return rec
}

func TestHealthz(t *testing.T) {
	if rec := do(newTestServer(t, fakeStore{}, fakeDB{}), http.MethodGet, "/healthz"); rec.Code != http.StatusOK {
		t.Errorf("healthy: %d", rec.Code)
	}
	rec := do(newTestServer(t, fakeStore{}, fakeDB{err: errors.New("down")}), http.MethodGet, "/healthz")
	if rec.Code != http.StatusServiceUnavailable {
		t.Errorf("db down: %d", rec.Code)
	}
}

func TestHomeRendersWithCSPNonce(t *testing.T) {
	store := fakeStore{
		stats: dbgen.SiteStatsRow{VisiblePersons: 4722, Ratings: 1000000, Users: 50000},
		cats:  []dbgen.ListCategoriesWithVisibleCountsRow{{ID: 1, Name: "Actors", Slug: "actors", PersonCount: 3}},
	}
	rec := do(newTestServer(t, store, fakeDB{}), http.MethodGet, "/?category=actors")
	if rec.Code != http.StatusOK {
		t.Fatalf("status %d", rec.Code)
	}
	body := rec.Body.String()
	for _, want := range []string{
		"<title>Personmeter</title>",
		"1,000,000",
		`href="/?category=actors" aria-current="true"`,
		`<link rel="canonical" href="https://personmeter.test/">`,
		"© 2026 Personmeter",
	} {
		if !strings.Contains(body, want) {
			t.Errorf("body missing %q", want)
		}
	}

	csp := rec.Header().Get("Content-Security-Policy")
	m := regexp.MustCompile(`'nonce-([^']+)'`).FindStringSubmatch(csp)
	if m == nil {
		t.Fatalf("CSP without nonce: %q", csp)
	}
	if !strings.Contains(body, `<script nonce="`+m[1]+`">`) {
		t.Error("inline script does not carry the CSP nonce")
	}
	if strings.Contains(body, "googletagmanager") || strings.Contains(body, "cdn.jsdelivr") {
		t.Error("page must not reference third-party CDNs")
	}
}

func TestHomeDatabaseErrorRendersServerErrorPage(t *testing.T) {
	rec := do(newTestServer(t, fakeStore{err: errors.New("boom")}, fakeDB{}), http.MethodGet, "/")
	if rec.Code != http.StatusInternalServerError || !strings.Contains(rec.Body.String(), "Something went wrong") {
		t.Errorf("status %d", rec.Code)
	}
}

func TestNotFoundAndMethodNotAllowed(t *testing.T) {
	h := newTestServer(t, fakeStore{}, fakeDB{})
	rec := do(h, http.MethodGet, "/no/such/page")
	if rec.Code != http.StatusNotFound || !strings.Contains(rec.Body.String(), "Page not found") {
		t.Errorf("404: %d", rec.Code)
	}
	if !strings.Contains(rec.Body.String(), `<meta name="robots" content="noindex">`) {
		t.Error("404 page must be noindex")
	}
	if rec := do(h, http.MethodPost, "/healthz", "Sec-Fetch-Site", "same-origin"); rec.Code != http.StatusMethodNotAllowed {
		t.Errorf("POST /healthz: %d", rec.Code)
	}
}

func TestCrossSitePostIsRejected(t *testing.T) {
	h := newTestServer(t, fakeStore{}, fakeDB{})
	if rec := do(h, http.MethodPost, "/", "Sec-Fetch-Site", "cross-site"); rec.Code != http.StatusForbidden {
		t.Errorf("cross-site POST: %d, want 403", rec.Code)
	}
}

func TestSecurityHeaders(t *testing.T) {
	prod := newTestServer(t, fakeStore{}, fakeDB{}, func(c *config.Config) {
		c.Env = config.EnvProduction
		c.UmamiScriptURL = &url.URL{Scheme: "https", Host: "stats.personmeter.test", Path: "/script.js"}
		c.UmamiWebsiteID = "site-id"
	})
	rec := do(prod, http.MethodGet, "/")
	for header, want := range map[string]string{
		"X-Content-Type-Options":    "nosniff",
		"X-Frame-Options":           "DENY",
		"Strict-Transport-Security": "max-age=31536000; includeSubDomains; preload",
	} {
		if got := rec.Header().Get(header); got != want {
			t.Errorf("%s = %q, want %q", header, got, want)
		}
	}
	if csp := rec.Header().Get("Content-Security-Policy"); !strings.Contains(csp, "https://stats.personmeter.test") {
		t.Errorf("CSP does not allow the Umami origin: %q", csp)
	}
	if !strings.Contains(rec.Body.String(), `data-website-id="site-id"`) {
		t.Error("Umami script tag missing")
	}
}

func TestStaticAssetsAreServedAndCompressed(t *testing.T) {
	h := newTestServer(t, fakeStore{}, fakeDB{})
	body := do(h, http.MethodGet, "/").Body.String()
	css := regexp.MustCompile(`href="(/static/app\.[0-9a-f]{8}\.css)"`).FindStringSubmatch(body)
	if css == nil {
		t.Fatal("hashed stylesheet link not found")
	}
	rec := do(h, http.MethodGet, css[1], "Accept-Encoding", "gzip")
	if rec.Code != http.StatusOK || rec.Header().Get("Content-Encoding") != "gzip" {
		t.Errorf("css: %d encoding=%q", rec.Code, rec.Header().Get("Content-Encoding"))
	}
}

func TestClientIP(t *testing.T) {
	trusted := func(a netip.Addr) bool { return netip.MustParsePrefix("10.0.0.0/8").Contains(a) }
	cases := []struct {
		name, remote, xff, want string
	}{
		{"direct client ignores header", "203.0.113.7:5000", "1.2.3.4", "203.0.113.7"},
		{"trusted proxy uses right-most untrusted hop", "10.0.0.2:80", "6.6.6.6, 198.51.100.9", "198.51.100.9"},
		{"skips chained trusted proxies", "10.0.0.2:80", "198.51.100.9, 10.0.0.3", "198.51.100.9"},
		{"garbage header falls back to proxy", "10.0.0.2:80", "not-an-ip", "10.0.0.2"},
		{"no header", "10.0.0.2:80", "", "10.0.0.2"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			r := httptest.NewRequest(http.MethodGet, "/", nil)
			r.RemoteAddr = tc.remote
			if tc.xff != "" {
				r.Header.Set("X-Forwarded-For", tc.xff)
			}
			if got := clientIP(r, trusted).String(); got != tc.want {
				t.Errorf("clientIP = %s, want %s", got, tc.want)
			}
		})
	}
}

func TestRecovererRendersErrorPage(t *testing.T) {
	logger := slog.New(slog.NewTextHandler(io.Discard, nil))
	h := recoverer(logger, func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusInternalServerError)
	})(http.HandlerFunc(func(http.ResponseWriter, *http.Request) { panic("boom") }))
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/", nil))
	if rec.Code != http.StatusInternalServerError {
		t.Errorf("status %d", rec.Code)
	}
}
