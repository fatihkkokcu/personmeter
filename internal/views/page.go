// Package views contains the templ components that render every HTML page.
package views

import (
	"context"
	"fmt"
	"io"
	"net/url"
	"strconv"
	"strings"

	"github.com/a-h/templ"

	"github.com/fatihkkokcu/personmeter/internal/assets"
	"github.com/fatihkkokcu/personmeter/internal/i18n"
)

// Site holds per-process data every page needs.
type Site struct {
	Assets  *assets.Assets
	BaseURL *url.URL
	Umami   *Umami // nil when analytics is disabled
}

type Umami struct {
	ScriptURL string
	WebsiteID string
}

// User is the signed-in user as the templates need it (nil when anonymous).
type User struct {
	ID       int64
	Username string
	IsStaff  bool
}

// Page is the per-request data shared by the layout.
type Page struct {
	Site        *Site
	Title       string // without the " · Personmeter" suffix; empty for the home page
	Description string // empty uses the site description
	Path        string // request path, used for canonical URL and active navigation
	Nonce       string // CSP nonce for inline scripts
	User        *User
	Query       string // current search query, echoed in the navbar search box
	Year        int
	NoIndex     bool // error pages and private pages
}

func (p Page) FullTitle(ctx context.Context) string {
	site := i18n.T(ctx, "site.name")
	if p.Title == "" {
		return site
	}
	return p.Title + " · " + site
}

func (p Page) MetaDescription(ctx context.Context) string {
	if p.Description != "" {
		return p.Description
	}
	return i18n.T(ctx, "site.description")
}

func (p Page) Canonical() string {
	if p.Site == nil || p.Site.BaseURL == nil {
		return p.Path
	}
	return p.Site.BaseURL.JoinPath(p.Path).String()
}

// NavActive reports whether the navigation entry rooted at prefix is the current section.
func (p Page) NavActive(prefix string) bool {
	return strings.HasPrefix(p.Path, prefix)
}

func (p Page) Asset(name string) string { return p.Site.Assets.Path(name) }

// Icon renders an inline Lucide icon. Inline SVG costs no request and inherits currentColor.
func Icon(name string, size int) templ.Component {
	inner, ok := iconPaths[name]
	if !ok {
		panic("views: unknown icon " + name)
	}
	s := strconv.Itoa(size)
	svg := `<svg xmlns="http://www.w3.org/2000/svg" width="` + s + `" height="` + s +
		`" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"` +
		` stroke-linejoin="round" aria-hidden="true" focusable="false">` + inner + `</svg>`
	return templ.ComponentFunc(func(_ context.Context, w io.Writer) error {
		_, err := io.WriteString(w, svg)
		return err
	})
}

// formatCount renders 1234567 as "1,234,567".
func formatCount(n int64) string {
	s := strconv.FormatInt(n, 10)
	neg := strings.HasPrefix(s, "-")
	s = strings.TrimPrefix(s, "-")
	var b strings.Builder
	for i, c := range s {
		if i > 0 && (len(s)-i)%3 == 0 {
			b.WriteByte(',')
		}
		b.WriteRune(c)
	}
	if neg {
		return "-" + b.String()
	}
	return b.String()
}

func categoryHref(slug string) templ.SafeURL {
	return templ.SafeURL(fmt.Sprintf("/?category=%s", url.QueryEscape(slug)))
}
