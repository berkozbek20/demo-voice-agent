"""İş kurallarının testleri. Bu testler LLM'siz çalışır: kuralların modelden
bağımsız olarak doğru uygulandığını kanıtlar."""

from datetime import date

import pytest

from ajan.araclar import araci_calistir
from magaza.kurallar import Magaza, Oturum, kvkk_maskele, tl
from magaza.veri import veritabani_olustur

BUGUN = date(2026, 12, 6)


@pytest.fixture
def magaza():
    return Magaza(veritabani_olustur(BUGUN), bugun=BUGUN)


def dogrulanmis(magaza, siparis="10234", son4="4567"):
    o = Oturum()
    assert magaza.kimlik_dogrula(o, siparis, son4)["dogrulandi"]
    return o


# --- Ürün ve taksit ---

def test_urun_arama_stok_ve_fiyat(magaza):
    r = magaza.urun_ara("Fender gitar")
    assert r["urunler"][0]["ad"].startswith("Fender")
    assert r["urunler"][0]["fiyat"] == "42.000 TL"
    assert magaza.urun_ara("dijital piyano")["urunler"][0]["stok_durumu"] == "stokta yok"


def test_urun_arama_turkce_buyuk_harf(magaza):
    assert magaza.urun_ara("UKULELE")["bulunan"] == 1
    assert magaza.urun_ara("AKORT CİHAZI")["bulunan"] >= 1


def test_olmayan_urun(magaza):
    assert magaza.urun_ara("keman")["bulunan"] == 0


def test_taksit_hesabi(magaza):
    s = {x["taksit_sayisi"]: x for x in magaza.taksit_secenekleri(42000)["secenekler"]}
    assert s[3]["aylik_tutar"] == "14.000 TL" and s[3]["vade_farki"] == "yok"
    assert s[6]["toplam"] == "44.100 TL"          # %5 vade farkı
    assert s[9]["toplam"] == "45.360 TL"          # %8 vade farkı


def test_kucuk_tutara_taksit_yok(magaza):
    assert magaza.taksit_secenekleri(650)["secenekler"] == []


def test_gecersiz_tutar(magaza):
    assert magaza.taksit_secenekleri("abc")["hata"] == "gecersiz_tutar"
    assert magaza.taksit_secenekleri(-5)["hata"] == "gecersiz_tutar"


# --- Kimlik doğrulama ---

def test_dogru_bilgiyle_dogrulama(magaza):
    o = Oturum()
    r = magaza.kimlik_dogrula(o, "10 234", "45-67")   # konuşmadan gelen boşluk/tire temizlenir
    assert r == {"dogrulandi": True, "musteri_adi": "Ayşe"}
    assert o.dogrulandi


def test_yanlis_bilgi_hangisinin_yanlis_oldugunu_soylemez(magaza):
    r = magaza.kimlik_dogrula(Oturum(), "10234", "0000")
    assert not r["dogrulandi"]
    assert "telefon" not in r["mesaj"].lower() and "sipariş" not in r["mesaj"].lower()


def test_uc_basarisiz_denemeden_sonra_kilit(magaza):
    o = Oturum()
    for _ in range(3):
        magaza.kimlik_dogrula(o, "10234", "0000")
    # Doğru bilgi verilse bile artık doğrulanmaz
    r = magaza.kimlik_dogrula(o, "10234", "4567")
    assert r["hata"] == "deneme_limiti" and not o.dogrulandi


def test_kimliksiz_bilgi_verilmez(magaza):
    o = Oturum()
    assert magaza.siparis_durumu(o, "10234")["hata"] == "kimlik_dogrulanmadi"
    assert magaza.taksit_borcu(o)["hata"] == "kimlik_dogrulanmadi"
    assert magaza.iade_talebi(o, "10234", "beğenmedim")["hata"] == "kimlik_dogrulanmadi"


def test_baskasinin_siparisi_gorulmez(magaza):
    o = dogrulanmis(magaza)                      # Ayşe
    assert magaza.siparis_durumu(o, "20411")["hata"] == "siparis_bulunamadi"   # Mehmet'in
    assert magaza.iade_talebi(o, "20411", "x")["hata"] == "siparis_bulunamadi"


# --- Sipariş ve taksit ---

def test_siparis_durumu(magaza):
    r = magaza.siparis_durumu(dogrulanmis(magaza), "10235")
    assert r["durum"] == "kargoya verildi, yolda"


def test_geciken_taksit_hatirlatmasi(magaza):
    o = dogrulanmis(magaza, "20411", "6543")     # Mehmet
    r = magaza.taksit_borcu(o)
    assert r["geciken_taksit_sayisi"] == 1
    assert r["geciken_taksitler"][0]["kac_gun_gecikti"] == 5
    assert "hatirlatma" in r


def test_gecikmesi_olmayan_musteri(magaza):
    r = magaza.taksit_borcu(dogrulanmis(magaza))  # Ayşe
    assert r["geciken_taksit_sayisi"] == 0 and r["odenmemis_taksit"] == 6
    assert "hatirlatma" not in r


# --- İade kuralı (14 gün) ---

def test_14_gun_icinde_iade_acilir(magaza):
    r = magaza.iade_talebi(dogrulanmis(magaza), "10234", "sesini beğenmedim")
    assert r["iade_acildi"] and r["iade_no"].startswith("IA") and r["kalan_gun"] == 9


def test_ayni_siparise_ikinci_iade_acilmaz(magaza):
    o = dogrulanmis(magaza)
    magaza.iade_talebi(o, "10234", "x")
    assert not magaza.iade_talebi(o, "10234", "x")["iade_acildi"]


def test_14_gunu_gecen_iade_reddedilir(magaza):
    r = magaza.iade_talebi(dogrulanmis(magaza, "20411", "6543"), "20411", "yer kaplıyor")
    assert not r["iade_acildi"] and "20 gün" in r["gerekce"]


def test_teslim_edilmemis_urun_iade_edilemez(magaza):
    r = magaza.iade_talebi(dogrulanmis(magaza), "10235", "vazgeçtim")
    assert not r["iade_acildi"]


# --- KVKK maskeleme ---

@pytest.mark.parametrize("girdi,beklenen", [
    ("Numaranız 05321234567 olarak kayıtlı", "Numaranız *******4567 olarak kayıtlı"),
    ("0532 123 45 67", "*******4567"),
    ("Kartım 4543 1234 5678 9012", "Kartım ************9012"),
    ("TC 12345678901", "TC *******8901"),
    ("Sipariş 10234, tutar 44.100 TL", "Sipariş 10234, tutar 44.100 TL"),  # bunlara dokunmaz
])
def test_kvkk_maskele(girdi, beklenen):
    assert kvkk_maskele(girdi) == beklenen


def test_tl_bicimi():
    assert tl(44100) == "44.100 TL" and tl(7350.5) == "7.350,50 TL" and tl(650) == "650 TL"


# --- Araç çalıştırıcı ---

def test_bilinmeyen_arac_cokertmez(magaza):
    assert araci_calistir(magaza, Oturum(), "para_transferi", {})["hata"] == "bilinmeyen_arac"


def test_insana_aktarma(magaza):
    o = Oturum()
    assert araci_calistir(magaza, o, "insana_aktar", {"sebep": "müşteri istedi"})["aktarildi"]
    assert o.aktarildi
