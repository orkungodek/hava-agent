#!/usr/bin/env python3
"""
hava-agent — İstanbul hava durumu bildirimi
Veri: Open-Meteo (ücretsiz, anahtarsız)  →  Bildirim: ntfy (ücretsiz)

Ortam değişkenleri:
  NTFY_TOPIC   : ntfy konu adı (zorunlu, GitHub Secrets'ta saklanır)
  NTFY_SERVER  : varsayılan https://ntfy.sh
  DRY_RUN=1    : bildirimi göndermez, mesajı ekrana yazar
  MOCK_JSON    : test için Open-Meteo yanıtı yerine dosyadan veri okur
"""
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Istanbul")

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

# Uyarı eşikleri
ESIK = {
    "yagis_olasilik": 50,   # %
    "yagis_mm": 0.3,        # saatlik mm
    "hamle_kuvvetli": 50,   # km/sa
    "hamle_firtina": 75,    # km/sa
    "sicaklik_degisim": 4,  # °C (3 saat içinde)
    "sis_gorus": 1000,      # metre
    "kalin_giyin": 5,       # hissedilen °C
    "cok_soguk": 0,         # hissedilen °C
    "sicak": 32,            # hissedilen °C
}

HOURLY = ["temperature_2m", "apparent_temperature", "relative_humidity_2m",
          "precipitation_probability", "precipitation", "snowfall",
          "weather_code", "wind_speed_10m", "wind_gusts_10m", "visibility"]
CURRENT = ["temperature_2m", "apparent_temperature", "relative_humidity_2m",
           "precipitation", "snowfall", "weather_code",
           "wind_speed_10m", "wind_gusts_10m"]
