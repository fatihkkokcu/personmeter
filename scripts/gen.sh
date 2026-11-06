#!/usr/bin/env bash
# Regenerates everything that is generated and committed:
#   sqlc     -> internal/db/dbgen/*.go
#   templ    -> internal/views/*_templ.go
#   Tailwind -> web/static/app.css
# Runs in containers, so only Docker is required.
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1

TAILWIND_VERSION=v4.3.4
SQLC_IMAGE=sqlc/sqlc:1.31.1
src="$(pwd -W 2>/dev/null || pwd)"

docker run --rm -v "$src":/src -w /src "$SQLC_IMAGE" generate

scripts/go.sh sh -c "
  set -e
  apk add --no-cache -q libstdc++ libgcc
  go tool templ generate -log-level warn
  tw=.cache/tailwindcss-$TAILWIND_VERSION
  if [ ! -x \"\$tw\" ]; then
    mkdir -p .cache
    wget -qO \"\$tw\" https://github.com/tailwindlabs/tailwindcss/releases/download/$TAILWIND_VERSION/tailwindcss-linux-x64-musl
    chmod +x \"\$tw\"
  fi
  \"\$tw\" -i web/styles/app.css -o web/static/app.css --minify 2>&1 | grep -v '^≈' || true
  test -s web/static/app.css
"
echo "generated: sqlc, templ, tailwind"
