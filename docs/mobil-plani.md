# Personmeter — Native iOS ve Android Planı

Hazırlanma: 2026-11-06 · Dayandığı plan: [yeni-stack-plani.md](yeni-stack-plani.md) (Go rewrite)

**Önerilen kararlar (onay bekliyor):** iOS için Swift + SwiftUI, Android için Kotlin + Jetpack Compose. İki uygulama da Go binary'sine eklenecek tek bir `/api/v1` JSON API'sini kullanır. API'nin tek doğruluk kaynağı bir OpenAPI 3.1 dosyasıdır; Go sunucu tipleri ile Swift ve Kotlin istemcileri bu dosyadan üretilir. Moderasyon ve personel ekranları webde kalır.

---

## 0. Özet

| | Web (bugün / Go rewrite) | Mobil hedef |
|---|---|---|
| İstemci | templ SSR + htmx | SwiftUI (iOS 18+), Jetpack Compose (Android 8.0+, minSdk 26) |
| Sunucu arayüzü | HTML sayfaları ve htmx parçaları | `/api/v1` JSON, aynı Go binary, aynı `domain` paketi |
| Sözleşme | Yok (şablonlar) | `api/openapi.yaml` → `oapi-codegen` (Go), `swift-openapi-generator` (iOS), OpenAPI Generator `kotlin` + kotlinx.serialization (Android) |
| Kimlik | Cookie session (scs) + Origin tabanlı CSRF | Opak bearer token: kısa ömürlü access + dönen (rotating) refresh, DB'de hash'li |
| Görsel | 320/640/1024 JPEG varyantları | Aynı varyantlar; API URL + `width/height` döner |
| Derin link | `/person/<slug>/` | Universal Links + Android App Links, aynı URL'ler |
| Bildirim | Yok | Faz M6: APNs + FCM, Go'dan doğrudan |

**Neden native (Flutter / React Native / KMP değil):** Kullanıcının isteği native. Ek olarak uygulama okuma ağırlıklı, ekran sayısı orta (≈15), iş mantığı sunucuda. İstemcide paylaşılacak kod az olduğu için Kotlin Multiplatform'un kazancı küçük; paylaşılan şey zaten OpenAPI sözleşmesi ve tasarım token'ları. Bunlar dosya düzeyinde paylaşılıyor.

---

## 1. Önce Sunucu: Mobil API

Mobil uygulamaların tamamı bu katmana bağlı. Go planındaki `domain` paketi HTTP'den bağımsız tasarlandığı için API handler'ları ince kalır: web handler'ı HTML render eder, API handler'ı aynı domain fonksiyonunu çağırıp JSON döner. İş kuralları (görünürlük, yaptırım, rate limit, honeypot hariç flood/duplicate kontrolleri, otomatik gizleme) **tek yerde** kalır.

### 1.1 Yapı

```
api/openapi.yaml                  # sözleşme (elle yazılır, review edilir)
internal/http/api/                # /api/v1 handler'ları (oapi-codegen strict server arayüzünü uygular)
internal/http/api/gen/            # oapi-codegen çıktısı (commit edilir)
internal/auth/tokens.go           # access/refresh token üretimi, doğrulama, rotasyon
```

- Router: mevcut `http.ServeMux`; `/api/v1/` alt ağacı ayrı middleware zinciriyle bağlanır (session ve `CrossOriginProtection` yerine `bearerAuth`; HTML güvenlik header'ları yerine JSON'a uygun olanlar).
- CI: `oapi-codegen` ve istemci üretimi sonrası `git diff --exit-code`; sözleşmeye uymayan değişiklik merge olmaz.
- Sürümleme: `/api/v1` bozulmadan genişler (alan ekleme serbest, silme/yeniden adlandırma yasak). Kırıcı değişiklik `/api/v2` ister. Eski uygulama sürümleri için `GET /api/v1/meta` → `min_supported_version` döner; altındaki sürümler "güncelle" ekranı gösterir.

### 1.2 Kimlik doğrulama