DAILY = ["temperature_2m_max", "temperature_2m_min",
         "precipitation_probability_max", "precipitation_sum",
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


# ---------- Biçimlendirme (Türkçe sayı formatı) ----------
def sayi(x, ondalik=0):
    if x is None:
        return "-"
    s = f"{x:.{ondalik}f}"
    if s.startswith("-") and float(s) == 0:
        s = s[1:]
    return s.replace(".", ",")


def derece(x):
    return f"{sayi(x)}°C"


def ortalama(lst):
    lst = [v for v in lst if v is not None]
    return sum(lst) / len(lst) if lst else None


def enbuyuk(lst):
    lst = [v for v in lst if v is not None]
    return max(lst) if lst else None


def enkucuk(lst):
    lst = [v for v in lst if v is not None]
    return min(lst) if lst else None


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
        "forecast_days": 2,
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
    """Tek nokta için: şimdiki durum + sonraki 3 saat + günlük."""
    cur = d["current"]
    h = d["hourly"]
    saat_str = cur["time"][:13] + ":00"
    try:
        i = h["time"].index(saat_str)
    except ValueError:
        i = 0
    sonraki = []
    for j in range(i + 1, min(i + 4, len(h["time"]))):
        sonraki.append({k: h[k][j] for k in HOURLY} | {"time": h["time"][j]})
    return {"simdi": cur, "sonraki": sonraki, "gunluk": d.get("daily", {})}


def birlestir(ozetler):
    """Birden çok noktayı tek bölge özetine indirger (temkinli: en kötü durum)."""
    simdi = {
        "temperature_2m": ortalama([o["simdi"]["temperature_2m"] for o in ozetler]),
        "apparent_temperature": ortalama([o["simdi"]["apparent_temperature"] for o in ozetler]),
        "relative_humidity_2m": ortalama([o["simdi"]["relative_humidity_2m"] for o in ozetler]),
        "precipitation": enbuyuk([o["simdi"]["precipitation"] for o in ozetler]),
        "snowfall": enbuyuk([o["simdi"].get("snowfall") for o in ozetler]),
        "weather_code": enbuyuk([o["simdi"]["weather_code"] for o in ozetler]),
        "wind_speed_10m": ortalama([o["simdi"]["wind_speed_10m"] for o in ozetler]),
        "wind_gusts_10m": enbuyuk([o["simdi"]["wind_gusts_10m"] for o in ozetler]),
    }
    n = min(len(o["sonraki"]) for o in ozetler)
    sonraki = []
    for j in range(n):
        s = [o["sonraki"][j] for o in ozetler]
        sonraki.append({
            "time": s[0]["time"],
            "temperature_2m": ortalama([x["temperature_2m"] for x in s]),
            "apparent_temperature": enkucuk([x["apparent_temperature"] for x in s]),
            "relative_humidity_2m": ortalama([x["relative_humidity_2m"] for x in s]),
            "precipitation_probability": enbuyuk([x["precipitation_probability"] for x in s]),
            "precipitation": enbuyuk([x["precipitation"] for x in s]),
            "snowfall": enbuyuk([x["snowfall"] for x in s]),
            "weather_code": enbuyuk([x["weather_code"] for x in s]),
            "wind_speed_10m": ortalama([x["wind_speed_10m"] for x in s]),
            "wind_gusts_10m": enbuyuk([x["wind_gusts_10m"] for x in s]),
            "visibility": enkucuk([x["visibility"] for x in s]),
        })
    gunluk = {}
    for gun in (0, 1):
        try:
            gunluk[gun] = {
                "min": enkucuk([o["gunluk"]["temperature_2m_min"][gun] for o in ozetler]),
                "max": enbuyuk([o["gunluk"]["temperature_2m_max"][gun] for o in ozetler]),
                "yagis_olas": enbuyuk([o["gunluk"]["precipitation_probability_max"][gun] for o in ozetler]),
                "yagis_mm": enbuyuk([o["gunluk"]["precipitation_sum"][gun] for o in ozetler]),
                "hamle": enbuyuk([o["gunluk"]["wind_gusts_10m_max"][gun] for o in ozetler]),
                "kod": enbuyuk([o["gunluk"]["weather_code"][gun] for o in ozetler]),
            }
        except (KeyError, IndexError, TypeError):
            pass
    return {"simdi": simdi, "sonraki": sonraki, "gunluk": gunluk}


# ---------- Yorum ----------
def saat(t):
    return t[11:16]


def uyarilar(b):
    """Bölge özeti için uyarı listesi ve etiket kümesi döndürür."""
    sim, son = b["simdi"], b["sonraki"]
    out, etiket = [], set()
    if not son:
        return out, etiket

    yagan_simdi = (sim["precipitation"] or 0) > 0.1
    yagisli = [x for x in son if (x["precipitation_probability"] or 0) >= ESIK["yagis_olasilik"]
               or (x["precipitation"] or 0) >= ESIK["yagis_mm"]]
    kar = any((x["snowfall"] or 0) > 0 for x in son) or (sim.get("snowfall") or 0) > 0
    firtina = any((x["weather_code"] or 0) >= 95 for x in son)
    tur = "gök gürültülü sağanak" if firtina else ("kar" if kar else "yağmur")

    if yagisli:
        olas = enbuyuk([x["precipitation_probability"] for x in son])
        if kar:
            miktar = f"~{sayi(sum((x['snowfall'] or 0) for x in son), 1)} cm kar"
        else:
            miktar = f"~{sayi(sum((x['precipitation'] or 0) for x in son), 1)} mm"
        if yagan_simdi:
            out.append(f"{tur.capitalize()} sürüyor; önümüzdeki 3 saatte toplam {miktar} "
                       f"(olasılık %{sayi(olas)}).")
        else:
            out.append(f"{saat(yagisli[0]['time'])} civarından itibaren {tur} bekleniyor "
                       f"(olasılık %{sayi(olas)}, {miktar}).")
        etiket.add("snowflake" if kar else "umbrella")
    elif yagan_simdi:
        out.append("Yağışın önümüzdeki saatte dinmesi bekleniyor.")

    hamle = enbuyuk([x["wind_gusts_10m"] for x in son])
    if hamle and hamle >= ESIK["hamle_firtina"]:
        out.append(f"Fırtına seviyesinde rüzgar: hamleler {sayi(hamle)} km/sa'e ulaşabilir.")
        etiket.add("dash")
    elif hamle and hamle >= ESIK["hamle_kuvvetli"]:
        out.append(f"Kuvvetli rüzgar: hamleler {sayi(hamle)} km/sa.")
        etiket.add("dash")

    t0 = sim["temperature_2m"]
    tmin = enkucuk([x["temperature_2m"] for x in son])
    tmax = enbuyuk([x["temperature_2m"] for x in son])
    if t0 is not None and tmin is not None and t0 - tmin >= ESIK["sicaklik_degisim"]:
        out.append(f"Sıcaklık belirgin düşüyor: {derece(t0)} → {derece(tmin)}.")
    elif t0 is not None and tmax is not None and tmax - t0 >= ESIK["sicaklik_degisim"]:
        out.append(f"Sıcaklık belirgin yükseliyor: {derece(t0)} → {derece(tmax)}.")
    if tmin is not None and tmin <= 0:
        out.append("Don ve buzlanma riski var.")

    gorus = enkucuk([x["visibility"] for x in son])
    if gorus is not None and gorus < ESIK["sis_gorus"]:
        out.append(f"Sis: görüş mesafesi {sayi(gorus)} m'ye kadar düşebilir.")
        etiket.add("fog")

    return out, etiket


def oneriler(bolge_ozetleri):
    hepsi_sim = [b["simdi"] for b in bolge_ozetleri]
    hepsi_son = [x for b in bolge_ozetleri for x in b["sonraki"]]
    his = enkucuk([s["apparent_temperature"] for s in hepsi_sim] +
                  [x["apparent_temperature"] for x in hepsi_son])
    his_max = enbuyuk([s["apparent_temperature"] for s in hepsi_sim] +
                      [x["apparent_temperature"] for x in hepsi_son])
    yagis = any((x["precipitation_probability"] or 0) >= ESIK["yagis_olasilik"]
                or (x["precipitation"] or 0) >= ESIK["yagis_mm"] for x in hepsi_son) \
        or any((s["precipitation"] or 0) > 0.1 for s in hepsi_sim)
    kar = any((x["snowfall"] or 0) > 0 for x in hepsi_son)
    hamle = enbuyuk([x["wind_gusts_10m"] for x in hepsi_son])
    gorus = enkucuk([x["visibility"] for x in hepsi_son])

    o = []
    if kar:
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


def bolge_metni(ad, b):
    s = b["simdi"]
    satirlar = [
        f"▸ {ad}: {derece(s['temperature_2m'])} (hissedilen {derece(s['apparent_temperature'])}), "
        f"{WMO.get(s['weather_code'], 'bilinmiyor')}. Nem %{sayi(s['relative_humidity_2m'])}, "
        f"rüzgar {sayi(s['wind_speed_10m'])} km/sa (hamle {sayi(s['wind_gusts_10m'])})."
    ]
    if b["sonraki"]:
        satirlar.append("  Sonraki 3 saat: " + " · ".join(
            f"{saat(x['time'])} {derece(x['temperature_2m'])} %{sayi(x['precipitation_probability'])}"
            for x in b["sonraki"]))
    u, etiket = uyarilar(b)
    if u:
        satirlar += [f"  ⚠ {x}" for x in u]
    else:
        satirlar.append("  Önümüzdeki 3 saatte önemli bir değişiklik beklenmiyor.")
    return "\n".join(satirlar), bool(u), etiket


def gun_metni(baslik, g):
    return (f"{baslik}: {WMO.get(g['kod'], '')}, en düşük {derece(g['min'])}, en yüksek {derece(g['max'])}; "
            f"yağış olasılığı en fazla %{sayi(g['yagis_olas'])} (~{sayi(g['yagis_mm'], 1)} mm), "
            f"en kuvvetli hamle {sayi(g['hamle'])} km/sa.")


def mesaj_olustur(data, simdi=None):
    simdi = simdi or datetime.now(TZ)
    nk = noktalar()
    ozet_nokta = [nokta_ozet(d) for d in data]
    gruplar = {}
    for (bolge, _, _, _), oz in zip(nk, ozet_nokta):
        gruplar.setdefault(bolge, []).append(oz)
    bolgeler = {"İstanbul Geneli": birlestir(ozet_nokta)}
    for bolge, lst in gruplar.items():
        bolgeler[bolge] = birlestir(lst)

    parcalar, uyari_var, etiketler = [], False, set()
    genel = bolgeler["İstanbul Geneli"]
    if simdi.hour < 9 and 0 in genel["gunluk"]:
        parcalar.append(gun_metni("Bugün", genel["gunluk"][0]))
    if simdi.hour >= 21 and 1 in genel["gunluk"]:
        parcalar.append(gun_metni("Yarın", genel["gunluk"][1]))

    for ad, b in bolgeler.items():
        metin, u, e = bolge_metni(ad, b)
        parcalar.append(metin)
        uyari_var |= u
        etiketler |= e

    o = oneriler(list(bolgeler.values()))
    if o:
        parcalar.append(f"Öneri: {o}")
    parcalar.append("Veri: Open-Meteo.com (CC BY 4.0)")

    baslik = f"İstanbul Hava – {simdi.day} {AYLAR[simdi.month - 1]} {simdi:%H:%M}"
    if uyari_var:
        baslik = "⚠ " + baslik
    etiket_list = (["warning"] if uyari_var else ["cloud"]) + sorted(etiketler)
    oncelik = 4 if uyari_var else 3
    return baslik, "\n\n".join(parcalar), oncelik, etiket_list


# ---------- Bildirim ----------
def gonder(baslik, mesaj, oncelik, etiketler):
    topic = os.environ.get("NTFY_TOPIC")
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
