// Package config loads and validates runtime configuration from environment variables.
// Every setting the binary needs is read here once at startup; nothing else reads os.Getenv.
package config

import (
	"encoding/base64"
	"errors"
	"fmt"
	"log/slog"
	"net/netip"
	"net/url"
	"strconv"
	"strings"
	"time"
)

const (
	EnvDevelopment = "development"
	EnvProduction  = "production"
)

type Config struct {
	Env             string
	Addr            string
	BaseURL         *url.URL
	DatabaseURL     string
	SessionKey      []byte
	RunMigrations   bool
	LogLevel        slog.Level
	TrustedProxies  []netip.Prefix
	MediaDir        string
	ShutdownTimeout time.Duration

	// Optional self-hosted Umami analytics. Both must be set to enable the tracking script.
	UmamiScriptURL *url.URL
	UmamiWebsiteID string
}

func (c Config) IsProduction() bool { return c.Env == EnvProduction }

// UmamiEnabled reports whether the analytics script should be rendered.
func (c Config) UmamiEnabled() bool { return c.UmamiScriptURL != nil && c.UmamiWebsiteID != "" }

// Load reads configuration through getenv (os.Getenv in production, a map in tests)
// and returns every validation problem at once so a misconfigured deploy fails with a full list.
func Load(getenv func(string) string) (Config, error) {
	var errs []error
	get := func(key, def string) string {
		if v := strings.TrimSpace(getenv(key)); v != "" {
			return v
		}
		return def
	}

	cfg := Config{
		Env:         get("APP_ENV", EnvDevelopment),
		Addr:        ":" + get("PORT", "8080"),
		DatabaseURL: get("DATABASE_URL", ""),
		MediaDir:    get("MEDIA_LOCAL_DIR", "./data/media"),
	}

	if cfg.Env != EnvDevelopment && cfg.Env != EnvProduction {
		errs = append(errs, fmt.Errorf("APP_ENV must be %q or %q, got %q", EnvDevelopment, EnvProduction, cfg.Env))
	}

	if cfg.DatabaseURL == "" {
		errs = append(errs, errors.New("DATABASE_URL is required"))
	}

	base, err := url.Parse(get("APP_BASE_URL", "http://localhost:8080"))
	if err != nil || base.Scheme == "" || base.Host == "" {
		errs = append(errs, fmt.Errorf("APP_BASE_URL must be an absolute URL, got %q", get("APP_BASE_URL", "")))
	} else {
		cfg.BaseURL = base
		if cfg.Env == EnvProduction && base.Scheme != "https" {
			errs = append(errs, errors.New("APP_BASE_URL must use https in production"))
		}
	}

	if raw := get("APP_SESSION_KEY", ""); raw != "" {
		key, err := base64.StdEncoding.DecodeString(raw)
		if err != nil || len(key) < 32 {
			errs = append(errs, errors.New("APP_SESSION_KEY must be base64 for at least 32 random bytes (openssl rand -base64 32)"))
		} else {
			cfg.SessionKey = key
		}
	} else if cfg.Env == EnvProduction {
		errs = append(errs, errors.New("APP_SESSION_KEY is required in production"))
	}

	cfg.RunMigrations, err = parseBool(get("RUN_MIGRATIONS", "false"))
	if err != nil {
		errs = append(errs, fmt.Errorf("RUN_MIGRATIONS: %w", err))
	}

	if err := cfg.LogLevel.UnmarshalText([]byte(get("LOG_LEVEL", "info"))); err != nil {
		errs = append(errs, fmt.Errorf("LOG_LEVEL: %w", err))
	}

	for _, raw := range splitList(get("TRUSTED_PROXIES", "")) {
		prefix, err := netip.ParsePrefix(raw)
		if err != nil {
			addr, addrErr := netip.ParseAddr(raw)
			if addrErr != nil {
				errs = append(errs, fmt.Errorf("TRUSTED_PROXIES: %q is not an IP or CIDR", raw))
				continue
			}
			prefix = netip.PrefixFrom(addr, addr.BitLen())
		}
		cfg.TrustedProxies = append(cfg.TrustedProxies, prefix.Masked())
	}

	cfg.ShutdownTimeout, err = time.ParseDuration(get("SHUTDOWN_TIMEOUT", "20s"))
	if err != nil {
		errs = append(errs, fmt.Errorf("SHUTDOWN_TIMEOUT: %w", err))
	}

	umamiScript, umamiID := get("UMAMI_SCRIPT_URL", ""), get("UMAMI_WEBSITE_ID", "")
	if (umamiScript == "") != (umamiID == "") {
		errs = append(errs, errors.New("UMAMI_SCRIPT_URL and UMAMI_WEBSITE_ID must be set together"))
	} else if umamiScript != "" {
		u, err := url.Parse(umamiScript)
		if err != nil || u.Scheme != "https" || u.Host == "" {
			errs = append(errs, fmt.Errorf("UMAMI_SCRIPT_URL must be an absolute https URL, got %q", umamiScript))
		} else {
			cfg.UmamiScriptURL = u
			cfg.UmamiWebsiteID = umamiID
		}
	}

	return cfg, errors.Join(errs...)
}

func parseBool(s string) (bool, error) {
	switch strings.ToLower(s) {
	case "1", "true", "yes", "on":
		return true, nil
	case "0", "false", "no", "off":
		return false, nil
	}
	return strconv.ParseBool(s)
}

func splitList(s string) []string {
	var out []string
	for _, part := range strings.Split(s, ",") {
		if part = strings.TrimSpace(part); part != "" {
			out = append(out, part)
		}
	}
	return out
}
