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
    assert r["iade_acildi"] and r["iade_no"].startswith("IA") and "kalan_gun" not in r  # model "9 günde gönderin" diye yanlış okuyordu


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


# --- Kart kampanyaları ve kredi (hayalî bankalar) ---

def test_kart_kampanyalari_ortak_hesapla_tutarli(magaza):
    """Kart tablosu mağazanın taksit hesabıyla aynı fonksiyonu kullanır."""
    kart = magaza.kart_kampanyalari(tutar=8000, kart="Pusula Kart")["kartlar"][0]
    magazanin = {s["taksit_sayisi"]: s for s in magaza.taksit_secenekleri(8000)["secenekler"]}
    for s in kart["secenekler"]:
        if s["taksit_sayisi"] in (1, 3) and "kampanya_ile" not in s:  # ikisinde de vade farkı yok
            assert s["aylik_tutar"] == magazanin[s["taksit_sayisi"]]["aylik_tutar"]


def test_liman_kart_ek_taksit_toplami_degistirmez(magaza):
    r = magaza.kart_kampanyalari("Fender gitar", kart="Liman Kart'la")
    assert [k["kart"] for k in r["kartlar"]] == ["Liman Kart"]  # "kart" kelimesi Pusula Kart'ı getirmez
    alti = next(s for s in r["kartlar"][0]["secenekler"] if s.get("kampanya_ile", "").startswith("6 taksit"))
    assert alti["taksit_sayisi"] == 9 and alti["toplam"] == "44.100 TL" and alti["aylik_tutar"] == "4.900 TL"


def test_cinar_plus_vade_farksiz_alti_taksit_sinirli(magaza):
    buyuk = magaza.kart_kampanyalari(tutar=12000, kart="Çınar")["kartlar"][0]
    kucuk = magaza.kart_kampanyalari(tutar=5000, kart="Çınar")["kartlar"][0]
    alti = lambda k: next(s for s in k["secenekler"] if s["taksit_sayisi"] == 6)
    assert alti(buyuk)["vade_farki"] == "yok" and buyuk["kampanya_gecerli"]
    assert alti(kucuk)["vade_farki"] == "yüzde 4" and not kucuk["kampanya_gecerli"]


def test_kart_kampanyasi_kucuk_tutar_ve_bilinmeyen_kart(magaza):
    assert magaza.kart_kampanyalari(tutar=500)["kartlar"] == []
    assert magaza.kart_kampanyalari(tutar=5000, kart="Olmayan Kart")["hata"] == "kart_bulunamadi"


def test_kredi_anuite_ve_siralama(magaza):
    from magaza.kurallar import anuite
    assert round(anuite(12000, 0.01, 12), 2) == 1066.19  # bilinen anüite değeri
    r = magaza.kredi_hesapla(40000, 12)
    assert len(r["teklifler"]) == 3 and "bankaya aittir" in r["uyari"]
    maliyet = [float(t["toplam_maliyet"].replace(" TL", "").replace(".", "").replace(",", ".")) for t in r["teklifler"]]
    assert maliyet == sorted(maliyet)


def test_kredi_vade_ve_tutar_sinirlari(magaza):
    r = magaza.kredi_hesapla(40000, 18, "Çınar Finans")  # Çınar en fazla 12 ay
    assert r["teklifler"] == [] and r["uygun_olmayanlar"][0]["banka"] == "Çınar Finans"
    assert magaza.kredi_hesapla(1000, 12)["teklifler"] == []  # her bankanın alt sınırının altında
    assert magaza.kredi_hesapla(0, 12)["hata"] == "gecersiz_deger"
    assert "aylik_kar_payi_orani" in magaza.kredi_hesapla(40000, 12, "Pusula")["teklifler"][0]


# --- Stok bildirimi ---

def test_stok_bildirimi_dogrulanmamis_sadece_maskeli(magaza):
    o = Oturum()
    assert magaza.stok_bildirimi(o, "Roland piyano")["hata"] == "iletisim_gerekli"
    r = magaza.stok_bildirimi(o, "Roland piyano", "4567")
    assert r["kayit_acildi"] and r["iletisim"] == "sonu 4567 ile biten numara"
    assert magaza.stok_bildirimi(o, "Roland piyano", "4567")["kayit_acildi"] is False  # mükerrer kayıt yok


