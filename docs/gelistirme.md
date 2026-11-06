# Geliştirme ve Deploy Rehberi (Go)

Bu doküman `go-rewrite` branch'indeki Go uygulaması içindir. Plan: [yeni-stack-plani.md](yeni-stack-plani.md) · Performans hedefleri: [baseline.md](baseline.md).

## Gereksinimler

Sadece **Docker Desktop**. Go, templ, sqlc ve Tailwind'in hepsi container içinde çalışıyor (`scripts/go.sh`, `scripts/gen.sh`). Editörde otomatik tamamlama ve hata gösterimi için yine de yerel Go kurmak faydalı:

```bash
winget install GoLang.Go
```

Yerel Go varsa aşağıdaki `scripts/go.sh go …` komutlarını doğrudan `go …` olarak da çalıştırabilirsin.

## Klasör yapısı

```
cmd/personmeter/     binary'nin giriş noktası: serve | migrate | healthcheck | version
internal/config/     ortam değişkenleri (tek okuma noktası) + doğrulama
internal/db/         bağlantı havuzu, migration'lar (SQL, binary'ye gömülü), sqlc sorguları
  migrations/        goose SQL dosyaları — şemanın tek kaynağı
  queries/           sqlc girdileri (ham SQL)
  dbgen/             sqlc çıktısı (üretilir, commit edilir, elle düzenlenmez)
internal/server/     route'lar, middleware, handler'lar
internal/views/      templ şablonları (*.templ) + üretilmiş *_templ.go
internal/assets/     /static altında hash'li URL'lerle servis
internal/i18n/       arayüz metinleri (varsayılan İngilizce)
web/styles/          Tailwind girişi (app.css) + self-host font tanımları
web/static/          servis edilen dosyalar: app.css (üretilir), app.js, fontlar, görseller
bench/               performans ölçüm düzeneği (Faz 0)
```

Eski Django kodu (`core/`, `personmeter/`, `manage.py`) geçiş bitene kadar referans olarak duruyor.

## Günlük komutlar (Git Bash)

```bash
docker compose -f compose.dev.yml up --build
```
Uygulama http://localhost:8090 adresinde açılır; migration'lar açılışta otomatik uygulanır. Port başka bir projeyle çakışırsa `PM_HTTP_PORT=8095` ile değiştirilebilir.

```bash
scripts/gen.sh
```
`.templ`, `.sql` (sorgu/şema) veya `web/styles/app.css` değiştiyse üretilmiş dosyaları yeniler. Üretilen dosyalar commit edilir; CI güncel olmadıklarını yakalar.

```bash
scripts/go.sh go test ./...
```
Veritabanı gerektirmeyen testleri çalıştırır. DB testleri `TEST_DATABASE_URL` yoksa atlanır.

