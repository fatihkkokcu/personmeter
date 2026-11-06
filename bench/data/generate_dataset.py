"""Deterministic benchmark dataset for the Django schema.

Usage (inside the bench django container):
    python /bench/data/generate_dataset.py --profile S|L

Wipes the bench database's application tables and bulk-loads them with COPY.
The same profile + seed must later be reproduced by the Go `seed-dev` command so
that Django and Go are measured against identical data.

Profiles
  S: mirrors the current local dev database (launch-day scale).
  L: growth scenario used to expose query costs that are invisible at S scale.
"""

import argparse
import json
import os
import random
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, "/app")

import django  # noqa: E402

django.setup()

from django.contrib.auth.hashers import make_password  # noqa: E402
from django.db import connection, transaction  # noqa: E402
from django.utils.text import slugify  # noqa: E402

from core.models import normalize_slug_source  # noqa: E402

PROFILES = {
    "S": dict(persons=100, users=123, ratings=6_240, comments=416, favorites=354, collections=7, items_per_collection=4),
    "L": dict(persons=5_000, users=50_000, ratings=1_000_000, comments=100_000, favorites=50_000, collections=2_000, items_per_collection=10),
}

SEED = 20261016
BENCH_PASSWORD = "bench-password-123"
NOW = datetime(2026, 10, 16, 12, 0, tzinfo=timezone.utc)

CATEGORIES = ["Actors", "Athletes", "Creators", "Musicians", "Public Figures"]
FIRST = """Ada Alan Alex Ali Amara Ana Andre Aria Ayla Ben Bora Carla Chen Clara Dana David Defne Deniz Diego Elif Ella Emir
Emma Eren Ezra Fatma Felix Hana Hugo Ines Iris Ivan Jack Jade Jonas Kai Kemal Lara Leo Lina Luca Maya Mehmet Mila Nina
Noah Omar Oscar Paula Ravi Rosa Sara Selin Sofia Tariq Theo Uma Vera Yusuf Zara""".split()
LAST = """Adams Akin Alvarez Arslan Baker Bauer Becker Bianchi Brown Celik Chen Costa Demir Dubois Erdem Fischer Garcia Gomez
Grant Gunes Hansen Hoffmann Ito Jensen Kaya Keller Khan Kim Koch Kurt Larsen Laurent Lee Lopez Martin Meyer Moreau
Murphy Nakamura Novak Ozturk Park Patel Perez Petrov Polat Quinn Rossi Russo Sahin Santos Sato Schmidt Silva Singh
Smith Sorensen Suzuki Tanaka Taylor Torres Turan Vargas Walker Weber Wilson Wong Yamamoto Yildiz Yilmaz Young Zhang""".split()
TAGS = """actor film television hollywood award-winning musician pop rap rock jazz songwriter touring athlete football basketball
tennis olympian creator youtube streaming podcast gaming politician author activist entrepreneur scientist chef comedian
director producer model fashion philanthropist journalist""".split()
WORDS = """known for career global audience influence award performance public role record history team stage brand
community record-breaking leadership debate interview season tour album series match championship campaign venture
creative critical acclaim fans growth decade impact style energy vision talent work legacy early later major""".split()
CITIES = """Istanbul Ankara Izmir Berlin London Paris Madrid Rome Amsterdam Vienna Prague Warsaw Lisbon Athens Dublin
New-York Toronto Chicago Mexico-City Sao-Paulo Buenos-Aires Tokyo Seoul Mumbai Dubai Cairo Lagos Sydney Singapore""".split()


def sentence(rng, n_min, n_max):
    words = [rng.choice(WORDS) for _ in range(rng.randint(n_min, n_max))]
    return " ".join(words).capitalize() + "."


def random_past(rng, days=365, recent_share=0.2):
    if rng.random() < recent_share:
        delta = timedelta(seconds=rng.randint(0, 30 * 86400))
    else:
        delta = timedelta(seconds=rng.randint(0, days * 86400))
    return NOW - delta


def zipf_cum_weights(n, exponent):
    total = 0.0
    cum = []
    for rank in range(1, n + 1):
        total += 1.0 / rank**exponent
        cum.append(total)
    return cum


def copy_rows(cursor, table, columns, rows):
    cols = ", ".join(f'"{c}"' for c in columns)
    with cursor.copy(f"COPY {table} ({cols}) FROM STDIN") as copy:
        for row in rows:
            copy.write_row(row)


def reset_sequences(cursor, tables):
    for table in tables:
        cursor.execute(
            f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), COALESCE((SELECT MAX(id) FROM {table}), 1))"
        )


