// Package i18n holds every user-facing UI string. English is the default and only locale for now;
// keeping strings in one catalog from day one makes adding Turkish a data change, not a rewrite.
package i18n

import (
	"context"
	"fmt"
)

type Locale string

const (
	English Locale = "en"
	Default        = English
)

var catalogs = map[Locale]map[string]string{
	English: en,
}

type ctxKey struct{}

// WithLocale stores the request locale in ctx.
func WithLocale(ctx context.Context, l Locale) context.Context {
	return context.WithValue(ctx, ctxKey{}, l)
}

func FromContext(ctx context.Context) Locale {
	if l, ok := ctx.Value(ctxKey{}).(Locale); ok {
		return l
	}
	return Default
}

// T translates key for the locale in ctx, formatting args with fmt.Sprintf when given.
// Missing keys fall back to English and finally to the key itself, so a gap is visible, not fatal.
func T(ctx context.Context, key string, args ...any) string {
	msg, ok := catalogs[FromContext(ctx)][key]
	if !ok {
		if msg, ok = en[key]; !ok {
			msg = key
		}
	}
	if len(args) > 0 {
		return fmt.Sprintf(msg, args...)
	}
	return msg
}

// Keys returns the English catalog keys; used by tests to check other locales are complete.
func Keys() []string {
	keys := make([]string, 0, len(en))
	for k := range en {
		keys = append(keys, k)
	}
	return keys
}
