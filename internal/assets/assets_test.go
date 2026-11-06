package assets

import (
	"net/http"
	"net/http/httptest"
	"regexp"
	"testing"
	"testing/fstest"
)

func TestHashedPathsAndCaching(t *testing.T) {
	a, err := New(fstest.MapFS{
		"app.css":         {Data: []byte("body{}")},
		"fonts/inter.woff2": {Data: []byte("wOF2")},
	})
	if err != nil {
		t.Fatal(err)
	}

	css := a.Path("app.css")
	if !regexp.MustCompile(`^/static/app\.[0-9a-f]{8}\.css$`).MatchString(css) {
		t.Fatalf("Path(app.css) = %q", css)
	}

	rec := httptest.NewRecorder()
	a.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, css, nil))
	if rec.Code != http.StatusOK || rec.Body.String() != "body{}" {
		t.Fatalf("hashed GET: %d %q", rec.Code, rec.Body)
	}
	if got := rec.Header().Get("Cache-Control"); got != "public, max-age=31536000, immutable" {
		t.Errorf("hashed Cache-Control = %q", got)
	}
	if got := rec.Header().Get("Content-Type"); got != "text/css; charset=utf-8" {
		t.Errorf("Content-Type = %q", got)
	}

	rec = httptest.NewRecorder()
	a.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/static/fonts/inter.woff2", nil))
	if rec.Code != http.StatusOK || rec.Header().Get("Cache-Control") != "public, max-age=3600" {
		t.Errorf("plain GET: %d %q", rec.Code, rec.Header().Get("Cache-Control"))
	}

	rec = httptest.NewRecorder()
	a.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/static/missing.js", nil))
	if rec.Code != http.StatusNotFound {
		t.Errorf("missing file: %d", rec.Code)
	}
}

func TestCSSReferencesAreRewrittenToHashedURLs(t *testing.T) {
	a, err := New(fstest.MapFS{
		"app.css":           {Data: []byte(`@font-face{src:url("/static/fonts/inter.woff2")}`)},
		"fonts/inter.woff2": {Data: []byte("wOF2")},
	})
	if err != nil {
		t.Fatal(err)
	}
	rec := httptest.NewRecorder()
	a.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, a.Path("app.css"), nil))
	want := `@font-face{src:url("` + a.Path("fonts/inter.woff2") + `")}`
	if rec.Body.String() != want {
		t.Errorf("css = %q, want %q", rec.Body, want)
	}
}

func TestPathPanicsOnUnknownAsset(t *testing.T) {
	a, _ := New(fstest.MapFS{})
	defer func() {
		if recover() == nil {
			t.Error("expected panic")
		}
	}()
	a.Path("nope.css")
}
