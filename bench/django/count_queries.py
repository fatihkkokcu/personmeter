"""Per-page SQL query count and single-request server time (no concurrency).

Usage (inside the bench django container):
    python /bench/django/count_queries.py
Reads /bench/out/targets.json written by the dataset generator.
"""

import json
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, "/app")

import django  # noqa: E402

django.setup()

from django.contrib.auth.models import User  # noqa: E402
from django.db import connection  # noqa: E402
from django.test import Client  # noqa: E402

RUNS = 15
OUT = Path("/bench/out")
targets = json.loads((OUT / "targets.json").read_text())
slugs = targets["slugs"]

pages = [
    ("home", "/"),
    ("people p1", "/people/"),
    ("people deep page", f"/people/?page={max(1, len(slugs) // 12 // 2)}"),
    ("detail (most popular)", f"/person/{slugs[0]}/"),
    ("detail (median)", f"/person/{slugs[len(slugs) // 2]}/"),
    ("search q", f"/search/?q={targets['search_terms'][0]}"),
    ("search filters", f"/search/?q=&tags={targets['tags'][0]}&min_rating=5&sort=-avg_rating"),
    ("top-rated", "/top-rated/"),
    ("collections", "/collections/"),
    ("collection detail", f"/collections/{targets['collections'][0]}/"),
]
auth_only = [("profile", "/profile/")]

user = User.objects.get(username="user2")


class QueryCounter:
    """Counts every SQL execution, survives connection close/reopen between requests."""

    def __init__(self):
        self.count = 0
        self.seconds = 0.0

    def __call__(self, execute, sql, params, many, context):
        t = time.perf_counter()
        try:
            return execute(sql, params, many, context)
        finally:
            self.count += 1
            self.seconds += time.perf_counter() - t


def measure(client, path):
    counter = QueryCounter()
    with connection.execute_wrapper(counter):
        resp = client.get(path)
    assert resp.status_code == 200, (path, resp.status_code)
    sql_ms = counter.seconds * 1000
    timings = []
    for _ in range(RUNS):
        t = time.perf_counter()
        client.get(path)
        timings.append((time.perf_counter() - t) * 1000)
    return dict(queries=counter.count, sql_ms=round(sql_ms, 1),
                server_ms_median=round(statistics.median(timings), 1), html_kb=round(len(resp.content) / 1024, 1))


results = {}
anon = Client()
logged = Client()
logged.force_login(user)
for name, path in pages:
    results[name] = dict(path=path, anon=measure(anon, path), auth=measure(logged, path))
for name, path in auth_only:
    results[name] = dict(path=path, anon=None, auth=measure(logged, path))

(OUT / f"queries-{targets['profile']}.json").write_text(json.dumps(results, indent=2))

print(f"profile {targets['profile']}")
print(f"{'page':24} {'q(anon)':>8} {'q(auth)':>8} {'sql ms':>8} {'srv ms anon':>12} {'srv ms auth':>12} {'html KB':>8}")
for name, r in results.items():
    a, u = r["anon"], r["auth"]
    print(f"{name:24} {a['queries'] if a else '-':>8} {u['queries']:>8} {u['sql_ms']:>8} "
          f"{a['server_ms_median'] if a else '-':>12} {u['server_ms_median']:>12} {u['html_kb']:>8}")
