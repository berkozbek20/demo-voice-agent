"""İngilizce desteği: dil algılama, dile göre cevap ve ses. Gerçek model/API çağrılmaz."""

from datetime import date

import pytest

from ajan.beyin import YEDEK_CEVAP_EN, Ajan, dusunceyi_temizle
from ajan.dil import ingilizce_rakamlar, metin_dili, tur_dili, whisper_dili
from ajan.ses import _parcala, ingilizce_seslendirmeye_hazirla, seslendirmeye_hazirla
from magaza.kurallar import Magaza
from magaza.veri import veritabani_olustur
from testler.test_ajan import SahteModel, _wav, yanit_arac, yanit_metin

BUGUN = date(2026, 12, 6)


def ajan_kur(yanitlar):
    m = SahteModel(yanitlar)
    return Ajan(Magaza(veritabani_olustur(BUGUN), bugun=BUGUN), istemci=m, model="sahte"), m


# ---------- Dil algılama ----------

@pytest.mark.parametrize("metin,beklenen", [
    ("Merhaba, Fender gitarınız stokta var mı?", "tr"),
    ("Siparis numaram 40103, son dort hane 2026", "tr"),   # Türkçe harfsiz Türkçe
    ("Hi, do you have the Fender Stratocaster in stock?", "en"),
    ("Where is my order? My order number is 40103.", "en"),
    ("evet", "tr"),
    ("yes please", "en"),
    ("thank you", "en"),
    ("teşekkürler", "tr"),
])
def test_metin_dili(metin, beklenen):
    assert metin_dili(metin) == beklenen


def test_metin_dili_kararsizsa_onceki_dil_kalir():
    assert metin_dili("40103", "en") == "en"
    assert metin_dili("40103", "tr") == "tr"
    assert metin_dili("Fender Stratocaster", "en") == "en"
    assert metin_dili("", None) == "tr"
    assert metin_dili("40103", "de") == "tr"  # desteklenmeyen önceki dil -> Türkçe


def test_whisper_dili_normalize():
    assert whisper_dili("english") == "en" and whisper_dili("English") == "en" and whisper_dili("en") == "en"
    assert whisper_dili("turkish") == "tr" and whisper_dili("tr") == "tr"
    assert whisper_dili("german") is None and whisper_dili(None) is None


def test_tur_dili_uzun_ifadede_whisper_kisa_ifadede_metin():
    assert tur_dili("Where is my amplifier please", "english", "tr") == "en"
    assert tur_dili("Kargom nerede acaba söyler misiniz", "turkish", "en") == "tr"
    # Kısa ifade: Whisper "nynorsk" dese de önceki dil / metin kararı
    assert tur_dili("40103", "nynorsk", "en") == "en"
    assert tur_dili("evet", "english", "en") == "tr"      # kısa Türkçe kelime
    # Desteklenmeyen dil, uzun ifade: metne bakılır, o da kararsızsa önceki dil
    assert tur_dili("Where is my order now", "german", "tr") == "en"
    # Whisper İngilizce dese de Türkçe harf varsa Türkçe
    assert tur_dili("Sipariş numaram kırk bin yüz üç", "english", "en") == "tr"


def test_ingilizce_rakamlar():
    assert ingilizce_rakamlar("my order is four oh one oh three") == "my order is 40103"
    assert ingilizce_rakamlar("last four digits two zero two six") == "last four digits 2026"
    assert ingilizce_rakamlar("I want one guitar") == "I want one guitar"  # tek kelime değişmez


# ---------- STT ----------

