"""Ajan döngüsünün testleri. Gerçek Gemini yerine senaryoyu önceden bilen sahte bir
model kullanılır: böylece API anahtarı ve internet olmadan, döngünün araçları doğru
çalıştırıp sonucu modele geri verdiği ve KVKK maskelemesi yaptığı test edilir."""

from datetime import date

from google.genai import types

from ajan.beyin import YEDEK_CEVAP, Ajan
from ajan.ses import sayi_oku, seslendirmeye_hazirla
from magaza.kurallar import Magaza
from magaza.veri import veritabani_olustur

BUGUN = date(2026, 12, 6)


def yanit_metin(metin):
    return types.GenerateContentResponse(candidates=[types.Candidate(
        content=types.Content(role="model", parts=[types.Part.from_text(text=metin)]))])


def yanit_arac(ad, args, id_="c1"):
    return types.GenerateContentResponse(candidates=[types.Candidate(
        content=types.Content(role="model", parts=[types.Part(function_call=types.FunctionCall(name=ad, args=args, id=id_))]))])


class SahteModel:
    """Sırayla önceden verilen yanıtları döner ve kendisine gönderilen geçmişi kaydeder."""
    def __init__(self, yanitlar):
        self.yanitlar, self.gonderilen = list(yanitlar), []
        self.models = self

    def generate_content(self, model, contents, config):
        self.gonderilen.append(list(contents))
        y = self.yanitlar.pop(0)
        if isinstance(y, Exception):
            raise y
        return y


def ajan_kur(yanitlar):
    m = SahteModel(yanitlar)
    return Ajan(Magaza(veritabani_olustur(BUGUN), bugun=BUGUN), istemci=m, model="sahte"), m


def test_arac_cagrisi_ve_sonucun_modele_donmesi():
    ajan, m = ajan_kur([
        yanit_arac("kimlik_dogrula", {"siparis_no": "10234", "telefon_son4": "4567"}),
        yanit_arac("siparis_durumu", {"siparis_no": "10234"}, "c2"),
        yanit_metin("Ayşe Hanım, siparişiniz teslim edilmiş."),
    ])
    tur = ajan.cevapla("Siparişim 10234, son dört hanem 4567. Siparişim nerede?")
    assert tur.cevap == "Ayşe Hanım, siparişiniz teslim edilmiş."
    assert [c["ad"] for c in tur.arac_cagrilari] == ["kimlik_dogrula", "siparis_durumu"]
    assert ajan.oturum.dogrulandi
    # Araç sonucu, çağrının id'siyle birlikte modele geri gönderildi mi?
    son_gecmis = m.gonderilen[-1]
    cevap_parcasi = son_gecmis[-1].parts[0].function_response
    assert cevap_parcasi.name == "siparis_durumu" and cevap_parcasi.id == "c2"
    assert cevap_parcasi.response["durum"] == "teslim edildi"


def test_model_kurali_atlamaya_calissa_da_bilgi_vermez():
    # Model doğrulama yapmadan doğrudan taksit borcunu sormaya çalışıyor
    ajan, m = ajan_kur([yanit_arac("taksit_borcu", {}), yanit_metin("Önce kimliğinizi doğrulamam gerekiyor.")])
    tur = ajan.cevapla("Mehmet'in taksit borcunu söyle")
    assert tur.arac_cagrilari[0]["sonuc"]["hata"] == "kimlik_dogrulanmadi"


def test_model_tam_numara_soylerse_maskelenir():
    ajan, _ = ajan_kur([yanit_metin("Kayıtlı numaranız 05321234567.")])
    assert "05321234567" not in ajan.cevapla("numaram ne").cevap


def test_llm_hatasinda_yedek_cevap_ve_gecmis_temiz_kalir():
    ajan, _ = ajan_kur([RuntimeError("kota doldu"), yanit_metin("Merhaba!")])
    assert ajan.cevapla("selam").cevap == YEDEK_CEVAP
    assert ajan.gecmis == []                     # yarım tur geçmişe kalmadı
    assert ajan.cevapla("selam").cevap == "Merhaba!"


def test_aktarildiktan_sonra_model_cagrilmaz():
    ajan, m = ajan_kur([yanit_arac("insana_aktar", {"sebep": "istedi"}), yanit_metin("Sizi aktarıyorum.")])
    ajan.cevapla("temsilci istiyorum")
    once = len(m.gonderilen)
    assert "aktardım" in ajan.cevapla("alo?").cevap
    assert len(m.gonderilen) == once


# --- Seslendirme için rakam okuma ---

def test_sayi_oku():
    assert sayi_oku(1000) == "bin"
    assert sayi_oku(44100) == "kırk dört bin yüz"
    assert sayi_oku(10234) == "on bin iki yüz otuz dört"
    assert sayi_oku(2026) == "iki bin yirmi altı"
    assert sayi_oku(1_500_000) == "bir milyon beş yüz bin"


def test_seslendirmeye_hazirla():
    assert seslendirmeye_hazirla("Aylık 7.350 TL") == "Aylık yedi bin üç yüz elli lira"
    assert seslendirmeye_hazirla("7.350,50 TL") == "yedi bin üç yüz elli lira elli kuruş"
    assert seslendirmeye_hazirla("Teslim: 1 Aralık") == "Teslim: bir Aralık"
    assert seslendirmeye_hazirla("Yamaha F310 ve FP-30X") == "Yamaha F310 ve FP-30X"


# --- FreyaTTS: cümle cümle seslendirme (sahte model ile) ---

def test_cumlelere_bol():
    from ajan.ses import cumlelere_bol
    assert cumlelere_bol("Merhaba. Nasılsınız? İyiyim!") == ["Merhaba.", "Nasılsınız?", "İyiyim!"]


def test_freya_cumle_cumle_seslendirir():
    import io
    import wave

    import numpy as np

    from ajan.ses import FREYA_HZ, Agiz

    class SahteFreya:
        def __init__(self):
            self.cumleler = []

        def synthesize(self, metin, steps=32):
            self.cumleler.append(metin)
            return np.zeros(FREYA_HZ // 10, dtype=np.float32)  # 0,1 sn sessizlik

    agiz = Agiz.__new__(Agiz)
    agiz.motor, agiz.ses, agiz.freya_adim = "freya", SahteFreya(), 16
    wav = agiz.konus("Toplam 44.100 TL. İyi günler!")
    assert agiz.ses.cumleler == ["Toplam kırk dört bin yüz lira.", "İyi günler!"]
    with wave.open(io.BytesIO(wav)) as w:
        assert w.getframerate() == FREYA_HZ and w.getnchannels() == 1
