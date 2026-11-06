# Faz 0 — Django Baseline

Ölçüm tarihi: 2026-10-16 · Ortam ve tekrar üretme adımları: [`bench/README.md`](../bench/README.md) · Ham sonuçlar: `bench/out/*.json`

Bu doküman, Go'ya geçişten önce mevcut Django uygulamasının ölçülmüş performansıdır. Faz 1'den itibaren Go servisi **aynı veri setleri, aynı CPU limitleri ve aynı k6 senaryolarıyla** ölçülüp bu tabloların yanına eklenecek.

---

## 1. Ortam

| | |
|---|---|
| Uygulama | `FeaturePalace` branch'inin çalışma kopyası (commit edilmemiş değişiklikler dahil), production Dockerfile'ı |
| Sunucu | gunicorn, 3 sync worker (production ayarı) — container limiti **2 CPU** |
| DB | PostgreSQL 18.6 — container limiti **1.5 CPU**, `shared_buffers=1GB` |
| Django ayarları | `DEBUG=False`, WhiteNoise manifest, `CONN_MAX_AGE` ve `CACHES` production'daki gibi **tanımsız** (her istekte yeni DB bağlantısı, process başına LocMem cache) |
| Yük üretici | k6 2.3.0, CPU limitsiz (darboğaz değil) |
| Makine | Geliştirme makinesi, Docker Desktop. Mutlak sayılar VPS'te farklı çıkacaktır; amaç Django ile Go'yu **aynı düzenekte** karşılaştırmak |

### Veri setleri (deterministik, seed `20261016`)

| | S (bugünkü boyut) | L (büyüme senaryosu) |
|---|---|---|
| Kullanıcı | 123 | 50.000 |
| Kişi (görünür) | 100 (95) | 5.000 (4.722) |
| Puan | 6.240 | 1.000.000 |
| Tek kişideki en fazla puan | 122 | 25.020 |
| Yorum | 416 | 100.000 |
| Favori | 354 | 50.000 |
| Koleksiyon / öğe | 7 / 28 | 2.000 / 20.000 |

Popülerlik uzun kuyruklu (Zipf). k6 trafiği de popüler kişilere yoğunlaşıyor, yani gerçek kullanıma benziyor.

---

## 2. Sonuçlar

### 2.1 Sayfa başına sorgu ve sunucu süresi (tek istek, eşzamanlılık yok)

| Sayfa | Sorgu anonim / giriş | S sunucu ms (giriş) | L SQL ms | L sunucu ms (giriş) | L HTML KB |
|---|---|---|---|---|---|
| Ana sayfa | 4 / 14 | 27.7 | 11.2 | 32.5 | 73 |
| `/people/` | 2 / 8 | 15.4 | 4.7 | 26.1 | 59 |
| Kişi detayı (en popüler) | 12 / 15 | 34.4 | **672.8** | **1079.2** | 157 |
| Kişi detayı (medyan) | 12 / 15 | 27.3 | 37.0 | 55.7 | 55 |
| Arama (metin) | 3 / 9 | 14.7 | 27.0 | 39.1 | 54 |
| Arama (filtre) | 3 / 9 | 20.6 | 9.3 | 28.7 | 55 |
| Top 250 | 1 / 3 | 7.0 | 3.9 | 55.6 | 175 |
| Koleksiyon listesi | **27 → 62** / 29 → 64 | 31.3 | 37.4 | 81.1 | 41 |
| Koleksiyon detayı | 10 / 12 | 14.9 | 5.5 | 16.6 | 17 |
| Profil | – / 7 | 14.3 | 2.8 | 9.8 | 12 |

Giriş yapmış kullanıcıda her sayfaya ~6–10 sorgu ekleniyor: session, user, profile, favori sayıları ve kullanıcının koleksiyonları.

### 2.2 Maksimum throughput (32 eşzamanlı kullanıcı, bekleme yok)

| Senaryo | S istek/sn | S p95 ms | L istek/sn | L p95 ms | S → L |
|---|---|---|---|---|---|
| Ana sayfa | 88.6 | 431 | 85.6 | 427 | ≈ |
| `/people/` | 118.3 | 345 | 81.5 | 457 | −31% |
| **Kişi detayı** | 60.4 | 638 | **8.5** | **5.504** | **−86%** |
| Arama | 99.4 | 384 | 48.7 | 782 | −51% |
| Top 250 | 138.5 | 273 | 30.0 | 1.152 | −78% |
| Koleksiyonlar | 78.4 | 480 | 42.4 | 884 | −46% |
| **Karışık trafik** | **73.5** | 537 | **14.4** | **3.857** | **−80%** |