def test_stok_bildirimi_dogrulanmis_musteriye_bagli(magaza):
    o = dogrulanmis(magaza)
    r = magaza.stok_bildirimi(o, "dijital piyano")
    satir = magaza.db.execute("SELECT * FROM stok_bildirimleri WHERE bildirim_no = ?", (r["bildirim_no"],)).fetchone()
    assert satir["musteri_id"] == o.musteri_id and "05321234567" not in satir["iletisim"]


def test_stokta_olan_urune_bildirim_acilmaz(magaza):
    assert magaza.stok_bildirimi(Oturum(), "Yamaha gitar", "4567")["kayit_acildi"] is False


# --- Servis randevusu ---

def test_randevu_bilgisi_serbest_ayirmak_kimlik_ister(magaza):
    r = magaza.servis_randevusu(Oturum(), "davul bakımı yapıyor musunuz")
    assert r["hizmet"] == "davul bakımı" and r["ucret"] == "700 TL" and r["uygun_zamanlar"]
    assert magaza.servis_randevusu(Oturum(), "gitar bakımı", "salı", "14:00")["hata"] == "kimlik_dogrulanmadi"


def test_randevu_bos_saatler_ve_rezervasyon(magaza):
    o = dogrulanmis(magaza)
    r = magaza.servis_randevusu(o, "gitarıma bakım yaptırmak istiyorum")
    assert r["hizmet"] == "gitar bakımı ve ayarı" and r["rezerve"] is False
    assert r["uygun_zamanlar"][0]["gun"] == "Salı" and "10:00" not in r["uygun_zamanlar"][0]["bos_saatler"]
    ok = magaza.servis_randevusu(o, "gitar bakımı", "salı", "14")
    assert ok["rezerve"] and ok["randevu_kodu"].startswith("RV") and ok["saat"] == "14:00"
    cakisma = magaza.servis_randevusu(dogrulanmis(magaza, "20411", "6543"), "tel değişimi", "2026-12-08", "14:00")
    assert cakisma["rezerve"] is False and "14:00" not in cakisma["bos_saatler"]


def test_randevu_kapali_gun_ve_gecmis_tarih(magaza):
    o = dogrulanmis(magaza)
    assert magaza.servis_randevusu(o, "piyano akordu", "pazartesi", "14:00")["rezerve"] is False
    assert magaza.servis_randevusu(o, "piyano akordu", "bugün", "14:00")["hata"] == "gecmis_tarih"
    assert magaza.servis_randevusu(o, "gitar teli değişimi")["hizmet"] == "tel değişimi"


def test_tarih_coz():
    from magaza.kurallar import tarih_coz
    assert tarih_coz("yarın", BUGUN) == date(2026, 12, 7)
    assert tarih_coz("cuma", BUGUN) == date(2026, 12, 11)
    assert tarih_coz("15 Aralık", BUGUN) == date(2026, 12, 15)
    assert tarih_coz("3 Ocak", BUGUN) == date(2027, 1, 3)
    assert tarih_coz("anlamsız", BUGUN) is None


# --- Kargo takip ---

def test_kargo_takip_maskeli_ve_siparisle_tutarli(magaza):
    o = dogrulanmis(magaza)
    r = magaza.kargo_takip(o, "10235")
    assert r["durum"] == magaza.siparis_durumu(o, "10235")["durum"]
    assert r["takip_no"].endswith("8123") and r["takip_no"].startswith("****") and "tahmini_teslim" in r
    assert magaza.kargo_takip(o, "10234")["teslim_tarihi"] == magaza.siparis_durumu(o, "10234")["teslim_tarihi"]


def test_kargo_takip_baskasinin_siparisi_ve_hazirlanan(magaza):
    o = dogrulanmis(magaza)
    assert magaza.kargo_takip(o, "30587")["hata"] == "siparis_bulunamadi"  # Zeynep'in siparişi
    z = dogrulanmis(magaza, "30587", "2233")
    assert magaza.kargo_takip(z, "30587")["kargoya_verildi"] is False
    assert magaza.kargo_takip(Oturum(), "10235")["hata"] == "kimlik_dogrulanmadi"


def test_yeni_araclar_calistiricidan_cagrilir(magaza):
    o = Oturum()
    assert "teklifler" in araci_calistir(magaza, o, "kredi_hesapla", {"tutar": 40000, "vade_ay": 12})
    assert "kartlar" in araci_calistir(magaza, o, "kart_kampanyalari", {"urun_adi": "Fender"})
    assert araci_calistir(magaza, o, "kargo_takip", {"siparis_no": "10235"})["hata"] == "kimlik_dogrulanmadi"


# --- Çağrı merkezi akışları ---

