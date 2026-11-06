#!/usr/bin/env bash
# Runs a command inside the pinned Go toolchain container, so no local Go install is needed.
#   scripts/go.sh go test ./...
#   scripts/go.sh go tool templ generate
# Extra docker flags (e.g. a network) can be passed with DOCKER_GO_ARGS.
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1
src="$(pwd -W 2>/dev/null || pwd)"
exec docker run --rm -i \
  -v "$src":/src -w /src \
  -v personmeter-gomod:/go/pkg/mod \
  -v personmeter-gocache:/root/.cache/go-build \
  -e GOFLAGS=-buildvcs=false \
  ${DOCKER_GO_ARGS:-} \
  golang:1.27-alpine "$@"
