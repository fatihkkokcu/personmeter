package config

import (
	"net/netip"
	"strings"
	"testing"
	"time"
)

func env(m map[string]string) func(string) string {
	return func(k string) string { return m[k] }
}

func TestLoadDevelopmentDefaults(t *testing.T) {
	cfg, err := Load(env(map[string]string{"DATABASE_URL": "postgres://localhost/pm"}))
	if err != nil {
		t.Fatalf("Load: %v", err)
	}
	if cfg.Env != EnvDevelopment || cfg.Addr != ":8080" || cfg.RunMigrations {
		t.Errorf("unexpected defaults: %+v", cfg)
	}
	if cfg.BaseURL.String() != "http://localhost:8080" {
		t.Errorf("BaseURL = %s", cfg.BaseURL)
	}
	if cfg.ShutdownTimeout != 20*time.Second {
		t.Errorf("ShutdownTimeout = %s", cfg.ShutdownTimeout)
	}
	if cfg.UmamiEnabled() {
		t.Error("Umami must be disabled by default")
	}
}

func TestLoadProductionRequiresSecrets(t *testing.T) {
	_, err := Load(env(map[string]string{
		"APP_ENV":      "production",
		"APP_BASE_URL": "http://personmeter.net",
	}))
	if err == nil {
		t.Fatal("expected error")
	}
	for _, want := range []string{"DATABASE_URL is required", "APP_SESSION_KEY is required", "must use https"} {
		if !strings.Contains(err.Error(), want) {
			t.Errorf("error %q does not mention %q", err, want)
		}
	}
}

func TestLoadProductionValid(t *testing.T) {
	cfg, err := Load(env(map[string]string{
		"APP_ENV":          "production",
		"APP_BASE_URL":     "https://personmeter.net",
		"DATABASE_URL":     "postgres://db/pm",
		"APP_SESSION_KEY":  "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY=", // 32 bytes
		"RUN_MIGRATIONS":   "true",
		"TRUSTED_PROXIES":  "10.0.0.0/8, 172.18.0.5",
		"UMAMI_SCRIPT_URL": "https://stats.personmeter.net/script.js",
		"UMAMI_WEBSITE_ID": "abc",
	}))
	if err != nil {
		t.Fatalf("Load: %v", err)
	}
	if !cfg.IsProduction() || !cfg.RunMigrations || len(cfg.SessionKey) != 32 || !cfg.UmamiEnabled() {
		t.Errorf("unexpected config: %+v", cfg)
	}
	want := []netip.Prefix{netip.MustParsePrefix("10.0.0.0/8"), netip.MustParsePrefix("172.18.0.5/32")}
	if len(cfg.TrustedProxies) != 2 || cfg.TrustedProxies[0] != want[0] || cfg.TrustedProxies[1] != want[1] {
		t.Errorf("TrustedProxies = %v, want %v", cfg.TrustedProxies, want)
	}
}

func TestLoadRejectsBadValues(t *testing.T) {
	_, err := Load(env(map[string]string{
		"APP_ENV":          "staging",
		"DATABASE_URL":     "postgres://db/pm",
		"APP_SESSION_KEY":  "c2hvcnQ=",
		"RUN_MIGRATIONS":   "maybe",
		"TRUSTED_PROXIES":  "not-an-ip",
		"UMAMI_SCRIPT_URL": "https://stats.example/script.js",
	}))
	if err == nil {
		t.Fatal("expected error")
	}
	for _, want := range []string{"APP_ENV", "APP_SESSION_KEY", "RUN_MIGRATIONS", "TRUSTED_PROXIES", "UMAMI_SCRIPT_URL and UMAMI_WEBSITE_ID"} {
		if !strings.Contains(err.Error(), want) {
			t.Errorf("error %q does not mention %q", err, want)
		}
	}
}