Cookie session mobilde zayıf (WebView dışı cookie yönetimi, CSRF modeli tarayıcıya göre). Bunun yerine:

| Token | Ömür | Saklama (sunucu) | Saklama (istemci) |
|---|---|---|---|
| Access | 15 dk | Opak; `api_tokens` tablosunda yalnızca SHA-256 hash'i | Bellek |
| Refresh | 60 gün, her kullanımda yenilenir | `api_tokens` (hash, `device_name`, `last_used_at`, `family_id`) | iOS Keychain (`kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly`), Android Keystore ile şifreli DataStore |

- JWT değil opak token: tek instance, DB zaten her istekte kullanıcıyı yüklüyor; iptal (logout, ban, parola değişimi) anında etkili olur.
- Refresh rotasyonu + yeniden kullanım tespiti: daha önce kullanılmış bir refresh token gelirse o `family_id`'nin tüm token'ları iptal edilir.
- Ban / askı: `loadUser` mantığı aynen; askıdaki kullanıcı okuyabilir, yazma uçları `403` + `error.code = "sanctioned"` + bitiş zamanı döner.
- Parola hash'i argon2id semaphore'u web ile ortak; mobil login dalgası da aynı sınırla korunur.
- Web'de "aktif cihazlar" listesi ve tek tek oturum kapatma (`api_tokens` üzerinden) eklenir.

Endpoint'ler: `POST /auth/register`, `POST /auth/login`, `POST /auth/refresh`, `POST /auth/logout`, `POST /auth/password-reset` (SMTP kararına bağlı, bkz. §9), `DELETE /me` (hesap silme, bkz. §6).

### 1.3 Endpoint listesi (v1)

Tümü `/api/v1` altında. Listeler **keyset (cursor) sayfalama** kullanır: `?cursor=<opak>&limit=20` → `{ items, next_cursor }`. Sonsuz kaydırmada offset'in kayma ve maliyet sorunu olmaz.

