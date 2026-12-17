# Tayland 2027 Uçak Bileti Fiyat Takip Sistemi

İstanbul (`IST`/`SAW`) çıkışlı, 2027 Mart Kurban Bayramı dönemi için otomatik çapraz (open-jaw) uçuş takipçisi.

## Takip Edilen Kriterler
- **Gidiş:** `2027-03-05` (`22:00+` TRT) veya `2027-03-06` (tüm gün)
- **Dönüş:** `2027-03-13` veya `2027-03-14`
- **Çapraz Rotalar (8 kombinasyon):**
  - `İstanbul → Bangkok` gidiş / `Phuket → İstanbul` dönüş
  - `İstanbul → Phuket` gidiş / `Bangkok → İstanbul` dönüş
- **Maksimum Aktarma:** `15 saat` (`900 dk`)
- **Hedef Fiyat:** `≤ 40.000 TL` (`MAX_PRICE_TRY` ile değiştirilebilir)
- **Bagaj:** Kabin bagajı (`bags=1`) zorunlu; hedef fiyata yaklaşan biletlerde `booking_token` üzerinden uçak altı bagaj bilgisi de çekilir.

## Neden Haftada 6 Kez (Günde 2–3 Kez Seçili Günlerde)?
- Uluslararası havayolu tarifeleri **ATPCO** üzerinden saatlik güncellenir; modern dinamik fiyatlandırmada tek bir "sihirli saat" yoktur ancak **hafta sonu yüksek talep + ATPCO Cumartesi gece bakım penceresi** nedeniyle hafta sonunu (ve Pzt/Cum'u) atlayıp **hafta ortasına (Salı–Çarşamba–Perşembe)** odaklanmak ücretsiz kotayı en verimli şekilde kullanır.
- **Varsayılan plan (`Midweek2x`):** Salı, Çarşamba, Perşembe günleri **05:15** (gece PNR iptalleri/envanter yenilenmesi) ve **15:30** (Avrupa/Orta Doğu rakip fiyat eşitlemesi) → **6 çalıştırma/hafta ≈ 208 arama/ay** (SerpApi'nin 250/ay ücretsiz kotasının içinde kalır, ~42 arama bagaj detayı ve manuel test için yedekte kalır).
- **Alternatif (`TueWed3x`):** Salı ve Çarşamba günleri **05:15, 15:30, 22:30** (günde 3 kez, yine haftada 6 çalıştırma).
- **Spam Koruması:** Fiyat `≤ 40.000 TL` ise **anında 🔥 alarmı** gelir; eşiğin üstündeyse günde en fazla **1 kez** özet mesajı atılır.

## Kurulum

### 1. Ücretsiz SerpApi Anahtarı Al
1. `https://serpapi.com` üzerinden ücretsiz hesap oluştur (**Free Plan: ayda 250 ücretsiz arama**).
2. Dashboard'daki **Your Private API Key** değerini kopyala.

### 2. Telegram Botu Oluştur
1. Telegram'da `@BotFather` botunu aç → `/newbot` yaz → isim/kullanıcı adı ver → çıkan **Bot Token**'ı kopyala.
2. Oluşturduğun bota Telegram'dan `/start` yaz (botun sana mesaj atabilmesi için şart).
3. `@userinfobot` ile kendi **Chat ID** numaranı öğren.

### 3. `.env` Dosyasını Oluştur ve Test Et
```powershell
Copy-Item .env.example .env
python tracker.py --summary
```

### 4. Otomatik Zamanlamayı Kur
#### Seçenek A: PC Kapalıyken Bulutta Tam Zamanında (`cron-job.org` + GitHub Actions)
1. GitHub'da **Private** bir repo oluştur ve bu klasörü (`tracker.py`, `test_tracker.py`, `.gitignore`, `.github/workflows/track.yml`) `main` dalına yükle (`.env` otomatik dışlanır).
2. GitHub repo **Settings → Secrets and variables → Actions → New repository secret** altına 3 secret ekle:
   - `SERPAPI_API_KEY`
   - `TELEGRAM_BOT_TOKEN`
   - `TELEGRAM_CHAT_ID`
3. GitHub **Settings → Developer settings → Personal access tokens → Fine-grained tokens** üzerinden sadece bu repoya **Actions: Read and write** yetkili bir token üret.
4. `https://cron-job.org` ücretsiz hesabında **2 görev** oluştur (Saat dilimi: `Europe/Istanbul`, Günler: **Salı, Çarşamba, Perşembe**, Saatler: `05:15` ve `15:30`):
   - **URL:** `https://api.github.com/repos/<KULLANICI>/<REPO>/actions/workflows/track.yml/dispatches`
   - **Method:** `POST`
   - **Headers:**
     - `Accept: application/vnd.github+json`
     - `Authorization: Bearer <GITHUB_TOKEN>`
     - `X-GitHub-Api-Version: 2022-11-28`
   - **Body:** `{"ref":"main"}`

#### Seçenek B: Yerel Windows Görev Zamanlayıcı
Varsayılan (Salı, Çarşamba, Perşembe günde 2 kez):
```powershell
powershell -ExecutionPolicy Bypass -File .\setup_schedule.ps1
```
Salı & Çarşamba günde 3 kez istersen:
```powershell
powershell -ExecutionPolicy Bypass -File .\setup_schedule.ps1 -Mode TueWed3x
```
