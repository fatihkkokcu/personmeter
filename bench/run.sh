#!/usr/bin/env bash
# Runs the full k6 suite against one app service and samples container resources.
#   ./run.sh <service> [base_url]
#   ./run.sh django                 # -> http://django:8000
#   ./run.sh go http://go:8080      # (Faz 1+)
# Results land in out/ (k6-<profile>-*.json, stats-<profile>-<service>.txt).
set -euo pipefail
cd "$(dirname "$0")"
export MSYS_NO_PATHCONV=1

SERVICE="${1:?service name}"
BASE_URL="${2:-http://$SERVICE:8000}"
PROFILE="$(python -c 'import json;print(json.load(open("out/targets.json"))["profile"])')"
ENDPOINT_DURATION="${ENDPOINT_DURATION:-20s}"
VUS="${VUS:-32}"
STATS="out/stats-$PROFILE-$SERVICE.txt"

k6() { docker compose run --rm -T -e BASE_URL="$BASE_URL" "$@" k6 run --quiet "${K6_SCRIPT}"; }

sample_stats() {  # sample_stats <label> <seconds>
  local label="$1" secs="$2"
  for _ in $(seq 1 "$secs"); do
    docker stats --no-stream --format "$label {{.Name}} cpu={{.CPUPerc}} mem={{.MemUsage}}" \
      "personmeter-bench-$SERVICE-1" personmeter-bench-db-1 >> "$STATS" 2>/dev/null || true
    sleep 1
  done
}

: > "$STATS"
sample_stats idle 3

echo "== warmup"
K6_SCRIPT=k6/read.js k6 -e MODE=mix -e VUS=8 -e DURATION=10s -e LABEL=warmup >/dev/null

echo "== per-endpoint max throughput ($VUS VUs, $ENDPOINT_DURATION each)"
for ep in home people detail search toprated collections; do
  K6_SCRIPT=k6/read.js k6 -e MODE=endpoint -e ENDPOINT="$ep" -e VUS="$VUS" -e DURATION="$ENDPOINT_DURATION"
done

echo "== mixed max throughput ($VUS VUs, 30s)"
sample_stats mix 25 &
K6_SCRIPT=k6/read.js k6 -e MODE=mix -e VUS="$VUS" -e DURATION=30s
wait

for rate in 20 50; do
  echo "== mixed fixed rate ${rate} rps (30s)"
  K6_SCRIPT=k6/read.js k6 -e MODE=rate -e RATE="$rate" -e DURATION=30s -e LABEL="rate$rate"
done

echo "== logged-in writes (30 VUs, 60s)"
K6_SCRIPT=k6/write.js k6 -e VUS=30 -e DURATION=60s

sample_stats after 2
echo "stats -> $STATS"
