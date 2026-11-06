# bench/ — Performans ölçüm ortamı

Faz 0'da mevcut Django uygulamasının baseline'ını almak için kuruldu. Faz 1'den itibaren aynı compose dosyasına Go servisi eklenecek ve **aynı veri setiyle, aynı CPU limitleriyle, aynı k6 senaryolarıyla** ölçülecek. Sonuçlar: [`docs/baseline.md`](../docs/baseline.md).

## İçerik

| Dosya | Ne yapar |
|---|---|
| `docker-compose.yml` | Django imajı `docker/django.Dockerfile`'dan. PostgreSQL 18 (1.5 CPU) + Django/gunicorn 3 worker (2 CPU) + k6 (araç profili). Toplam ~4 vCPU, hedef VPS'i taklit eder |
| `django/settings_bench.py` | Production ayarlarının S3'süz kopyası (DEBUG=False, Postgres, WhiteNoise manifest, `CONN_MAX_AGE`/`CACHES` production'daki gibi tanımsız) |
| `data/generate_dataset.py` | Deterministik veri seti (seed `20261016`), COPY ile yükler. `S` = bugünkü dev DB boyutu, `L` = büyüme senaryosu |
| `django/count_queries.py` | Sayfa başına SQL sorgu sayısı, SQL süresi, tek istek sunucu süresi, HTML boyutu |
| `k6/read.js` | Anonim okuma: sayfa başına maks. throughput, karışık trafik, sabit hızda gecikme |
| `k6/write.js` | Giriş yapmış kullanıcı: detay → puan → (her 3 turda) yorum |
| `run.sh` | Tüm k6 setini bir servise karşı çalıştırır, `docker stats` örnekler |
| `out/` | Sonuç JSON'ları (git'e girmez) |

## Çalıştırma (Git Bash)

```bash
cd bench
export MSYS_NO_PATHCONV=1          # Git Bash'in /bench yollarını Windows yoluna çevirmesini engeller
docker compose up -d --build
```

Mevcut Django migration'ları boş bir PostgreSQL'de çalışmıyor (bkz. `docs/baseline.md` §Bulgular). Bench için şu sırayla elle uygulanıyor:

```bash
docker compose exec -T django python manage.py migrate core 0005
docker compose exec -T django python manage.py migrate core 0007 --fake
docker compose exec -T django python manage.py migrate core 0010
docker compose exec -T db psql -U personmeter -d personmeter -c "ALTER TABLE core_person ADD COLUMN slug varchar(230) NOT NULL; ALTER TABLE core_person ADD CONSTRAINT core_person_slug_key UNIQUE (slug); CREATE INDEX core_person_slug_like ON core_person (slug varchar_pattern_ops);"
docker compose exec -T django python manage.py migrate core 0011 --fake
docker compose exec -T django python manage.py migrate
```

Veri seti + ölçüm:

```bash
docker compose exec -T django python /bench/data/generate_dataset.py --profile S   # veya L
docker compose exec -T django python /bench/django/count_queries.py
./run.sh django
```

Bench kullanıcıları: `user2` … `userN`, parola `bench-password-123`; personel hesabı `benchadmin` (aynı parola). Uygulama http://localhost:8001 adresinde.

## Notlar

- Load generator (k6) CPU limitsiz çalışıyor, yani darboğaz olmuyor; app ve DB limitli.
- `write.js` her kullanıcıyı uygulamanın kendi rate limit'lerinin altında tutar (3 sn bekleme). Amaç limiter'ı değil yazma yolunu ölçmek.
- `docker stats` CPU yüzdesi, limitli container'larda çekirdek başına %100 üzerinden raporlanır (2 CPU = en fazla %200).
