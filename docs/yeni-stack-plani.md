# Personmeter — Yeni Tech Stack Geçiş Planı

Hazırlanma: 2026-10-16 · Hedef ortam: Coolify yönetimli tek VPS (4 vCPU, 24 GB RAM)

**Kesinleşen kararlar (2026-10-16):** Canlıda veri yok (taşıma yok, sıfırdan seed). AWS kullanılmayacak (medya VPS volume'unda, off-site yedek Cloudflare R2'ye). Arayüz dili varsayılan İngilizce; metinler baştan bir katalogdan okunur, ileride TR eklemek kolay olur. Analitik: self-hosted Umami. E-posta (SMTP) şimdilik yok.

---

## 0. Özet

| | Şu an | Hedef |
|---|---|---|
| Dil / framework | Python 3.10 + Django 5.2 | **Go** (stdlib `net/http`) |
| Şablon | Django templates + crispy-forms | **templ** (tip güvenli, derlenen şablonlar) |
| Etkileşim | Tam sayfa POST + redirect, biraz vanilla JS | **htmx 2** + mevcut küçük vanilla JS |
| CSS | Bootstrap 5 (CDN) + 1269 satır özel CSS | **Tailwind v4 standalone CLI** (Node yok) + tasarım token'ları |
| DB erişimi | Django ORM | **PostgreSQL 18 + pgx v5 + sqlc** (SQL'den üretilen tip güvenli kod) |
| Migration | Django migrations | **goose** (binary'ye gömülü SQL migration'lar) |
| Sunucu | gunicorn, 3 sync worker | Tek Go binary, goroutine başına istek |
| Cache / rate limit | Tanımsız → process başına LocMem (worker'lar arası paylaşılmıyor) | Process içi cache (otter) + process içi limiter; tek instance olduğu için tutarlı |
| Medya | S3 (django-storages), upload'da 800px JPEG | Coolify persistent volume (`/data/media`) + Cloudflare cache; upload'da 3 boyut + `srcset` |
| İmaj | ~400 MB+ (python:3.10-slim + bağımlılıklar) | ~25 MB (alpine + statik binary) |
| RAM (app) | ~250–400 MB (3 worker) | ~30–80 MB |

**Neden Go:** Tek VPS'te Coolify, Traefik ve Postgres zaten RAM'in büyük kısmını alıyor. Go tek statik binary üretir, bellek kullanımı düşüktür, eşzamanlılık bedavaya gelir, cold start yoktur. Site büyük ölçüde sunucu tarafında render edilen, SEO'ya bağlı bir içerik sitesi (kişi sayfaları, sitemap); SPA'ya ihtiyaç yok. templ + htmx bu profile birebir uyuyor: sayfalar SSR kalır, puanlama, favori ve yorum gibi etkileşimler tam sayfa yenilemeden çalışır.

**Dürüst not:** Mevcut yavaşlığın önemli kısmı Django'nun kendisinden değil; sorgu sayısından, eksik cache'ten ve render'ı bloklayan CDN kaynaklarından geliyor (bkz. §1). Bunların düzeltmesi yeni stack'te tasarımın parçası. Sadece "daha hızlı" hedefi için Django'da kalıp optimize etmek de bir seçenek; karşılaştırması §11'de.

---

## 1. Mevcut Sistemin Analizi

### 1.1 Kapsam (taşınacak her şey)

- **Kod:** `core/views.py` (1373 satır), `core/models.py` (857), `core/forms.py` (228), 26 şablon, `static/css/personmeter.css` (1269), `static/js/personmeter.js` (135), 2 management komutu (`seed_mock_data`, `seed_wikipedia_celebrities`), 28 test.
- **Modeller:** `Category`, `Person`, `Rating`, `Comment`, `Report`, `ModerationLog`, `RemovalRequest`, `UserProfile`, `Favorite`, `Collection`, `CollectionItem` + Django `User`.
- **İş kuralları (birebir korunmalı):**
  - Yayın onayı: yeni/düzenlenen profil `pending` olur; onay için "kamu figürü gerekçesi" zorunlu.
  - Görünürlük: `is_hidden=false AND publication_status='published'`; personel her şeyi görür, gönderen kendi bekleyen kaydını görür.
  - Şikayet: kişi 5, yorum 3 bekleyen şikayette otomatik gizlenir, eşik altına düşünce geri açılır; `actioned` şikayet kalıcı gizler.
  - Kademeli yaptırım: 1. strike uyarı → 2. 24 saat susturma → 3. 7 gün askı → 4. kalıcı ban.
  - Kötüye kullanım: rate limit (puan 25/5dk, yorum 10/5dk, şikayet 10/saat, kaldırma talebi IP başına 5/saat), honeypot alanı (`website`), yorum flood (30 sn) ve 15 dk içinde aynı yorumu engelleme, aynı puanı 10 sn içinde tekrar göndermeyi engelleme.
  - KVKK: girişsiz kaldırma/düzeltme/cevap hakkı başvurusu; kabul edilirse profil anında gizlenir; tüm adımlar `ModerationLog`'a yazılır.
- **URL'ler:** Django URL'leri sonda `/` ile bitiyor (`/person/<slug>/`). SEO için **aynen korunacak**; `/person/<int:pk>/` → slug'a 301 de korunacak.

### 1.2 Performans darboğazları (kodda tespit edilen)

| Yer | Sorun | Yeni stack'teki çözüm |
|---|---|---|
| `person_detail` | Tek sayfa için ~12–15 sorgu: istatistik, dağılım, trend, demografi, benzer kişiler (rater'lar üzerinden join + aggregate) | Sayaçlar denormalize; benzer kişiler periyodik job ile önceden hesaplanır; kalan sorgular tek round-trip'te (`pgx.Batch`) |
| Ayarlar | `CACHES` tanımsız → process başına LocMem. 3 gunicorn worker'da rate limit fiilen 3 katı | Tek process, paylaşılan limiter. Ölçeklenirse Valkey'e geçiş |
| `search` | `icontains` + her etiket için ayrı `icontains`; index kullanılamaz | `pg_trgm` GIN index + `tsvector` FTS; etiketler `text[]` + GIN |
| `Rating` sinyali | Her puanda kişinin tüm puanları yeniden aggregate ediliyor | Postgres trigger ile artımlı `ratings_count` / `ratings_sum` |
| `CollectionListView`, `CategoryListView` | Satır başına ek sorgu (N+1) | Tek sorguda `COUNT`/`AVG` ile join |
| `core/signals.py` | `User` her kaydedildiğinde (her login'deki `last_login` dahil) profil de yeniden kaydediliyor | Profil alanları `users` tablosuna birleşir; sinyal kalkar |
| Frontend | Bootstrap CSS, Bootstrap Icons font, Google Fonts, Bootstrap JS: hepsi 3. parti CDN'den, render'ı bloklayarak geliyor | Tek hash'li CSS (~20 KB), self-host edilmiş woff2 font, inline SVG ikon sprite'ı, `immutable` cache |
| Görseller | Tek boyut (800px JPEG), `srcset` yok; kartlarda 800px görsel iniyor | Upload'da 320/640/1024 genişlik, `srcset` + `loading="lazy"` + sabit `width/height` (CLS yok) |

### 1.3 Port sırasında düzeltilecek hatalar

- **Faz 0'da bulundu:** Django migration'ları (`0006`/`0007`, `0011`) boş PostgreSQL'de çalışmıyor; mevcut uygulama Coolify'a deploy edilseydi ilk açılışta çökerdi. Go'da migration'lar baştan PostgreSQL'de, CI'da boş DB'ye karşı test edilerek yazılacak.
- **Faz 0'da bulundu:** Windows checkout'unda `*.sh` dosyaları CRLF geliyor. Go repo'sunda `.gitattributes` ile `*.sh text eol=lf` sabitlenecek.
- `remove_from_collection` HTTP metodunu kontrol etmiyor; GET ile silme yapılabiliyor.
- `add_to_collection` kişinin görünürlüğünü kontrol etmiyor; gizli veya onay bekleyen profiller koleksiyona eklenebiliyor.
- `CollectionDetailView` koleksiyondaki kişileri görünürlüğe göre süzmüyor; gizlenmiş profiller koleksiyonda görünmeye devam ediyor.
- `_client_ip` `X-Forwarded-For`'un ilk (istemcinin uydurabileceği) değerini alıyor. Traefik arkasında güvenilir proxy'den gelen en sağdaki adres alınmalı.
- `get_demographics` yaşı gün cinsinden ham farka göre grupluyor, yaş aralığına göre değil. Gerçek aralıklar (18–24, 25–34, …) kullanılacak.
- "Trending" aslında tüm zamanların en çok puanlananı. Son 7 günün puan hareketine göre yeniden tanımlanacak.

---

## 2. Hedef Mimari

```
                 ┌──────────────────────────── Cloudflare (DNS + proxy + cache, opsiyonel) ───┐
 Tarayıcı ──HTTPS──▶ Traefik (Coolify, TLS) ──▶ personmeter (Go binary, :8080)               │
                                                 │  ├─ net/http ServeMux + middleware        │
                                                 │  ├─ templ şablonları (SSR) + htmx parçaları│
                                                 │  ├─ otter cache (sıcak sorgular)           │
                                                 │  ├─ rate limiter (bellek içi)              │
                                                 │  ├─ arka plan job'ları (goroutine)         │
                                                 │  └─ embed.FS: /static (hash'li, immutable) │
                                                 ├──▶ PostgreSQL 18 (Coolify DB kaynağı)     │
                                                 └──▶ Medya: /data/media volume ───────────┘
                                                       (günlük DB + medya yedeği → Cloudflare R2)
```

**Tek instance, tek process.** Bu ölçekte yatay ölçeklemeye gerek yok. Bu sayede rate limit, cache ve job'lar ek altyapı olmadan process içinde tutarlı çalışır. İleride ikinci instance gerekirse limiter ve cache arayüzlerinin Valkey implementasyonu eklenir; çağıran kod değişmez.

### 2.1 Kütüphane seçimleri

| İhtiyaç | Seçim | Not |
|---|---|---|
| Router | stdlib `http.ServeMux` (method + wildcard pattern) | Ek bağımlılık yok |
| Şablon | `github.com/a-h/templ` | Derleme zamanında tip kontrolü; `templ generate` |
| DB | `github.com/jackc/pgx/v5` + `sqlc` | Ham SQL yazılır, Go kodu üretilir; ORM yok |
| Migration | `github.com/pressly/goose/v3` | SQL dosyaları `embed` ile binary'de |
| Session | `github.com/alexedwards/scs/v2` + `pgxstore` | Postgres'te session; flash mesajlar da burada |
| CSRF | Go stdlib `http.CrossOriginProtection` + `SameSite=Lax` cookie | Token'sız, Origin/Sec-Fetch-Site tabanlı |
| Parola | `golang.org/x/crypto/argon2` (argon2id) | Bkz. §4.2 |
| Cache | `github.com/maypok86/otter/v2` | TTL + boyut limiti |
| Rate limit | Kendi sabit pencere implementasyonu (mevcut `abuse.py` mantığı) | ~60 satır |
| Görsel | stdlib `image` + `golang.org/x/image` (draw, webp decode) | CGO yok, statik binary |
| Object storage | `github.com/minio/minio-go/v7` | AWS S3, Cloudflare R2, Garage ile uyumlu |
| Log | stdlib `log/slog` (JSON) | Coolify log ekranında okunur |
| Test | stdlib `testing` + Postgres container (`testcontainers-go`) | DB'li entegrasyon testleri |
| Dev | `air` (hot reload), `templ generate --watch`, Tailwind CLI `--watch` | `Taskfile.yml` ile tek komut |

---

## 3. Proje Yapısı

```
personmeter/
├── cmd/personmeter/main.go          # alt komutlar: serve | migrate | seed-wikipedia | seed-dev | healthcheck | createsuperuser
├── internal/
│   ├── config/                      # env okuma, doğrulama (eksik değişkende açılışta hata)
│   ├── db/
│   │   ├── migrations/*.sql         # goose
│   │   ├── queries/*.sql            # sqlc girdileri
│   │   └── gen/                     # sqlc çıktısı (commit edilir)
│   ├── domain/                      # iş kuralları: görünürlük, moderasyon, yaptırım, yayın onayı (HTTP'den bağımsız, test edilebilir)
│   ├── http/
│   │   ├── server.go                # middleware zinciri, graceful shutdown
│   │   ├── middleware/              # session, auth, cross-origin, real-ip, recover, log, gzip/brotli
│   │   └── handlers/                # persons.go, ratings.go, comments.go, collections.go, moderation.go, auth.go, profile.go, sitemap.go
│   ├── views/                       # *.templ: layout, components (person_card, pagination, rating_widget), pages
│   ├── auth/                        # argon2id parola hash, session yardımcıları
│   ├── abuse/                       # rate limit, honeypot, flood kontrolleri
│   ├── media/                       # Storage arayüzü (local, s3), upload doğrulama, resize
│   ├── cache/
│   └── jobs/                        # benzer kişi hesaplama, trending, süresi dolan yaptırımlar, session temizliği
├── web/
│   ├── styles/app.css               # Tailwind girişi + tasarım token'ları
│   ├── js/app.js                    # tema, toast, sayfa geçişleri (mevcut personmeter.js'ten)
│   └── static/                      # derlenmiş çıktı (embed edilir), fontlar, ikon sprite'ı, logo
├── Dockerfile
├── Taskfile.yml
├── sqlc.yaml
└── .env.example
```

İlke: `domain` paketi HTTP'yi ve şablonları bilmez. Mevcut `views.py` içindeki `_reconcile_target_visibility`, `_apply_escalating_sanction`, `_person_blocked_for_interaction` gibi kurallar oraya taşınır ve tek başına test edilir.

---

## 4. Veri Modeli (PostgreSQL)

### 4.1 Şema

Django şemasına yakın tutuluyor; **ID'ler ve slug'lar korunuyor**. Böylece veri taşıma düz bir kopyalama olur ve eski linkler bozulmaz.

```sql
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS unaccent;
CREATE EXTENSION IF NOT EXISTS citext;

-- unaccent() IMMUTABLE değil; generated column'da kullanmak için sarmalayıcı:
CREATE FUNCTION immutable_unaccent(text) RETURNS text
  LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$ SELECT public.unaccent('public.unaccent', $1) $$;

-- (Özet: categories, comments vb. tablolar aşağıda listelenmiş; gerçek migration'da sıralı oluşturulur.)

CREATE TYPE publication_status AS ENUM ('pending','published','rejected');
CREATE TYPE moderation_status  AS ENUM ('active','warned','muted','suspended','banned');

-- Django User + UserProfile tek tabloda (signals.py'deki çift kayıt sorunu ortadan kalkar)
CREATE TABLE users (
  id               bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
  username         citext UNIQUE NOT NULL,
  email            citext,
  password_hash    text NOT NULL,           -- 'pbkdf2_sha256$...' (Django) veya '$argon2id$...'
  is_staff         boolean NOT NULL DEFAULT false,
  is_superuser     boolean NOT NULL DEFAULT false,
  is_active        boolean NOT NULL DEFAULT true,
  bio              text NOT NULL DEFAULT '',
  location         text NOT NULL DEFAULT '',
  birth_date       date,
  moderation_status moderation_status NOT NULL DEFAULT 'active',
  warning_count    int NOT NULL DEFAULT 0,
  strike_count     int NOT NULL DEFAULT 0,
  muted_until      timestamptz,
  suspended_until  timestamptz,
  banned_at        timestamptz,
  moderation_note  text NOT NULL DEFAULT '',
  date_joined      timestamptz NOT NULL DEFAULT now(),
  last_login       timestamptz
);

CREATE TABLE persons (
  id                 bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
  name               text NOT NULL,
  slug               text UNIQUE NOT NULL,
  description        text NOT NULL,
  image_key          text,                       -- storage anahtarı; varyantlar: {key}_320.jpg vb.
  image_w            int, image_h int,
  wikipedia_url      text NOT NULL DEFAULT '',
  image_attribution_url text NOT NULL DEFAULT '',
  category_id        bigint REFERENCES categories(id) ON DELETE SET NULL,
  tags               text[] NOT NULL DEFAULT '{}',
  created_by         bigint REFERENCES users(id) ON DELETE SET NULL,
  is_hidden          boolean NOT NULL DEFAULT false,
  hidden_at          timestamptz, hidden_reason text NOT NULL DEFAULT '',
  publication_status publication_status NOT NULL DEFAULT 'pending',
  is_public_figure   boolean NOT NULL DEFAULT false,
  public_figure_basis text NOT NULL DEFAULT '',
  submitted_at timestamptz, reviewed_by bigint REFERENCES users(id) ON DELETE SET NULL,
  reviewed_at timestamptz, review_note text NOT NULL DEFAULT '',
  -- denormalize sayaçlar (trigger'larla güncel tutulur)
  ratings_count      int NOT NULL DEFAULT 0,
  ratings_sum        int NOT NULL DEFAULT 0,
  ratings_avg        real GENERATED ALWAYS AS
                       (CASE WHEN ratings_count > 0 THEN ratings_sum::real / ratings_count ELSE 0 END) STORED,
  favorites_count    int NOT NULL DEFAULT 0,
  search             tsvector GENERATED ALWAYS AS (
                       setweight(to_tsvector('simple', immutable_unaccent(name)), 'A') ||
                       setweight(to_tsvector('simple', immutable_unaccent(description)), 'B')) STORED,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
-- Herkese açık listelerin tamamı bu koşulu kullanıyor → kısmi index'ler
CREATE INDEX persons_visible_recent  ON persons (created_at DESC, id DESC) WHERE NOT is_hidden AND publication_status = 'published';
CREATE INDEX persons_visible_top     ON persons (ratings_avg DESC, ratings_count DESC) WHERE NOT is_hidden AND publication_status = 'published';
CREATE INDEX persons_visible_popular ON persons (ratings_count DESC) WHERE NOT is_hidden AND publication_status = 'published';
CREATE INDEX persons_name_trgm ON persons USING gin (name gin_trgm_ops);
CREATE INDEX persons_search    ON persons USING gin (search);
CREATE INDEX persons_tags      ON persons USING gin (tags);
CREATE INDEX persons_pending   ON persons (submitted_at) WHERE publication_status = 'pending';

CREATE TABLE ratings (
  person_id bigint NOT NULL REFERENCES persons(id) ON DELETE CASCADE,
  user_id   bigint NOT NULL REFERENCES users(id)   ON DELETE CASCADE,
  score     smallint NOT NULL CHECK (score BETWEEN 1 AND 10),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (person_id, user_id)
);
CREATE INDEX ratings_user   ON ratings (user_id, created_at DESC);
CREATE INDEX ratings_recent ON ratings (created_at DESC);   -- trending job'ı için
```

Diğer tablolar (`categories`, `comments`, `favorites`, `collections`, `collection_items`, `reports`, `moderation_logs`, `removal_requests`) mevcut alanlarla birebir. Mevcut kısıtlar da aynen kalıyor: `report_single_target` CHECK'i ve kişi/yorum başına kullanıcı başına tek şikayet UNIQUE'leri. Eklemeler:

- `favorites`: `user_profile_id` yerine doğrudan `user_id` (profil birleştiği için), PK `(user_id, person_id)`.
- `comments`: `INDEX (person_id, created_at DESC) WHERE NOT is_hidden`.
- `person_similar (person_id, similar_id, common_raters, score)`: job tarafından doldurulur.
- `sessions (token text PK, data bytea, expiry timestamptz)`: scs şeması.

**Sayaç trigger'ı:** `ratings` tablosundaki INSERT, UPDATE ve DELETE işlemleri `persons.ratings_count` / `ratings_sum` değerlerini aynı transaction içinde artımlı günceller (`favorites` → `favorites_count` için de aynısı). Uygulama kodundan sayaçlara dokunulmaz, bu yüzden tutarsızlık oluşamaz. Haftalık bir job tüm sayaçları sıfırdan hesaplayıp karşılaştırır; sapma varsa loglar.

### 4.2 Parolalar

Canlıda kullanıcı olmadığı için Django hash uyumuna gerek yok. Parolalar baştan **argon2id** ile saklanır (`m=64MB, t=1, p=4`; OWASP önerisi). PHC formatında (`$argon2id$v=19$...`) tutulur, böylece parametreler ileride artırılırsa eski hash'ler login sırasında yükseltilebilir.

Her hash işlemi 64 MB RAM kullandığı için hash'leme bir semaphore ile `runtime.NumCPU()` eşzamanlılığa sınırlanır. Aksi halde bir giriş dalgası (baseline'da 30 eşzamanlı giriş) ~2 GB RAM ister ve diğer istekleri boğar. Kabul kriteri: 30 eşzamanlı girişte p50 < 200 ms (Django: 1.510 ms, bkz. [baseline.md](baseline.md)).

### 4.3 Sorgu örneği: kişi detay sayfası

Mevcut ~12–15 sorgu yerine tek `pgx.Batch` (tek ağ round-trip'i):

1. Kişi + kategori + oluşturan (`JOIN`)
2. Oturumdaki kullanıcının puanı ve favori durumu
3. Puan dağılımı (`GROUP BY score`, en fazla 10 satır)
4. Son 30 günlük trend (`GROUP BY date_trunc('day', created_at)`)
5. Yorumların ilk sayfası + toplam sayı (`count(*) OVER ()`)
6. Benzer kişiler (`person_similar` tablosundan hazır)
7. Demografi (yaş aralığı ve konum, `GROUP BY` ile)

Anonim ziyaretçiler için 1, 3, 4, 6 ve 7 numaralı sorguların sonuçları otter cache'te 60 saniye tutulur. Puan veya yorum gelince ilgili kişinin cache anahtarı silinir.

---

## 5. Uygulama Katmanı

### 5.1 Route eşleme (parite kontrol listesi)

| Django URL | Go route | Not |
|---|---|---|
| `/` | `GET /{$}` | Kategori filtresi `?category=` |
| `/people/` | `GET /people/` | Sayfalama 12'li |
| `/person/new/` | `GET,POST /person/new/` | Upload + `pending` |
| `/person/<int:pk>/` | `GET /person/{id}/` | Sayısal ise slug'a 301 |
| `/person/<slug>/` | `GET /person/{slug}/` | |
| `/person/<slug>/edit/` | `GET,POST /person/{slug}/edit/` | Personel değilse tekrar incelemeye düşer |
| `/person/<slug>/rate/` | `POST /person/{slug}/rate/` | htmx: rating widget parçasını döner; JS yoksa redirect |
| `/person/<slug>/comment/` | `POST /person/{slug}/comment/` | htmx: yeni yorumu listeye ekler |
| `/person/<slug>/report/` | `POST /person/{slug}/report/` | |
| `/comment/<pk>/report/` | `POST /comment/{id}/report/` | |
| `/person/<slug>/favorite/` | `POST /person/{slug}/favorite/` | Şu an JSON dönüyor; htmx buton parçasına çevrilir |
| `/person/<slug>/removal-request/` | `GET,POST /person/{slug}/removal-request/` | Girişsiz, IP limitli |
| `/top-rated/` | `GET /top-rated/` | |
| `/search/` | `GET /search/` | FTS + trigram; htmx ile canlı öneri (`/search/suggest`) |
| `/profile/`, `/profile/edit/`, `/profile/<pk>/` | aynı | |
| `/collections/...` (7 route) | aynı | `remove` → yalnızca POST |
| `/categories/...` (4 route) | aynı | personel |
| `/moderation/reports/`, `/logs/`, `/persons/`, `/removal-requests/` + aksiyonlar | aynı | personel |
| `/login/`, `/logout/`, `/register/` | aynı | `logout` → POST |
| `/sitemap.xml` | `GET /sitemap.xml` | **Gerçek kişi URL'lerini** içerecek (şu an sadece liste sayfaları var) |
| `/admin/` | — | Bkz. §5.3 |
| — | `GET /healthz` | DB ping; Coolify healthcheck |
| — | `GET /robots.txt` | |

Her satır, aşağıdaki §8'deki fazların kabul kriterlerinde işaretlenecek.

### 5.2 Middleware zinciri

`recover` → `realIP` (yalnızca Traefik ağından gelen `X-Forwarded-For`'a güven) → `requestID` + `slog` erişim logu → güvenlik header'ları (HSTS, CSP, nosniff, `X-Frame-Options: DENY`, Referrer-Policy) → sıkıştırma (gzip/br) → `scs.LoadAndSave` → `CrossOriginProtection` → `loadUser` (session'dan kullanıcıyı tek sorguda yükler, yaptırım durumunu normalize eder) → handler.

Yetki için `requireLogin`, `requireStaff` ve `requireNotSanctioned(action)` sarmalayıcıları kullanılır. Mevcut `_reject_sanctioned_action` mantığı bunlarla karşılanır.

### 5.3 Django admin'in yerine ne gelecek

Mevcut moderasyon ekranları (şikayetler, loglar, onay kuyruğu, kaldırma talepleri, kategoriler) zaten Django admin dışında yazılmış; bunlar birebir port edilir. Django admin'in sağlayıp kendi ekranlarımızın sağlamadığı şeyler için küçük bir `/staff/` bölümü eklenir:

- Kullanıcı listesi ve arama, `is_staff` / `is_active` değiştirme, yaptırımı elle kaldırma
- Kişi kaydında ham alan düzenleme (slug, tags, kamu figürü gerekçesi)

İlk süperkullanıcı CLI ile oluşturulur: `personmeter createsuperuser`.

### 5.4 Arka plan job'ları

Process içinde `time.Ticker` + `context` ile çalışır. Her job Postgres advisory lock alır; ileride ikinci instance eklenirse iki kez çalışmaz.

| Job | Sıklık | İş |
|---|---|---|
| `similar_persons` | 15 dk | Ortak puanlayan sayısına göre kişi başına ilk 6 benzer kişi → `person_similar` |
| `trending` | 5 dk | Son 7 günde en çok puan alanlar → cache'te bellek içi liste |
| `sanction_expiry` | 1 dk | Süresi dolan `muted` / `suspended` durumları `active`'e çekilir (şu an her istekte yapılıyor) |
| `session_gc` | 1 saat | Süresi dolmuş session'ları siler |
| `counter_audit` | haftalık | Denormalize sayaçları doğrular |

### 5.5 Medya hattı

1. **Doğrulama:** `http.MaxBytesReader` ile 5 MB sınırı, `image.DecodeConfig` ile format ve piksel kontrolü (25 MP), uzantı ve MIME beyaz listesi. Bu, mevcut `PERSONMETER_ALLOWED_*` ayarlarıyla aynı.
2. **İşleme:** EXIF yönü uygulanır, RGB'ye çevrilir, `x/image/draw.CatmullRom` ile 320/640/1024 genişliklerde JPEG (q=82) üretilir. Orijinal saklanmaz. Bu, metadata ve gizlilik riski azaltır.
3. **Saklama:** `Storage` arayüzünün iki implementasyonu var:
   - `local`: Coolify persistent volume (`/data/media`). Go doğrudan servis eder, `Cache-Control: public, max-age=31536000, immutable` header'ı ile. Anahtar içerik hash'i olduğu için dosya hiç değişmez.
   - `s3`: AWS S3, Cloudflare R2 (egress ücretsiz) veya kendi barındırılan Garage.
   - **Öneri:** Başlangıçta `local` + Cloudflare proxy. Medya şu an ~41 MB, yani VPS diski fazlasıyla yeterli. Yedekler için volume, Coolify yedeğine dahil edilir veya `rclone` ile R2'ye kopyalanır.
4. **Gösterim:** Kartlarda `srcset="…_320.jpg 320w, …_640.jpg 640w"` + `sizes`, detay sayfasında 1024. Tümü `loading="lazy"` ve `decoding="async"` ile, `width` / `height` değerleri DB'den gelir.
5. **Sonra (opsiyonel):** WebP/AVIF için Coolify'da bir `imgproxy` servisi; bu Go binary'sini CGO'suz bırakır.

### 5.6 Frontend

- **Layout:** `base.html` → `views/layout.templ`. Mevcut görsel kimlik (renkler, Inter / Plus Jakarta Sans, kart tasarımı, karanlık tema) korunur. Bootstrap sınıfları Tailwind utility'lerine çevrilir; `personmeter.css`'teki özel kurallar `@layer components` içine taşınır.
- **Fontlar:** Google Fonts yerine self-host edilmiş, subset'lenmiş woff2 (Latin + Latin Extended, Türkçe karakterler dahil), `font-display: swap`, kritik font için `preload`.
- **İkonlar:** Bootstrap Icons font'u (~100 KB+) yerine kullanılan ~25 ikonluk inline SVG sprite.
- **JS:** htmx (~14 KB gzip) + mevcut `personmeter.js` (tema, toast, sayfa geçişi). Bootstrap JS (dropdown, modal) yerine `<details>`, `<dialog>` ve birkaç satır JS.
- **Analitik:** Google tag (`G-X6SRRHS7WT`) KVKK açısından çerez onayı gerektiriyor ve render'a ek yük getiriyor. Seçenekler:
  - (a) GA'yı tutmak: çerez onay banner'ı + `defer` ile yüklemek.
  - (b) Coolify'da tek tıkla kurulan, çerezsiz, KVKK dostu **Umami** veya **Plausible**. **Önerilen bu.**
- **Bütçe:** İlk yükleme HTML + CSS + JS + font < 150 KB (görseller hariç). Lighthouse performans ≥ 95, CLS < 0.05.

---

## 6. Coolify Üzerinde Barındırma

### 6.1 Kaynaklar

Coolify'da `personmeter` projesi, içinde `staging` ve `production` ortamları:

| Kaynak | Tür | Ayar |
|---|---|---|
| `pm-db` | Coolify → Database → PostgreSQL 18 | İç ağda erişim, dışa port açılmaz; günlük zamanlanmış yedek → Cloudflare R2 (S3 uyumlu destination, 10 GB'a kadar ücretsiz), 14 gün saklama |
| `pm-app` | Application → Dockerfile build pack, GitHub repo | Port `8080`, domain `https://personmeter.net,https://www.personmeter.net`, healthcheck `GET /healthz`, persistent volume `/data/media` |
| `pm-analytics` (opsiyonel) | Service → Umami | Kendi Postgres'iyle |

**Kaynak bütçesi (4 vCPU / 24 GB):** Coolify + Traefik + Coolify'ın kendi DB/Redis'i ~1 GB, Postgres ~6 GB (çoğu sayfa cache'i), app < 100 MB, Umami ~250 MB. 15 GB'tan fazla boş kalıyor. RAM bol olduğu için asıl kısıt **CPU**: 4 çekirdeği Postgres, app ve build'ler paylaşıyor. Bu yüzden Coolify'da build'lerin production'ı yavaşlatmaması için app'e `cpus: 3` limiti konur ve staging aynı VPS'te düşük öncelikle çalışır.

### 6.2 Dockerfile

```dockerfile
# --- build ---
FROM golang:1.27-alpine AS build
WORKDIR /src
RUN apk add --no-cache curl \
 && curl -sSLo /usr/local/bin/tailwindcss https://github.com/tailwindlabs/tailwindcss/releases/download/v4.1.13/tailwindcss-linux-x64-musl \
 && chmod +x /usr/local/bin/tailwindcss
COPY go.mod go.sum ./
RUN go mod download
COPY . .
RUN go run github.com/a-h/templ/cmd/templ@v0.3.943 generate \
 && tailwindcss -i web/styles/app.css -o web/static/app.css --minify \
 && CGO_ENABLED=0 go build -trimpath -ldflags="-s -w -X main.version=$(git rev-parse --short HEAD 2>/dev/null || echo dev)" -o /out/personmeter ./cmd/personmeter

# --- runtime ---
FROM alpine:3.22
RUN apk add --no-cache ca-certificates tzdata && adduser -D -u 10001 app && mkdir -p /data/media && chown app /data/media
COPY --from=build /out/personmeter /usr/local/bin/personmeter
USER app
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=3s CMD wget -qO- http://127.0.0.1:8080/healthz || exit 1
ENTRYPOINT ["personmeter"]
CMD ["serve"]
```

> Neden `distroless` değil de `alpine`: Coolify'ın healthcheck'i container içinde `curl` veya `wget` arıyor. Alpine'deki busybox `wget` bunu karşılıyor, imaj yine ~25 MB.
> Sürüm numaraları (Go, templ, Tailwind) uygulama başlarken güncel stable'a sabitlenecek.

### 6.3 Ortam değişkenleri

```
APP_ENV=production
APP_BASE_URL=https://personmeter.net
APP_SESSION_KEY=<32 bayt rastgele, base64>
DATABASE_URL=postgres://pm:<parola>@pm-db:5432/personmeter?sslmode=disable&pool_max_conns=20
MEDIA_BACKEND=local                # local | s3
MEDIA_LOCAL_DIR=/data/media
S3_ENDPOINT= S3_BUCKET= S3_ACCESS_KEY= S3_SECRET_KEY= S3_REGION= S3_PUBLIC_BASE_URL=
TRUSTED_PROXIES=10.0.0.0/8,172.16.0.0/12   # Traefik/Docker ağı
MAX_IMAGE_UPLOAD_MB=5
MAX_IMAGE_PIXELS=25000000
RUN_MIGRATIONS=true
LOG_LEVEL=info
```

Açılışta `config` paketi tüm zorunlu değişkenleri doğrular; eksik varsa net bir hata mesajıyla çıkar. Bu, mevcut `settings_production.py` davranışıyla aynı.

### 6.4 Deploy akışı

1. `main` branch'ine push → GitHub Actions: `go vet`, `staticcheck`, `go test ./...` (Postgres service container ile), `templ generate` sonrası diff kontrolü.
2. CI yeşilse Coolify deploy webhook'u tetiklenir (Coolify'da "Auto Deploy" kapalı; tetikleyici CI).
3. Container açılırken `RUN_MIGRATIONS=true` ise goose, advisory lock altında migration'ları uygular, ardından HTTP dinlemeye başlar.
4. Coolify healthcheck yeşil olunca trafiği yeni container'a geçirir (rolling update, kesintisiz).
5. `SIGTERM` gelince `http.Server.Shutdown` ile 20 sn içinde açık istekler tamamlanır, job'lar `context` ile durdurulur.

**Migration kuralı:** Kesintisiz deploy için migration'lar geriye uyumlu yazılır (expand → deploy → contract). Kolon silme ve yeniden adlandırma ayrı bir sonraki release'te yapılır.

### 6.5 Postgres ayarları (4 vCPU / 24 GB, paylaşımlı)

`shared_buffers=4GB`, `effective_cache_size=12GB`, `work_mem=16MB`, `maintenance_work_mem=512MB`, `max_connections=50`, `max_worker_processes=4`, `max_parallel_workers_per_gather=2`, `random_page_cost=1.1` (SSD), `pg_stat_statements` açık. Coolify'da DB kaynağının "Custom PostgreSQL Configuration" alanından verilir.

### 6.6 Cloudflare (önerilir)

- DNS proxy açık, SSL modu **Full (strict)**. Traefik'in Let's Encrypt sertifikası korunur.
- Cache kuralları: `/static/*` ve `/media/*` → "Cache Everything", edge TTL 1 yıl. HTML: `session` cookie'si olmayan GET istekleri için uygulamanın verdiği `Cache-Control: public, s-maxage=30` kullanılır.
- Bu sayede anonim trafiğin büyük kısmı VPS'e hiç ulaşmaz.

### 6.7 Gözlem ve yedek

- Loglar: `slog` JSON → Coolify log ekranı.
- Uptime: Coolify'da **Uptime Kuma** servisi; `/healthz` ve ana sayfa kontrolü, e-posta veya Telegram bildirimi.
- Hata takibi (opsiyonel): Sentry uyumlu **GlitchTip** veya Sentry SaaS ücretsiz plan.
- Yedek: Coolify DB yedeği günlük → R2/S3. Medya volume'u günlük `rclone sync` ile. **Ayda bir restore testi** staging'e yapılır.

---

## 7. Veri ve Seed

Canlıda veri olmadığı için Django'dan taşıma yapılmayacak. Yeni sistem boş şemayla açılır ve şu komutlarla doldurulur:

- `personmeter seed-wikipedia`: mevcut `seed_wikipedia_celebrities` komutunun Go karşılığı. Wikipedia REST API'den 100 kişinin özetini ve portresini çeker, atıf linklerini doldurur, kişileri `published` olarak ekler. İdempotent.
- `personmeter seed-dev`: geliştirme ve yük testi için sahte kullanıcı, puan, yorum, favori ve koleksiyon üretir. Bench için ayrıca `seed-dev --from-csv <dizin>` modu olur: Faz 0'daki `bench/data/generate_dataset.py`'ye eklenecek CSV çıktısını okur. Böylece Django ile Go **birebir aynı satırlarla** ölçülür (iki dilin rastgele sayı üreticileri farklı olduğu için verinin tek kaynaktan üretilmesi gerekiyor).
- `personmeter createsuperuser`: ilk personel hesabı.

---

## 8. Fazlar

Süreler tek geliştiricinin odaklı çalışma günü cinsinden kaba tahmindir.

### Faz 0 — Ölçüm ve hazırlık (1 gün) ✅ tamamlandı (2026-10-16)
- `bench/`: production'a yakın Django + PostgreSQL 18 düzeneği, deterministik S/L veri setleri, k6 senaryoları, sorgu sayacı.
- Sonuçlar ve Go kabul kriterleri: [`docs/baseline.md`](baseline.md). Özet: L veri setinde karışık trafik 14 istek/sn, en popüler kişi sayfası ~1 sn, DB süresinin %68'i tek sorguda (benzer kişiler), mobil Lighthouse 69.

### Faz 1 — İskelet ve ilk deploy (2 gün) ✅ kod tamam (2026-11-06), staging kurulumu bekliyor
- Go modülü, `config`, `slog`, `ServeMux`, middleware zinciri, graceful shutdown, `/healthz`.
- goose + ilk migration'lar (tüm şema), sqlc kurulumu.
- templ layout + Tailwind; mevcut tasarımın header/footer/tema geçişi.
- Dockerfile, GitHub Actions, Coolify staging (`staging.personmeter.net`) + staging DB.
- **Kabul:** Staging'de boş layout HTTPS üzerinden açılıyor; deploy push ile tetikleniyor; healthcheck yeşil.

### Faz 2 — Kimlik ve kullanıcı (2 gün)
- Kayıt, giriş, çıkış; scs session; flash mesajlar; argon2id.
- Profil görüntüleme ve düzenleme; `createsuperuser` CLI.
- Kayıt formunda parola kuralları (Django validator'larının karşılığı: min uzunluk, yaygın parola listesi, kullanıcı adına benzerlik, tamamen sayısal olmama).
- **Kabul:** Kayıt → çıkış → giriş akışı çalışıyor; session Postgres'te; CSRF koruması cross-origin POST'u reddediyor.

### Faz 3 — Okuma yolu (3 gün)
- Ana sayfa (trending, son eklenenler, en iyiler, kategori filtresi), `/people/`, kişi detayı (batch sorgu, istatistik, demografi, benzer kişiler), `/top-rated/`, arama (FTS + trigram + filtreler + sıralama), koleksiyon listesi ve detayı, sitemap, robots, legacy 301.
- Görünürlük kuralları `domain` paketinde, testli.
- Cache katmanı + invalidation.
- **Kabul:** Bu sayfaların HTML çıktısı Django'yla içerik olarak eşleşiyor (aynı seed verisiyle); p95 sunucu süresi < 20 ms (cache'siz < 50 ms).

### Faz 4 — Yazma yolu (3 gün)
- Puanlama, yorum, favori (htmx parçaları + JS'siz fallback).
- Koleksiyon oluşturma, düzenleme, silme, kişi ekleme ve çıkarma.
- Kişi gönderme ve düzenleme + medya hattı.
- Rate limit, honeypot, flood ve duplicate kontrolleri, yaptırım kontrolleri.
- **Kabul:** Mevcut `core/tests.py`'deki yazma testlerinin Go karşılıkları geçiyor.

### Faz 5 — Moderasyon ve KVKK (3 gün)
- Kişi ve yorum şikayeti, otomatik gizleme ve geri açma, kademeli yaptırım.
- Şikayet listesi ve durum güncelleme, moderasyon logu, yayın onay kuyruğu (gerekçe zorunlu), kaldırma talebi formu ve personel ekranı.
- Kategori CRUD, `/staff/` kullanıcı yönetimi.
- **Kabul:** Moderasyon akışlarının tamamı entegrasyon testleriyle kapsanıyor (eşikler, strike sırası, `actioned` sonrası kalıcı gizleme, kaldırma kabulünde anında gizleme).

### Faz 6 — Seed komutları (1 gün)
- `seed-wikipedia`, `seed-dev`, `createsuperuser`.
- **Kabul:** Boş DB'den tek komutla 100 kişilik katalog ve tüm görseller hazır; `seed-dev --from-csv` Faz 0 veri setini (S ve L) birebir yüklüyor.

### Faz 7 — Sertleştirme ve canlıya geçiş (2 gün)
- Yük testi (Faz 0 senaryolarıyla karşılaştırma), Lighthouse, güvenlik header'ları ve CSP doğrulaması.
- Uptime Kuma, yedek + restore testi, Cloudflare kuralları.
- **Canlıya çıkış:** Taşınacak veri olmadığı için bakım penceresi gerekmez. Production DB'ye `seed-wikipedia` + `createsuperuser` çalıştırılır, domain `pm-app`'e verilir, smoke test yapılır (kayıt, puan, yorum, şikayet, arama, görseller). Django kaynağı Coolify'da tutulmaz; kod `main` branch geçmişinde kalır.

**Toplam: ~17 iş günü.** Ben kodla birlikte ilerlediğim için gerçek süre bunun altında olabilir; asıl darboğaz senin test edip onaylaman olacak.

---

## 9. Test Stratejisi

- **Birim:** `domain` paketi (görünürlük, yaptırım sırası, otomatik gizleme eşikleri, rate limit pencereleri, parola hash, slug üretimi ve Türkçe karakter dönüşümü), saf fonksiyon testleri.
- **Entegrasyon:** Her test paketi için geçici Postgres (testcontainers); handler'lar `httptest` ile uçtan uca, gerçek SQL ve trigger'larla.
- **Parite:** Mevcut 28 Django testinin her biri için bir Go karşılığı; liste PR açıklamasında işaretlenir.
- **E2E (hafif):** Playwright ile 5 kritik akış (kayıt → puan → yorum, kişi gönder → onayla, şikayet → otomatik gizleme), staging'e karşı CI'da.
- **Performans regresyonu:** `k6` senaryosu CI'da haftalık staging'e karşı; p95 eşiği aşılırsa uyarı.

---

## 10. Riskler

| Risk | Etki | Önlem |
|---|---|---|
| Yeniden yazımda iş kuralı kaçırmak (özellikle moderasyon/KVKK) | Hukuki | §1.1 listesi + parite testleri; Faz 5'te kural kural kabul |
| Django admin'in kaybı | Operasyonel | §5.3 `/staff/` + CLI komutları; eksik kalan ihtiyaçlar canlıdan önce listelenir |
| SEO kaybı | Trafik | URL'ler ve trailing slash aynen; 301'ler; sitemap kişi sayfalarını da içerecek (iyileşme); `<title>` / meta / canonical paritesi |
| Go'ya aşinalık | Hız | Kod `domain` / `handlers` / `views` ayrımıyla sade tutulur; sqlc ile SQL görünür kalır, ORM sihri yok |
| Tek VPS = tek arıza noktası | Erişilebilirlik | Günlük yedek + test edilmiş restore; Cloudflare statik içeriği kesinti sırasında da sunar; Coolify ile yeni VPS'e kurulum < 1 saat (runbook) |

---

## 11. Değerlendirilen Alternatifler

| Seçenek | Artı | Eksi | Karar |
|---|---|---|---|
| **Django'da kalıp optimize etmek** (Postgres + `CONN_MAX_AGE`, Valkey cache, `person_detail` sorgu/cache düzeltmeleri, Bootstrap CDN'den kurtulma, gunicorn `gthread`) | 2–3 günde gözle görülür hız; sıfır yeniden yazım riski; Django admin kalır | RAM ve imaj boyutu yüksek kalır; tek worker başına eşzamanlılık sınırı devam eder | Yeniden yazım istemiyorsan doğru tercih. §1.2'deki maddelerin çoğu burada da uygulanabilir |
| **Go + templ + htmx** | En düşük kaynak tüketimi, en yüksek throughput, tek binary, SSR ve SEO doğal | Admin paneli yok; yazılacak kod miktarı fazla | **Önerilen** |
| SvelteKit + Drizzle + Postgres | Zengin etkileşim, tek dil (TS), iyi DX | Node runtime RAM'i (~150 MB+), build zinciri, bu sitenin ihtiyacından fazla JS | İleride çok etkileşimli özellikler gelirse yeniden değerlendirilir |
| Next.js | Ekosistem | Kendi barındırmada ağır, VPS için fazla karmaşık, cache semantiği karışık | Hayır |
| Rust (Axum + Askama) | Go'dan da az kaynak | Geliştirme hızı belirgin şekilde düşük; bu ölçekte fark hissedilmez | Hayır |

---

## 12. Açık Sorular

1. ~~Canlıda veri var mı?~~ Yok. Taşıma kapsam dışı.
2. ~~Medya?~~ AWS yok. VPS volume + R2 yedeği.
3. ~~Arayüz dili?~~ Varsayılan İngilizce, metinler katalogda.
4. ~~Analitik?~~ Umami (self-hosted, Coolify). `UMAMI_SCRIPT_URL` + `UMAMI_WEBSITE_ID` ile açılır.
5. ~~VPS?~~ 4 vCPU / 24 GB.
6. ~~E-posta?~~ Şimdilik yok; ileride gerekirse eklenecek. Faz 2'de "parolamı unuttum" akışı yok, kaldırma taleplerine cevap elle verilir.
