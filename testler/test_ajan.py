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
    assert seslendirmeye_hazirla("Yamaha F310 ve FP-30X") == "Yamaha F310 ve FP otuz X"  # tireli kod: harf ve rakam ayrı


# --- FreyaTTS: cümle cümle seslendirme (sahte model ile) ---

def test_cumlelere_bol():
    from ajan.ses import cumlelere_bol
    assert cumlelere_bol("Merhaba. Nasılsınız? İyiyim!") == ["Merhaba.", "Nasılsınız?", "İyiyim!"]


def test_freya_cumle_cumle_ve_sayilari_okunur_seslendirir():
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
    assert agiz.ses.cumleler == ["Toplam kırk dört bin yüz lira.", "İyi günler!"]  # cümle cümle
    with wave.open(io.BytesIO(wav)) as w:
        assert w.getframerate() == FREYA_HZ and w.getnchannels() == 1


# --- Akışlı (streaming) cevap ---

def yanit_parca(metin):
    return yanit_metin(metin)


class SahteAkisliModel(SahteModel):
    """generate_content_stream destekleyen sahte Gemini: her yanıt bir parça listesidir."""
    def generate_content_stream(self, model, contents, config):
        self.gonderilen.append(list(contents))
        y = self.yanitlar.pop(0)
        if isinstance(y, Exception):
            raise y
        return iter(y if isinstance(y, list) else [y])


def test_akis_cumle_cumle_ve_cumle_bazinda_maskeler():
    m = SahteAkisliModel([[yanit_parca("Kayıtlı numaranız 0532"), yanit_parca("1234567. Başka bir "),
                           yanit_parca("konuda yardımcı olabilir miyim?")]])
    ajan = Ajan(Magaza(veritabani_olustur(BUGUN), bugun=BUGUN), istemci=m, model="sahte")
    olaylar = list(ajan.akis("numaram ne"))
    cumleler = [o["metin"] for o in olaylar if o["tip"] == "cumle"]
    assert cumleler == ["Kayıtlı numaranız *******4567.", "Başka bir konuda yardımcı olabilir miyim?"]
    assert all("05321234567" not in c for c in cumleler)
    assert olaylar[-1]["tip"] == "tur" and olaylar[-1]["tur"].cevap == " ".join(cumleler)
    # Parça parça gelen metin geçmişe tek parça olarak yazıldı
    assert ajan.gecmis[-1].parts[0].text == "Kayıtlı numaranız 05321234567. Başka bir konuda yardımcı olabilir miyim?"


def test_akis_arac_olaylari_sirasi():
    m = SahteAkisliModel([yanit_arac("urun_ara", {"sorgu": "ukulele"}), [yanit_parca("Kala soprano ukulele stokta var.")]])
    ajan = Ajan(Magaza(veritabani_olustur(BUGUN), bugun=BUGUN), istemci=m, model="sahte")
    tipler = [o["tip"] for o in ajan.akis("ukulele var mı")]
    assert tipler == ["arac_basladi", "arac", "cumle", "tur"]


# --- Groq (OpenAI uyumlu) motoru, sahte akışla ---

def groq_parca(icerik=None, arac=None):
    delta = {}
    if icerik:
        delta["content"] = icerik
    if arac:
        delta["tool_calls"] = [arac]
    return {"choices": [{"delta": delta}]}


def groq_ajani(akislar):
    from ajan.beyin import GroqMotoru
    gonderilen = []

    def akis(govde):
        gonderilen.append(govde)
        y = akislar.pop(0)
        if isinstance(y, Exception):
            raise y
        yield from y

    motor = GroqMotoru(akis=akis, model="sahte-groq")
    return Ajan(Magaza(veritabani_olustur(BUGUN), bugun=BUGUN), motor=motor), gonderilen


