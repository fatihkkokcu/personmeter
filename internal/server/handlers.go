package server

import (
	"context"
	"io"
	"net/http"
	"time"

	"github.com/fatihkkokcu/personmeter/internal/views"
)

// healthz is used by the Docker HEALTHCHECK and Coolify: healthy means "can serve pages",
// which requires the database.
func (s *Server) healthz(w http.ResponseWriter, r *http.Request) {
	ctx, cancel := context.WithTimeout(r.Context(), 2*time.Second)
	defer cancel()
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("Content-Type", "text/plain; charset=utf-8")
	if err := s.DB.Ping(ctx); err != nil {
		s.Logger.WarnContext(ctx, "healthcheck: database unreachable", "error", err)
		w.WriteHeader(http.StatusServiceUnavailable)
		_, _ = io.WriteString(w, "database unavailable\n")
		return
	}
	_, _ = io.WriteString(w, "ok\n")
}

func (s *Server) robots(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "text/plain; charset=utf-8")
	w.Header().Set("Cache-Control", "public, max-age=3600")
	_, _ = io.WriteString(w, "User-agent: *\nDisallow: /moderation/\nDisallow: /staff/\n\nSitemap: "+
		s.Config.BaseURL.JoinPath("sitemap.xml").String()+"\n")
}

func (s *Server) notFound(w http.ResponseWriter, r *http.Request) {
	p := s.page(r, "")
	p.Title = "404"
	p.NoIndex = true
	s.render(w, r, http.StatusNotFound, views.NotFound(p))
}

func (s *Server) home(w http.ResponseWriter, r *http.Request) {
	ctx := r.Context()
	stats, err := s.Store.SiteStats(ctx)
	if err != nil {
		s.fail(w, r, "home: site stats", err)
		return
	}
	cats, err := s.Store.ListCategoriesWithVisibleCounts(ctx)
	if err != nil {
		s.fail(w, r, "home: categories", err)
		return
	}

	data := views.HomeData{
		Stats:            views.HomeStats{People: stats.VisiblePersons, Ratings: stats.Ratings, Members: stats.Users},
		SelectedCategory: r.URL.Query().Get("category"),
	}
	for _, c := range cats {
		data.Categories = append(data.Categories, views.CategoryLink{Name: c.Name, Slug: c.Slug, Count: c.PersonCount})
	}
	s.render(w, r, http.StatusOK, views.Home(s.page(r, ""), data))
}
