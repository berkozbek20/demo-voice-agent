"""Mağazanın iş kuralları.

Önemli tasarım kararı: Bu kurallar dil modelinde (LLM) DEĞİL, burada kodla uygulanır.
Model "hangi aracı çağırayım" diye karar verir; "iade açılabilir mi", "bu kişi bu
siparişi görebilir mi" gibi kararları her zaman bu dosya verir. Model ikna edilse
bile kural çiğnenemez.
"""

import re
import secrets
import sqlite3
from dataclasses import dataclass, field
from datetime import date, timedelta

from magaza.veri import (ATOLYE_KAPALI_GUNLER, ATOLYE_SAATLERI, CAYMA_HAKKI_GUN, GARANTI_YIL,
                         GECIKME_BEDELI_AYLIK, GUVENCE_KAPSAM, GUVENCE_KAPSAM_DISI, GUVENCE_ORANLARI,
                         GUVENCE_SATIN_ALMA_GUN, HIZMETLER, KART_PROGRAMLARI, KREDI_TEKLIFLERI,
                         MAGAZA_BILGISI, TEDARIK_GUN, URUN_PROFILI)

IADE_SURESI_GUN = 14
MAKS_DOGRULAMA_DENEMESI = 3
TAKSIT_MIN_TUTAR = 1000.0
# taksit sayısı -> toplam vade farkı oranı
VADE_FARKI = {1: 0.0, 3: 0.0, 6: 0.05, 9: 0.08}

# Kredi hesabında vergiler için basit, açıkça YAKLAŞIK bir pay (demo). Gerçek oranlar mevzuata
# ve krediye göre değişir; burada yalnızca faizin üstüne konan kaba bir çarpan olarak kullanılır.
KREDI_VERGI_PAYI_YAKLASIK = 0.30
KREDI_UYARISI = ("Bu yaklaşık bir hesaptır. Kesin oran ve kredi onayı bankaya aittir; "
                 "başvuru bankanın kendi kanalından yapılır.")
GUNLER = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]

AYLAR = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz",
         "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]
DURUM_METNI = {
    "hazirlaniyor": "hazırlanıyor",
    "kargoda": "kargoya verildi, yolda",
    "teslim_edildi": "teslim edildi",
    "iptal_edildi": "iptal edildi",
}


# ---------- Biçimlendirme ve KVKK yardımcıları ----------

def tl(tutar: float) -> str:
    """44100.0 -> '44.100 TL', 7350.5 -> '7.350,50 TL'"""
    tam, kurus = divmod(round(tutar * 100), 100)
    metin = f"{tam:,}".replace(",", ".")
    return f"{metin},{kurus:02d} TL" if kurus else f"{metin} TL"


def tarih_metin(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d.day} {AYLAR[d.month - 1]} {d.year}"


def taksit_hesapla(tutar: float, sayi: int, oran: float, odeme_sayisi: int | None = None) -> dict:
    """Ortak taksit hesabı: mağaza tablosu ve kart kampanyaları aynı fonksiyonu kullanır.
    odeme_sayisi: ek taksit kampanyasında toplam aynı kalır, ödeme sayısı artar."""
    toplam = round(tutar * (1 + oran), 2)
    odeme = odeme_sayisi or sayi
    # taksit_sayisi = müşterinin ödeyeceği aylık taksit adedi (ek taksit dahil): model bunu okusun
    sonuc = {"taksit_sayisi": odeme, "aylik_tutar": tl(toplam / odeme), "toplam": tl(toplam),
             "vade_farki": "yok" if oran == 0 else f"yüzde {round(oran * 100)}"}
    if odeme != sayi:
        sonuc["kampanya_ile"] = f"{sayi} taksit ve {odeme - sayi} ek taksit"
    return sonuc


def taksit_ozeti(secenekler: list[dict]) -> str:
    """Sesli cevap için kısa özet: kaç taksite kadar vade farksız, sonrası hangi vade farkıyla.
    Aylık tutarlar özette yok; müşteri belli bir taksit sayısını sorarsa secenekler'den okunur."""
    taksitli = [x for x in secenekler if x["taksit_sayisi"] > 1]
    if not taksitli:
        return "sadece peşin"
    farksiz = [x for x in taksitli if x["vade_farki"] == "yok"]
    farkli = [x for x in taksitli if x["vade_farki"] != "yok"]
    parcalar = []
    if farksiz:
        parcalar.append(f"{farksiz[-1]['taksit_sayisi']} taksite kadar vade farksız")
    if farkli:
        parcalar.append(", ".join(f"{x['taksit_sayisi']} taksitte {x['vade_farki']}" for x in farkli) + " vade farkı")
    return "; ".join(parcalar)


_GENEL_KELIMELER = {"kart", "kartı", "kartla", "kartıyla", "kredi", "bank", "bankası", "banka", "finans", "katılım", "plus"}


def _kurum_eslesir(ifade: str, ad: str) -> bool:
    """'Liman Kart' -> Liman Kart (Pusula Kart değil): 'kart', 'bank' gibi genel kelimeler sayılmaz."""
    kelimeler = [w for w in re.split(r"\W+", tr_kucuk(ifade)) if len(w) > 2 and w not in _GENEL_KELIMELER]
    hedef = tr_kucuk(ad)
    return any(w in hedef or hedef.split()[0].startswith(w[:4]) for w in kelimeler)


def anuite(anapara: float, aylik_oran: float, vade: int) -> float:
    """Eşit taksitli kredi: aylık taksit = A * r / (1 - (1 + r)^-n)."""
    if aylik_oran == 0:
        return anapara / vade
    return anapara * aylik_oran / (1 - (1 + aylik_oran) ** -vade)


def tarih_coz(ifade: str, bugun: date) -> date | None:
    """'2026-12-10', 'yarın', 'cuma', '15 Aralık', '15.12' gibi ifadeleri tarihe çevirir."""
    t = tr_kucuk((ifade or "").strip())
    if not t:
        return None
    try:
        return date.fromisoformat(t)
    except ValueError:
        pass
    if "öbür" in t or "ertesi gün" in t:
        return bugun + timedelta(days=2)
    if "yarın" in t:
        return bugun + timedelta(days=1)
    if "bugün" in t:
        return bugun
    for i, gun in enumerate(GUNLER):
        if tr_kucuk(gun) in t:
            fark = (i - bugun.weekday()) % 7 or 7  # "cuma" = bir sonraki cuma
            return bugun + timedelta(days=fark)
    m = re.search(r"(\d{1,2})\s*[./ ]\s*(\d{1,2}|" + "|".join(tr_kucuk(a) for a in AYLAR) + ")", t)
    if m:
        gun = int(m.group(1))
        ay = int(m.group(2)) if m.group(2).isdigit() else [tr_kucuk(a) for a in AYLAR].index(m.group(2)) + 1
        for yil in (bugun.year, bugun.year + 1):
            try:
                d = date(yil, ay, gun)
            except ValueError:
                return None
            if d >= bugun:
                return d
    return None


def telefon_maskele(telefon: str) -> str:
    """'05321234567' -> 'sonu 4567 ile biten numara'"""
    return f"sonu {telefon[-4:]} ile biten numara"