def test_siparis_iptal_onay_ister_sonra_iptal_eder(magaza):
    z = dogrulanmis(magaza, "30587", "2233")
    ozet = magaza.siparis_iptal(z, "30587")
    assert ozet["onay_gerekli"] and magaza.siparis_durumu(z, "30587")["durum"] == "hazırlanıyor"
    r = magaza.siparis_iptal(z, "30587", onay=True)
    assert r["iptal_edildi"] and magaza.siparis_durumu(z, "30587")["durum"] == "iptal edildi"
    assert magaza.siparis_iptal(z, "30587", onay=True)["iptal_edildi"] is False  # ikinci kez olmaz


def test_kargodaki_ve_teslim_edilen_siparis_iptal_edilmez(magaza):
    o = dogrulanmis(magaza)
    assert "iade" in magaza.siparis_iptal(o, "10235", onay=True)["gerekce"]
    assert "iade" in magaza.siparis_iptal(o, "10234", onay=True)["gerekce"]
    assert magaza.siparis_iptal(Oturum(), "30587", onay=True)["hata"] == "kimlik_dogrulanmadi"


def test_iade_durumu_asamalari(magaza):
    m = dogrulanmis(magaza, "20411", "6543")
    r = magaza.iade_durumu(m)
    assert r["iade_no"] == "IA204120" and r["asama"] == "ürün depoda, incelemede" and "para_iadesi_tarihi" in r
    a = dogrulanmis(magaza)
    assert magaza.iade_durumu(a)["hata"] == "iade_bulunamadi"  # Mehmet'in iadesini Ayşe göremez
    acilan = magaza.iade_talebi(a, "10234", "beğenmedim")
    assert magaza.iade_durumu(a, acilan["iade_no"])["asama"].startswith("kargo firması")


def test_gecikmis_taksit_odeme_bedel_ve_sms(magaza):
    m = dogrulanmis(magaza, "20411", "6543")
    r = magaza.gecikmis_taksit_odeme(m)
    assert r["gecikmis_taksit"] == 1 and r["taksit_tutari"] == "3.780 TL"
    assert r["gecikme_bedeli"] == "18,90 TL"  # 3.780 x yüzde 3 x 5/30 gün
    assert "baglanti_gonderildi" not in r and "Kart bilgisi telefonda alınmaz" in r["guvenlik"]
    g = magaza.gecikmis_taksit_odeme(m, gonder=True)
    assert g["baglanti_gonderildi"] and g["gonderilen"] == "sonu 6543 ile biten numara"
    assert magaza.gecikmis_taksit_odeme(dogrulanmis(magaza))["gecikmis_taksit"] == 0


def test_uzatilmis_garanti_teklif_ve_police(magaza):
    teklif = magaza.uzatilmis_garanti(Oturum(), urun="Roland piyano")
    assert [p["fiyat"] for p in teklif["paketler"]] == ["1.890 TL", "3.150 TL", "4.095 TL"]
    assert "14 gün" in teklif["cayma_hakki"]
    m = dogrulanmis(magaza, "20411", "6543")
    ozet = magaza.uzatilmis_garanti(m, siparis_no="20411", sure_yil=2)
    assert ozet["onay_gerekli"] and ozet["fiyat"] == "3.150 TL"
    p = magaza.uzatilmis_garanti(m, siparis_no="20411", sure_yil=2, onay=True)
    assert p["police_no"].startswith("NG")
    assert magaza.uzatilmis_garanti(m, siparis_no="20411", sure_yil=1, onay=True)["uygun"] is False  # mükerrer
    assert magaza.uzatilmis_garanti(Oturum(), urun="akort cihazı")["uygun"] is False  # aksesuar


def test_adres_guncelle_maskeli_ve_onayli(magaza):
    from magaza.kurallar import adres_maskele
    z = dogrulanmis(magaza, "30587", "2233")
    adres = "Alsancak Mahallesi Kıbrıs Şehitleri Caddesi No 40 Daire 5, Konak, İzmir"
    ozet = magaza.adres_guncelle(z, adres)
    assert ozet["onay_gerekli"] and ozet["yeni_adres_ilce_il"] == "***, Konak, İzmir"
    assert ozet["etkilenen_siparisler"] == ["30587"] and "Kıbrıs" not in str(ozet)
    assert magaza.adres_guncelle(z, adres, onay=True)["guncellendi"]
    assert adres_maskele("Bağdat Caddesi No 5 Maltepe İstanbul") == "***, Maltepe, İstanbul"
    a = dogrulanmis(magaza)
    r = magaza.adres_guncelle(a, adres)
    assert "10235" in r["degismeyen"]  # kargodaki değişmez
    assert r["etkilenen_siparisler"] == ["10236"]  # hazırlanan klavye yeni adrese gider