| Alan | Endpoint | Not |
|---|---|---|
| Meta | `GET /meta` | min sürüm, kategori listesi, rapor nedenleri, limitler (yorum uzunluğu vb.) |
| Ana sayfa | `GET /home` | trending, son eklenenler, haftanın en iyileri, öne çıkan koleksiyonlar; tek istek |
| Kişiler | `GET /persons?category=&sort=` | `sort`: recent, top, popular |
| | `GET /persons/{slug}` | kişi + kategori + istatistik özeti + benzer kişiler + `viewer` bloğu (kendi puanı, favori mi) |
| | `GET /persons/{slug}/stats` | dağılım, 30 günlük trend, demografi (ayrı: ekran ilk açılışta hızlı gelsin) |
| | `GET /persons/{slug}/comments` | cursor'lı |
| | `POST /persons` (multipart) | kişi gönderme: alanlar + görsel + kamu figürü gerekçesi → `pending` |
| | `PATCH /persons/{slug}` | düzenleme, personel değilse tekrar incelemeye |
| Etkileşim | `PUT /persons/{slug}/rating` · `DELETE …/rating` | idempotent; `{score}` |
| | `PUT /persons/{slug}/favorite` · `DELETE …/favorite` | idempotent (web'deki "toggle" yerine; çift dokunma ve tekrar denemede güvenli) |
| | `POST /persons/{slug}/comments` | `Idempotency-Key` header'ı: ağ kopup tekrar denenirse çift yorum olmaz |
| | `POST /persons/{slug}/reports` · `POST /comments/{id}/reports` | |
| Arama | `GET /search?q=&category=&min_rating=&min_votes=&sort=` | FTS + trigram |
| | `GET /search/suggest?q=` | hafif yanıt, 150 ms debounce ile çağrılır |
| Top | `GET /top-rated` | |
| Koleksiyon | `GET /collections` · `GET /collections/{id}` · `POST` · `PATCH` · `DELETE` | |
| | `PUT /collections/{id}/items/{slug}` · `DELETE …` | görünürlük kontrolü sunucuda (Go planı §1.3'teki hata düzeltmeleri) |
| Kullanıcı | `GET /me` · `PATCH /me` · `GET /users/{id}` | profil, favoriler, puanladıkları, koleksiyonları (her biri cursor'lı alt uç) |
| | `PUT /users/{id}/block` · `DELETE …` · `GET /me/blocks` | **yeni**, bkz. §1.5 |
| Cihaz | `PUT /me/devices/{token}` · `DELETE …` | push token kaydı (Faz M6) |

Moderasyon, kategori CRUD, `/staff/` ve KVKK kaldırma talebi personel ekranları **API'ye girmez**. Kaldırma talebi formu (girişsiz, veri sahibi için) uygulamada sistem tarayıcısında web formunu açar.

### 1.4 Ortak sözleşme kuralları

- Hata gövdesi her yerde aynı: `{ "error": { "code": "rate_limited", "message": "…", "retry_after": 42, "fields": { "score": "…" } } }`. `message` sunucunun i18n kataloğundan, `Accept-Language`'a göre gelir; istemci `code`'a göre davranır, `message`'ı gösterir.
- Rate limit: kimlik doğrulanmış isteklerde kullanıcı başına (web ile **aynı sayaç**; mobil ayrı kota değildir), girişsizde IP başına. `429` + `Retry-After`.
- Honeypot (`website` alanı) mobilde anlamsız; yerine yazma uçlarında flood/duplicate kontrolleri ve App Attest / Play Integrity (Faz M5, opsiyonel).
- Zaman: RFC 3339 UTC. Para birimi, sayı biçimi istemcide yerelleştirilir.
- Görseller: `{ "url_320": "...", "url_640": "...", "url_1024": "...", "width": 1024, "height": 1280, "attribution_url": "..." }`. URL'ler içerik hash'li ve `immutable`; istemci diskte süresiz cache'leyebilir.
- `ETag` / `If-None-Match`: ana sayfa, kişi detayı ve listeler için. Mobilde 304 hem veri hem pil tasarrufu.
- Gzip açık (mevcut `gzhttp`).

### 1.5 Mağaza kuralları yüzünden sunucuya eklenecekler

Bunlar opsiyonel değil; eksikse inceleme reddedilir.

1. **Kullanıcı engelleme** (App Store Review Guideline 1.2, kullanıcı içeriği): `user_blocks (blocker_id, blocked_id, created_at)` tablosu. Engellenen kullanıcının yorumları engelleyene hiçbir listede gösterilmez (sorgu düzeyinde süzülür). Webde de aynı özellik açılır.
2. **Uygulama içi hesap silme** (Apple 5.1.1(v), Google Play hesap silme politikası): `DELETE /me` + webde `/account/delete` sayfası (Play, uygulama dışı bir silme URL'si de istiyor). Puanlar ve favoriler `ON DELETE CASCADE` ile gider; yorumlar için karar gerekli: silinsin mi, "silinmiş kullanıcı" olarak anonimleşsin mi (bkz. §9). Moderasyon logları `ON DELETE SET NULL` ile korunur.
3. **İçerik şikayeti ve iletişim**: mevcut şikayet akışı karşılıyor; uygulamada her yorum ve kişide görünür "Şikayet et" + ayarlarda destek e-postası.
4. **Gizlilik politikası ve kullanım koşulları URL'leri**: webde `/privacy/` ve `/terms/` sayfaları (KVKK aydınlatma metniyle birlikte).

---

## 2. Ortak Varlıklar

| Varlık | Kaynak | iOS | Android |
|---|---|---|---|
| API sözleşmesi | `api/openapi.yaml` | `swift-openapi-generator` (SPM build plugin) | OpenAPI Generator `kotlin` (`jvm-retrofit2` + kotlinx.serialization), Gradle task |
| Tasarım token'ları | `design/tokens.json` (`web/styles/app.css`'teki `--pm-*` değerlerinden çıkarılır: accent `#7c5cff`, star `#ffc93c`, danger, success, yüzey/metin, açık/koyu, radius 10/16/22) | Asset Catalog renkleri (Any/Dark) + `Theme.swift` | `Color.kt` + `Theme.kt` (Material 3 `ColorScheme`, açık/koyu) |
| Fontlar | Inter + Plus Jakarta Sans (mevcut woff2'lerin TTF/OTF karşılıkları, OFL) | bundle + Dynamic Type ile ölçeklenen `Font.custom(_:size:relativeTo:)` | `res/font`, `Typography` |
| Metinler | Go `internal/i18n` anahtarları | String Catalog (`.xcstrings`) | `strings.xml` |
| İkonlar | Web'deki SVG sprite | SF Symbols karşılıkları (native his) | Material Symbols |

`scripts/gen-mobile.sh`: token JSON'undan Swift ve Kotlin tema dosyalarını, OpenAPI'den istemcileri üretir. Metin anahtarları başlangıçta İngilizce; Türkçe eklemek web ile aynı anda veri değişikliği olur.

Logo ve uygulama ikonu: mevcut `static/logo/logo.png` yetersiz çözünürlükte olabilir; iOS için 1024×1024 tek katman, Android için adaptive icon (foreground + background + monochrome) gerekir. Vektör kaynak hazırlanmalı.

---

## 3. iOS Uygulaması

### 3.1 Teknoloji

| İhtiyaç | Seçim | Not |
|---|---|---|
| Dil | Swift 6, strict concurrency | |
| UI | SwiftUI, `NavigationStack` + `TabView` | UIKit yalnızca gerekirse (`UIViewRepresentable`) |
| Durum | Observation (`@Observable`), ekran başına bir model | Ek mimari çerçeve (TCA vb.) yok; ölçek gerektirmiyor |
| Ağ | `URLSession` + async/await, `swift-openapi-generator` + `swift-openapi-urlsession` | Token yenileme bir `ClientMiddleware`; eşzamanlı 401'lerde tek refresh (actor) |
| Görsel | Nuke (`LazyImage`) | Disk cache, prefetch, downsampling; `AsyncImage` cache tutmaz |
| Grafik | Swift Charts | puan dağılımı (bar), trend (line), demografi |
| Kalıcılık | Keychain (token), `URLCache` + Nuke disk cache (veri/görsel) | v1'de SwiftData yok; çevrimdışı mod kapsam dışı |
| Fotoğraf seçme | `PhotosPicker` | izin istemez; yükleme öncesi istemcide 1024 px'e küçültme + EXIF temizleme |
| Test | Swift Testing (birim), XCUITest (3–4 kritik akış), snapshot (opsiyonel) | |
| Hata takibi | Sentry Cocoa SDK → GlitchTip veya Sentry | Go planındaki seçimle aynı |
| Bağımlılık | Swift Package Manager | |

**Minimum iOS 18.** Aktif cihazların büyük çoğunluğunu kapsar ve `@Observable`, yeni `NavigationStack` API'leri, Swift Charts etkileşimleri sorunsuz.

### 3.2 Proje yapısı

```
mobile/ios/
├── Personmeter.xcodeproj
├── Personmeter/
│   ├── App/              # PersonmeterApp, AppEnvironment (APIClient, AuthStore, ImagePipeline)
│   ├── Features/         # Home, Persons, PersonDetail, Search, TopRated, Collections, Profile, Auth, Settings
│   ├── DesignSystem/     # Theme (üretilen), RatingControl, PersonCard, StatChips, EmptyState, ErrorView
│   └── Resources/        # Assets.xcassets, Localizable.xcstrings, PrivacyInfo.xcprivacy
└── Packages/
    └── PersonmeterAPI/   # openapi.yaml'a sembolik bağ + generator config; üretilen istemci
```

---

## 4. Android Uygulaması

### 4.1 Teknoloji

| İhtiyaç | Seçim | Not |
|---|---|---|
| Dil | Kotlin (K2), coroutines + Flow | |
| UI | Jetpack Compose, Material 3, edge-to-edge | |
| Navigasyon | Navigation Compose, tip güvenli (`@Serializable` route'lar) | |
| Mimari | MVVM: ekran başına `ViewModel` + tek `UiState` `StateFlow` | |
| DI | Hilt | |
| Ağ | OkHttp + Retrofit + kotlinx.serialization (OpenAPI'den üretilen) | Token yenileme `Authenticator`; `Mutex` ile tek refresh |
| Sayfalama | Paging 3 (cursor'lı uçlar için `PagingSource`) | |
| Görsel | Coil 3 | disk cache, `srcset` benzeri boyuta göre URL seçimi |
| Grafik | Compose `Canvas` ile özel bar/line | dağılım ve trend basit; ağır kütüphane gereksiz |
| Kalıcılık | DataStore + Android Keystore ile şifreleme (token), OkHttp disk cache | v1'de Room yok |
| Fotoğraf seçme | Photo Picker (`PickVisualMedia`) | izin istemez |
| Test | JUnit + Turbine (ViewModel), Compose UI testleri, Roborazzi (opsiyonel) | |
| Performans | Baseline Profile + R8 | açılış süresi |
| Hata takibi | Sentry Android SDK | |
| Build | Gradle Kotlin DSL + version catalog (`libs.versions.toml`) | |

**minSdk 26 (Android 8.0), targetSdk:** Play'in o yılki zorunlu hedefi (2026 yeni uygulamalar için API 36). Sürüm numaraları başlarken güncel stable'a sabitlenir.

### 4.2 Proje yapısı

```
mobile/android/
├── app/                  # Application, MainActivity, NavHost, Hilt modülleri
├── core/
│   ├── network/          # üretilen API istemcisi, auth interceptor/authenticator
│   ├── designsystem/     # Theme (üretilen), RatingBar, PersonCard, ...
│   └── data/             # repository'ler, Paging kaynakları
└── feature/              # home, person, search, toprated, collections, profile, auth, settings
```

Modül sayısı bilerek az: tek geliştirici için çok modüllü yapı build süresi kazancından çok bakım yükü getirir.

---

## 5. Ekranlar ve Kapsam

### 5.1 v1 (mağazaya çıkış)

| Ekran | İçerik | Giriş gerekir mi |
|---|---|---|
| Ana sayfa (sekme) | trending, son eklenenler, haftanın en iyileri, öne çıkan koleksiyonlar, kategori çipleri | Hayır |
| Keşfet / Kişiler | filtre + sıralama, sonsuz liste | Hayır |
| Kişi detayı | görsel, açıklama, Wikipedia atfı, ortalama + oy sayısı, puan ver (1–10), favori, koleksiyona ekle, istatistikler (dağılım, trend, demografi), benzer kişiler, yorumlar, paylaş, şikayet et | Okuma hayır, etkileşim evet |
| Arama (sekme) | canlı öneri, filtreler (puan aralığı, oy sayısı, kategori, tarih), son aramalar (cihazda) | Hayır |
| Top 250 | sıralama seçenekleri | Hayır |
| Koleksiyonlar (sekme) | herkese açık koleksiyonlar, benim koleksiyonlarım, oluştur/düzenle/sil, kişi ekle/çıkar | Kendi koleksiyonları için evet |
| Profil (sekme) | kendi profilim, düzenle, favoriler, puanladıklarım, koleksiyonlarım; başka kullanıcının profili; engelle | Evet |
| Giriş / Kayıt | parola kuralları web ile aynı, sunucu doğrular | — |
| Ayarlar | tema (sistem/açık/koyu), engellenen kullanıcılar, aktif cihazlar, gizlilik politikası, koşullar, destek, hesabı sil, çıkış | Kısmen |

Giriş gerektiren bir eyleme girişsiz dokunulursa giriş sayfası sheet olarak açılır, girişten sonra eylem tamamlanır.

### 5.2 v1.1

- Kişi gönderme ve düzenleme (fotoğraf seçme + istemcide küçültme + kamu figürü gerekçesi). Moderasyon kuyruğuna düştüğü için v1'den ayrı tutuldu; inceleme sırasında "kullanıcılar gerçek kişi profili oluşturabiliyor" riskini azaltır (bkz. §8).
- Parola sıfırlama (SMTP kararından sonra).

### 5.3 v1.2 ve sonrası

- Push bildirimleri: favori kişiye yorum/puan hareketi, kişi gönderiminin onaylanması veya reddedilmesi, yaptırım bildirimi.
- Ana ekran widget'ı (iOS WidgetKit, Android Glance): "bugün trending".
- Sign in with Apple ve Google ile giriş (bkz. §9).
- Türkçe arayüz.

---

## 6. Platform ve Mağaza Gereksinimleri

### 6.1 Ortak

- **Derin linkler:** Go sunucusu `GET /.well-known/apple-app-site-association` (JSON, `Content-Type: application/json`, yönlendirmesiz) ve `GET /.well-known/assetlinks.json` servis eder. Kapsam: `/person/*`, `/collections/*`, `/profile/*`. URL'ler değişmediği için webdeki paylaşım linkleri doğrudan uygulamada açılır.
- **Paylaşım:** sistem paylaşım sayfası, kişi URL'si. Web sayfasındaki Open Graph etiketleri önizlemeyi zaten sağlar.
- **Erişilebilirlik:** Dynamic Type / font ölçeği, VoiceOver / TalkBack etiketleri (özellikle puan kontrolü: "10 üzerinden 7"), en az 44 pt / 48 dp dokunma alanı, kontrast (accent `#7c5cff` beyaz zeminde metin için sınırda; metinde `accent-strong` kullanılır).
- **Karanlık tema:** web token'larında hazır.
- **Analitik:** v1'de yok veya Umami'nin `POST /api/send` olay ucu ile yalnızca ekran görüntülemesi, kişisel veri ve cihaz kimliği olmadan. Bu sayede ATT izni gerekmez ve gizlilik etiketi temiz kalır.

### 6.2 App Store

- Apple Developer Program üyeliği (yıllık ücretli). Bireysel mi şirket mi açılacağı satıcı adını belirler (bkz. §9).
- `PrivacyInfo.xcprivacy` (kullanılan "required reason" API'leri, ör. `UserDefaults`), App Store Connect gizlilik etiketi.
- Yaş derecelendirmesi anketi: kullanıcı içeriği var.
- Hesap silme uygulama içinde (§1.5).
- İnceleme için demo hesabı (seed'den, yalnızca review notlarında).
- TestFlight: dahili test → harici beta.

### 6.3 Google Play

- Play Console geliştirici hesabı (tek seferlik ücret, kimlik doğrulama).
- **Yeni kişisel hesaplar için kapalı test zorunluluğu:** üretime çıkmadan önce en az 12 test kullanıcısıyla 14 gün kesintisiz kapalı test. Takvime şimdiden eklenmeli (Faz M4). Kurumsal hesapta bu şart yok.
- Data safety formu, hesap silme URL'si, içerik derecelendirme anketi, hedef kitle (çocuklara yönelik değil).
- Android App Bundle (AAB), Play App Signing.

### 6.4 KVKK

- Mobil uygulama yeni veri toplamıyor (aynı hesap verisi); ek olarak cihaz adı (aktif cihazlar listesi için) ve ileride push token. Aydınlatma metnine eklenmeli.
- Sunucu Türkiye dışındaysa yurt dışı aktarım maddesi mevcut web için de geçerli; mobil yeni bir durum yaratmıyor.

---

## 7. CI/CD

| Adım | iOS | Android |
|---|---|---|
| PR kontrolü | GitHub Actions macOS runner: üretilen kod diff kontrolü, build, birim testleri | GitHub Actions Linux: `./gradlew lint test assembleDebug` |
| Dağıtım | fastlane `match` (sertifikalar şifreli ayrı repo) + `pilot` → TestFlight; alternatif: Xcode Cloud (aylık ücretsiz kota) | fastlane `supply` veya Gradle Play Publisher → internal track |
| Sürümleme | `CFBundleShortVersionString` = semver, build no = CI run no | `versionName` semver, `versionCode` = CI run no |
| Gizli anahtarlar | App Store Connect API key (GitHub secret) | upload keystore + Play service account JSON (GitHub secret) |

Sunucu tarafı: `api/openapi.yaml` değiştiğinde üç üretim adımı da CI'da çalışır; mobil istemciler sözleşmeyle senkron değilse PR kırmızı.

**Önemli kısıt:** iOS uygulaması Windows'ta derlenemez ve simülatörde çalıştırılamaz. Geliştirme için bir Mac (Apple Silicon) gerekir. CI'daki macOS runner yalnızca build ve dağıtım içindir, günlük geliştirmenin yerini tutmaz.

---

## 8. Riskler

| Risk | Etki | Önlem |
|---|---|---|
| App Store'un "gerçek kişileri puanlama" içeriğine bakışı (1.1.1 karalayıcı içerik, 1.2 kullanıcı içeriği) | Reddedilme | Yalnızca kamu figürü kuralı ve yayın onayı zaten var; inceleme notunda moderasyon akışı, şikayet eşikleri, KVKK kaldırma süreci ve engelleme anlatılır; v1'de kişi gönderme kapalı |
| Mac yok | iOS geliştirilemez | Android önce (§10); iOS için Mac edinilmesi veya bulut Mac kiralanması |
| Go web rewrite henüz bitmedi | API'nin dayanacağı `domain` paketi hazır değil | API fazları Go Faz 3–5 ile iç içe planlandı (§10) |
| İki native kod tabanı, tek geliştirici | Bakım yükü ×2 | İş mantığı sunucuda; istemciler ince. Ekran tasarımları aynı, platform kalıpları farklı. İkinci platform birincinin kopyası gibi hızlı ilerler |
| API'nin web ile ayrışması (bir kural webde var, API'de yok) | Tutarsızlık, kötüye kullanım | Kurallar yalnızca `domain`'de; API ve web aynı entegrasyon test setini paylaşır (aynı senaryo iki giriş noktasından) |
| Eski uygulama sürümleri | Kırıcı değişiklikte çökme | `/api/v1` yalnızca genişler; `min_supported_version` zorunlu güncelleme |
| Token sızıntısı | Hesap ele geçirme | Kısa access ömrü, refresh rotasyonu + yeniden kullanım tespiti, cihaz bazında iptal, Keychain/Keystore |

---

## 9. Açık Sorular

1. **Mac var mı?** Yoksa iOS fazları Mac edinilene kadar bekler; plan Android'i öne alıyor.
2. **Hangi platform önce?** Öneri: Android (Windows'ta tam geliştirilebilir), ardından iOS. Mac varsa ikisi paralel de olabilir; ama tek geliştiricide sıralı ilerlemek ikinciyi hızlandırır.
3. **Geliştirici hesapları bireysel mi şirket mi?** Mağazada görünen satıcı adı ve Play'in 12 test kullanıcısı/14 gün kuralı buna bağlı.
4. **SMTP:** Go planındaki açık soru 6. Mobilde parola sıfırlamasız çıkmak kullanıcı kaybettirir; v1.1'e kadar netleşmeli.
5. **Hesap silinince yorumlar:** tamamen silinsin mi, "silinmiş kullanıcı" olarak kalsın mı? (KVKK açısından ikisi de savunulabilir; anonimleştirme sayfaların bütünlüğünü korur.)
6. **Sosyal giriş:** v1'de yalnızca kullanıcı adı/parola mı? Google ile giriş eklenirse iOS'ta eşdeğer gizlilik odaklı bir seçenek (pratikte Sign in with Apple) da gerekir.
7. **v1'de kişi gönderme:** plan v1.1'e bırakıyor; v1'e alınsın mı?

---

## 10. Fazlar

Süreler tek geliştiricinin odaklı iş günü cinsinden kaba tahmindir. Go planı fazlarıyla (G1–G7) ilişkisi belirtilmiştir.

### Faz M0 — Sözleşme ve kimlik (3 gün) · Go Faz 2'den sonra
- `api/openapi.yaml` v1 taslağı (§1.3), hata modeli, sayfalama, görsel nesnesi.
- `oapi-codegen` kurulumu, `/api/v1` alt router'ı, `bearerAuth` middleware.
- `api_tokens` migration'ı, login/register/refresh/logout, refresh rotasyonu, aktif cihazlar.
- `/.well-known/` dosyaları, `/api/v1/meta`.
- **Kabul:** `curl` ile kayıt → login → refresh → logout; yeniden kullanılan refresh tüm aileyi iptal ediyor; entegrasyon testleri yeşil.

### Faz M1 — Okuma API'si (3 gün) · Go Faz 3 ile birlikte
- Ana sayfa, kişiler, kişi detayı + stats, yorumlar, arama + öneri, top-rated, koleksiyonlar, kullanıcı profilleri. Cursor sayfalama, ETag.
- **Kabul:** Her uç web sayfasıyla aynı veriyi döndürüyor (aynı seed); görünürlük kuralları ortak testlerden geçiyor; p95 < 30 ms.

### Faz M2 — Android okuma yolu (6 gün)
- Proje iskeleti, tema üretimi, üretilen istemci, Hilt, navigasyon, sekmeler.
- Ana sayfa, keşfet, kişi detayı (grafikler dahil), arama, top 250, koleksiyon listesi/detayı, kullanıcı profili.
- Giriş/kayıt, token saklama, otomatik refresh.
- App Links, paylaşım, karanlık tema, boş/hata/yükleniyor durumları.
- **Kabul:** Girişsiz tüm okuma akışları ve giriş/çıkış çalışıyor; `personmeter.net/person/<slug>/` linki uygulamada açılıyor.

### Faz M3 — Yazma API'si + Android yazma yolu (5 gün) · Go Faz 4–5'ten sonra
- API: puan, favori, yorum (`Idempotency-Key`), şikayet, koleksiyon yönetimi, profil düzenleme, kullanıcı engelleme (`user_blocks`, web dahil), hesap silme (`DELETE /me` + web sayfası), `/privacy/` ve `/terms/`.
- Android: aynı akışların ekranları; yaptırım ve rate limit hatalarının kullanıcıya düzgün gösterimi; ayarlar ekranı.
- **Kabul:** Go'daki yazma ve moderasyon testlerinin API karşılıkları geçiyor; engellenen kullanıcının yorumu hiçbir listede görünmüyor; hesap silme uçtan uca çalışıyor.

### Faz M4 — Android yayın (2 gün + 14 gün kapalı test)
- Sentry, Baseline Profile, R8, erişilebilirlik turu, ikon ve mağaza görselleri.
- Play Console: Data safety, içerik derecelendirme, hesap silme URL'si; kapalı test (12+ kişi, 14 gün) başlar.
- **Kabul:** Kapalı test süresi doluyor, kritik hata yok; üretim başvurusu yapılıyor.

### Faz M5 — iOS (10 gün) · M4'ün 14 günlük test süresiyle örtüşür
- M2 + M3'ün SwiftUI karşılığı (API ve ekran tasarımları hazır olduğu için Android'den hızlı).
- Keychain, Universal Links, Swift Charts, PrivacyInfo, TestFlight.
- Opsiyonel: App Attest (iOS) ve Play Integrity (Android) ile yazma uçlarına cihaz doğrulama.
- **Kabul:** Android ile özellik paritesi; TestFlight harici beta; App Store incelemesine gönderim (demo hesabı + moderasyon açıklaması ile).

### Faz M6 — v1.1 / v1.2 (5–8 gün)
- Kişi gönderme ve düzenleme (iki platform), parola sıfırlama.
- Push: `device_tokens` tablosu, Go'dan APNs (token tabanlı `.p8`, HTTP/2) ve FCM HTTP v1; bildirim tercihleri; job'lar Go planındaki `jobs` paketine eklenir.

**Toplam: ~34–37 iş günü** (+ Play'in 14 günlük zorunlu kapalı test süresi, iOS işiyle paralel). Asıl belirsizlik mağaza incelemeleri: özellikle App Store'un ilk incelemesi bir iki tur geri dönüş alabilir.