# 10-11 haneli telefon ve 15-16 haneli kart numaralarını (boşluklu/tireli de) yakalar
_TELEFON = re.compile(r"(?<!\d)(?:\+?90[\s-]?)?0?5\d{2}[\s-]?\d{3}[\s-]?\d{2}[\s-]?\d{2}(?!\d)")
_KART = re.compile(r"(?<!\d)(?:\d[\s-]?){15,16}(?!\d)")
_TCKN = re.compile(r"(?<!\d)[1-9]\d{10}(?!\d)")


def kvkk_maskele(metin: str) -> str:
    """Son savunma hattı: ajanın cevabında ya da kayıtlarda açık telefon, kart veya
    TC kimlik numarası kalırsa son 4 hane hariç maskeler."""
    def maskele(m):
        rakamlar = re.sub(r"\D", "", m.group())
        return "*" * (len(rakamlar) - 4) + rakamlar[-4:]
    metin = _KART.sub(maskele, metin)
    metin = _TELEFON.sub(maskele, metin)
    return _TCKN.sub(maskele, metin)


# Konuşmada kart numarası: "kart" geçen cümlede 8+ rakam ya da 15-16 haneli dizi
_KART_SOZLU = re.compile(r"(?<!\d)(?:\d[\s-]?){7,18}\d(?!\d)")


def kart_numarasi_ayikla(metin: str) -> tuple[str, bool]:
    """Müşteri kart numarası söylemeye kalkarsa numarayı modele ve kayda gitmeden maskeler.
    (maskeli_metin, kart_bulundu) döner."""
    bulundu = bool(_KART.search(metin)) or ("kart" in tr_kucuk(metin) and bool(_KART_SOZLU.search(metin)))
    if not bulundu:
        return metin, False
    def maskele(m):
        rakamlar = re.sub(r"\D", "", m.group())
        return "*" * (len(rakamlar) - 4) + rakamlar[-4:]
    return _KART_SOZLU.sub(maskele, metin), True


def adres_maskele(adres: str) -> str:
    """'Moda Caddesi No 5 Daire 3, Kadıköy, İstanbul' -> '***, Kadıköy, İstanbul' (sadece ilçe/il)."""
    parcalar = [p.strip() for p in re.split(r"[,/]", adres or "") if p.strip()]
    if len(parcalar) < 3:  # virgülsüz söylenmişse son iki kelime ilçe ve il sayılır
        kelimeler = re.sub(r"[^\w\s]", " ", adres or "").split()
        parcalar = ["", *kelimeler[-2:]] if len(kelimeler) >= 2 else [""]
    return ", ".join(["***", *parcalar[-2:]])


def tr_kucuk(metin: str) -> str:
    """Türkçe'ye uygun küçük harf: 'İ' -> 'i', 'I' -> 'ı'."""
    return metin.replace("İ", "i").replace("I", "ı").lower()


_BIRLER = {"sıfır": 0, "bir": 1, "iki": 2, "üç": 3, "dört": 4, "beş": 5, "altı": 6, "yedi": 7,
           "sekiz": 8, "dokuz": 9}
_ONLAR = {"on": 10, "yirmi": 20, "otuz": 30, "kırk": 40, "elli": 50, "altmış": 60, "yetmiş": 70,
          "seksen": 80, "doksan": 90}
_SAYI_KELIME = {**_BIRLER, **_ONLAR, "yüz": 100, "bin": 1000}
_SAYI_DIZISI = re.compile(r"\b(?:(?:%s)\s+)+(?:%s)\b" % ("|".join(_SAYI_KELIME), "|".join(_SAYI_KELIME)),
                          re.IGNORECASE)


def _sayi_dizisini_coz(kelimeler: list[str]) -> str:
    """['dört','sıfır','bir','sıfır','üç'] -> '40103' (rakam rakam);
    ['kırk','bin','yüz','üç'] -> '40103' (bileşik okuyuş)."""
    if "sıfır" in kelimeler or not any(k in ("yüz", "bin") for k in kelimeler) and all(k in _BIRLER for k in kelimeler):
        return "".join(str(_SAYI_KELIME[k]) for k in kelimeler if k not in ("yüz", "bin"))
    toplam, simdiki = 0, 0
    for k in kelimeler:
        if k == "bin":
            toplam += (simdiki or 1) * 1000
            simdiki = 0
        elif k == "yüz":
            simdiki = (simdiki or 1) * 100 if simdiki < 100 else simdiki + 100
        else:
            simdiki += _SAYI_KELIME[k]
    return str(toplam + simdiki)


def sayilari_rakama(metin: str) -> str:
    """Konuşmada yazıyla gelen sayı dizilerini rakama çevirir: "dört sıfır bir sıfır üç" -> "40103",
    "kırk bin yüz üç" -> "40103". Tek kelimeye dokunmaz ("bir de", "iki yıllık" olduğu gibi kalır)."""
    def cevir(m):
        return _sayi_dizisini_coz(tr_kucuk(m.group(0)).split())
    return _SAYI_DIZISI.sub(cevir, metin or "")


def _rakamlar(deger) -> str:
    """Konuşmadan gelen '10 234', '10-234' ya da 'on bin iki yüz otuz dört' gibi değerleri '10234' yapar."""
    metin = str(deger or "")
    if not re.search(r"\d", metin):  # tamamen yazıyla söylenmişse tek kelimeyi de çevir ("dört")
        metin = " ".join(str(_SAYI_KELIME.get(k, k)) if len(metin.split()) == 1 else k for k in tr_kucuk(metin).split())
    return re.sub(r"\D", "", sayilari_rakama(metin))


# ---------- Oturum (bir çağrı = bir oturum) ----------

@dataclass
class Oturum:
    musteri_id: int | None = None
    musteri_adi: str | None = None
    basarisiz_deneme: int = 0
    aktarildi: bool = False
    aktarim_sebebi: str | None = None
    olaylar: list = field(default_factory=list)  # denetim kaydı
    # Geri alınamaz işlemlerde müşteriye özeti söylenmiş işlemler. Model özet vermeden onay=true
    # gönderirse kod bunu onay saymaz, önce özet döner.
    ozetlenen: set = field(default_factory=set)

    def onayli(self, anahtar, onay: bool) -> bool:
        if onay and anahtar in self.ozetlenen:
            return True
        self.ozetlenen.add(anahtar)
        return False

    @property
    def dogrulandi(self) -> bool:
        return self.musteri_id is not None


KIMLIK_GEREKLI = {
    "hata": "kimlik_dogrulanmadi",
    "mesaj": "Bu bilgi için önce kimlik doğrulaması gerekli. Müşteriden sipariş "
             "numarasını ve kayıtlı telefonunun son 4 hanesini iste.",
}


