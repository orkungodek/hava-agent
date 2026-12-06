#!/usr/bin/env python3
"""
tarihce.py — İstanbul için son 50 yılın günlük hava verisini repoda (tarihce.json) tutar.
Kaynak: Open-Meteo Historical Weather API (ERA5 yeniden analiz), ücretsiz, anahtarsız.

- Dosya yoksa: son 50 yılı 10'ar yıllık parçalar halinde indirir.
- Dosya varsa: sadece eksik günleri ekler (arşiv birkaç gün gecikmeli güncellenir).
- Aynı gün içinde ikinci kez çalışırsa hiçbir şey yapmaz.
"""
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Istanbul")
DOSYA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tarihce.json")
NOKTA = (41.04, 29.00)   # İstanbul merkez (Boğaz çevresi)
YIL = 50
ALANLAR = {"temperature_2m_max": "tmax", "temperature_2m_min": "tmin",
           "precipitation_sum": "yagis", "snowfall_sum": "kar"}


def indir(bas, bit):
    params = {
        "latitude": NOKTA[0], "longitude": NOKTA[1],
        "start_date": bas.isoformat(), "end_date": bit.isoformat(),
        "daily": ",".join(ALANLAR), "timezone": "Europe/Istanbul",
    }
    url = "https://archive-api.open-meteo.com/v1/archive?" + urllib.parse.urlencode(params)
    son_hata = None
    for deneme in range(4):
        try:
            with urllib.request.urlopen(url, timeout=90) as r:
                return json.load(r)["daily"]
        except Exception as e:
            son_hata = e
            time.sleep(10 * (deneme + 1))
    raise RuntimeError(f"Arşiv verisi alınamadı ({bas}–{bit}): {son_hata}")


def ekle(veri, gunluk):
    for i, t in enumerate(gunluk["time"]):
        if gunluk["temperature_2m_max"][i] is None:   # arşivde henüz olmayan gün
            continue
        veri["gunler"]["time"].append(t)
        for api_ad, kisa in ALANLAR.items():
            v = gunluk[api_ad][i]
            veri["gunler"][kisa].append(round(v, 1) if v is not None else None)


def main():
    bugun = datetime.now(TZ).date()
    if os.path.exists(DOSYA):
        with open(DOSYA, encoding="utf-8") as f:
            veri = json.load(f)
        if veri.get("kontrol") == bugun.isoformat():
            print("Tarihçe bugün zaten güncellendi.")
            return
        son = date.fromisoformat(veri["gunler"]["time"][-1])
        bas = son + timedelta(days=1)
    else:
        veri = {"kaynak": "Open-Meteo Historical Weather API (ERA5)",
                "nokta": list(NOKTA), "gunler": {"time": [], **{k: [] for k in ALANLAR.values()}}}
        bas = date(bugun.year - YIL, 1, 1)

    bit = bugun - timedelta(days=1)
    eklenen = 0
    while bas <= bit:
        parca_bit = min(bit, date(bas.year + 9, 12, 31))
        onceki = len(veri["gunler"]["time"])
        ekle(veri, indir(bas, parca_bit))
        eklenen += len(veri["gunler"]["time"]) - onceki
        bas = parca_bit + timedelta(days=1)
        time.sleep(2)

    veri["kontrol"] = bugun.isoformat()
    with open(DOSYA, "w", encoding="utf-8") as f:
        json.dump(veri, f, ensure_ascii=False, separators=(",", ":"))
    print(f"Tarihçe güncellendi: {eklenen} gün eklendi, son gün {veri['gunler']['time'][-1]}.")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print("HATA:", e, file=sys.stderr)
        sys.exit(1)
