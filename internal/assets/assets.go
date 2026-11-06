// Package assets serves embedded static files under content-hashed URLs
// (/static/app.3f9a1c2b.css) so they can be cached forever with "immutable".
package assets

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"io/fs"
	"mime"
	"net/http"
	"path"
	"strings"
	"time"
)

const Prefix = "/static/"

type file struct {
	data        []byte
	contentType string
}

// Assets maps logical names ("app.css") to hashed URLs and serves both forms.
type Assets struct {
	byLogical map[string]string // "app.css" -> "/static/app.3f9a1c2b.css"
	files     map[string]file   // "app.3f9a1c2b.css" and "app.css" -> content
	modTime   time.Time
}

// New reads every file in fsys into memory. The static bundle is small (fonts, css, js, icons),
// so serving from memory avoids disk I/O and lets us hash once at startup.
// CSS files are hashed last, after their url(/static/...) references are rewritten to hashed
// URLs, so fonts referenced from CSS are cached immutably too.
func New(fsys fs.FS) (*Assets, error) {
	a := &Assets{byLogical: map[string]string{}, files: map[string]file{}, modTime: time.Now()}
	var cssFiles []string
	err := fs.WalkDir(fsys, ".", func(p string, d fs.DirEntry, err error) error {
		if err != nil || d.IsDir() {
			return err
		}
		if path.Ext(p) == ".css" {
			cssFiles = append(cssFiles, p)
			return nil
		}
		data, err := fs.ReadFile(fsys, p)
		if err != nil {
			return err
		}
		a.add(p, data)
		return nil
	})
	if err != nil {
		return nil, fmt.Errorf("load static assets: %w", err)
	}
	for _, p := range cssFiles {
		data, err := fs.ReadFile(fsys, p)
		if err != nil {
			return nil, fmt.Errorf("load static assets: %w", err)
		}
		for logical, hashed := range a.byLogical {
			data = bytes.ReplaceAll(data, []byte(Prefix+logical), []byte(hashed))
		}
		a.add(p, data)
	}
	return a, nil
}

func (a *Assets) add(p string, data []byte) {
	sum := sha256.Sum256(data)
	ext := path.Ext(p)
	hashed := strings.TrimSuffix(p, ext) + "." + hex.EncodeToString(sum[:4]) + ext
	ct := mime.TypeByExtension(ext)
	if ct == "" {
		ct = http.DetectContentType(data)
	}
	f := file{data: data, contentType: ct}
	a.files[hashed] = f
	a.files[p] = f
	a.byLogical[p] = Prefix + hashed
}

// Path returns the hashed URL for a logical asset name. It panics on unknown names so a
// typo in a template fails the first render in tests instead of shipping a broken link.
func (a *Assets) Path(name string) string {
	p, ok := a.byLogical[name]
	if !ok {
		panic("assets: unknown static file " + name)
	}
	return p
}

// ServeHTTP serves /static/<name>. Hashed names get a one-year immutable cache; plain names
// (e.g. referenced from CSS before hashing, or by external tools) get a short cache.
func (a *Assets) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	name := strings.TrimPrefix(r.URL.Path, Prefix)
	f, ok := a.files[name]
	if !ok {
		http.NotFound(w, r)
		return
	}
	w.Header().Set("Content-Type", f.contentType)
	if _, plain := a.byLogical[name]; plain {
		w.Header().Set("Cache-Control", "public, max-age=3600")
	} else {
		w.Header().Set("Cache-Control", "public, max-age=31536000, immutable")
	}
	http.ServeContent(w, r, name, a.modTime, bytes.NewReader(f.data))
}
