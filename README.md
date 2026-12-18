# Tayland 2027 Uçak Bileti Fiyat Takip Sistemi

İstanbul (`IST`/`SAW`) çıkışlı, 2027 Mart Kurban Bayramı dönemi için otomatik çapraz (open-jaw) uçuş takipçisi.

## Takip Edilen Kriterler
- **Gidiş:** `2027-03-05` (`22:00+` TRT) veya `2027-03-06` (tüm gün)
- **Dönüş:** `2027-03-13` veya `2027-03-14`
- **Çapraz Rotalar (8 kombinasyon):**
  - `İstanbul → Bangkok` gidiş / `Phuket → İstanbul` dönüş
  - `İstanbul → Phuket` gidiş / `Bangkok → İstanbul` dönüş
- **Maksimum Aktarma / Toplam Süre:** Aktarma `≤ 15 saat` (`900 dk`), toplam yolculuk `< 17 saat` (`1019 dk`)
- **Hedef Fiyat:** `≤ 40.000 TL` (`MAX_PRICE_TRY` ile değiştirilebilir)
- **Bagaj:** Kabin bagajı (`bags=1`) zorunlu; hedef fiyata yaklaşan biletlerde `booking_token` üzerinden uçak altı bagaj bilgisi de çekilir.

## Hibrit Mimari (`fast-flights` + `SerpApi`)
- **`fast-flights` (`--source fast`, kotasız):** 8 kombinasyon için 8 benzersiz tek yön bacak (4 gidiş + 4 dönüş) sorgular ve çapraz eşleştirir. Her gün 3 kez (`08:00`, `14:00`, `21:00` TRT) + Telegram `/ara` komutuyla sınırsız çalışır.
- **`SerpApi` (`--source serpapi`, tek bilet `multi-city`):** Aylık 250 ücretsiz kota (`MONTHLY_API_LIMIT=245` güvenlik sınırı). Kalan Aralık kotasını değerlendirmek için günde 2 kez (`06:00`, `15:30` TRT) çalışır; Ocak'tan itibaren `.github/workflows/track.yml` içinde günde 1 kez (`30 12 * * *`) bırakarak 250 kotayı ay geneline yayabilirsiniz.
- **Spam Koruması:** İki kaynağın alarm ve günlük özet geçmişi (`history.json`) ayrı tutulur; fiyat `≤ 40.000 TL` ise anında 🔥 alarmı, eşiğin üstündeyse kaynak başına günde en fazla 1 özet gönderilir.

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
pip install "fast-flights>=3.1.0"
python tracker.py --source fast --summary
python tracker.py --source serpapi --summary
```

### 4. Otomatik Zamanlamayı Kur
#### Seçenek A: GitHub Actions (Hibrit Cron) + Telegram `/ara` (Cloudflare Workers)
1. GitHub'da **Private** bir repo oluştur ve bu klasörü (`main` dalına) yükle (`.env` otomatik dışlanır).
2. GitHub repo **Settings → Secrets and variables → Actions → New repository secret** altına 3 secret ekle:
   - `SERPAPI_API_KEY`
   - `TELEGRAM_BOT_TOKEN`
   - `TELEGRAM_CHAT_ID`
3. `.github/workflows/track.yml` otomatik olarak `fast-flights` (günde 3x) ve `SerpApi` (günde 2x) çalıştırır.
4. **Telegram `/ara` komutu için (Cloudflare Workers ücretsiz):**
   - `cloudflare-worker/worker.js` kodunu Cloudflare Dashboard → Workers & Pages → Create Worker içine yapıştır.
   - Worker **Settings → Variables and Secrets** altına `TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET` (rastgele uzun bir parola), `ALLOWED_CHAT_ID`, `GITHUB_TOKEN` (Fine-grained PAT, *Actions: Read and write*), `GITHUB_REPO` (`kullanici/repo`) ekle.
   - Telegram webhook'u bağla:
     ```powershell
     curl.exe -X POST "https://api.telegram.org/bot<BOT_TOKEN>/setWebhook" -d "url=https://<WORKER_URL>" -d "secret_token=<TELEGRAM_WEBHOOK_SECRET>"
     ```

#### Seçenek B: Yerel Windows Görev Zamanlayıcı
Varsayılan (her gün 3 kez kotasız `fast-flights`):
```powershell
powershell -ExecutionPolicy Bypass -File .\setup_schedule.ps1
```