def test_demo_senaryolari_verisi(magaza):
    """DEMO_SENARYOLARI.md'deki beş videonun dayandığı kayıtlar."""
    a = dogrulanmis(magaza)
    assert magaza.kargo_takip(a, "10235")["kargo_firmasi"] == "Martı Kargo"
    assert magaza.iade_talebi(a, "10234", "beğenmedim")["iade_acildi"]
    m = dogrulanmis(magaza, "20411", "6543")
    assert magaza.gecikmis_taksit_odeme(m)["gecikmis_taksit"] == 1
    assert not magaza.iade_talebi(m, "20411", "vazgeçtim")["iade_acildi"]
    assert magaza.uzatilmis_garanti(m, siparis_no="20411", sure_yil=2)["onay_gerekli"]
    assert magaza.urun_ara("Fender")["urunler"][0]["stok_adedi"] > 0


def test_sikayet_kaydi_maskeli_ve_tekrarda_aktarim_onerir(magaza):
    o = Oturum()
    r = magaza.sikayet_kaydi(o, "kargo gecikti", "numaram 0532 123 45 67, kimse aramadı")
    satir = magaza.db.execute("SELECT aciklama FROM sikayetler WHERE kayit_no = ?", (r["kayit_no"],)).fetchone()
    assert "0532 123" not in satir["aciklama"] and "48 saat" in r["donus"] and "oneri" not in r
    assert "insan" in magaza.sikayet_kaydi(o, "yine aynı sorun")["oneri"]


def test_magaza_bilgisi_konuya_gore(magaza):
    assert set(magaza.magaza_bilgisi("otopark var mı")) == {"otopark"}
    assert "calisma_saatleri" in magaza.magaza_bilgisi("kaçta açıksınız")
    assert "14 gün" in magaza.magaza_bilgisi("iade politikası")["iade"]
    assert set(magaza.magaza_bilgisi()) == {"calisma_saatleri", "subeler"}


def test_geri_arama_saat_siniri_ve_iletisim(magaza):
    assert magaza.geri_arama_talebi(Oturum(), "gece 23:00")["kayit_acildi"] is False
    assert magaza.geri_arama_talebi(Oturum(), "yarın 14:00-16:00")["hata"] == "iletisim_gerekli"
    r = magaza.geri_arama_talebi(dogrulanmis(magaza), "yarın 14:00-16:00")
    assert r["kayit_acildi"] and r["aranacak"] == "sonu 4567 ile biten numara"


def test_konusmadaki_kart_numarasi_maskelenir():
    from magaza.kurallar import kart_numarasi_ayikla
    m, var = kart_numarasi_ayikla("Kart numaram 4543 1234 5678 9012, son kullanma 12/27")
    assert var and "4543" not in m and "9012" in m
    m, var = kart_numarasi_ayikla("kartımın numarası 4543 1234 56")  # yarım söylense de
    assert var and "4543" not in m
    assert kart_numarasi_ayikla("sipariş numaram 10234")[1] is False


def test_adres_araci_panelde_maskeli(magaza):
    from ajan.araclar import gorunur_args
    g = gorunur_args("adres_guncelle", {"yeni_adres": "Moda Caddesi No 5, Kadıköy, İstanbul", "onay": True})
    assert g["yeni_adres"] == "***, Kadıköy, İstanbul" and g["onay"] is True


def test_kisa_ozetler_tabloyu_okutmaz(magaza):
    """Sesli cevapta tablo okunmasın: kart ve kredi sonuçları tek cümlelik özet taşır."""
    kart = magaza.kart_kampanyalari("Fender", kart="Liman Kart")
    assert kart["kartlar"][0]["ozet"] == "6 taksite kadar vade farksız; 9 taksitte yüzde 5, 12 taksitte yüzde 8 vade farkı"
    kredi = magaza.kredi_hesapla(42000, 12)
    assert kredi["teklifler"][0]["banka"] in kredi["soyle"] and "toplam geri ödeme" in kredi["soyle"]
    assert magaza.urun_ara("Fender Stratocaster elektro gitar")["bulunan"] == 1  # sadece en iyi eşleşme