Karışık trafik ağırlıkları: detay %50, ana sayfa %15, arama %15, `/people/` %10, Top 250 %5, koleksiyonlar %5.

### 2.3 Sabit yük altında gecikme (karışık trafik)

| Hedef | S karşılanan | S p50 / p95 ms | L karşılanan | L p50 / p95 ms |
|---|---|---|---|---|
| 20 istek/sn | 20.0 | 38 / 50 | 18.1 | 2.488 / 4.170 |
| 50 istek/sn | 50.0 | 42 / 79 | **18.5** | **14.493 / 20.826** |

L'de site saniyede ~18 isteğin üstüne çıkamıyor. 20 istek/sn bile sürekli kuyruk demek; 50 istek/sn'de kullanıcı bir sayfa için ~15–20 saniye bekliyor.

### 2.4 Giriş yapmış kullanıcı yazma yolu (30 kullanıcı, 60 sn, kullanıcı başına 3 sn bekleme)

| İşlem | S p50 / p95 ms | L p50 / p95 ms |
|---|---|---|
| Giriş (`POST /login/`) | 1.510 / 2.646 | 1.273 / 2.242 |
| Kişi detayı (giriş yapmış) | 53 / 589 | 1.041 / 2.675 |
| Puan verme | 29 / 353 | 951 / 2.348 |
| Yorum | 26 / 173 | 228 / 1.532 |

Hata %0, kontroller %100. S'de veritabanına 139 yeni puan ve 160 yorum yazıldığı doğrulandı (aynı kişiyi tekrar puanlamak güncelleme sayılıyor).

### 2.5 Kaynak kullanımı

| | Django (3 worker) | PostgreSQL |
|---|---|---|
| Boşta RAM | 137 MB (S) / 166 MB (L) | 78 MB (S) / 316 MB (L) |
| Yük altında RAM | 160 MB (S) / 289 MB (L) | 86 MB (S) / 447 MB (L) |
| Yük altında CPU (limit) | %167 / %200 (S) | **%140 / %150 (S)**, %150 / %150 (L) |
| Docker imajı | **369 MB** | 433 MB (postgres:18-alpine) |

### 2.6 Frontend (Lighthouse 12.8.2, mobil profil, L veri seti)

| | Ana sayfa | Kişi detayı |
|---|---|---|
| Performans skoru | **69** | **69** |
| First Contentful Paint | 3.7 sn | 3.6 sn |
| Largest Contentful Paint | **6.2 sn** | **6.0 sn** |
| Total Blocking Time | 60 ms | 130 ms |
| CLS | 0.024 | 0 |
| Toplam indirme | **797 KB** | 648 KB |
| — 3. parti (CDN, font, analitik) | 450 KB / 8 istek | 450 KB / 8 istek |
| — Script | 202 KB | 202 KB |
| — Font | 202 KB | 202 KB |
| — Görsel | 307 KB (5) | 155 KB (2) |
| Render'ı bloklayan kaynak | Google Fonts CSS (~0.8 sn), Bootstrap CSS (~1.2 sn), Bootstrap Icons CSS, `personmeter.css` | aynı |

Sunucu yanıt süresi Lighthouse'ta 40–90 ms. Yani mobil kullanıcının beklediği ~6 saniyenin neredeyse tamamı ağır ve render'ı bloklayan 3. parti kaynaklardan geliyor, Django'dan değil.

---

## 3. Bulgular

### 3.1 Kritik

1. **Django migration'ları boş bir PostgreSQL'de çalışmıyor.**
   - `0006_alter_person_id` id'yi `UUIDField` yapıyor, `0007` geri `BigAutoField` yapıyor. SQLite tabloyu yeniden kurduğu için sorun çıkmıyor; PostgreSQL'de `cannot cast type bigint to uuid` ile duruyor.
   - `0011_person_slug`: `db_index=True` slug alanı `unique=True` yapılırken Django `_like` index'ini ikinci kez oluşturmaya çalışıyor (`relation "core_person_slug_..._like" already exists`).
   - Sonuç: mevcut uygulama Coolify'da ilk açılışta (`PERSONMETER_RUN_MIGRATIONS=1`) çökerdi. Go'ya geçildiği için Django'da düzeltilmedi; bench'te elle aşıldı.