def test_stt_groq_dili_algilar_ve_onceki_dilin_ipucunu_verir(monkeypatch):
    from ajan.ses import STT_IPUCU, STT_IPUCU_EN, Kulak
    monkeypatch.setenv("STT_MOTORU", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test")
    k = Kulak()
    ipuclari = []

    def sahte(wav, model, ipucu):
        ipuclari.append(ipucu)
        return "Where is my amplifier, order 40103?", "english"
    k.groq_cevir = sahte
    assert k.yaziya_cevir_dilli(_wav(), "tr") == ("Where is my amplifier, order 40103?", "en")
    assert k.yaziya_cevir_dilli(_wav(), "en")[1] == "en"
    assert ipuclari == [STT_IPUCU, STT_IPUCU_EN]


def test_stt_yerel_dil_algilar(monkeypatch):
    from ajan.ses import Kulak
    monkeypatch.setenv("STT_MOTORU", "kapali")
    k = Kulak()
    k.motor = "mlx"
    monkeypatch.setattr(k, "_yerel_cevir", lambda ses, onceki=None: ("Is the piano in stock today", "en"))
    assert k.yaziya_cevir_dilli(_wav(), "tr") == ("Is the piano in stock today", "en")


# ---------- Ajan ----------

def test_ingilizce_turda_dil_notu_gider_ve_cevap_atilmaz():
    ajan, m = ajan_kur([yanit_metin("Yes, the Fender Stratocaster is in stock. It costs 42,000 lira.")])
    tur = ajan.cevapla("Do you have the Fender Stratocaster in stock?", "en")
    assert tur.cevap == "Yes, the Fender Stratocaster is in stock. It costs 42,000 lira."
    assert tur.dil == "en" and ajan.dil == "en"
    assert "İngilizce cevapla" in str(m.gonderilen[-1])


def test_dil_verilmezse_metinden_bulunur_ve_turkceye_donuste_not_eklenir():
    ajan, m = ajan_kur([yanit_metin("Of course, let me check that for you."),
                        yanit_metin("Tabii, hemen yardımcı olayım.")])
    assert ajan.cevapla("Hello, can you help me please?").dil == "en"
    tur = ajan.cevapla("Türkçe konuşabilir miyiz?")
    assert tur.dil == "tr"
    assert "Türkçe cevap ver" in str(m.gonderilen[-1])


def test_ingilizce_rakamlar_modele_rakamla_gider_turkce_sayi_kurali_uygulanmaz():
    ajan, m = ajan_kur([yanit_arac("kimlik_dogrula", {"siparis_no": "40103", "telefon_son4": "2026"}),
                        yanit_metin("Thank you, Mr. Özbek. Your amplifier is on the way.")])
    ajan.cevapla("Order four oh one oh three, last digits two zero two six", "en")
    giden = str(m.gonderilen[0])
    assert "40103" in giden and "2026" in giden
    assert ajan.oturum.dogrulandi


def test_ingilizce_yedek_cevap():
    ajan, _ = ajan_kur([RuntimeError("model çöktü")])
    assert ajan.cevapla("Where is my order?", "en").cevap == YEDEK_CEVAP_EN


def test_dusunceyi_temizle_ingilizcede_dogal_cumleleri_korur():
    assert dusunceyi_temizle("Let me check that for you.", "en") == "Let me check that for you."
    assert dusunceyi_temizle("I'll send the payment link now.", "en") == "I'll send the payment link now."
    assert dusunceyi_temizle("The user wants shipping info. Your package is on the way.", "en") == \
        "Your package is on the way."
    # Türkçe turda İngilizce cümle hâlâ atılır
    assert dusunceyi_temizle("We should use the tool and answer the user.", "tr") == ""


# ---------- TTS ----------

def test_turkce_okunus_kurallari_ingilizceye_uygulanmaz():
    en = ingilizce_seslendirmeye_hazirla("The Stratocaster costs 42,000 TL.")
    assert "Stratocaster" in en and "Stratokastır" not in en and "Turkish lira" in en
    assert "kırk" not in en
    tr = seslendirmeye_hazirla("Stratocaster 42.000 TL.")
    assert "Stratokastır" in tr and "kırk iki bin lira" in tr


def test_ingilizce_hazirlik_kod_ve_maske():
    s = ingilizce_seslendirmeye_hazirla("Order 40103, phone *******2026, total 3,666.67 TL.")
    assert "4-0-1-0-3" in s and "ending in 2026" in s and "3,666.67 Turkish lira" in s


def test_parcala_200_karakter_siniri():
    uzun = "This is a long sentence, " * 20 + "and it ends here."
    parcalar = _parcala(uzun)
    assert all(len(p) <= 200 for p in parcalar) and "".join(parcalar).replace(" ", "") == uzun.replace(" ", "")


def _wav_baytlari(hz=24000, sn=0.2):
    import io
    import wave
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(hz)
        w.writeframes(b"\x00\x10" * int(hz * sn))
    return b.getvalue()


def test_ingilizce_groq_tts_ve_hatada_tarayiciya_duser(monkeypatch):
    from ajan.ses import Agiz
    monkeypatch.setenv("TTS_MOTORU", "tarayici")
    monkeypatch.setenv("TTS_EN_MOTORU", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test")
    agiz = Agiz()
    assert agiz.en_motor == "groq" and agiz.en_ses == "hannah"
    gelen = []

    def sahte(metin, model, ses):
        gelen.append(metin)
        return _wav_baytlari()
    agiz.groq_seslendir = sahte
    wav = agiz.konus("Your order 40103 is on the way. " * 8, "en")
    assert wav[:4] == b"RIFF" and len(gelen) > 1 and all(len(g) <= 200 for g in gelen)
    assert "Stratokastır" not in "".join(gelen)

    def kota(metin, model, ses):
        e = RuntimeError("Groq TTS 429: rate limit"); e.kod = 429; e.bekleme = 0
        raise e
    agiz.groq_seslendir = kota
    assert agiz.konus("Hello there, how are you?", "en") is None   # tarayıcı okur
    assert "kota" in agiz.en_hata
    agiz.groq_seslendir = sahte
    assert agiz.konus("Hello again.", "en") is None  # kota beklemesinde API'ye gidilmez


def test_sartlar_onaylanmamissa_acik_hata(monkeypatch):
    from ajan.ses import Agiz
    monkeypatch.setenv("TTS_MOTORU", "tarayici")
    monkeypatch.setenv("GROQ_API_KEY", "test")
    monkeypatch.delenv("TTS_EN_MOTORU", raising=False)
    agiz = Agiz()

    def sartlar(metin, model, ses):
        e = RuntimeError('Groq TTS 400: {"error":{"message":"The model requires terms acceptance","code":"model_terms_required"}}')
        e.kod = 400
        raise e
    agiz.groq_seslendir = sartlar
    assert agiz.konus("Hello.", "en") is None
    assert "console.groq.com" in agiz.en_hata


def test_groq_anahtari_yoksa_ingilizce_tarayicida(monkeypatch):
    from ajan.ses import Agiz
    monkeypatch.setenv("TTS_MOTORU", "tarayici")
    monkeypatch.setenv("GROQ_API_KEY", "")
    agiz = Agiz()
    assert agiz.en_motor is None and agiz.konus("Hello.", "en") is None


def test_ingilizce_hazirlik_turkce_sayi_bicimini_cevirir():
    assert ingilizce_seslendirmeye_hazirla("Refund of 11.500 TL.") == "Refund of 11,500 Turkish lira."
    assert ingilizce_seslendirmeye_hazirla("3.666,67 TL is due.") == "3,666.67 Turkish lira is due."
    assert ingilizce_seslendirmeye_hazirla("It costs 42,000 lira.") == "It costs 42,000 lira."


def test_orpheus_bastaki_sessizlik_kirpilir():
    import numpy as np

    from ajan.ses import sessizligi_kirp
    hz = 24000
    ornek = np.concatenate([np.zeros(int(0.8 * hz)), np.full(hz, 0.3), np.zeros(int(0.5 * hz))]).astype(np.float32)
    kirpik = sessizligi_kirp(ornek, hz)
    assert abs(len(kirpik) / hz - (1 + 0.05 + 0.12)) < 0.01