class Magaza:
    """Ajanın kullandığı mağaza servisi. Gerçek projede bu, müşterinin (banka,
    mağaza) API'sine istek atan ince bir katman olurdu."""

    def __init__(self, db: sqlite3.Connection, bugun: date | None = None):
        self.db = db
        self._bugun = bugun

    @property
    def bugun(self) -> date:
        return self._bugun or date.today()

    # --- Kimlik gerektirmeyenler ---

    def urun_ara(self, sorgu: str) -> dict:
        kelimeler = [k for k in re.split(r"\W+", tr_kucuk(sorgu or "")) if len(k) > 2]
        puanli = []
        for u in self.db.execute("SELECT * FROM urunler"):
            ad = tr_kucuk(f"{u['ad']} {u['kategori']}")
            puan = sum(k in ad for k in kelimeler)  # kaç kelime eşleşti: en iyi eşleşme başa
            if puan:
                puanli.append((puan, {
                    "ad": u["ad"],
                    "fiyat": tl(u["fiyat"]),
                    "stok_durumu": "stokta var" if u["stok"] > 0 else "stokta yok",
                    "stok_adedi": u["stok"],
                    **({"seviye": URUN_PROFILI[u["id"]][0], "aciklama": URUN_PROFILI[u["id"]][1]}
                       if u["id"] in URUN_PROFILI else {}),
                }))
        # Sadece en iyi eşleşenler döner: "Fender Stratocaster" sorusuna beş gitar okunmasın (token da azalır)
        en_iyi = max((p for p, _ in puanli), default=0)
        sonuc = [u for p, u in sorted(puanli, key=lambda x: -x[0]) if p == en_iyi]
        if not sonuc:
            return {"bulunan": 0, "mesaj": "Bu isimle ürün bulunamadı."}
        sonuc = sonuc[:5]
        if len(sonuc) == 1:
            # Tek ürün bulunduysa kart kampanyası özeti de gelsin: "stokta var mı, Liman Kart'la kaç taksit"
            # gibi iki soruyu küçük model tek araçla cevaplayabilsin, taksit uydurmasın.
            kart = self.kart_kampanyalari(sonuc[0]["ad"])
            if kart.get("kartlar"):
                sonuc[0]["kart_taksitleri"] = {k["kart"]: k["ozet"] + "; kampanya: " + k["kampanya"]
                                               for k in kart["kartlar"]}
        return {"bulunan": len(sonuc), "urunler": sonuc}

    def taksit_secenekleri(self, tutar: float) -> dict:
        try:
            tutar = float(tutar)
        except (TypeError, ValueError):
            return {"hata": "gecersiz_tutar"}
        if tutar <= 0:
            return {"hata": "gecersiz_tutar"}
        if tutar < TAKSIT_MIN_TUTAR:
            return {"tutar": tl(tutar), "secenekler": [],
                    "mesaj": f"{tl(TAKSIT_MIN_TUTAR)} altındaki alışverişlerde taksit yapılmıyor, sadece peşin."}
        secenekler = [taksit_hesapla(tutar, sayi, oran) for sayi, oran in VADE_FARKI.items()]
        return {"tutar": tl(tutar), "ozet": taksit_ozeti(secenekler), "secenekler": secenekler,
                "soyle": "Önce ozet'i söyle. Aylık tutarı sadece müşteri belirli bir taksit sayısını sorarsa söyle."}

    def _urun_bul(self, ad: str):
        """Konuşmadaki ürün adına en çok uyan ürün satırı (urun_ara ile aynı puanlama)."""
        kelimeler = [k for k in re.split(r"\W+", tr_kucuk(ad or "")) if len(k) > 2]
        en_iyi, en_iyi_puan = None, 0
        for u in self.db.execute("SELECT * FROM urunler"):
            puan = sum(k in tr_kucuk(f"{u['ad']} {u['kategori']}") for k in kelimeler)
            if puan > en_iyi_puan:
                en_iyi, en_iyi_puan = u, puan
        return en_iyi

    def kart_kampanyalari(self, urun_adi: str | None = None, tutar=None, kart: str | None = None) -> dict:
        """Hangi (hayalî) bankanın kartıyla kaç taksit, vade farkı ve kampanya var."""
        urun = None
        if urun_adi:
            urun = self._urun_bul(urun_adi)
            if not urun and tutar is None:
                return {"hata": "urun_bulunamadi", "mesaj": "Bu isimle ürün bulunamadı."}
        if urun is not None:
            tutar = urun["fiyat"]
        try:
            tutar = float(tutar)
        except (TypeError, ValueError):
            return {"hata": "gecersiz_tutar", "mesaj": "Ürün adı ya da tutar gerekli."}
        if tutar <= 0:
            return {"hata": "gecersiz_tutar"}
        programlar = KART_PROGRAMLARI
        if kart:
            programlar = [p for p in KART_PROGRAMLARI if _kurum_eslesir(kart, p["kart"] + " " + p["banka"])]
            if not programlar:
                return {"hata": "kart_bulunamadi", "anlasmali_kartlar": [p["kart"] for p in KART_PROGRAMLARI]}
        sonuc = {"tutar": tl(tutar), "kartlar": []}
        if urun is not None:
            sonuc["urun"] = urun["ad"]
        if tutar < TAKSIT_MIN_TUTAR:
            sonuc["mesaj"] = f"{tl(TAKSIT_MIN_TUTAR)} altındaki alışverişlerde taksit yapılmıyor, sadece peşin."
            return sonuc
        for p in programlar:
            kamp = p["kampanya"]
            gecerli = tutar >= kamp.get("min_tutar", 0)
            secenekler = []
            for sayi, oran in p["vade_farki"].items():
                if kamp["tur"] == "vade_farksiz" and gecerli and sayi <= kamp["taksit"]:
                    oran = 0.0
                ek = kamp["ek"] if kamp["tur"] == "ek_taksit" and gecerli and sayi > 1 else 0
                secenekler.append(taksit_hesapla(tutar, sayi, oran, sayi + ek if ek else None))
            satir = {"kart": p["kart"], "banka": p["banka"], "secenekler": secenekler,
                     "kampanya": kamp["aciklama"], "kampanya_gecerli": gecerli}
            if kamp["tur"] == "puan":
                satir["kazanilacak_puan"] = tl(min(tutar * kamp["oran"], kamp["ust_sinir"]))
            if kamp["tur"] == "ek_taksit" and gecerli:
                satir["not"] = f"Ek taksitle ödeme sayısı {kamp['ek']} artar, toplam tutar değişmez."
            satir["ozet"] = taksit_ozeti(secenekler)
            sonuc["kartlar"].append(satir)
        sonuc["soyle"] = ("Tabloyu ve aylık tutarları okuma; sorulan kartın ozet'ini ve kampanyasını söyle. "
                          "Aylık tutarı sadece müşteri belirli bir taksit sayısını sorarsa secenekler'den söyle.")
        return sonuc

    def kredi_hesapla(self, tutar, vade_ay, banka: str | None = None) -> dict:
        """Hayalî bankaların alışveriş kredisi tekliflerini hesaplar. Başvuru YAPMAZ."""
        try:
            tutar, vade = float(tutar), int(round(float(vade_ay)))
        except (TypeError, ValueError):
            return {"hata": "gecersiz_deger", "mesaj": "Tutar ve vade (ay) gerekli."}
        if tutar <= 0 or not 1 <= vade <= 60:
            return {"hata": "gecersiz_deger", "mesaj": "Tutar sıfırdan büyük, vade 1-60 ay olmalı."}
        teklifler = KREDI_TEKLIFLERI
        if banka:
            teklifler = [t for t in KREDI_TEKLIFLERI if _kurum_eslesir(banka, t["banka"])]
            if not teklifler:
                return {"hata": "banka_bulunamadi", "anlasmali_bankalar": [t["banka"] for t in KREDI_TEKLIFLERI]}
        uygun, uygun_degil = [], []
        for t in teklifler:
            (vmin, vmax), (tmin, tmax) = t["vade"], t["tutar"]
            if not (vmin <= vade <= vmax and tmin <= tutar <= tmax):
                uygun_degil.append({"banka": t["banka"],
                                    "sebep": f"vade {vmin} ile {vmax} ay, tutar {tl(tmin)} ile {tl(tmax)} arası"})
                continue
            oran = t["aylik_oran"] * (1 + KREDI_VERGI_PAYI_YAKLASIK)
            aylik = anuite(tutar, oran, vade)
            dosya = round(tutar * t["dosya_orani"] + t["dosya_sabit"], 2)
            toplam = aylik * vade
            uygun.append({
                "banka": t["banka"],
                ("aylik_kar_payi_orani" if t.get("kar_payi") else "aylik_faiz_orani"):
                    f"yüzde {t['aylik_oran'] * 100:.2f}".replace(".", ","),
                "aylik_taksit": tl(aylik), "toplam_geri_odeme": tl(toplam),
                "dosya_masrafi": tl(dosya) if dosya else "yok",
                "toplam_maliyet": tl(toplam - tutar + dosya), "_maliyet": toplam - tutar + dosya,
            })
        uygun.sort(key=lambda x: x["_maliyet"])
        for u in uygun:
            del u["_maliyet"]
        sonuc = {"tutar": tl(tutar), "vade_ay": vade, "teklifler": uygun if banka else uygun[:3],
                 "vergiler": "taksitlere yaklaşık olarak dahildir", "uyari": KREDI_UYARISI}
        if uygun:
            e = uygun[0]
            sonuc["soyle"] = (f"Sadece en uygun teklifi söyle: {e['banka']}, aylık {e['aylik_taksit']}, "
                              f"toplam geri ödeme {e['toplam_geri_odeme']}. Yaklaşık olduğunu ve onayın bankada olduğunu ekle.")
        if not uygun:
            sonuc["mesaj"] = "Bu tutar ve vade için uygun teklif yok."
            sonuc["uygun_olmayanlar"] = uygun_degil
        elif banka and uygun_degil:
            sonuc["uygun_olmayanlar"] = uygun_degil
        return sonuc

    def stok_bildirimi(self, oturum: "Oturum", urun: str, telefon_son4: str | None = None) -> dict:
        """Stokta olmayan ürün gelince haber verme kaydı. Telefonun tamamı asla saklanmaz."""
        u = self._urun_bul(urun)
        if not u:
            return {"hata": "urun_bulunamadi", "mesaj": "Bu isimle ürün bulunamadı."}
        if u["stok"] > 0:
            return {"kayit_acildi": False, "urun": u["ad"], "mesaj": "Ürün şu anda stokta, bildirime gerek yok.",
                    "stok_adedi": u["stok"]}
        if oturum.dogrulandi:
            tel = self.db.execute("SELECT telefon FROM musteriler WHERE id = ?", (oturum.musteri_id,)).fetchone()
            iletisim = telefon_maskele(tel["telefon"])
        else:
            son4 = _rakamlar(telefon_son4)
            if len(son4) != 4:
                return {"hata": "iletisim_gerekli",
                        "mesaj": "Kimlik doğrulanmadı. Aradığı numaranın son 4 hanesini iste; "
                                 "mağaza o numaradan dönecek."}
            iletisim = f"sonu {son4} ile biten numara"
        var = self.db.execute("SELECT bildirim_no FROM stok_bildirimleri WHERE urun_id = ? AND iletisim = ?",
                              (u["id"], iletisim)).fetchone()
        gelis = TEDARIK_GUN.get(u["id"])
        sonuc = {"urun": u["ad"], "iletisim": iletisim}
        if gelis:
            sonuc["tahmini_gelis"] = tarih_metin((self.bugun + timedelta(days=gelis)).isoformat())
        if var:
            return {**sonuc, "kayit_acildi": False, "bildirim_no": var["bildirim_no"],
                    "mesaj": "Bu ürün için zaten bildirim kaydınız var."}
        no = "SB" + "".join(secrets.choice("0123456789") for _ in range(5))
        self.db.execute("INSERT INTO stok_bildirimleri VALUES (?,?,?,?,?)",
                        (no, u["id"], oturum.musteri_id, iletisim, self.bugun.isoformat()))
        self.db.commit()
        oturum.olaylar.append("stok_bildirimi")
        return {**sonuc, "kayit_acildi": True, "bildirim_no": no,
                "mesaj": "Ürün gelince bu numaraya kısa mesajla haber verilecek."}

    # --- Kimlik doğrulama ---

    def kimlik_dogrula(self, oturum: Oturum, siparis_no: str, telefon_son4: str) -> dict:
        if oturum.basarisiz_deneme >= MAKS_DOGRULAMA_DENEMESI:
            return {"dogrulandi": False, "hata": "deneme_limiti",
                    "mesaj": "Deneme hakkı doldu. Müşteriyi insan temsilciye aktar."}
        siparis_no, son4 = _rakamlar(siparis_no), _rakamlar(telefon_son4)
        sorgu = ("SELECT m.id, m.ad, m.telefon FROM siparisler s "
                 "JOIN musteriler m ON m.id = s.musteri_id WHERE s.siparis_no = ?")
        satir = self.db.execute(sorgu, (siparis_no,)).fetchone()
        if satir and len(son4) == 4 and satir["telefon"].endswith(son4):
            oturum.musteri_id, oturum.musteri_adi = satir["id"], satir["ad"]
            oturum.basarisiz_deneme = 0
            oturum.olaylar.append("kimlik_dogrulandi")
            return {"dogrulandi": True, "musteri_adi": satir["ad"]}
        oturum.basarisiz_deneme += 1
        oturum.olaylar.append("kimlik_dogrulama_basarisiz")
        kalan = MAKS_DOGRULAMA_DENEMESI - oturum.basarisiz_deneme
        # Güvenlik: hangi bilginin yanlış olduğunu söylemeyiz.
        return {"dogrulandi": False, "kalan_deneme": kalan,
                "mesaj": "Bilgiler eşleşmedi." + (" Deneme hakkı doldu, insan temsilciye aktar." if kalan == 0 else
                         " Hangisinin yanlış olduğunu söyleme. İki bilgiyi de rakam rakam, tek tek tekrar "
                         "söylemesini kibarca iste; numara tahmin etme.")}

    # --- Kimlik gerektirenler ---

    def _musterinin_siparisi(self, oturum: Oturum, siparis_no: str):
        sorgu = ("SELECT s.*, u.ad AS urun_adi FROM siparisler s JOIN urunler u ON u.id = s.urun_id "
                 "WHERE s.siparis_no = ? AND s.musteri_id = ?")
        no = _rakamlar(siparis_no)
        satir = self.db.execute(sorgu, (no, oturum.musteri_id)).fetchone()
        return satir

    def siparis_durumu(self, oturum: Oturum, siparis_no: str) -> dict:
        if not oturum.dogrulandi:
            return KIMLIK_GEREKLI
        s = self._musterinin_siparisi(oturum, siparis_no)
        if not s:
            # Başkasının siparişi de olsa "bulunamadı" deriz: varlığını bile sızdırmayız.
            return {"hata": "siparis_bulunamadi", "mesaj": "Bu numarayla size ait bir sipariş bulunamadı. Numarayı rakam rakam tekrar söylemesini iste."}
        sonuc = {"siparis_no": s["siparis_no"], "urun": s["urun_adi"],
                 "durum": DURUM_METNI[s["durum"]], "tutar": tl(s["tutar"]),
                 "siparis_tarihi": tarih_metin(s["siparis_tarihi"])}
        if s["teslim_tarihi"]:
            sonuc["teslim_tarihi"] = tarih_metin(s["teslim_tarihi"])
        return sonuc

    def taksit_borcu(self, oturum: Oturum) -> dict:
        if not oturum.dogrulandi:
            return KIMLIK_GEREKLI
        satirlar = self.db.execute(
            "SELECT t.* FROM taksitler t JOIN siparisler s ON s.siparis_no = t.siparis_no "
            "WHERE s.musteri_id = ? AND t.odendi = 0 ORDER BY t.vade_tarihi",
            (oturum.musteri_id,)).fetchall()
        if not satirlar:
            return {"odenmemis_taksit": 0, "mesaj": "Ödenmemiş taksit yok."}
        geciken = [t for t in satirlar if date.fromisoformat(t["vade_tarihi"]) < self.bugun]
        siradaki = next((t for t in satirlar if date.fromisoformat(t["vade_tarihi"]) >= self.bugun), None)
        sonuc = {"odenmemis_taksit": len(satirlar),
                 "kalan_toplam_borc": tl(sum(t["tutar"] for t in satirlar)),
                 "geciken_taksit_sayisi": len(geciken)}
        if geciken:
            sonuc["geciken_taksitler"] = [{
                "siparis_no": t["siparis_no"], "taksit_no": t["taksit_no"], "tutar": tl(t["tutar"]),
                "vade_tarihi": tarih_metin(t["vade_tarihi"]),
                "kac_gun_gecikti": (self.bugun - date.fromisoformat(t["vade_tarihi"])).days,
            } for t in geciken]
            sonuc["hatirlatma"] = ("Müşteriye geciken taksidi nazikçe hatırlat ve web sitesinden "
                                   "ya da mağazadan ödeyebileceğini söyle.")
        if siradaki:
            sonuc["siradaki_taksit"] = {"tutar": tl(siradaki["tutar"]),
                                        "vade_tarihi": tarih_metin(siradaki["vade_tarihi"])}
        return sonuc

    def iade_talebi(self, oturum: Oturum, siparis_no: str, sebep: str) -> dict:
        if not oturum.dogrulandi:
            return KIMLIK_GEREKLI
        s = self._musterinin_siparisi(oturum, siparis_no)
        if not s:
            return {"hata": "siparis_bulunamadi", "mesaj": "Bu numarayla size ait bir sipariş bulunamadı. Numarayı rakam rakam tekrar söylemesini iste."}
        if s["durum"] != "teslim_edildi":
            return {"iade_acildi": False, "gerekce": "Ürün henüz teslim edilmediği için iade açılamaz. "
                    "Teslim aldıktan sonra 14 gün içinde iade edilebilir."}
        gecen = (self.bugun - date.fromisoformat(s["teslim_tarihi"])).days
        if gecen > IADE_SURESI_GUN:
            return {"iade_acildi": False,
                    "gerekce": f"Ürün {gecen} gün önce teslim edilmiş. İade süresi teslimden itibaren "
                               f"{IADE_SURESI_GUN} gün. Ürün arızalıysa garanti için temsilciye aktarılabilir."}
        var = self.db.execute("SELECT iade_no FROM iadeler WHERE siparis_no = ?", (s["siparis_no"],)).fetchone()
        if var:
            return {"iade_acildi": False, "gerekce": "Bu sipariş için zaten bir iade talebi var.",
                    "iade_no": var["iade_no"]}
        iade_no = "IA" + "".join(secrets.choice("0123456789") for _ in range(6))
        self.db.execute("INSERT INTO iadeler VALUES (?,?,?,?)",
                        (iade_no, s["siparis_no"], (sebep or "belirtilmedi")[:200], self.bugun.isoformat()))
        self.db.commit()
        oturum.olaylar.append("iade_acildi")
        return {"iade_acildi": True, "iade_no": iade_no,
                "sonraki_adim": "Kargo firması 2 iş günü içinde ürünü adresten alacak. "
                                "Ücret iadesi ürün depoya ulaştıktan sonra 5 iş gününde yapılır."}

    def _hizmet_bul(self, hizmet: str) -> str | None:
        t = tr_kucuk(hizmet or "")
        if t in HIZMETLER:
            return t
        puanli = [(sum(k in t for k in h["kelimeler"]), ad) for ad, h in HIZMETLER.items()]
        puan, ad = max(puanli)
        if not puan:  # enstrüman söylenmeden "bakım" denirse en yaygını: gitar bakımı
            return "gitar_bakimi" if ("bakım" in t or "bakim" in t) else None
        # "gitar teli" hem bakım hem tel içerir: tel değişimi daha özel
        return "tel_degisimi" if "tel" in t.split() or "teli" in t or "telleri" in t else ad

    def _bos_saatler(self, gun: date) -> list[str]:
        if gun.weekday() in ATOLYE_KAPALI_GUNLER:
            return []
        dolu = {r["saat"] for r in self.db.execute("SELECT saat FROM randevular WHERE tarih = ?", (gun.isoformat(),))}
        return [s for s in ATOLYE_SAATLERI if s not in dolu]

    def servis_randevusu(self, oturum: "Oturum", hizmet: str, tarih: str | None = None,
                         saat: str | None = None) -> dict:
        """Atölye randevusu: saat verilmezse boş saatleri listeler (kimlik gerekmez), verilirse
        çakışma kontrolüyle ayırır (kimlik gerekir)."""
        if saat and not oturum.dogrulandi:
            return KIMLIK_GEREKLI
        anahtar = self._hizmet_bul(hizmet)
        if not anahtar:
            return {"hata": "hizmet_bulunamadi",
                    "hizmetler": [h["ad"] for h in HIZMETLER.values()]}
        h = HIZMETLER[anahtar]
        bilgi = {"hizmet": h["ad"], "ucret": tl(h["ucret"]) + (f" ({h['not']})" if h.get("not") else "")}
        gun = tarih_coz(tarih, self.bugun) if tarih else None
        if tarih and not gun:
            return {**bilgi, "hata": "tarih_anlasilamadi", "mesaj": "Tarihi gün ve ay olarak tekrar sor."}
        if gun and gun <= self.bugun:
            return {**bilgi, "hata": "gecmis_tarih", "mesaj": "Randevu en erken yarın için alınabilir."}
        saat = (saat or "").strip().replace(".", ":")
        if re.fullmatch(r"\d{1,2}", saat):
            saat = f"{int(saat):02d}:00"
        elif re.fullmatch(r"\d:\d\d", saat):
            saat = "0" + saat
        if gun and saat:
            if gun.weekday() in ATOLYE_KAPALI_GUNLER:
                return {**bilgi, "rezerve": False, "mesaj": "Atölye pazar ve pazartesi kapalı."}
            if saat not in ATOLYE_SAATLERI:
                return {**bilgi, "rezerve": False, "mesaj": "Atölye saatleri dışında.",
                        "bos_saatler": self._bos_saatler(gun)}
            kod = "RV" + "".join(secrets.choice("0123456789") for _ in range(5))
            try:
                self.db.execute("INSERT INTO randevular VALUES (?,?,?,?,?)",
                                (kod, anahtar, gun.isoformat(), saat, oturum.musteri_id))
                self.db.commit()
            except sqlite3.IntegrityError:  # çakışma: o saat dolu
                return {**bilgi, "rezerve": False, "mesaj": "Bu saat dolu.",
                        "tarih": tarih_metin(gun.isoformat()), "bos_saatler": self._bos_saatler(gun)}
            oturum.olaylar.append("randevu_alindi")
            return {**bilgi, "rezerve": True, "randevu_kodu": kod, "tarih": tarih_metin(gun.isoformat()),
                    "gun": GUNLER[gun.weekday()], "saat": saat}
        # Saat yoksa: istenen gün ya da sonraki ilk açık günlerden boş saatler (rezervasyon yapılmaz)
        gunler = [gun] if gun else [self.bugun + timedelta(days=n) for n in range(1, 15)]
        secenek = []
        for g in gunler:
            bos = self._bos_saatler(g)
            if bos:
                secenek.append({"tarih": tarih_metin(g.isoformat()), "gun": GUNLER[g.weekday()],
                                "bos_saatler": bos[:4]})
            if len(secenek) == 2:
                break
        if not secenek:
            return {**bilgi, "mesaj": "Bu gün atölye kapalı ya da dolu.", "bos_gunler": []}
        return {**bilgi, "rezerve": False, "uygun_zamanlar": secenek,
                "mesaj": "Müşteriye bir gün ve saat seçtir, sonra aynı aracı tarih ve saatle çağır."}

    def kargo_takip(self, oturum: "Oturum", siparis_no: str) -> dict:
        if not oturum.dogrulandi:
            return KIMLIK_GEREKLI
        s = self._musterinin_siparisi(oturum, siparis_no)
        if not s:
            return {"hata": "siparis_bulunamadi", "mesaj": "Bu numarayla size ait bir sipariş bulunamadı. Numarayı rakam rakam tekrar söylemesini iste."}
        k = self.db.execute("SELECT * FROM kargolar WHERE siparis_no = ?", (s["siparis_no"],)).fetchone()
        sonuc = {"siparis_no": s["siparis_no"], "urun": s["urun_adi"], "durum": DURUM_METNI[s["durum"]]}
        if s["durum"] == "iptal_edildi":
            return {**sonuc, "kargoya_verildi": False}
        if not k:  # hazırlanıyor: henüz kargoya verilmedi
            hedef = date.fromisoformat(s["siparis_tarihi"]) + timedelta(days=2)
            return {**sonuc, "kargoya_verildi": False,
                    "tahmini_kargoya_verilis": tarih_metin(max(hedef, self.bugun).isoformat())}
        sonuc.update({"kargoya_verildi": True, "kargo_firmasi": k["firma"],
                      "takip_no": "*" * (len(k["takip_no"]) - 4) + k["takip_no"][-4:],
                      "son_hareket": k["son_hareket"], "son_hareket_tarihi": tarih_metin(k["son_hareket_tarihi"])})
        if s["durum"] == "teslim_edildi":
            sonuc["teslim_tarihi"] = tarih_metin(s["teslim_tarihi"])
        elif k["tahmini_teslim"]:
            sonuc["tahmini_teslim"] = tarih_metin(k["tahmini_teslim"])
        return sonuc

    # --- Çağrı merkezi akışları (iptal, iade durumu, ödeme, güvence, adres, şikayet, geri arama) ---

    def _kod(self, onek: str, hane: int = 6) -> str:
        return onek + "".join(secrets.choice("0123456789") for _ in range(hane))

    def _musteri(self, oturum: "Oturum"):
        return self.db.execute("SELECT * FROM musteriler WHERE id = ?", (oturum.musteri_id,)).fetchone()

    def siparis_iptal(self, oturum: "Oturum", siparis_no: str, onay: bool = False) -> dict:
        if not oturum.dogrulandi:
            return KIMLIK_GEREKLI
        s = self._musterinin_siparisi(oturum, siparis_no)
        if not s:
            return {"hata": "siparis_bulunamadi", "mesaj": "Bu numarayla size ait bir sipariş bulunamadı. Numarayı rakam rakam tekrar söylemesini iste."}
        if s["durum"] == "iptal_edildi":
            return {"iptal_edildi": False, "mesaj": "Bu sipariş zaten iptal edilmiş."}
        if s["durum"] == "kargoda":
            return {"iptal_edildi": False, "gerekce": "Sipariş kargoya verildiği için iptal edilemez. "
                    "Teslim aldıktan sonra 14 gün içinde iade edebilirsiniz."}
        if s["durum"] == "teslim_edildi":
            return {"iptal_edildi": False, "gerekce": "Sipariş teslim edilmiş; iptal yerine iade talebi açılabilir."}
        iade = ("Ödediğiniz tutar 3 iş günü içinde kartınıza iade edilir." if s["taksit_sayisi"] == 1 else
                "Ödenen taksitler kartınıza iade edilir, kalan taksitler iptal olur.")
        ozet = {"siparis_no": s["siparis_no"], "urun": s["urun_adi"], "tutar": tl(s["tutar"])}
        if not oturum.onayli(("iptal", s["siparis_no"]), onay):  # geri alınamaz adım: önce özet ve açık onay
            return {**ozet, "onay_gerekli": True, "para_iadesi": iade,
                    "mesaj": "Müşteriye özetle, 'onaylıyor musunuz' diye sor. Evet derse onay=true ile tekrar çağır."}
        self.db.execute("UPDATE siparisler SET durum = 'iptal_edildi' WHERE siparis_no = ?", (s["siparis_no"],))
        self.db.execute("DELETE FROM taksitler WHERE siparis_no = ? AND odendi = 0", (s["siparis_no"],))
        self.db.commit()
        oturum.olaylar.append("siparis_iptal")
        return {**ozet, "iptal_edildi": True, "para_iadesi": iade}

    def iade_durumu(self, oturum: "Oturum", iade_no: str | None = None) -> dict:
        if not oturum.dogrulandi:
            return KIMLIK_GEREKLI
        sorgu = ("SELECT i.*, s.taksit_sayisi, s.tutar, u.ad AS urun_adi FROM iadeler i "
                 "JOIN siparisler s ON s.siparis_no = i.siparis_no JOIN urunler u ON u.id = s.urun_id "
                 "WHERE s.musteri_id = ?")
        satirlar = self.db.execute(sorgu, (oturum.musteri_id,)).fetchall()
        if iade_no:
            hedef = re.sub(r"[^0-9A-Z]", "", str(iade_no).upper())
            satirlar = [r for r in satirlar if r["iade_no"] == hedef or r["iade_no"].endswith(_rakamlar(hedef)[-4:] or "x")]
        if not satirlar:
            return {"hata": "iade_bulunamadi", "mesaj": "Size ait bir iade kaydı bulunamadı."}
        r = satirlar[-1]
        gecen = (self.bugun - date.fromisoformat(r["tarih"])).days
        asama = ("kargo firması ürünü adresinizden alacak" if gecen <= 2 else
                 "ürün depoda, incelemede" if gecen <= 6 else "para iadesi yapıldı")
        para = date.fromisoformat(r["tarih"]) + timedelta(days=7)
        sonuc = {"iade_no": r["iade_no"], "urun": r["urun_adi"], "asama": asama, "tutar": tl(r["tutar"]),
                 "iade_yontemi": "Tutar ödeme yapılan karta iade edilir." if r["taksit_sayisi"] == 1 else
                                 "Ödenen taksitler karta iade edilir, kalan taksitler iptal olur.",
                 "not": "Bankaya göre karta yansıması 1 ile 3 iş günü sürebilir."}
        sonuc["para_iadesi_tarihi" if gecen <= 6 else "para_iadesi_yapildi"] = tarih_metin(para.isoformat())
        return sonuc

    def gecikmis_taksit_odeme(self, oturum: "Oturum", gonder: bool = False) -> dict:
        """Gecikmiş taksit + basit gecikme bedeli. Ödeme sesle ALINMAZ: kayıtlı telefona SMS ile
        güvenli ödeme bağlantısı gönderilir (simülasyon)."""
        if not oturum.dogrulandi:
            return KIMLIK_GEREKLI
        satirlar = self.db.execute(
            "SELECT t.* FROM taksitler t JOIN siparisler s ON s.siparis_no = t.siparis_no "
            "WHERE s.musteri_id = ? AND t.odendi = 0 AND t.vade_tarihi < ?",
            (oturum.musteri_id, self.bugun.isoformat())).fetchall()
        if not satirlar:
            return {"gecikmis_taksit": 0, "mesaj": "Gecikmiş taksidiniz yok."}
        anapara = sum(t["tutar"] for t in satirlar)
        bedel = sum(t["tutar"] * GECIKME_BEDELI_AYLIK * (self.bugun - date.fromisoformat(t["vade_tarihi"])).days / 30
                    for t in satirlar)
        toplam = round(anapara + bedel, 2)
        tel = telefon_maskele(self._musteri(oturum)["telefon"])
        sonuc = {"gecikmis_taksit": len(satirlar), "taksit_tutari": tl(anapara),
                 "gecikme_bedeli": tl(bedel), "odenecek_toplam": tl(toplam),
                 "guvenlik": "Kart bilgisi telefonda alınmaz; ödeme SMS ile gelen güvenli bağlantıdan yapılır."}
        if not oturum.onayli(("odeme", toplam), gonder):
            return {**sonuc, "onay_gerekli": True, "mesaj": f"Bağlantı henüz gönderilmedi. Müşteriye tutarı söyle ve {tel} numaraya ödeme bağlantısı gönderelim mi diye sor. Evet derse gonder=true ile tekrar çağır."}
        no = self._kod("OB")
        self.db.execute("INSERT INTO odeme_baglantilari VALUES (?,?,?,?)",
                        (no, oturum.musteri_id, toplam, self.bugun.isoformat()))
        self.db.commit()
        oturum.olaylar.append("odeme_baglantisi_gonderildi")
        return {**sonuc, "baglanti_gonderildi": True, "gonderilen": tel, "gecerlilik": "24 saat"}

    def uzatilmis_garanti(self, oturum: "Oturum", urun: str | None = None, siparis_no: str | None = None,
                          sure_yil: int | None = None, onay: bool = False) -> dict:
        """Hayalî 'Nota Güvence' uzatılmış garanti paketi: teklif herkese, poliçe doğrulanmış müşteriye."""
        satir = None
        if siparis_no:
            if not oturum.dogrulandi:
                return KIMLIK_GEREKLI
            satir = self._musterinin_siparisi(oturum, siparis_no)
            if not satir:
                return {"hata": "siparis_bulunamadi", "mesaj": "Bu numarayla size ait bir sipariş bulunamadı. Numarayı rakam rakam tekrar söylemesini iste."}
            u = self.db.execute("SELECT * FROM urunler WHERE id = ?", (satir["urun_id"],)).fetchone()
        else:
            u = self._urun_bul(urun or "")
            if not u:
                return {"hata": "urun_bulunamadi", "mesaj": "Ürün adı ya da sipariş numarası gerekli."}
        if u["kategori"] == "aksesuar":
            return {"urun": u["ad"], "uygun": False, "mesaj": "Aksesuarlar için güvence paketi yok."}
        paketler = [{"sure": f"{yil} yıl", "fiyat": tl(u["fiyat"] * oran)} for yil, oran in GUVENCE_ORANLARI.items()]
        teklif = {"paket": "Nota Güvence", "urun": u["ad"], "standart_garanti": f"{GARANTI_YIL} yıl",
                  "paketler": paketler, "kapsam": GUVENCE_KAPSAM, "kapsam_disi": GUVENCE_KAPSAM_DISI,
                  "cayma_hakki": f"{CAYMA_HAKKI_GUN} gün içinde ücretsiz vazgeçilebilir"}
        if satir is None or not sure_yil:
            return teklif
        try:
            yil = int(sure_yil)
        except (TypeError, ValueError):
            yil = 0
        if yil not in GUVENCE_ORANLARI:
            return {**teklif, "hata": "gecersiz_sure", "mesaj": "1, 2 ya da 3 yıl seçilebilir."}
        if satir["durum"] != "teslim_edildi":
            return {**teklif, "uygun": False, "mesaj": "Güvence ürün teslim edildikten sonra eklenir."}
        gecen = (self.bugun - date.fromisoformat(satir["teslim_tarihi"])).days
        if gecen > GUVENCE_SATIN_ALMA_GUN:
            return {**teklif, "uygun": False,
                    "mesaj": f"Güvence teslimden sonraki {GUVENCE_SATIN_ALMA_GUN} gün içinde alınabilir."}
        var = self.db.execute("SELECT police_no FROM policeler WHERE siparis_no = ?", (satir["siparis_no"],)).fetchone()
        if var:
            return {"uygun": False, "mesaj": "Bu ürün için zaten güvence var.", "police_no": var["police_no"]}
        prim = round(u["fiyat"] * GUVENCE_ORANLARI[yil], 2)
        teslim = date.fromisoformat(satir["teslim_tarihi"])
        bas = teslim.replace(year=teslim.year + GARANTI_YIL)
        bitis = bas.replace(year=bas.year + yil)
        ozet = {"urun": u["ad"], "sure": f"{yil} yıl", "fiyat": tl(prim),
                "kapsam_baslangici": tarih_metin(bas.isoformat()), "kapsam_bitisi": tarih_metin(bitis.isoformat())}
        if not oturum.onayli(("guvence", satir["siparis_no"], yil), onay):
            return {**ozet, "onay_gerekli": True, "kapsam": GUVENCE_KAPSAM, "kapsam_disi": GUVENCE_KAPSAM_DISI,
                    "mesaj": "Müşteriye özetle, 'onaylıyor musunuz' diye sor. Evet derse onay=true ile tekrar çağır."}
        no = self._kod("NG")
        self.db.execute("INSERT INTO policeler VALUES (?,?,?,?,?,?)",
                        (no, satir["siparis_no"], yil, prim, bas.isoformat(), bitis.isoformat()))
        self.db.commit()
        oturum.olaylar.append("guvence_eklendi")
        return {**ozet, "police_no": no, "odeme": "Ücret, siparişte kullanılan karttan tek çekimle alınır.",
                "cayma_hakki": f"{CAYMA_HAKKI_GUN} gün içinde ücretsiz vazgeçebilirsiniz."}

    def adres_guncelle(self, oturum: "Oturum", yeni_adres: str, onay: bool = False) -> dict:
        if not oturum.dogrulandi:
            return KIMLIK_GEREKLI
        adres = re.sub(r"\s+", " ", yeni_adres or "").strip()
        if len(adres) < 10:
            return {"hata": "adres_eksik", "mesaj": "Mahalle, cadde, numara, ilçe ve il ile tam adresi iste."}
        bekleyen = self.db.execute("SELECT siparis_no FROM siparisler WHERE musteri_id = ? AND durum = 'hazirlaniyor'",
                                   (oturum.musteri_id,)).fetchall()
        yolda = self.db.execute("SELECT siparis_no FROM siparisler WHERE musteri_id = ? AND durum = 'kargoda'",
                                (oturum.musteri_id,)).fetchall()
        sonuc = {"yeni_adres_ilce_il": adres_maskele(adres),
                 "etkilenen_siparisler": [r["siparis_no"] for r in bekleyen]}
        if yolda:
            sonuc["degismeyen"] = ("Kargodaki siparişin adresi değişmez: " + ", ".join(r["siparis_no"] for r in yolda)
                                   + ". Kargo firmasıyla teslimat günü ayarlanabilir.")
        if not oturum.onayli(("adres", tr_kucuk(adres)), onay):
            return {**sonuc, "onay_gerekli": True,
                    "mesaj": "Müşterinin söylediği adresi ona tekrar oku ve 'onaylıyor musunuz' diye sor. "
                             "Evet derse onay=true ile tekrar çağır."}
        self.db.execute("UPDATE musteriler SET adres = ? WHERE id = ?", (adres, oturum.musteri_id))
        self.db.commit()
        oturum.olaylar.append("adres_guncellendi")
        return {**sonuc, "guncellendi": True}

    def sikayet_kaydi(self, oturum: "Oturum", konu: str, aciklama: str = "") -> dict:
        konu = kvkk_maskele((konu or "genel").strip())[:100]
        aciklama = kvkk_maskele((aciklama or "").strip())[:500]
        no = self._kod("SK")
        self.db.execute("INSERT INTO sikayetler VALUES (?,?,?,?,?)",
                        (no, oturum.musteri_id, konu, aciklama or konu, self.bugun.isoformat()))
        self.db.commit()
        oturum.olaylar.append("sikayet_kaydi")
        onceki = oturum.olaylar.count("sikayet_kaydi")
        sonuc = {"kayit_no": no, "konu": konu, "donus": "48 saat içinde müşteri ilişkileri ekibi dönüş yapacak."}
        if not oturum.dogrulandi:
            sonuc["not"] = "Kimlik doğrulanmadığı için kayıt aradığınız numaraya bağlanır."
        if onceki >= 2:
            sonuc["oneri"] = "Aynı görüşmede ikinci şikayet: müşteriyi insan temsilciye aktarmayı öner."
        return sonuc

    def magaza_bilgisi(self, konu: str | None = None) -> dict:
        t = tr_kucuk(konu or "")
        alanlar = {
            "calisma_saatleri": ["saat", "açık", "kapalı", "kaçta", "mesai"],
            "subeler": ["adres", "şube", "nerede", "konum", "yer"],
            "otopark": ["otopark", "park", "araba"],
            "kargo": ["kargo", "teslimat", "gönderim"],
            "iade": ["iade", "değişim"],
            "iletisim": ["iletişim", "telefon", "destek", "canlı"],
        }
        bilgi = {**MAGAZA_BILGISI,
                 "kargo": "Yeni siparişler iki iş günü içinde Martı Kargo'ya verilir; teslimat genellikle "
                          "bir ile üç iş günü sürer. 1.000 TL üzeri kargo ücretsiz.",
                 "iade": "Teslimden itibaren 14 gün içinde iade edilebilir. Kargo ürünü adresten alır; "
                         "para iadesi ürün depoya ulaştıktan sonra 5 iş gününde yapılır."}
        secili = [a for a, kelimeler in alanlar.items() if any(k in t for k in kelimeler)]
        return {a: bilgi[a] for a in (secili or ["calisma_saatleri", "subeler"])}

    def geri_arama_talebi(self, oturum: "Oturum", zaman_araligi: str, telefon_son4: str | None = None) -> dict:
        zaman = (zaman_araligi or "").strip()[:80]
        saatler = [int(h) for h in re.findall(r"\b(\d{1,2})(?:[:.]\d{2})?\b", zaman)]
        if not zaman or any(h < 9 or h > 21 for h in saatler):
            return {"kayit_acildi": False, "mesaj": "Geri arama 09:00 ile 21:00 arasında yapılır; uygun bir aralık sor."}
        if oturum.dogrulandi:
            iletisim = telefon_maskele(self._musteri(oturum)["telefon"])
        else:
            son4 = _rakamlar(telefon_son4)
            if len(son4) != 4:
                return {"hata": "iletisim_gerekli", "mesaj": "Aradığı numaranın son 4 hanesini iste."}
            iletisim = f"sonu {son4} ile biten numara"
        no = self._kod("GA")
        self.db.execute("INSERT INTO geri_aramalar VALUES (?,?,?,?,?)",
                        (no, oturum.musteri_id, iletisim, zaman, self.bugun.isoformat()))
        self.db.commit()
        oturum.olaylar.append("geri_arama_talebi")
        return {"kayit_acildi": True, "kayit_no": no, "zaman": zaman, "aranacak": iletisim}

    # --- Aktarım ---

    def insana_aktar(self, oturum: Oturum, sebep: str) -> dict:
        oturum.aktarildi, oturum.aktarim_sebebi = True, (sebep or "belirtilmedi")[:200]
        oturum.olaylar.append("insana_aktarildi")
        return {"aktarildi": True, "tahmini_bekleme": "yaklaşık 2 dakika",
                "mesaj": "Müşteriye temsilciye aktarıldığını ve kısa bir bekleme olacağını söyle."}