def test_groq_arac_cagrisi_parca_parca_ve_sonuc_geri_doner():
    ajan, gonderilen = groq_ajani([
        [groq_parca(arac={"index": 0, "id": "g1", "function": {"name": "kimlik_dogrula", "arguments": '{"siparis_no": "10'}}),
         groq_parca(arac={"index": 0, "function": {"arguments": '234", "telefon_son4": "4567"}'}})],
        [groq_parca("Ayşe Hanım, kimliğiniz "), groq_parca("doğrulandı.")],
    ])
    tur = ajan.cevapla("Siparişim 10234, son dört hanem 4567")
    assert tur.cevap == "Ayşe Hanım, kimliğiniz doğrulandı."
    assert tur.arac_cagrilari[0]["ad"] == "kimlik_dogrula" and ajan.oturum.dogrulandi
    ikinci = gonderilen[1]["messages"]
    assert ikinci[-2]["tool_calls"][0]["function"]["name"] == "kimlik_dogrula"
    assert ikinci[-1]["role"] == "tool" and ikinci[-1]["tool_call_id"] == "g1"
    assert gonderilen[0]["tools"][0]["type"] == "function"


def test_groq_hatasinda_yedek_cevap_ve_gecmis_temiz():
    from ajan.beyin import GroqHatasi
    ajan, _ = groq_ajani([GroqHatasi("429 kota doldu")])
    assert ajan.cevapla("selam").cevap == YEDEK_CEVAP
    assert ajan.gecmis == []


# --- Seslendirme: tarih, sıra sayısı, saat, telefon haneleri ---

def test_seslendirme_ozel_durumlar():
    assert seslendirmeye_hazirla("12.12.2026 tarihinde") == "on iki Aralık iki bin yirmi altı tarihinde"
    assert seslendirmeye_hazirla("3. taksit") == "üçüncü taksit"
    assert seslendirmeye_hazirla("son 4 hanesi *******4567.") == "son dört hanesi dört beş altı yedi."
    assert seslendirmeye_hazirla("sonu 4567 ile biten") == "sonu dört beş altı yedi ile biten"
    assert seslendirmeye_hazirla("Saat 14:30") == "Saat on dört buçuk"


# --- Groq: düşünce sızıntısı ve araç öncesi ara metin ---

def test_groq_dusunce_sizintisi_ve_arac_oncesi_ara_metin_atilir():
    ajan, gonderilen = groq_ajani([
        [{"choices": [{"delta": {"reasoning": "The user asks about piano. Need to call urun_ara."}}]},
         groq_parca("Roland dijital piyano bakıyorum"),
         groq_parca(arac={"index": 0, "id": "g1", "function": {"name": "urun_ara", "arguments": '{"sorgu": "piyano"}'}})],
        [{"choices": [{"delta": {"reasoning_content": "We need to respond properly."}}]},
         groq_parca("? Need to respond properly.Roland FP-30X dijital piyano 31.500 TL, şu anda stokta yok. "),
         groq_parca("Başka bir ürünle ilgilenir misiniz?")],
    ])
    olaylar = list(ajan.akis("piyano var mı"))
    cumleler = [o["metin"] for o in olaylar if o["tip"] == "cumle"]
    assert cumleler == ["Roland FP-30X dijital piyano 31.500 TL, şu anda stokta yok.", "Başka bir ürünle ilgilenir misiniz?"]
    assert [o["tip"] for o in olaylar].index("arac_basladi") < [o["tip"] for o in olaylar].index("cumle")
    assert all(m["role"] != "assistant" or "Need to" not in (m["content"] or "") for m in gonderilen[1]["messages"][:-1])


def test_dusunceyi_temizle():
    from ajan.beyin import dusunceyi_temizle
    assert dusunceyi_temizle("Need to respond properly.") == ""
    assert dusunceyi_temizle("assistantfinalFender stokta var.") == "Fender stokta var."
    assert dusunceyi_temizle("Fender gitar 42.000 TL.") == "Fender gitar 42.000 TL."


def test_groq_gpt_oss_dusunceyi_istemez():
    from ajan.beyin import GroqMotoru
    gonderilen = []
    motor = GroqMotoru(akis=lambda g: (gonderilen.append(g), iter([groq_parca("Merhaba, nasıl yardımcı olabilirim?")]))[1],
                       model="openai/gpt-oss-120b")
    Ajan(Magaza(veritabani_olustur(BUGUN), bugun=BUGUN), motor=motor).cevapla("selam")
    assert gonderilen[0]["include_reasoning"] is False and gonderilen[0]["reasoning_effort"]


# --- STT: Groq Whisper ve yerel yedek ---