def build(profile_name):
    spec = PROFILES[profile_name]
    rng = random.Random(SEED)
    t0 = time.time()

    image_dir = Path("/app/media/person_images")
    images = sorted(p.name for p in image_dir.iterdir() if p.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"})
    if not images:
        sys.exit("No images found in /app/media/person_images")

    # --- categories
    categories = [(i + 1, name, f"{name} category.", NOW - timedelta(days=400)) for i, name in enumerate(CATEGORIES)]

    # --- users (+ profiles, ids aligned); id 1 = staff
    pw_hash = make_password(BENCH_PASSWORD)
    users, profiles = [], []
    for uid in range(1, spec["users"] + 1):
        joined = random_past(rng, days=400, recent_share=0.1)
        is_admin = uid == 1
        username = "benchadmin" if is_admin else f"user{uid}"
        users.append((uid, pw_hash, None, is_admin, username, "", "", f"{username}@example.test", is_admin, True, joined))
        birth = None
        if rng.random() < 0.7:
            birth = date(rng.randint(1960, 2008), rng.randint(1, 12), rng.randint(1, 28))
        location = rng.choice(CITIES) if rng.random() < 0.8 else ""
        profiles.append((uid, uid, "", location, birth, "active", 0, 0, None, None, None, "", joined, joined))

    # --- persons
    persons = []
    used_slugs = {}
    person_mean = {}
    for pid in range(1, spec["persons"] + 1):
        name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
        base = slugify(normalize_slug_source(name))[:230] or "person"
        n = used_slugs.get(base, 0) + 1
        used_slugs[base] = n
        slug = base if n == 1 else f"{base}-{n}"
        roll = rng.random()
        status = "published" if roll < 0.95 else ("pending" if roll < 0.99 else "rejected")
        hidden = status == "published" and rng.random() < 0.01
        created = random_past(rng, days=365, recent_share=0.1)
        tags = ",".join(rng.sample(TAGS, rng.randint(2, 5)))
        description = " ".join(sentence(rng, 8, 16) for _ in range(rng.randint(2, 4)))
        person_mean[pid] = min(9.5, max(2.0, rng.gauss(6.5, 1.5)))
        persons.append(dict(
            id=pid, name=name, slug=slug, description=description,
            image=f"person_images/{images[(pid - 1) % len(images)]}",
            wikipedia_url="", image_attribution_url="",
            category_id=rng.randint(1, len(CATEGORIES)), tags=tags,
            created_at=created, updated_at=created, created_by_id=1,
            is_hidden=hidden, hidden_at=created if hidden else None,
            hidden_reason="Hidden by moderation action" if hidden else "",
            ratings_count_cached=0, ratings_average_cached=0.0,
            publication_status=status, is_public_figure=status == "published",
            public_figure_basis="Bench dataset" if status == "published" else "",
            submitted_at=created, reviewed_by_id=1 if status != "pending" else None,
            reviewed_at=created if status != "pending" else None, review_note="",
        ))

    # --- ratings: popularity of persons and activity of users are both long-tailed
    person_ids = list(range(1, spec["persons"] + 1))
    rng.shuffle(person_ids)  # popularity rank independent of id
    user_ids = list(range(2, spec["users"] + 1))
    rng.shuffle(user_ids)
    p_cum = zipf_cum_weights(len(person_ids), 0.8)
    u_cum = zipf_cum_weights(len(user_ids), 0.6)

    pairs = set()
    target = spec["ratings"]
    while len(pairs) < target:
        need = int((target - len(pairs)) * 1.1) + 10
        ps = rng.choices(person_ids, cum_weights=p_cum, k=need)
        us = rng.choices(user_ids, cum_weights=u_cum, k=need)
        for pair in zip(ps, us):
            pairs.add(pair)
            if len(pairs) >= target:
                break

    ratings = []
    sums, counts = {}, {}
    for rid, (pid, uid) in enumerate(sorted(pairs), start=1):
        score = min(10, max(1, round(rng.gauss(person_mean[pid], 2.0))))
        ts = random_past(rng)
        ratings.append((rid, pid, uid, score, ts, ts))
        sums[pid] = sums.get(pid, 0) + score
        counts[pid] = counts.get(pid, 0) + 1
    for p in persons:
        c = counts.get(p["id"], 0)
        p["ratings_count_cached"] = c
        p["ratings_average_cached"] = (sums[p["id"]] / c) if c else 0.0

    # --- comments (concentrated on popular persons)
    comments = []
    c_persons = rng.choices(person_ids, cum_weights=p_cum, k=spec["comments"])
    c_users = rng.choices(user_ids, cum_weights=u_cum, k=spec["comments"])
    for cid, (pid, uid) in enumerate(zip(c_persons, c_users), start=1):
        ts = random_past(rng)
        hidden = rng.random() < 0.005
        comments.append((cid, pid, uid, " ".join(sentence(rng, 6, 20) for _ in range(rng.randint(1, 3))),
                         ts, ts, hidden, ts if hidden else None, "Hidden by moderation action" if hidden else ""))

    # --- favorites (profile id == user id)
    fav_pairs = set()
    while len(fav_pairs) < spec["favorites"]:
        fav_pairs.add((rng.choices(user_ids, cum_weights=u_cum)[0], rng.choices(person_ids, cum_weights=p_cum)[0]))
    favorites = [(fid, uid, pid, random_past(rng)) for fid, (uid, pid) in enumerate(sorted(fav_pairs), start=1)]

    # --- collections
    collections, items = [], []
    item_id = 0
    for col_id in range(1, spec["collections"] + 1):
        ts = random_past(rng)
        collections.append((col_id, f"{rng.choice(WORDS).capitalize()} {rng.choice(WORDS)} list #{col_id}",
                            sentence(rng, 6, 14), rng.choice(user_ids), rng.random() < 0.85, ts, ts))
        for order, pid in enumerate(rng.sample(person_ids, spec["items_per_collection"])):
            item_id += 1
            items.append((item_id, col_id, pid, "", order, ts))

    gen_seconds = time.time() - t0

    # --- load
    t1 = time.time()
    person_cols = list(persons[0].keys())
    with transaction.atomic():
        with connection.cursor() as wrapper:
            cur = wrapper.cursor
            cur.execute(
                "TRUNCATE core_collectionitem, core_collection, core_favorite, core_report, core_moderationlog, "
                "core_removalrequest, core_comment, core_rating, core_person, core_category, core_userprofile, "
                "auth_user_groups, auth_user_user_permissions, django_admin_log, django_session, auth_user "
                "RESTART IDENTITY CASCADE"
            )
            copy_rows(cur, "core_category", ["id", "name", "description", "created_at"], categories)
            copy_rows(cur, "auth_user", ["id", "password", "last_login", "is_superuser", "username", "first_name",
                                         "last_name", "email", "is_staff", "is_active", "date_joined"], users)
            copy_rows(cur, "core_userprofile", ["id", "user_id", "bio", "location", "birth_date", "moderation_status",
                                                "warning_count", "strike_count", "muted_until", "suspended_until",
                                                "banned_at", "moderation_note", "created_at", "updated_at"], profiles)
            copy_rows(cur, "core_person", person_cols, ([p[c] for c in person_cols] for p in persons))
            copy_rows(cur, "core_rating", ["id", "person_id", "user_id", "score", "created_at", "updated_at"], ratings)
            copy_rows(cur, "core_comment", ["id", "person_id", "user_id", "content", "created_at", "updated_at",
                                            "is_hidden", "hidden_at", "hidden_reason"], comments)
            copy_rows(cur, "core_favorite", ["id", "user_profile_id", "person_id", "created_at"], favorites)
            copy_rows(cur, "core_collection", ["id", "title", "description", "created_by_id", "is_public",
                                               "created_at", "updated_at"], collections)
            copy_rows(cur, "core_collectionitem", ["id", "collection_id", "person_id", "notes", "order", "created_at"], items)
            reset_sequences(cur, ["core_category", "auth_user", "core_userprofile", "core_person", "core_rating",
                                  "core_comment", "core_favorite", "core_collection", "core_collectionitem"])
    with connection.cursor() as wrapper:
        wrapper.cursor.execute("VACUUM ANALYZE")
        wrapper.cursor.execute("CREATE EXTENSION IF NOT EXISTS pg_stat_statements")
    load_seconds = time.time() - t1

    # --- targets for k6: visible persons ordered by popularity (traffic follows popularity)
    visible = {p["id"]: p for p in persons if p["publication_status"] == "published" and not p["is_hidden"]}
    popular_slugs = [visible[pid]["slug"] for pid in person_ids if pid in visible]
    search_terms = sorted(set(rng.sample(FIRST, 10) + rng.sample(LAST, 10) + rng.sample(WORDS, 10)))
    public_collections = [c[0] for c in collections if c[4]]
    targets = dict(
        profile=profile_name, seed=SEED, password=BENCH_PASSWORD,
        user_count=spec["users"], slugs=popular_slugs, search_terms=search_terms,
        tags=rng.sample(TAGS, 8), categories=list(range(1, len(CATEGORIES) + 1)),
        collections=public_collections[:200],
    )
    out_dir = Path("/bench/out")
    out_dir.mkdir(exist_ok=True)
    (out_dir / "targets.json").write_text(json.dumps(targets))

    summary = dict(
        profile=profile_name, seed=SEED,
        counts=dict(users=len(users), persons=len(persons), visible_persons=len(visible), ratings=len(ratings),
                    comments=len(comments), favorites=len(favorites), collections=len(collections),
                    collection_items=len(items)),
        max_ratings_on_one_person=max(counts.values()),
        generate_seconds=round(gen_seconds, 1), load_seconds=round(load_seconds, 1),
    )
    (out_dir / f"dataset-{profile_name}.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile", choices=sorted(PROFILES), required=True)
    build(parser.parse_args().profile)
