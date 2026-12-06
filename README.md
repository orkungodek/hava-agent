# hava-agent — İstanbul Hava Bildirimi

Günde 5 kez (05:00, 12:00, 15:00, 18:00, 22:00 TSİ) İstanbul Geneli, Avrupa Yakası ve Anadolu Yakası için hava durumunu ve önümüzdeki 3 saatin beklentisini telefona bildirim olarak gönderir.

- **Veri:** Open-Meteo (ücretsiz, API anahtarı yok)
- **Bildirim:** ntfy (ücretsiz telefon uygulaması)
- **Çalıştırma:** GitHub Actions (ayda ~150 dakika; ücretsiz kotanın çok altında)
- **Maliyet:** 0 TL

## Kurulum

1. **ntfy uygulamasını kur**
   - Android: https://play.google.com/store/apps/details?id=io.heckel.ntfy
   - iPhone: https://apps.apple.com/app/ntfy/id1625396347
   - Uygulamada **+** → "Subscribe to topic" → tahmin edilmesi zor bir konu adı yaz (örnek: `orkun-hava-k7m29qx`) → Subscribe.
   - Konu adı şifre gibidir: bilen herkes bu kanala mesaj gönderebilir veya okuyabilir. Kimseyle paylaşma.

2. **GitHub'da repo aç:** https://github.com/new → ad: `hava-agent` → **Private** → Create repository.

3. **Dosyaları yükle:** Repo sayfasında "uploading an existing file" linkine tıkla → `hava_agent.py`, `README.md` dosyalarını sürükle → Commit changes.
   - İş akışı dosyası için: **Add file → Create new file** → dosya adı kutusuna `.github/workflows/hava.yml` yaz → `hava.yml` içeriğini yapıştır → Commit changes.

4. **Konu adını gizli değişken olarak ekle:** Repo → **Settings → Secrets and variables → Actions → New repository secret**
   - Name: `NTFY_TOPIC`
   - Secret: 1. adımda seçtiğin konu adı

5. **Test et:** Repo → **Actions** sekmesi → soldan `hava-agent` → **Run workflow** → birkaç saniye içinde telefona bildirim gelmeli.

## Notlar

- GitHub zamanlanmış görevleri yoğun saatlerde 5–30 dakika gecikebilir. Tam dakikada istenirse cron-job.org ile `workflow_dispatch` tetiklenir ve `hava.yml` içindeki `schedule` bölümü silinir (piyasa-agent'taki yöntemle aynı).
- 05:00 bildiriminde **günün özeti**, 22:00 bildiriminde **yarının özeti** de yer alır.
- Uyarı varsa bildirim başlığı ⚠ ile başlar ve yüksek öncelikle gelir.
- Eşikler `hava_agent.py` içindeki `ESIK` sözlüğünden, ilçe noktaları `BOLGELER` sözlüğünden değiştirilebilir.
- Yaka değerleri 4'er ilçe noktasından hesaplanır: sıcaklık, nem ve rüzgar için ortalama; yağış, hamle ve görüş için en kötü değer alınır.