DB testleri dahil tam set (test DB'si her seferinde sıfırlanır, başka bir şeye bağlama):

```bash
docker network create personmeter-test; docker run -d --name pm-testdb --network personmeter-test -e POSTGRES_USER=pm -e POSTGRES_PASSWORD=pm -e POSTGRES_DB=pm_test postgres:18-alpine
```

```bash
DOCKER_GO_ARGS="--network personmeter-test -e TEST_DATABASE_URL=postgres://pm:pm@pm-testdb:5432/pm_test?sslmode=disable" scripts/go.sh go test ./...
```

Veritabanına bağlanmak için:

```bash
docker compose -f compose.dev.yml exec db psql -U pm personmeter
```

## Kurallar

- **Şema değişikliği = yeni migration dosyası** (`internal/db/migrations/0000N_ad.sql`, `-- +goose Up` / `-- +goose Down`). Uygulanmış bir migration dosyası düzenlenmez. Kesintisiz deploy için önce ekle, sonra kullan, en son sil (expand → contract).
- **SQL sadece `internal/db/queries/*.sql` içinde.** `scripts/gen.sh` ile tip güvenli Go fonksiyonu üretilir.
- **Arayüz metni sadece `internal/i18n/en.go` içinde.** Şablonlarda `i18n.T(ctx, "anahtar")`.
- **3. parti kaynak yok.** CSS, JS, font ve ikonların hepsi kendi sunucumuzdan geliyor; CSP de bunu zorunlu kılıyor. İkonlar `internal/views/icons_gen.go` içinde inline SVG (Lucide). Yeni ikon eklemek için o dosyadaki `iconPaths` haritasına https://unpkg.com/lucide-static@1.69.0/icons/ADI.svg içindeki `<svg>` iç kısmı eklenir.
- **Satır sonları LF** (`.gitattributes`). Windows'ta CRLF'li shell script'i container'ı çökertiyor.

## Ortam değişkenleri

| Değişken | Zorunlu | Varsayılan | Açıklama |
|---|---|---|---|
| `APP_ENV` | | `development` | `production` HSTS'yi açar, JSON log'a geçer, aşağıdaki kontrolleri sıkılaştırır |
| `APP_BASE_URL` | prod'da https | `http://localhost:8080` | Canonical URL'ler, sitemap |
| `DATABASE_URL` | ✔ | | `postgres://user:pass@host:5432/db?sslmode=disable&pool_max_conns=20` |
| `APP_SESSION_KEY` | prod'da ✔ | | `openssl rand -base64 32` (Faz 2'de session için kullanılacak) |
| `RUN_MIGRATIONS` | | `false` | `true` ise açılışta advisory lock altında migration uygular |
| `TRUSTED_PROXIES` | | | Traefik/Docker ağı, ör. `10.0.0.0/8,172.16.0.0/12`. Sadece bu adreslerden gelen `X-Forwarded-For`'a güvenilir |
| `PORT` | | `8080` | |
| `LOG_LEVEL` | | `info` | `debug`, `info`, `warn`, `error` |
| `MEDIA_LOCAL_DIR` | | `/data/media` (imajda) | Yüklenen görseller (Faz 4) |
| `SHUTDOWN_TIMEOUT` | | `20s` | Deploy sırasında açık isteklerin bitmesi için bekleme |
| `UMAMI_SCRIPT_URL` | | | Ör. `https://stats.personmeter.net/script.js` |
| `UMAMI_WEBSITE_ID` | | | Umami panelindeki site ID'si. İkisi birlikte verilmezse analitik kapalı |

Yanlış veya eksik değişkenle uygulama açılmaz; hataların hepsini tek seferde listeler.

## Coolify: staging kurulumu

Bir kerelik, Coolify panelinden:

1. **Proje** → `personmeter`, ortam `staging`.
2. **+ New → Database → PostgreSQL**, imaj `postgres:18-alpine`. Oluşunca "Internal URL"i kopyala. Dışarıya port açma.
   - "Custom PostgreSQL Configuration": `shared_buffers=2GB`, `effective_cache_size=6GB`, `work_mem=16MB`, `random_page_cost=1.1`. Staging için production'ın yarısı yeterli.
   - **Backups**: S3 uyumlu hedef olarak Cloudflare R2 bucket'ı ekle, günlük, 14 gün saklama.
3. **+ New → Application → GitHub repo** (`fatihkkokcu/personmeter`), branch `go-rewrite`, **Build Pack: Dockerfile** (kökteki `Dockerfile`).
   - Port: `8080`. Domain: `https://staging.personmeter.net`.
   - Healthcheck: path `/healthz`, port `8080` (imajdaki `HEALTHCHECK` de aynı şeyi yapıyor).
   - Persistent storage: `/data/media`.
   - Ortam değişkenleri: `APP_ENV=production`, `APP_BASE_URL=https://staging.personmeter.net`, `DATABASE_URL=<Internal URL>`, `APP_SESSION_KEY=<openssl rand -base64 32>`, `RUN_MIGRATIONS=true`, `TRUSTED_PROXIES=10.0.0.0/8,172.16.0.0/12`.
   - "Include Source Commit in Build" açık olursa `personmeter version` commit hash'ini gösterir.
   - **Auto Deploy kapalı**: deploy'u CI tetikliyor, testler kırmızıyken deploy olmuyor.
4. Uygulamanın **Webhooks** sekmesindeki "Deploy Webhook" URL'ini ve **Keys & Tokens**'tan bir API token'ı GitHub'da repo secret'ı olarak ekle: `COOLIFY_DEPLOY_URL`, `COOLIFY_TOKEN`.
5. (Opsiyonel) **+ New → Service → Umami**, domain `https://stats.personmeter.net`. Panelden site ekleyip ID'yi `UMAMI_WEBSITE_ID`, `https://stats.personmeter.net/script.js`'i `UMAMI_SCRIPT_URL` olarak app'e ver.

Bundan sonra `go-rewrite`'a her push'ta: testler → imaj build + smoke test → Coolify deploy. Coolify yeni container `/healthz`'den yeşil dönmeden trafiği ona geçirmez.
