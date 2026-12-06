#!/usr/bin/env python3
"""
hava-agent — İstanbul hava durumu bildirimi
Veri: Open-Meteo (ücretsiz, anahtarsız)  →  Bildirim: ntfy (ücretsiz)
Mevsim normalleri: MGM İstanbul uzun yıllar ortalaması (1950–2025)

Ortam değişkenleri:
  NTFY_TOPIC   : ntfy konu adı (zorunlu, GitHub Secrets'ta saklanır)
  NTFY_SERVER  : varsayılan https://ntfy.sh
  DRY_RUN=1    : bildirimi göndermez, mesajı ekrana yazar
  MOCK_JSON    : test için Open-Meteo yanıtı yerine dosyadan veri okur
"""
import json
import math
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Istanbul")
UFUK_SAAT = 12          # ayrıntılı tahmin penceresi (saat)
TAHMIN_GUN = 8          # sinoptik yorum için gün sayısı

# Her yaka için temsilî ilçe noktaları (ad, enlem, boylam)
BOLGELER = {
    "Avrupa Yakası": [
        ("Beylikdüzü", 41.002, 28.640),
        ("Bakırköy", 40.980, 28.872),
        ("Şişli", 41.060, 28.987),
        ("Sarıyer", 41.167, 29.050),
    ],
    "Anadolu Yakası": [
        ("Kadıköy", 40.990, 29.029),
        ("Üsküdar", 41.026, 29.016),
        ("Ümraniye", 41.016, 29.124),
        ("Pendik", 40.877, 29.258),
    ],
}

# MGM İstanbul aylık ortalama sıcaklık (°C), ölçüm dönemi 1950–2025
# Kaynak: https://www.mgm.gov.tr/veridegerlendirme/il-ve-ilceler-istatistik.aspx?m=ISTANBUL
NORMAL_ORT = [6.8, 6.9, 8.5, 12.9, 17.6, 22.2, 24.7, 24.7, 21.2, 16.7, 12.6, 9.0]

# Uyarı eşikleri
ESIK = {
    "yagis_olasilik": 50,   # %
    "yagis_mm": 0.3,        # saatlik mm
    "siddetli_mm": 4.0,     # saatlik mm (kuvvetli yağış)
    "hamle_kuvvetli": 50,   # km/sa
    "hamle_firtina": 75,    # km/sa
    "sicaklik_degisim": 4,  # °C (3 saat içinde)
    "buzlanma": 1,          # °C ve altı
    "sis_gorus": 1000,      # metre
    "kalin_giyin": 5,       # hissedilen °C
    "cok_soguk": 0,         # hissedilen °C
    "sicak": 32,            # hissedilen °C
    "anomali": 3,           # normalden sapma (°C) — soğuk/sıcak hava dalgası
    "anomali_suren": 2,     # dalganın sürdüğü kabul edilen sapma (°C)
}

HOURLY = ["temperature_2m", "apparent_temperature", "relative_humidity_2m",
          "precipitation_probability", "precipitation", "snowfall",
          "weather_code", "wind_speed_10m", "wind_direction_10m", "wind_gusts_10m",
          "visibility", "temperature_850hPa", "wind_direction_850hPa"]
CURRENT = ["temperature_2m", "apparent_temperature", "relative_humidity_2m",
           "precipitation", "snowfall", "weather_code",
           "wind_speed_10m", "wind_gusts_10m"]
DAILY = ["temperature_2m_max", "temperature_2m_min", "temperature_2m_mean",
         "precipitation_probability_max", "precipitation_sum", "snowfall_sum",
         "wind_gusts_10m_max", "weather_code"]

AYLAR = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz",
         "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]

WMO = {
    0: "açık", 1: "çoğunlukla açık", 2: "parçalı bulutlu", 3: "kapalı",
    45: "sisli", 48: "kırağılı sis",
    51: "hafif çisenti", 53: "çisenti", 55: "yoğun çisenti",
    56: "dondurucu çisenti", 57: "yoğun dondurucu çisenti",
    61: "hafif yağmurlu", 63: "yağmurlu", 65: "kuvvetli yağmurlu",
    66: "dondurucu yağmur", 67: "kuvvetli dondurucu yağmur",
    71: "hafif kar yağışlı", 73: "kar yağışlı", 75: "yoğun kar yağışlı",
    77: "kar taneli",
    80: "hafif sağanak", 81: "sağanak", 82: "şiddetli sağanak",
    85: "hafif kar sağanağı", 86: "yoğun kar sağanağı",
    95: "gök gürültülü sağanak", 96: "dolu riskli fırtına",
    99: "şiddetli dolu riskli fırtına",
}


