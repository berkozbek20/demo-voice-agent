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
from datetime import date

IADE_SURESI_GUN = 14
MAKS_DOGRULAMA_DENEMESI = 3
TAKSIT_MIN_TUTAR = 1000.0
# taksit sayısı -> toplam vade farkı oranı
VADE_FARKI = {1: 0.0, 3: 0.0, 6: 0.05, 9: 0.08}

AYLAR = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz",
         "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]
DURUM_METNI = {
    "hazirlaniyor": "hazırlanıyor",
    "kargoda": "kargoya verildi, yolda",
    "teslim_edildi": "teslim edildi",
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


def tr_kucuk(metin: str) -> str:
    """Türkçe'ye uygun küçük harf: 'İ' -> 'i', 'I' -> 'ı'."""
    return metin.replace("İ", "i").replace("I", "ı").lower()


def _rakamlar(deger) -> str:
    """Konuşmadan gelen '10 234' veya '10-234' gibi değerleri '10234' yapar."""
    return re.sub(r"\D", "", str(deger or ""))


# ---------- Oturum (bir çağrı = bir oturum) ----------

@dataclass
class Oturum:
    musteri_id: int | None = None
    musteri_adi: str | None = None
    basarisiz_deneme: int = 0
    aktarildi: bool = False
    aktarim_sebebi: str | None = None
    olaylar: list = field(default_factory=list)  # denetim kaydı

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
                }))
        sonuc = [u for _, u in sorted(puanli, key=lambda x: -x[0])]
        if not sonuc:
            return {"bulunan": 0, "mesaj": "Bu isimle ürün bulunamadı."}
        return {"bulunan": len(sonuc), "urunler": sonuc[:5]}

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
        secenekler = []
        for sayi, oran in VADE_FARKI.items():
            toplam = round(tutar * (1 + oran), 2)
            secenekler.append({
                "taksit_sayisi": sayi,
                "aylik_tutar": tl(toplam / sayi),
                "toplam": tl(toplam),
                "vade_farki": "yok" if oran == 0 else f"yüzde {round(oran * 100)}",
            })
        return {"tutar": tl(tutar), "secenekler": secenekler}

    # --- Kimlik doğrulama ---

    def kimlik_dogrula(self, oturum: Oturum, siparis_no: str, telefon_son4: str) -> dict:
        if oturum.basarisiz_deneme >= MAKS_DOGRULAMA_DENEMESI:
            return {"dogrulandi": False, "hata": "deneme_limiti",
                    "mesaj": "Deneme hakkı doldu. Müşteriyi insan temsilciye aktar."}
        siparis_no, son4 = _rakamlar(siparis_no), _rakamlar(telefon_son4)
        satir = self.db.execute(
            "SELECT m.id, m.ad, m.telefon FROM siparisler s "
            "JOIN musteriler m ON m.id = s.musteri_id WHERE s.siparis_no = ?",
            (siparis_no,)).fetchone()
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
                "mesaj": "Bilgiler eşleşmedi." + (" Deneme hakkı doldu, insan temsilciye aktar." if kalan == 0 else "")}

    # --- Kimlik gerektirenler ---

    def _musterinin_siparisi(self, oturum: Oturum, siparis_no: str):
        return self.db.execute(
            "SELECT s.*, u.ad AS urun_adi FROM siparisler s JOIN urunler u ON u.id = s.urun_id "
            "WHERE s.siparis_no = ? AND s.musteri_id = ?",
            (_rakamlar(siparis_no), oturum.musteri_id)).fetchone()

    def siparis_durumu(self, oturum: Oturum, siparis_no: str) -> dict:
        if not oturum.dogrulandi:
            return KIMLIK_GEREKLI
        s = self._musterinin_siparisi(oturum, siparis_no)
        if not s:
            # Başkasının siparişi de olsa "bulunamadı" deriz: varlığını bile sızdırmayız.
            return {"hata": "siparis_bulunamadi", "mesaj": "Bu numarayla size ait bir sipariş bulunamadı."}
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
            return {"hata": "siparis_bulunamadi", "mesaj": "Bu numarayla size ait bir sipariş bulunamadı."}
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
        return {"iade_acildi": True, "iade_no": iade_no, "kalan_gun": IADE_SURESI_GUN - gecen,
                "sonraki_adim": "Kargo firması 2 iş günü içinde ürünü adresten alacak. "
                                "Ücret iadesi ürün depoya ulaştıktan sonra 5 iş gününde yapılır."}

    # --- Aktarım ---

    def insana_aktar(self, oturum: Oturum, sebep: str) -> dict:
        oturum.aktarildi, oturum.aktarim_sebebi = True, (sebep or "belirtilmedi")[:200]
        oturum.olaylar.append("insana_aktarildi")
        return {"aktarildi": True, "tahmini_bekleme": "yaklaşık 2 dakika",
                "mesaj": "Müşteriye temsilciye aktarıldığını ve kısa bir bekleme olacağını söyle."}