def _wav(sn=0.5):
    import io
    import wave

    import numpy as np
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        w.writeframes((np.sin(np.arange(int(16000 * sn)) / 5) * 3000).astype(np.int16).tobytes())
    return b.getvalue()


def test_stt_groq_secilir_ve_yerel_yuklenmez(monkeypatch):
    from ajan.ses import Kulak
    monkeypatch.setenv("STT_MOTORU", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test")
    k = Kulak()
    monkeypatch.setattr(k, "_yerel_yukle", lambda: (_ for _ in ()).throw(AssertionError("yerel yüklenmemeli")))
    k.groq_cevir = lambda wav, model, ipucu: "piyano var mı"
    assert k.motor == "groq" and k.etiket == "Groq Whisper" and k.model == "whisper-large-v3"
    assert k.yaziya_cevir(_wav()) == "piyano var mı"
    k.isit()  # Groq'ta yerel model ısıtılmaz


def test_stt_groq_hatasinda_yerele_duser(monkeypatch):
    from ajan.ses import Kulak
    monkeypatch.setenv("STT_MOTORU", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test")
    k = Kulak()

    def hata(*a):
        raise RuntimeError("429")

    def yerel_yukle():
        k.yerel = "sahte"
        return True

    k.groq_cevir = hata
    monkeypatch.setattr(k, "_yerel_yukle", yerel_yukle)
    monkeypatch.setattr(k, "_yerel_cevir", lambda ses, onceki=None: ("yerelden geldi", "tr"))
    assert k.yaziya_cevir(_wav()) == "yerelden geldi"


def test_groq_bozuk_arac_cagrisinda_tekrar_dener():
    from ajan.beyin import GroqHatasi

    def bozuk():
        yield groq_parca()
        raise GroqHatasi("tool_use_failed: attempted to call tool 'tak...'", "tool_use_failed")

    ajan, gonderilen = groq_ajani([
        [groq_parca(arac={"index": 0, "id": "g1", "function": {"name": "urun_ara", "arguments": '{"sorgu": "Fender"}'}})],
        bozuk(),
        [groq_parca("Fender gitarı 6 taksitle aylık 7.350 TL ödersiniz.")],
    ])
    tur = ajan.cevapla("Fender 6 taksit")
    assert tur.cevap == "Fender gitarı 6 taksitle aylık 7.350 TL ödersiniz."
    assert len(gonderilen) == 3


def test_groq_kisaltilmis_arac_adi_kurtarilir():
    from ajan.beyin import GroqHatasi

    def bozuk():
        yield groq_parca()
        raise GroqHatasi("tool_use_failed", "tool_use_failed", '{"name": "tak...", "arguments": {"tutar": 42000}}')

    ajan, gonderilen = groq_ajani([bozuk(), [groq_parca("6 taksitle aylık 7.350 TL ödersiniz.")]])
    tur = ajan.cevapla("42 bin liraya 6 taksit")
    assert tur.arac_cagrilari[0]["ad"] == "taksit_secenekleri" and tur.arac_cagrilari[0]["args"] == {"tutar": 42000}
    assert tur.cevap == "6 taksitle aylık 7.350 TL ödersiniz."


import sys
import numpy as np


def _sinus(f0, sure=1.0, hz=48000):
    t = np.arange(int(sure * hz)) / hz
    return (0.3 * np.sin(2 * np.pi * f0 * t)).astype(np.float32)


def test_ses_kalitesi_kadin_ve_cokmus_ayirir():
    from ajan.ses import leyla_mi
    assert leyla_mi(_sinus(280))
    assert not leyla_mi(_sinus(120))  # kalın / erkeksi
    gurultu = np.random.default_rng(0).normal(0, 0.3, 48000).astype(np.float32)
    assert not leyla_mi(gurultu)  # fısıltı / çöküş


def test_buyuk_harfle_baslat_turkce():
    from ajan.ses import buyuk_harfle_baslat
    assert buyuk_harfle_baslat("altı taksit") == "Altı taksit"
    assert buyuk_harfle_baslat("iade") == "İade"
    assert buyuk_harfle_baslat("ılık") == "Ilık"
    assert buyuk_harfle_baslat("Merhaba") == "Merhaba"


def test_leyla_sentez_tohumu_hic_degistirmez():
    from ajan.ses import leyla_sentez
    cagrilar = []
    def sahte(metin, steps, seed):
        cagrilar.append((metin, seed))
        return _sinus(120)  # hep çöksün: yine de tohum 9 kalmalı
    leyla_sentez(sahte, "toplam kırk lira,", 16, 9)
    assert {t for _, t in cagrilar} == {9}
    assert cagrilar[0][0] == "Toplam kırk lira,"
    assert cagrilar[1][0] == "Toplam kırk lira."


def test_leyla_sentez_iyi_seste_tek_deneme():
    from ajan.ses import leyla_sentez
    cagrilar = []
    def sahte(metin, steps, seed):
        cagrilar.append(metin)
        return _sinus(280)
    leyla_sentez(sahte, "altı taksitte.", 16, 9)
    assert cagrilar == ["Altı taksitte."]


class _SahteKonusma:
    def __init__(self, audio, sample_rate):
        self.audio, self.sample_rate = audio, sample_rate


class _SahteEMA:
    cagrilar = []
    def __init__(self, device="auto"):
        if device == "mps" and getattr(_SahteEMA, "mps_bozuk", False):
            raise RuntimeError("mps desteklenmiyor")
        self.device = device
    def say(self, text, seed=None, **_):
        _SahteEMA.cagrilar.append((text, seed))
        return _SahteKonusma(_sinus(280, 0.2, 48000), 48000)


def _sahte_ema_modulu(monkeypatch):
    import types
    modul = types.ModuleType("ema_lightning")
    modul.EMA = _SahteEMA
    monkeypatch.setitem(sys.modules, "ema_lightning", modul)
    _SahteEMA.cagrilar = []


def test_ema_motoru_secilir_ve_wav_uretir(monkeypatch):
    _sahte_ema_modulu(monkeypatch)
    monkeypatch.setenv("TTS_MOTORU", "ema")
    monkeypatch.setenv("EMA_CIHAZ", "cpu")
    from ajan.ses import Agiz
    agiz = Agiz()
    assert agiz.motor == "ema"
    wav = agiz.konus("Sipariş 12.12.2026 tarihinde kargoda.")
    assert wav[:4] == b"RIFF"
    metin, tohum = _SahteEMA.cagrilar[-1]
    assert "Aralık" in metin and tohum == 1  # tarih bizim kuralla yazıya döndü, tohum sabit


def test_ema_mps_bozuksa_cpuya_duser(monkeypatch):
    _sahte_ema_modulu(monkeypatch)
    monkeypatch.setattr(_SahteEMA, "mps_bozuk", True, raising=False)
    monkeypatch.setenv("TTS_MOTORU", "ema")
    monkeypatch.setenv("EMA_CIHAZ", "mps")
    from ajan.ses import Agiz
    agiz = Agiz()
    assert agiz.motor == "ema" and agiz.ema_cihaz == "cpu"


def test_ema_kurulu_degilse_zincire_duser(monkeypatch):
    monkeypatch.setitem(sys.modules, "ema_lightning", None)  # import ImportError verir
    monkeypatch.setenv("TTS_MOTORU", "ema")
    monkeypatch.setenv("PIPER_SES", "olmayan-ses")
    from ajan.ses import Agiz
    assert Agiz().motor != "ema"


def test_isaretler_dogru_okunur():
    from ajan.ses import seslendirmeye_hazirla as h
    assert h("Roland FP-30X") == "Roland FP otuz X"
    assert h("Teslimat 3-5 iş günü") == "Teslimat üç ile beş iş günü"
    assert h("Fiyatlar 10.000-15.000 TL arası") == "Fiyatlar on bin ile on beş bin lira arası"
    assert h("Mağaza 10:00-20:00 arası açık") == "Mağaza on ile yirmi arası açık"
    assert h("Korg - en çok satan") == "Korg, en çok satan"
    assert h("Korg — iyi seçim") == "Korg, iyi seçim"
    assert h("Sipariş NM-2024-0457") == "Sipariş NM iki bin yirmi dört sıfır dört beş yedi"
    assert h("Sıcaklık -5 derece") == "Sıcaklık eksi beş derece"
    assert h("gitar/bas teli") == "gitar ya da bas teli"
    assert h("24/7 destek") == "yedi gün yirmi dört saat destek"
    assert h("3x taksit") == "üç kez taksit" and h("3 x 4 metre") == "üç çarpı dört metre"
    assert h("#1 model") == "bir numara model" and h("Rock & Roll") == "Rock ve Roll"
    assert h("Kılıf (hediye) dahil.") == "Kılıf, hediye, dahil."
    assert h("%5 indirim") == "yüzde beş indirim"
    assert "-" not in h("Wi-Fi destekli WH-1000XM5")


def test_isaretler_maskeli_numara_ve_tarihle_cakismaz():
    from ajan.ses import seslendirmeye_hazirla as h
    assert h("Telefon ******4567.") == "Telefon dört beş altı yedi."
    assert h("Son 4 hanesi 4821.") == "Son dört hanesi dört sekiz iki bir."
    assert h("12/12/2026") == h("12.12.2026") == "on iki Aralık iki bin yirmi altı"
    assert h("0532-123-45-67") == "sıfır beş üç iki, bir iki üç, dört beş, altı yedi"


def test_yapisik_cumleler_ayrilir():
    from ajan.beyin import _cumle_ayir
    cumleler, _ = _cumle_ayir("Randevunuz onaylandı. Başka bir şey var mı?Başka sorunuz olursa buradayım.", son=True)
    assert cumleler[-1] == "Başka sorunuz olursa buradayım."


def test_akis_tekrarlanan_cevap_bir_kez_soylenir():
    tekrar = "Martı Kargo ile yolda. Tahmini teslim 8 Aralık. "
    m = SahteAkisliModel([[yanit_parca(tekrar), yanit_parca(tekrar)]])
    ajan = Ajan(Magaza(veritabani_olustur(BUGUN), bugun=BUGUN), istemci=m, model="sahte")
    cumleler = [o["metin"] for o in ajan.akis("kargom nerede") if o["tip"] == "cumle"]
    assert cumleler == ["Martı Kargo ile yolda.", "Tahmini teslim 8 Aralık."]


def test_canli_cumlelerdeki_unicode_tireler():
    """Canlı aramadan: model '2‑3' ve 'FP‑30X' yazarken U+2011 (bölünemez tire) kullanıyordu."""
    from ajan.ses import seslendirmeye_hazirla as h
    canli = "Fender Player Stratocaster elektro gitar şu an stokta, Türkiye içinde 2‑3 iş günü içinde kargoya verilir."
    assert "iki ile üç iş günü" in h(canli)
    assert h("Roland FP‑30X dijital piyano 31.500 TL") == "Roland FP otuz X dijital piyano otuz bir bin beş yüz lira"
    for tire in "‐‑‒–—―−﹘﹣－":
        cikti = h(f"Teslimat 3{tire}5 gün, model AB{tire}12, fiyat {tire}5 derece, Korg {tire} iyi.")
        assert not any(t in cikti for t in "-‐‑‒–—―−﹘﹣－"), (tire, cikti)


def test_telaffuz_sozlugu_sadece_sese_gider():
    from ajan.ses import seslendirmeye_hazirla as h
    from ajan.telaffuz import telaffuz_uygula
    assert h("Fender Player Stratocaster 42.000 TL.") == "Fendır Pleyır Stratokastır kırk iki bin lira."
    assert telaffuz_uygula("Fender'ı alın") == "Fendır'ı alın"           # Türkçe ek korunur
    assert telaffuz_uygula("fender") == "fendır"                         # küçük yazım küçük kalır
    assert telaffuz_uygula("Ernie Ball teli") == "Örni Bol teli"         # çok kelimeli ad
    assert telaffuz_uygula("Bossa nova, beş gün kala") == "Bossa nova, beş gün kala"  # kelime sınırı


def test_veritabanindaki_yabanci_markalar_sozlukte():
    """Mağazaya ürün eklenince okunuşu unutulmasın: Türkçe kuralla okunmayan markalar sözlükte olmalı."""
    from ajan.telaffuz import TELAFFUZ
    from magaza.veri import URUNLER
    turkce_okunan = {"Yamaha", "Roland", "Korg", "Kala"}
    for _, ad, *_ in URUNLER:
        marka = ad.split()[0]
        assert marka in TELAFFUZ or marka in turkce_okunan or ad.startswith("Ernie Ball"), marka


def test_kart_numarasi_modele_gitmez_ve_uyari_notu_eklenir():
    m = SahteModel([yanit_metin("Kart bilgisini telefonda almıyoruz, size SMS ile bağlantı gönderebilirim.")])
    ajan = Ajan(Magaza(veritabani_olustur(BUGUN), bugun=BUGUN), istemci=m, model="sahte")
    ajan.cevapla("Kart numaram 4543 1234 5678 9012")
    giden = str(m.gonderilen[-1])
    assert "4543 1234" not in giden and "9012" in giden and "Sistem notu" in giden
    assert "kart_numarasi_maskelendi" in ajan.oturum.olaylar


def test_groq_dakikalik_sinirda_bekleyip_tekrar_dener(monkeypatch):
    import ajan.beyin as b
    bekledi = []
    monkeypatch.setattr(b.time, "sleep", lambda s: bekledi.append(s))
    ajan, gonderilen = groq_ajani([
        b.GroqHatasi("429", "rate_limit", bekleme=4.2),
        [groq_parca("Fender gitar stokta var.")],
    ])
    assert ajan.cevapla("Fender var mı").cevap == "Fender gitar stokta var."
    assert len(gonderilen) == 2 and bekledi and bekledi[0] >= 4.2


def test_groq_uzun_beklemede_vazgecer(monkeypatch):
    import ajan.beyin as b
    from ajan.beyin import YEDEK_CEVAP
    monkeypatch.setattr(b.time, "sleep", lambda s: (_ for _ in ()).throw(AssertionError("beklememeli")))
    ajan, _ = groq_ajani([b.GroqHatasi("429", "rate_limit", bekleme=120)])
    assert ajan.cevapla("Fender var mı").cevap == YEDEK_CEVAP


def test_bekleme_suresi_ayristirma():
    from ajan.beyin import _bekleme_suresi
    class Y:
        headers = {}
    assert _bekleme_suresi(Y, "Please try again in 6.5s.") == 6.5
    assert _bekleme_suresi(Y, "try again in 1m2.5s") == 62.5
    assert _bekleme_suresi(Y, "try again in 850ms") == 0.85


def test_provadaki_ingilizce_ve_bozuk_cumleler_atilir():
    """Provada (Nota Güvence onayı) modelin yazdığı bozuk ve İngilizce cümleler."""
    from ajan.beyin import dusunceyi_temizle
    bozuk = "Poliçenin numarası NG ​​  ​  ​  ​  ​ …"
    assert dusunceyi_temizle(bozuk) == ""
    for c in ["The assistant output is garbled with many spaces and weird characters.",
              "That violates the rule: no weird characters, must be concise, no ellipsis.",
              "Use name. Must not exceed 2-3 short sentences, each max 12 words.",
              "Provide policy number and maybe next steps."]:
        assert dusunceyi_temizle(c) == "", c
    for c in ["Mehmet Bey, uzatılmış garanti onaylandı.", "Poliçe numarası NG409502.",
              "Fender Player Stratocaster stokta.", "Liman Kart ile 6 taksit yapılabilir."]:
        assert dusunceyi_temizle(c) == c


def test_markdown_kalin_yazi_temizlenir_maske_kalir():
    m = SahteAkisliModel([[yanit_parca("Aylık **4.547,41 TL** olur. Numaranız *******4567.")]])
    ajan = Ajan(Magaza(veritabani_olustur(BUGUN), bugun=BUGUN), istemci=m, model="sahte")
    cumleler = [o["metin"] for o in ajan.akis("kredi") if o["tip"] == "cumle"]
    assert cumleler == ["Aylık 4.547,41 TL olur.", "Numaranız *******4567."]


def test_groq_eski_arac_sonuclari_kisaltilir():
    from ajan.beyin import GroqMotoru, ESKI_SONUC_SINIRI
    m = GroqMotoru(akis=lambda govde: iter(()), model="sahte")
    m.gecmis = [{"role": "user", "content": "x"}, {"role": "tool", "tool_call_id": "1", "content": "a" * 2000}]
    m.kullanici_ekle("yeni soru")
    assert len(m.gecmis[1]["content"]) == ESKI_SONUC_SINIRI + 1 and m.gecmis[-1]["content"] == "yeni soru"