# ---------- Yardımcılar (Türkçe sayı formatı) ----------
def sayi(x, ondalik=0):
    if x is None:
        return "-"
    s = f"{x:.{ondalik}f}"
    if s.startswith("-") and float(s) == 0:
        s = s[1:]
    return s.replace(".", ",")


def derece(x):
    return f"{sayi(x)}°C"


def _temiz(lst):
    return [v for v in lst if v is not None]


def ortalama(lst):
    lst = _temiz(lst)
    return sum(lst) / len(lst) if lst else None


def enbuyuk(lst):
    lst = _temiz(lst)
    return max(lst) if lst else None


def enkucuk(lst):
    lst = _temiz(lst)
    return min(lst) if lst else None


def yon_ortalama(derecler):
    """Rüzgar yönlerinin vektörel ortalaması (derece)."""
    derecler = _temiz(derecler)
    if not derecler:
        return None
    x = sum(math.sin(math.radians(d)) for d in derecler)
    y = sum(math.cos(math.radians(d)) for d in derecler)
    return (math.degrees(math.atan2(x, y)) + 360) % 360


def yon_adi(d):
    """Ayrılma hâli eki ile: 'kuzeydoğudan'."""
    adlar = ["kuzeyden", "kuzeydoğudan", "doğudan", "güneydoğudan", "güneyden", "güneybatıdan",
             "batıdan", "kuzeybatıdan"]
    return adlar[int(((d + 22.5) % 360) // 45)]


def saat(t):
    return t[11:16]


def saat_den(hhmm):
    """'23:00' → "23:00'ten", '10:00' → "10:00'dan" (Türkçe ses uyumu)."""
    h = int(hhmm[:2])
    ek = {0: "dan", 1: "den", 2: "den", 3: "ten", 4: "ten", 5: "ten", 6: "dan",
          7: "den", 8: "den", 9: "dan"}
    if h % 10:
        e = ek[h % 10]
    else:
        e = {0: "dan", 10: "dan", 20: "den"}[h]
    return f"{hhmm}'{e}"


def tarih_metni(g):
    return f"{g.day} {AYLAR[g.month - 1]}"


def mevsim_normali(g):
    """MGM aylık ortalamalarını ay ortalarına yerleştirip günlük değere enterpole eder."""
    orta = date(g.year, g.month, 15)
    if g >= orta:
        a, b = g.month - 1, g.month % 12
        bas = orta
        son = date(g.year + (g.month == 12), b + 1, 15)
    else:
        a, b = (g.month - 2) % 12, g.month - 1
        bas = date(g.year - (g.month == 1), a + 1, 15)
        son = orta
    oran = (g - bas).days / (son - bas).days
    return NORMAL_ORT[a] + (NORMAL_ORT[b] - NORMAL_ORT[a]) * oran


# ---------- Veri ----------
def noktalar():
    return [(b, ad, lat, lon) for b, l in BOLGELER.items() for ad, lat, lon in l]


def veri_cek():
    if os.environ.get("MOCK_JSON"):
        with open(os.environ["MOCK_JSON"], encoding="utf-8") as f:
            return json.load(f)
    nk = noktalar()
    params = {
        "latitude": ",".join(str(n[2]) for n in nk),
        "longitude": ",".join(str(n[3]) for n in nk),
        "hourly": ",".join(HOURLY),
        "current": ",".join(CURRENT),
        "daily": ",".join(DAILY),
        "timezone": "Europe/Istanbul",
        "forecast_days": TAHMIN_GUN,
        "past_days": 1,
        "wind_speed_unit": "kmh",
    }
    url = "https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(params)
    son_hata = None
    for deneme in range(3):
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                data = json.load(r)
            return data if isinstance(data, list) else [data]
        except Exception as e:  # ağ hatasında tekrar dene
            son_hata = e
            time.sleep(5 * (deneme + 1))
    raise RuntimeError(f"Open-Meteo verisi alınamadı: {son_hata}")


def nokta_ozet(d):
    """Tek nokta: şimdiki durum + sonraki 12 saat + günlük seri."""
    cur = d["current"]
    h = d["hourly"]
    saat_str = cur["time"][:13] + ":00"
    try:
        i = h["time"].index(saat_str)
    except ValueError:
        i = 0
    sonraki = [{k: h.get(k, [None] * len(h["time"]))[j] for k in HOURLY} | {"time": h["time"][j]}
               for j in range(i + 1, min(i + 1 + UFUK_SAAT, len(h["time"])))]
    return {"simdi": cur, "sonraki": sonraki, "gunluk": d.get("daily", {})}


def birlestir(ozetler):
    """Noktaları bölge özetine indirger: sıcaklık/nem/rüzgar ortalama; yağış, hamle, görüş en kötü değer."""
    S = [o["simdi"] for o in ozetler]
    simdi = {
        "temperature_2m": ortalama([s["temperature_2m"] for s in S]),
        "apparent_temperature": ortalama([s["apparent_temperature"] for s in S]),
        "relative_humidity_2m": ortalama([s["relative_humidity_2m"] for s in S]),
        "precipitation": enbuyuk([s["precipitation"] for s in S]),
        "snowfall": enbuyuk([s.get("snowfall") for s in S]),
        "weather_code": enbuyuk([s["weather_code"] for s in S]),
        "wind_speed_10m": ortalama([s["wind_speed_10m"] for s in S]),
        "wind_gusts_10m": enbuyuk([s["wind_gusts_10m"] for s in S]),
    }
    n = min(len(o["sonraki"]) for o in ozetler)
    sonraki = []
    for j in range(n):
        s = [o["sonraki"][j] for o in ozetler]
        sonraki.append({
            "time": s[0]["time"],
            "temperature_2m": ortalama([x["temperature_2m"] for x in s]),
            "temp_min": enkucuk([x["temperature_2m"] for x in s]),
            "apparent_temperature": enkucuk([x["apparent_temperature"] for x in s]),
            "relative_humidity_2m": ortalama([x["relative_humidity_2m"] for x in s]),
            "precipitation_probability": enbuyuk([x["precipitation_probability"] for x in s]),
            "precipitation": enbuyuk([x["precipitation"] for x in s]),
            "snowfall": enbuyuk([x["snowfall"] for x in s]),
            "weather_code": enbuyuk([x["weather_code"] for x in s]),
            "wind_speed_10m": ortalama([x["wind_speed_10m"] for x in s]),
            "wind_direction_10m": yon_ortalama([x["wind_direction_10m"] for x in s]),
            "wind_gusts_10m": enbuyuk([x["wind_gusts_10m"] for x in s]),
            "visibility": enkucuk([x["visibility"] for x in s]),
            "wind_direction_850hPa": yon_ortalama([x["wind_direction_850hPa"] for x in s]),
        })
    gunluk = []
    gun_sayisi = min(len(o["gunluk"].get("time", [])) for o in ozetler)
    for g in range(gun_sayisi):
        G = [o["gunluk"] for o in ozetler]
        gunluk.append({
            "tarih": G[0]["time"][g],
            "ort": ortalama([x["temperature_2m_mean"][g] for x in G]),
            "min": enkucuk([x["temperature_2m_min"][g] for x in G]),
            "max": enbuyuk([x["temperature_2m_max"][g] for x in G]),
            "yagis_olas": enbuyuk([x["precipitation_probability_max"][g] for x in G]),
            "yagis_mm": enbuyuk([x["precipitation_sum"][g] for x in G]),
            "hamle": enbuyuk([x["wind_gusts_10m_max"][g] for x in G]),
            "kod": enbuyuk([x["weather_code"][g] for x in G]),
            "kar_cm": enbuyuk([(x.get("snowfall_sum") or [None] * (g + 1))[g] for x in G]),
        })
    return {"simdi": simdi, "sonraki": sonraki, "gunluk": gunluk}


# ---------- Yorum: genel durum (sinoptik) ----------
def hava_kutlesi(yon, soguk):
    """850 hPa rüzgar yönünden hava kütlesinin kaynağı (tahmini)."""
    if yon is None:
        return None
    if soguk:
        if 280 <= yon < 340:
            return "Balkanlar üzerinden gelen (kuzeybatılı)"
        if yon >= 340 or yon < 30:
            return "Karadeniz ve Rusya üzerinden gelen (kuzeyli)"
        if 30 <= yon < 80:
            return "Karadeniz üzerinden gelen (poyraz, kuzeydoğulu)"
        if 250 <= yon < 280:
            return "Ege ve Balkanlar üzerinden gelen (batılı)"
        return None
    if 200 <= yon < 250:
        return "Kuzey Afrika kökenli (lodos, güneybatılı)"
    if 150 <= yon < 200:
        return "Akdeniz ve Afrika kökenli (güneyli)"
    if 100 <= yon < 150:
        return "Anadolu iç kesimlerinden gelen (güneydoğulu)"
    return None


def genel_durum(genel, bugun):
    gunler = [g for g in genel["gunluk"] if g["tarih"] >= bugun.isoformat()]
    if not gunler:
        return None
    sapmalar = []
    for g in gunler:
        t = date.fromisoformat(g["tarih"])
        sapmalar.append((t, g["ort"], mevsim_normali(t), g["ort"] - mevsim_normali(t)))
    yon = yon_ortalama([x["wind_direction_850hPa"] for x in genel["sonraki"]])
    t0, ort0, nor0, s0 = sapmalar[0]

    def sure(isaret):
        n = 0
        for _, _, _, s in sapmalar:
            if s * isaret >= ESIK["anomali_suren"]:
                n += 1
            else:
                break
        return n

    if abs(s0) >= ESIK["anomali"]:
        soguk = s0 < 0
        n = sure(-1 if soguk else 1)
        kaynak = hava_kutlesi(yon, soguk)
        tur = "soğuk" if soguk else "sıcak"
        bas = f"{kaynak} {tur} hava etkili" if kaynak else f"{tur.capitalize()} bir hava etkili"
        metin = (f"{bas}: sıcaklıklar mevsim normallerinin ~{sayi(abs(s0))}°C "
                 f"{'altında' if soguk else 'üstünde'} (bugün ortalama {derece(ort0)}, normal {derece(nor0)}). ")
        if n >= len(sapmalar):
            metin += f"Bu durumun en az {n} gün sürmesi bekleniyor."
        elif n <= 1:
            metin += "Etkisinin yarından itibaren azalması bekleniyor."
        else:
            metin += (f"Bu durumun yaklaşık {n} gün, "
                      f"{tarih_metni(sapmalar[n - 1][0])} tarihine kadar sürmesi bekleniyor.")
        return metin

    # Bugün normal: önümüzdeki günlerde dalga var mı?
    for t, ort, nor, s in sapmalar[1:]:
        if abs(s) >= ESIK["anomali"]:
            tur = "soğuk" if s < 0 else "sıcak"
            return (f"Sıcaklıklar şu an mevsim normallerinde (bugün ortalama {derece(ort0)}, normal {derece(nor0)}). "
                    f"{tarih_metni(t)} itibarıyla {tur} hava dalgası bekleniyor "
                    f"(normalin ~{sayi(abs(s))}°C {'altı' if s < 0 else 'üstü'}).")
    return (f"Sıcaklıklar mevsim normalleri civarında (bugün ortalama {derece(ort0)}, normal {derece(nor0)}); "
            f"önümüzdeki {len(sapmalar)} günde belirgin bir soğuk veya sıcak hava dalgası beklenmiyor.")


# ---------- Yorum: 12 saatlik akış ve olaylar ----------
def kategori(x):
    k = x["weather_code"] or 0
    if k >= 95:
        return "gök gürültülü sağanak"
    if (x["snowfall"] or 0) > 0 or k in (71, 73, 75, 77, 85, 86):
        return "kar yağışlı"
    if (x["precipitation"] or 0) >= ESIK["yagis_mm"] or (x["precipitation_probability"] or 0) >= ESIK["yagis_olasilik"]:
        return "yağmurlu"
    if k in (45, 48):
        return "sisli"
    if k == 3:
        return "kapalı"
    return "açık / parçalı bulutlu"


def akis_metni(son):
    """Hava tipinin 12 saatteki değişimi: 'parçalı bulutlu → 18:00'den itibaren yağmurlu'."""
    if not son:
        return ""
    parcalar = []
    onceki = None
    for x in son:
        k = kategori(x)
        if k != onceki:
            parcalar.append((saat(x["time"]), k))
            onceki = k
    if len(parcalar) == 1:
        return f"gün boyu {parcalar[0][1]}" if len(son) >= 12 else parcalar[0][1]
    parcalar = parcalar[:4]
    metin = parcalar[0][1]
    for s, k in parcalar[1:]:
        metin += f" → {saat_den(s)} itibaren {k}"
    return metin


def araliklar(son, kosul):
    """Koşulun sağlandığı ardışık saat aralıkları: [(baş, bitiş, [saatler])]."""
    out, grup = [], []
    for x in son:
        if kosul(x):
            grup.append(x)
        elif grup:
            out.append(grup)
            grup = []
    if grup:
        out.append(grup)
    sonuc = []
    for g in out:
        bit = datetime.fromisoformat(g[-1]["time"]) + timedelta(hours=1)
        sonuc.append((saat(g[0]["time"]), f"{bit:%H:%M}", g))
    return sonuc


def olaylar(b):
    """12 saatlik pencerede dikkat gerektiren durumlar."""
    son, out = b["sonraki"], []
    if not son:
        return out

    for bas, bit, g in araliklar(son, lambda x: (x["precipitation"] or 0) >= ESIK["siddetli_mm"]
                                 or (x["weather_code"] or 0) in (65, 82, 95, 96, 99)):
        mm = enbuyuk([x["precipitation"] for x in g])
        out.append(f"{bas}–{bit} arası şiddetli yağış (saatte {sayi(mm, 1)} mm'ye kadar)")

    kar = araliklar(son, lambda x: (x["snowfall"] or 0) > 0)
    for bas, bit, g in kar:
        cm = sum((x["snowfall"] or 0) for x in g)
        out.append(f"{bas}–{bit} arası kar yağışı (~{sayi(cm, 1)} cm)")

    for bas, bit, g in araliklar(son, lambda x: (x["temp_min"] if x["temp_min"] is not None
                                                 else 99) <= ESIK["buzlanma"]):
        tmin = enkucuk([x["temp_min"] for x in g])
        out.append(f"{bas}–{bit} arası buzlanma ve don riski (en düşük {derece(tmin)})")

    for bas, bit, g in araliklar(son, lambda x: (x["wind_gusts_10m"] or 0) >= ESIK["hamle_kuvvetli"]):
        h = enbuyuk([x["wind_gusts_10m"] for x in g])
        yon = yon_adi(yon_ortalama([x["wind_direction_10m"] for x in g]) or 0)
        tur = "fırtına" if h >= ESIK["hamle_firtina"] else "kuvvetli rüzgar"
        out.append(f"{bas}–{bit} arası {yon} {tur} (hamle {sayi(h)} km/sa)")

    for bas, bit, g in araliklar(son, lambda x: (x["visibility"] if x["visibility"] is not None
                                                 else 99999) < ESIK["sis_gorus"]):
        v = enkucuk([x["visibility"] for x in g])
        out.append(f"{bas}–{bit} arası sis (görüş {sayi(v)} m'ye kadar)")
    return out


def bolge_satiri(ad, b):
    son = b["sonraki"]
    tmin = enkucuk([x["temperature_2m"] for x in son])
    tmax = enbuyuk([x["temperature_2m"] for x in son])
    olas = enbuyuk([x["precipitation_probability"] for x in son])
    mm = sum((x["precipitation"] or 0) for x in son)
    yagis = f"yağış olasılığı en fazla %{sayi(olas)}"
    if mm >= 0.5:
        yagis += f" (toplam ~{sayi(mm, 1)} mm)"
    return f"▸ {ad}: {sayi(tmin)} ile {derece(tmax)} arası, {akis_metni(son)}; {yagis}."


def uc_saat_metni(genel):
    ilk = genel["sonraki"][:3]
    if not ilk:
        return None
    sim = genel["simdi"]
    degisim = []
    k0 = kategori({**sim, "precipitation_probability": 0})
    k3 = {kategori(x) for x in ilk}
    if k3 - {k0}:
        degisim.append("hava tipi değişiyor")
    t3 = [x["temperature_2m"] for x in ilk]
    if sim["temperature_2m"] is not None and t3:
        if sim["temperature_2m"] - enkucuk(t3) >= ESIK["sicaklik_degisim"]:
            degisim.append(f"sıcaklık {derece(sim['temperature_2m'])} → {derece(enkucuk(t3))} düşüyor")
        elif enbuyuk(t3) - sim["temperature_2m"] >= ESIK["sicaklik_degisim"]:
            degisim.append(f"sıcaklık {derece(sim['temperature_2m'])} → {derece(enbuyuk(t3))} yükseliyor")
    if (enbuyuk([x["wind_gusts_10m"] for x in ilk]) or 0) >= ESIK["hamle_kuvvetli"]:
        degisim.append("rüzgar kuvvetleniyor")
    if not degisim:
        return "Önümüzdeki 3 saatte önemli bir değişiklik beklenmiyor."
    return "Önümüzdeki 3 saatte: " + ", ".join(degisim) + "."


def oneriler(bolge_ozetleri):
    S = [b["simdi"] for b in bolge_ozetleri]
    X = [x for b in bolge_ozetleri for x in b["sonraki"]]
    his = enkucuk([s["apparent_temperature"] for s in S] + [x["apparent_temperature"] for x in X])
    his_max = enbuyuk([s["apparent_temperature"] for s in S] + [x["apparent_temperature"] for x in X])
    yagis = any(kategori(x) in ("yağmurlu", "gök gürültülü sağanak") for x in X) \
        or any((s["precipitation"] or 0) > 0.1 for s in S)
    kar = any((x["snowfall"] or 0) > 0 for x in X)
    buz = any((x["temp_min"] if x["temp_min"] is not None else 99) <= ESIK["buzlanma"] for x in X)
    hamle = enbuyuk([x["wind_gusts_10m"] for x in X])
    gorus = enkucuk([x["visibility"] for x in X])

    o = []
    if kar or buz:
        o.append("kaygan zemine ve trafiğe dikkat et")
    if yagis:
        o.append("şemsiye al")
    if his is not None and his <= ESIK["cok_soguk"]:
        o.append("çok kalın giyin (bere, eldiven)")
    elif his is not None and his <= ESIK["kalin_giyin"]:
        o.append("kalın giyin")
    if hamle and hamle >= ESIK["hamle_kuvvetli"]:
        o.append("rüzgara karşı dikkatli ol, deniz ulaşımında aksama olabilir")
    if gorus is not None and gorus < ESIK["sis_gorus"]:
        o.append("sis nedeniyle trafikte dikkatli ol")
    if his_max is not None and his_max >= ESIK["sicak"]:
        o.append("bol su iç, öğle güneşinden kaçın")
    if not o:
        return None
    metin = ", ".join(o)
    return metin[0].upper() + metin[1:] + "."


def gun_metni(baslik, g):
    return (f"{baslik} ({tarih_metni(date.fromisoformat(g['tarih']))}): {WMO.get(g['kod'], '')}, "
            f"en düşük {derece(g['min'])}, en yüksek {derece(g['max'])}; "
            f"yağış olasılığı en fazla %{sayi(g['yagis_olas'])} (~{sayi(g['yagis_mm'], 1)} mm), "
            f"en kuvvetli hamle {sayi(g['hamle'])} km/sa.")


# ---------- Tarihsel karşılaştırma ----------
TARIHCE_DOSYA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tarihce.json")
PENCERELER = [50, 35, 20, 10, 5]   # yıl


def gun_bul(b, g):
    for x in b["gunluk"]:
        if x["tarih"] == g.isoformat():
            return x
    return None


def tarihce_yukle():
    try:
        with open(TARIHCE_DOSYA, encoding="utf-8") as f:
            v = json.load(f)["gunler"]
        return [(date.fromisoformat(t), v["tmax"][i], v["tmin"][i], v["yagis"][i], v["kar"][i])
                for i, t in enumerate(v["time"])]
    except (OSError, KeyError, ValueError):
        return None


def tarih_kisa(g):
    return f"{g.day:02d}.{g.month:02d}.{g.year}"


def rekor(tar, alan, deger, yon, referans, ay=None):
    """Değer, son W yılın (isteğe bağlı: aynı ayın) en uç değerini aşıyorsa en uzun W'yi döndürür."""
    idx = {"tmax": 1, "tmin": 2, "yagis": 3, "kar": 4}[alan]
    ilk = tar[0][0]
    for w in PENCERELER:
        bas = date(referans.year - w, referans.month, min(referans.day, 28))
        if bas < ilk:
            continue
        seri = [(r[0], r[idx]) for r in tar
                if r[0] >= bas and r[0] < referans and r[idx] is not None and (ay is None or r[0].month == ay)]
        if not seri:
            continue
        uc = min(seri, key=lambda x: x[1]) if yon == "min" else max(seri, key=lambda x: x[1])
        if (yon == "min" and deger < uc[1]) or (yon == "max" and deger > uc[1]):
            return w, uc
    return None


def rekor_metni(tar, etiket, alan, deger, yon, referans, birim, aciklama, ek=""):
    for ay in (None, referans.month):
        r = rekor(tar, alan, deger, yon, referans, ay)
        if r:
            w, (g, v) = r
            kapsam = "" if ay is None else f" {AYLAR[ay - 1]}"
            sifat = {"tmin": "en soğuk", "tmax": "en sıcak", "yagis": "en yağışlı", "kar": "en karlı"}[alan]
            if alan in ("yagis", "kar") and v <= 0:
                onceki = f"son {w} yılda bu dönemde kayıt yok"
            else:
                deger_txt = f"{sayi(v, 1)}°C" if birim == "°C" else f"{sayi(v, 1)} {birim}"
                onceki = f"önceki uç değer: {tarih_kisa(g)}, {deger_txt}"
            olabilir = "oldu" if etiket == "Dün" else "olabilir"
            return f"🏆 {etiket} {aciklama}{ek}: son {w} yılın {sifat}{kapsam} günü {olabilir} ({onceki})."
    return None


def tarihsel_kiyas(genel, simdi):
    tar = tarihce_yukle()
    if not tar:
        return None
    bugun = simdi.date()
    satirlar = []

    # 1) Aynı takvim dönemi (±7 gün) — son 50 tam yılın ortalaması
    yil_bas = bugun.year - 50
    pencere = []
    for r in tar:
        if yil_bas <= r[0].year < bugun.year:
            try:
                ayni = date(r[0].year, bugun.month, bugun.day)
            except ValueError:
                continue
            if abs((r[0] - ayni).days) <= 7:
                pencere.append(r)
    gb = gun_bul(genel, bugun)
    if pencere and gb:
        ort_min = ortalama([r[2] for r in pencere])
        ort_max = ortalama([r[1] for r in pencere])
        yil_say = len({r[0].year for r in pencere})
        fark = ((gb["min"] - ort_min) + (gb["max"] - ort_max)) / 2
        yorum = "normalin altında" if fark <= -2 else "normalin üstünde" if fark >= 2 else "normal civarında"
        satirlar.append(
            f"Tarihsel kıyas: Son {yil_say} yılda {tarih_metni(bugun)} civarı ortalama en düşük {derece(ort_min)}, "
            f"en yüksek {derece(ort_max)}. Bugün beklenen: {derece(gb['min'])} / {derece(gb['max'])} ({yorum}).")

    # 2) Rekor kontrolleri: dün (gerçekleşen, model), bugün ve yarın (tahmin)
    kontrol = [("Bugün", bugun, ""), ("Yarın", bugun + timedelta(days=1), "")]
    if simdi.hour < 9:   # dünün değerlendirmesi sadece sabah bildiriminde
        kontrol.insert(0, ("Dün", bugun - timedelta(days=1), " (model tahmini)"))
    for etiket, g, ek in kontrol:
        x = gun_bul(genel, g)
        if not x:
            continue
        adaylar = [
            ("tmin", x["min"], "min", "°C", f"en düşük sıcaklık {derece(x['min'])}"),
            ("tmax", x["max"], "max", "°C", f"en yüksek sıcaklık {derece(x['max'])}"),
        ]
        if (x.get("yagis_mm") or 0) >= 10:
            adaylar.append(("yagis", x["yagis_mm"], "max", "mm",
                            f"metrekareye ~{sayi(x['yagis_mm'])} kg yağış"))
        if (x.get("kar_cm") or 0) >= 1:
            adaylar.append(("kar", x["kar_cm"], "max", "cm", f"~{sayi(x['kar_cm'], 1)} cm kar"))
        for alan, deger, yon, birim, acik in adaylar:
            if deger is None:
                continue
            m = rekor_metni(tar, etiket, alan, deger, yon, g, birim, acik, ek)
            if m:
                satirlar.append(m)
    return "\n".join(satirlar) if satirlar else None


# ---------- Mesaj ----------
def mesaj_olustur(data, simdi=None):
    simdi = simdi or datetime.now(TZ)
    nk = noktalar()
    ozet_nokta = [nokta_ozet(d) for d in data]
    gruplar = {}
    for (bolge, _, _, _), oz in zip(nk, ozet_nokta):
        gruplar.setdefault(bolge, []).append(oz)
    genel = birlestir(ozet_nokta)
    yakalar = {ad: birlestir(lst) for ad, lst in gruplar.items()}

    parcalar = []
    bugun = simdi.date()
    gd = genel_durum(genel, bugun)
    if gd:
        parcalar.append(f"Genel durum: {gd}")

    s = genel["simdi"]
    parcalar.append(
        f"Şu an: {derece(s['temperature_2m'])} (hissedilen {derece(s['apparent_temperature'])}), "
        f"{WMO.get(s['weather_code'], 'bilinmiyor')}. Nem %{sayi(s['relative_humidity_2m'])}, "
        f"rüzgar {sayi(s['wind_speed_10m'])} km/sa (hamle {sayi(s['wind_gusts_10m'])}).")
    u3 = uc_saat_metni(genel)
    if u3:
        parcalar.append(u3)

    if genel["sonraki"]:
        bas = saat(genel["sonraki"][0]["time"])
        bit = f"{datetime.fromisoformat(genel['sonraki'][-1]['time']) + timedelta(hours=1):%H:%M}"
        satirlar = [f"Önümüzdeki {len(genel['sonraki'])} saat ({bas}–{bit}):"]
        g_satir = bolge_satiri("İstanbul geneli", genel)
        y_satir = [bolge_satiri(ad, b) for ad, b in yakalar.items()]
        govde = lambda x: x.split(":", 1)[1]
        if all(govde(y) == govde(g_satir) for y in y_satir):
            satirlar.append(g_satir.replace("İstanbul geneli:", "İstanbul geneli (iki yakada benzer):"))
        else:
            satirlar += [g_satir] + y_satir
        parcalar.append("\n".join(satirlar))

    # Olaylar: iki yakada ortaksa tek satır, değilse yaka adıyla
    yaka_olay = {ad: olaylar(b) for ad, b in yakalar.items()}
    ortak = set.intersection(*(set(v) for v in yaka_olay.values())) if yaka_olay else set()
    olay_satir = [f"⚠ Tüm İstanbul: {o}" for o in yaka_olay[next(iter(yaka_olay))] if o in ortak]
    for ad, lst in yaka_olay.items():
        olay_satir += [f"⚠ {ad}: {o}" for o in lst if o not in ortak]
    if olay_satir:
        parcalar.append("\n".join(olay_satir))

    g_bugun = gun_bul(genel, bugun)
    g_yarin = gun_bul(genel, bugun + timedelta(days=1))
    if simdi.hour < 9 and g_bugun:
        parcalar.append(gun_metni("Bugün", g_bugun))
    if simdi.hour >= 21 and g_yarin:
        parcalar.append(gun_metni("Yarın", g_yarin))

    tk = tarihsel_kiyas(genel, simdi)
    if tk:
        parcalar.append(tk)

    o = oneriler([genel] + list(yakalar.values()))
    if o:
        parcalar.append(f"Öneri: {o}")
    parcalar.append("Kaynak: Open-Meteo (CC BY 4.0), MGM normalleri (1950–2025), ERA5 arşivi. "
                    "Hava kütlesi yorumu ve tarihsel kıyaslar tahminidir; MGM istasyon rekorlarından farklı olabilir.")

    uyari_var = bool(olay_satir)
    baslik = f"İstanbul Hava – {simdi.day} {AYLAR[simdi.month - 1]} {simdi:%H:%M}"
    if uyari_var:
        baslik = "⚠ " + baslik
    etiketler = ["warning"] if uyari_var else ["cloud"]
    metin_tum = " ".join(olay_satir)
    if "kar" in metin_tum:
        etiketler.append("snowflake")
    if "yağış" in metin_tum or (o and "şemsiye" in o):
        etiketler.append("umbrella")
    if "rüzgar" in metin_tum or "fırtına" in metin_tum:
        etiketler.append("dash")
    if "sis" in metin_tum:
        etiketler.append("fog")
    if "buzlanma" in metin_tum:
        etiketler.append("ice_cube")
    if tk and "🏆" in tk:
        etiketler.append("trophy")
    oncelik = 4 if uyari_var else 3
    return baslik, "\n\n".join(parcalar), oncelik, etiketler


# ---------- Bildirim ----------
def gonder(baslik, mesaj, oncelik, etiketler):
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        raise RuntimeError("NTFY_TOPIC tanımlı değil (GitHub Secrets'a ekleyin).")
    server = os.environ.get("NTFY_SERVER", "https://ntfy.sh").rstrip("/") + "/"
    govde = json.dumps({"topic": topic, "title": baslik, "message": mesaj,
                        "priority": oncelik, "tags": etiketler}).encode("utf-8")
    req = urllib.request.Request(server, data=govde, method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        if r.status >= 300:
            raise RuntimeError(f"ntfy hata kodu: {r.status}")


def main():
    data = veri_cek()
    baslik, mesaj, oncelik, etiketler = mesaj_olustur(data)
    if os.environ.get("DRY_RUN") == "1":
        print(baslik)
        print(f"[öncelik {oncelik}, etiketler {etiketler}]")
        print(mesaj)
        return
    gonder(baslik, mesaj, oncelik, etiketler)
    print("Bildirim gönderildi:", baslik)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print("HATA:", e, file=sys.stderr)
        sys.exit(1)