def test_ozet_verilmeden_onay_sayilmaz(magaza):
    """Model özet vermeden doğrudan onay=true / gonder=true gönderirse işlem yapılmaz, önce özet döner."""
    m = dogrulanmis(magaza, "20411", "6543")
    ilk = magaza.gecikmis_taksit_odeme(m, gonder=True)
    assert ilk["onay_gerekli"] and "baglanti_gonderildi" not in ilk
    assert magaza.gecikmis_taksit_odeme(m, gonder=True)["baglanti_gonderildi"]
    z = dogrulanmis(magaza, "30587", "2233")
    assert magaza.siparis_iptal(z, "30587", onay=True)["onay_gerekli"]
    assert magaza.siparis_iptal(z, "30587", onay=True)["iptal_edildi"]
    a = dogrulanmis(magaza)
    adres = "Osmanağa Mahallesi Söğütlüçeşme Caddesi No 15 Daire 3, Kadıköy, İstanbul"
    assert magaza.adres_guncelle(a, adres, onay=True)["onay_gerekli"]
    assert magaza.adres_guncelle(a, "Başka Sokak No 1 Daire 2, Üsküdar, İstanbul", onay=True)["onay_gerekli"]
    assert magaza.adres_guncelle(a, adres, onay=True)["guncellendi"]


def test_berk_demo_musterisi_butun_senaryolari_destekler(magaza):
    b = dogrulanmis(magaza, "40104", "2026")
    assert b.musteri_adi == "Berk"
    assert magaza.kargo_takip(b, "40103")["kargo_firmasi"] == "Martı Kargo"
    assert magaza.gecikmis_taksit_odeme(b)["gecikmis_taksit"] == 1
    assert not magaza.iade_talebi(b, "40101", "vazgeçtim")["iade_acildi"]   # süre geçti
    assert magaza.iade_talebi(b, "40102", "beğenmedim")["iade_acildi"]      # 14 gün içinde
    assert magaza.uzatilmis_garanti(b, siparis_no="40101", sure_yil=2)["onay_gerekli"]
    assert magaza.adres_guncelle(b, "Moda Caddesi No 5 Daire 1, Kadıköy, İstanbul")["etkilenen_siparisler"] == ["40104"]
    assert magaza.siparis_iptal(b, "40104")["onay_gerekli"]
    assert magaza.siparis_iptal(b, "40103")["iptal_edildi"] is False        # kargoda


def test_tek_urun_aramasi_kart_ozetini_de_getirir(magaza):
    u = magaza.urun_ara("Fender Stratocaster")["urunler"][0]
    assert u["kart_taksitleri"]["Liman Kart"].startswith("6 taksite kadar vade farksız; 9 taksitte yüzde 5")
    assert "TL" not in u["kart_taksitleri"]["Liman Kart"].split("kampanya")[0]  # aylık tutar özette yok
    assert "kart_taksitleri" not in magaza.urun_ara("gitar")["urunler"][0]  # çok sonuçta tablo şişmesin


@pytest.mark.parametrize("girdi, beklenen", [
    ("dört sıfır bir sıfır üç", "40103"),
    ("Kırk bin yüz üç", "40103"),
    ("on bin iki yüz otuz dört", "10234"),
    ("iki bin yirmi altı", "2026"),
    ("iki sıfır iki altı", "2026"),
    ("Bir de amfim vardı, iki yıllık paket", "Bir de amfim vardı, iki yıllık paket"),  # tek kelimeye dokunmaz
    ("on iki ay", "12 ay"),
])
def test_yaziyla_sayilar_rakama(girdi, beklenen):
    from magaza.kurallar import sayilari_rakama
    assert sayilari_rakama(girdi) == beklenen


def test_yaziyla_siparis_numarasi_ile_dogrulama_ve_tahmin_yok(magaza):
    o = Oturum()
    assert magaza.kimlik_dogrula(o, "kırk bin yüz üç", "iki sıfır iki altı")["dogrulandi"]
    yanlis = magaza.kimlik_dogrula(Oturum(), "4103", "2026")  # Whisper'ın yuttuğu sıfır: tahmin edilmez
    assert not yanlis["dogrulandi"] and "rakam rakam" in yanlis["mesaj"]
    assert "rakam rakam" in magaza.kargo_takip(o, "4103")["mesaj"]


def test_magaza_taksit_ozeti(magaza):
    r = magaza.taksit_secenekleri(42000)
    assert r["ozet"] == "3 taksite kadar vade farksız; 6 taksitte yüzde 5, 9 taksitte yüzde 8 vade farkı"
    assert magaza.taksit_secenekleri(500)["secenekler"] == []