2. **Kişi detayı veri büyüdükçe çöküyor.** `get_similar_persons` sorgusu L'de **tüm DB süresinin %68'ini** tüketiyor (`pg_stat_statements`). Popüler kişilerde 25 bine kadar kullanıcı ID'si `IN (...)` listesine üç kez gömülüyor; en popüler kişinin sayfası tek başına ~1 sn. Trafiğin yarısı bu sayfaya gittiği için sitenin toplam kapasitesini bu sorgu belirliyor (L'de 14 istek/sn).

### 3.2 Yüksek

3. **Her istek yeni bir PostgreSQL bağlantısı açıyor** (`CONN_MAX_AGE` tanımsız). S veri setinde sorgular çok ucuz olmasına rağmen Postgres yük altında 1.5 CPU limitinin %93'ünü kullanıyor. Bu yükün büyük kısmı büyük ihtimalle bağlantı kurma maliyeti: yeni backend process'i ve kimlik doğrulama. Go tarafında `pgxpool` ile kalıcı havuz kullanılacak.
4. **Giriş çok pahalı.** Django 5.2'nin PBKDF2'si 1.000.000 iterasyonla çalışıyor. 30 kullanıcı aynı anda giriş yaptığında medyan 1.5 sn, p95 2.6 sn; giriş dalgası sırasında diğer sayfalar da 2+ saniyeye çıkıyor. Bu, sync worker modelinin CPU'ya bağlı bir işle kilitlenmesi.
5. **Koleksiyon listesinde N+1.** Sayfa başına 62 sorgu (her koleksiyon için `total_items`, `total_ratings`, `average_rating`).
6. **Frontend'in üçte ikisinden fazlası 3. parti.** 797 KB'ın 450 KB'ı CDN'lerden geliyor: Bootstrap CSS ve JS, Bootstrap Icons font'u, Google Fonts, gtag. Bunların dördü render'ı blokluyor; mobil LCP 6 sn.

### 3.3 Orta

7. **Arama tam tablo taraması yapıyor** (`UPPER(name) LIKE`), S → L'de throughput yarıya iniyor.
8. **Top 250** sorgu değil şablon maliyeti: 250 satırın Django template ile render'ı istek başına ~50 ms.
9. Uygulama 3 worker'la boşta 137 MB, yükte 160–290 MB; imaj 369 MB.
10. Windows checkout'unda (`core.autocrlf=true`) `docker/entrypoint.sh` CRLF geliyor ve container `set: Illegal option -` ile çöküyor. Repo'da LF olduğu için Coolify etkilenmez; sadece yerel build. Go projesinde `.gitattributes` ile `*.sh text eol=lf` sabitlenecek.

---

## 4. Go için hedefler (kabul kriterleri)

Aynı bench düzeneğinde (app 2 CPU, DB 1.5 CPU), L veri seti:

| Metrik | Django | Hedef |
|---|---|---|
| Karışık trafik maks. throughput | 14.4 istek/sn | **≥ 300 istek/sn** (cache'li anonim trafik dahil) |
| Kişi detayı (en popüler) tek istek | 1.079 ms | **< 15 ms** |
| Kişi detayı maks. throughput | 8.5 istek/sn | **≥ 300 istek/sn** |
| 50 istek/sn sabit yükte p95 | 20.826 ms | **< 50 ms** |
| Giriş p50 (30 eşzamanlı) | 1.510 ms | **< 200 ms** (bkz. not) |
| Puan verme p95 | 2.348 ms | **< 50 ms** |
| Koleksiyon listesi sorgu sayısı | 62 | **≤ 3** |
| App RAM (yük altında) | 289 MB | **< 100 MB** |
| Docker imajı | 369 MB | **< 30 MB** |
| Lighthouse mobil | 69 | **≥ 95** |
| LCP (mobil) | 6.2 sn | **< 2.0 sn** |
| Toplam indirme (ana sayfa) | 797 KB | **< 300 KB** (görseller dahil) |
| 3. parti render-blocking kaynak | 4 | **0** |

**Not (argon2id):** Planlanan `m=64MB` parametresiyle 30 eşzamanlı giriş ~2 GB RAM ister. Go tarafında hash işlemleri bir semaphore ile CPU sayısı kadar eşzamanlılığa sınırlanacak; böylece giriş dalgası hem RAM'i hem diğer istekleri boğmaz. Bu karar plana (§4.2) eklendi.

---

## 5. Tekrar üretme

```bash
cd bench
export MSYS_NO_PATHCONV=1
docker compose up -d --build
# migration adımları: bench/README.md
docker compose exec -T django python /bench/data/generate_dataset.py --profile L
docker compose exec -T django python /bench/django/count_queries.py
./run.sh django
```
