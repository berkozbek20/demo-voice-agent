"""Ses katmanı: konuşmayı yazıya (STT) ve yazıyı konuşmaya (TTS) çevirir.

- STT: Whisper. Apple çipli Mac'te `mlx-whisper` (Apple GPU'sunu kullanır), Windows,
  Linux ve Intel Mac'te `faster-whisper` (NVIDIA varsa GPU, yoksa CPU). İkisi de
  yerelde çalışır, ses dışarı gitmez.
- TTS: FreyaTTS-small (Freya'nın açık kaynak Türkçe modeli, Apache-2.0). NVIDIA yoksa
  CPU'da çalışır. Kurulu değilse yedek olarak Piper (tr_TR-dfki-medium) kullanılır.

İkisi de kurulu değilse sunucu yine açılır: tarayıcıda yazıyla konuşulur ve
cevaplar tarayıcının kendi Türkçe sesiyle okunur. Böylece tek bir parça
bozulduğunda bütün demo çökmez.
"""

import io
import os
import re
import sys
import wave
from pathlib import Path

import numpy as np

from ajan.dil import tur_dili
from ajan.telaffuz import telaffuz_uygula

KOK = Path(__file__).resolve().parent.parent
# Whisper'a alan kelimelerini önceden vermek, marka ve terimleri doğru yazmasına yardım eder.
STT_IPUCU = ("Nota Müzik. Sipariş numaram 40103, telefonumun son dört hanesi 2026. Siparişler 40101, 40102, "
             "40104, 10234, 10236, 20411, 30587. Taksit, iade, kargo, Liman Kart, amfi. "
             "Yamaha, Fender, Roland, Korg, Pearl, Kala, Ernie Ball, ukulele, piyano, gitar, davul.")
# İngilizce konuşan arayan için aynı ipucu. Whisper dili sesten algılar (ipucu algılamayı etkilemez);
# ipucu metnin yazımını yönlendirdiği için bir önceki turun dilindeki ipucu verilir.
STT_IPUCU_EN = ("Nota Müzik music store. My order number is 40103, the last four digits of my phone are 2026. "
                "Orders 40101, 40102, 40104. Installments, return, shipping, Liman Kart, amplifier. "
                "Yamaha, Fender, Roland, Korg, Pearl, Ernie Ball, ukulele, piano, guitar, drums.")


def stt_ipucu(dil: str | None) -> str:
    return STT_IPUCU_EN if dil == "en" else STT_IPUCU


# ---------- Rakamları Türkçe okunuşa çevirme (TTS için) ----------

_BIRLER = ["", "bir", "iki", "üç", "dört", "beş", "altı", "yedi", "sekiz", "dokuz"]
_ONLAR = ["", "on", "yirmi", "otuz", "kırk", "elli", "altmış", "yetmiş", "seksen", "doksan"]
_BUYUK = [(10**9, "milyar"), (10**6, "milyon"), (1000, "bin")]


def sayi_oku(n: int) -> str:
    """1234 -> 'bin iki yüz otuz dört'"""
    if n == 0:
        return "sıfır"
    parcalar = []
    for deger, ad in _BUYUK:
        if n >= deger:
            bolum, n = divmod(n, deger)
            # Türkçe'de "bir bin" denmez, "bin" denir.
            parcalar.append(ad if (deger == 1000 and bolum == 1) else f"{sayi_oku(bolum)} {ad}")
    if n >= 100:
        yuz, n = divmod(n, 100)
        parcalar.append("yüz" if yuz == 1 else f"{_BIRLER[yuz]} yüz")
    if n >= 10:
        parcalar.append(_ONLAR[n // 10])
        n %= 10
    if n:
        parcalar.append(_BIRLER[n])
    return " ".join(parcalar)


_SIRA_EKI = {"bir": "inci", "iki": "nci", "üç": "üncü", "dört": "üncü", "beş": "inci", "altı": "ncı", "yedi": "nci",
             "sekiz": "inci", "dokuz": "uncu", "on": "uncu", "yirmi": "nci", "otuz": "uncu", "kırk": "ıncı",
             "elli": "nci", "altmış": "ıncı", "yetmiş": "inci", "seksen": "inci", "doksan": "ıncı", "yüz": "üncü",
             "bin": "inci"}


def sira_oku(n: int) -> str:
    """3 -> 'üçüncü', 21 -> 'yirmi birinci'"""
    oku = sayi_oku(n)
    son = oku.split()[-1]
    kok = "dörd" if son == "dört" else son
    return oku[: len(oku) - len(son)] + kok + _SIRA_EKI.get(son, "")


def rakam_rakam(rakamlar: str) -> str:
    """'4567' -> 'dört beş altı yedi' (telefon haneleri böyle okunur)"""
    return " ".join("sıfır" if r == "0" else _BIRLER[int(r)] for r in rakamlar)


_AY_ADLARI = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]
_TARIH = re.compile(r"\b(\d{1,2})[./](\d{1,2})[./](\d{4})\b")
_SAAT = re.compile(r"\b([01]?\d|2[0-3])[:.]([0-5]\d)\b(?![.,]\d)")
# '3. taksit' gibi sıra sayıları (ardından küçük harfle başlayan kelime gelir)
_SIRA = re.compile(r"(?<![\w.,])(\d{1,3})\.(?=\s+[a-zçğıöşü])")
# Telefonun son 4 hanesi: '*******4567', 'son 4 hanesi 4567', 'sonu 4567 ile' -> rakam rakam
_HANE = re.compile(r"(\*+|(?:hanesi|haneniz|haneleri|hane|sonu)\s+)(\d{4})\b")
_PARA = re.compile(r"(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d{1,2}))?\s*(?:TL|₺|lira)\b")
# Harfe bitişik rakamlar (F310, FP-30X gibi model adları) olduğu gibi bırakılır.
_SAYI = re.compile(r"(?<![\w-])(?:\d{1,3}(?:\.\d{3})+|\d+)(?![\w-])")


_HARF = "A-Za-zÇĞİÖŞÜçğıöşü"
# Tireli kod: içinde harf olan, tireyle bağlı parçalar (FP-30X, WH-1000XM5, NM-2024-0457, Wi-Fi)
_KOD = re.compile(rf"(?<![\w-])(?=[\w-]*[{_HARF}])[\w]+(?:-[\w]+)+(?![\w-])")
# Sayı aralığı: 3-6, 10.000-15.000, 10:00-20:00, 12–13 (üçüncü bir tireli grup değilse: telefon vb. değil)
_ARALIK = re.compile(r"(?<![\w.,:-])(\d[\d.,:]*)\s?[-–]\s?(\d[\d.,:]*)(?![\w-]|[.,:]\d|\s?[-–]\s?\d)")


def _kod_oku(m: re.Match) -> str:
    """'FP-30X' -> 'FP 30 X', 'NM-2024-0457' -> 'NM 2024 sıfır dört beş yedi'."""
    parcalar = []
    for parca in m.group().split("-"):
        for p in re.findall(rf"\d+|[{_HARF}]+|\w+", parca):
            # baştaki sıfır ya da uzun rakam dizisi (sipariş/seri no) rakam rakam okunur
            parcalar.append(rakam_rakam(p) if p.isdigit() and (p[0] == "0" and len(p) > 1 or len(p) >= 5) else p)
    return " ".join(parcalar)


def isaretleri_oku(metin: str) -> str:
    """Seslendiricilerin harf harf okuduğu ya da 'tire', 'eğik çizgi' diye okuduğu işaretleri düzeltir."""
    # LLM'ler görünüşü aynı farklı tireler yazıyor (ör. '2‑3' içindeki bölünmez tire U+2011): hepsi tek tip
    metin = re.sub("[\u2010\u2011\u2012\u2212\ufe63\uff0d]", "-", metin)
    metin = re.sub("[\u2013\u2014\u2015\ufe58]", "–", metin)
    metin = re.sub(r"(?<![\w-])\d+(?:-\d+){2,}(?![\w-])",            # 0532-123-45-67 -> rakam rakam
                   lambda m: ", ".join(rakam_rakam(g) for g in m.group().split("-")), metin)
    metin = _ARALIK.sub(r"\1 ile \2", metin)                       # 3-6 ay -> 3 ile 6 ay
    metin = _KOD.sub(_kod_oku, metin)                                 # FP-30X -> FP 30 X
    metin = re.sub(r"\s*[–—]\s*|\s+-\s+", ", ", metin)              # cümle içi tire -> kısa es
    metin = re.sub(r"(?<![\w.,])-(?=\d)", "eksi ", metin)             # -5 -> eksi 5
    metin = re.sub(r"\b24/7\b", "7 gün 24 saat", metin)
    metin = re.sub(r"(?<![\d/])(\d+)/(\d+)(?![\d/])", r"\1 bölü \2", metin)  # 1/2 (tarih değil: o _TARIH'te)
    metin = re.sub(rf"(?<=[{_HARF}])\s*/\s*(?=[{_HARF}])", " ya da ", metin)  # gitar/bas -> gitar ya da bas
    metin = re.sub(r"(\d)\s+[xX×]\s+(?=\d)", r"\1 çarpı ", metin)            # 3 x 4 -> 3 çarpı 4
    metin = re.sub(r"\b(\d+)[x×](?=\s+[a-zçğıöşü])", r"\1 kez", metin)    # 3x taksit -> 3 kez taksit
    metin = re.sub(r"#(\d+)", r"\1 numara", metin)                  # #1 -> 1 numara
    metin = re.sub(r"\s*&\s*", " ve ", metin)
    metin = re.sub(r"\s*\(\s*", ", ", metin)                          # parantez -> kısa es
    metin = re.sub(r"\s*\)\s*(?=[.!?,]|$)", "", metin)
    metin = re.sub(r"\s*\)\s*", ", ", metin)
    metin = re.sub(r"^,\s*|,\s*(?=[,.!?])", "", metin.strip())       # baştaki / üst üste virgül
    return re.sub(r"\s{2,}", " ", metin)


def seslendirmeye_hazirla(metin: str) -> str:
    """'44.100 TL' -> 'kırk dört bin yüz lira'. Piper rakamları her zaman doğru okumadığı için."""
    def para(m):
        lira = sayi_oku(int(m.group(1).replace(".", "")))
        if m.group(2):
            kurus = int(m.group(2).ljust(2, "0"))
            return f"{lira} lira {sayi_oku(kurus)} kuruş" if kurus else f"{lira} lira"
        return f"{lira} lira"
    # "42 000 TL" (binlik ayıracı boşluk) -> "42.000 TL"
    metin = re.sub(r"(?<!\d)(\d{1,3})(?:[\u202f\u00a0 ](\d{3}))+(?!\d)",
                   lambda m: re.sub(r"[\u202f\u00a0 ]", ".", m.group()), metin) if re.search(r"\d[\u202f\u00a0]\d", metin) else metin
    metin = metin.replace("\u202f", " ").replace("\u00a0", " ")
    metin = telaffuz_uygula(metin)  # marka okunuşları: sadece sese giden metinde
    metin = _TARIH.sub(lambda m: f"{int(m.group(1))} {_AY_ADLARI[int(m.group(2)) - 1]} {m.group(3)}"
                       if 1 <= int(m.group(2)) <= 12 else m.group(), metin)  # 12/12/2026 '/' kuralından önce
    metin = isaretleri_oku(metin)
    metin = _TARIH.sub(lambda m: f"{int(m.group(1))} {_AY_ADLARI[int(m.group(2)) - 1]} {m.group(3)}"
                       if 1 <= int(m.group(2)) <= 12 else m.group(), metin)
    metin = _HANE.sub(lambda m: ("" if m.group(1).startswith("*") else m.group(1)) + rakam_rakam(m.group(2)), metin)
    metin = _PARA.sub(para, metin)
    metin = _SAAT.sub(lambda m: f"{sayi_oku(int(m.group(1)))} {'buçuk' if m.group(2) == '30' else sayi_oku(int(m.group(2))) if m.group(2) != '00' else ''}".strip(), metin)
    metin = _SIRA.sub(lambda m: sira_oku(int(m.group(1))), metin)
    metin = re.sub(r"%\s*(\d+)", lambda m: f"yüzde {m.group(1)}", metin)
    metin = _SAYI.sub(lambda m: sayi_oku(int(m.group().replace(".", ""))), metin)
    # Son güvenlik geçişi: hiçbir kurala uymayan tire kalırsa okunmasın (EMA "tire"/"eksi" der)
    metin = re.sub(r"\s*–\s*", ", ", metin)
    metin = re.sub(r"(?<=\w)-(?=\w)", " ", metin)
    metin = re.sub(r"\s*-+\s*", " ", metin).strip()
    return metin.replace("*", "")


def ingilizce_seslendirmeye_hazirla(metin: str) -> str:
    """İngilizce cevap için hafif hazırlık. Türkçe okunuş kuralları (telaffuz sözlüğü, sayıların
    Türkçe okunuşu) burada UYGULANMAZ: 'Stratocaster' İngilizcede zaten doğru okunur."""
    metin = metin.replace("\u202f", " ").replace("\u00a0", " ")
    metin = re.sub(r"\*+(\d{2,4})\b", r"ending in \1", metin)       # *******4567 -> ending in 4567
    # Türkçe sayı biçimi (araç sonuçlarından): 11.500 -> 11,500 ve 3.666,67 -> 3,666.67
    metin = re.sub(r"(?<![\d.,])(\d{1,3}(?:\.\d{3})+)(?:,(\d{1,2}))?(?![\d.,]?\d)",
                   lambda m: m.group(1).replace(".", ",") + ("." + m.group(2) if m.group(2) else ""), metin)
    metin = re.sub(r"(?<![\d.,])(\d+),(\d{1,2})(?=\s*(?:TL|₺|lira))", r"\1.\2", metin)
    metin = re.sub(r"\*+", "", metin)
    metin = re.sub(r"(\d)\s*(?:TL|₺)\b|₺\s*(\d)", lambda m: (m.group(1) or "") + " Turkish lira" if m.group(1)
                   else "Turkish lira " + m.group(2), metin)
    metin = re.sub(r"\bTL\b", "Turkish lira", metin)
    # Sipariş/kayıt numarası gibi 5+ haneli kodlar rakam rakam okunsun ("4-0-1-0-3"); para tutarları
    # ayraçlı yazıldığı için (42,000) etkilenmez.
    metin = re.sub(r"(?<![\d,.])(\d{5,})(?![\d,.]?\d)", lambda m: "-".join(m.group(1)), metin)
    return re.sub(r"\s{2,}", " ", metin).strip()


def _parcala(metin: str, sinir: int = 190) -> list[str]:
    """Groq Orpheus istek başına en fazla 200 karakter alır: cümle, sonra virgül, sonra kelime sınırında böl."""
    parcalar = []
    for cumle in cumlelere_bol(metin) or [metin]:
        while len(cumle) > sinir:
            kesim = max(cumle.rfind(", ", 0, sinir), cumle.rfind("; ", 0, sinir))
            if kesim < sinir // 3:
                kesim = cumle.rfind(" ", 0, sinir)
            if kesim <= 0:
                kesim = sinir
            parcalar.append(cumle[:kesim + 1].strip())
            cumle = cumle[kesim + 1:].strip()
        if cumle:
            parcalar.append(cumle)
    return parcalar


GROQ_TTS_ADRES = "https://api.groq.com/openai/v1/audio/speech"


def groq_seslendir(metin: str, model: str, ses: str) -> bytes:
    """Groq'un TTS API'si (Orpheus, İngilizce). WAV baytları döner; hata olursa RuntimeError."""
    import httpx
    anahtar = os.environ.get("GROQ_API_KEY", "").strip().strip("\"'`").strip()
    yanit = httpx.post(GROQ_TTS_ADRES, headers={"Authorization": f"Bearer {anahtar}"}, timeout=20,
                       json={"model": model, "input": metin, "voice": ses, "response_format": "wav"})
    if yanit.status_code >= 400:
        hata = RuntimeError(f"Groq TTS {yanit.status_code}: {yanit.text[:300]}")
        hata.kod = yanit.status_code
        hata.bekleme = float(yanit.headers.get("retry-after", "0") or 0)
        raise hata
    return yanit.content


def sessizligi_kirp(ornek: np.ndarray, hz: int, esik: float = 0.02, bas_pay: float = 0.05,
                    son_pay: float = 0.12) -> np.ndarray:
    """Baştaki ve sondaki sessizliği kırpar. Orpheus her parçanın başına ~0,8 sn sessizlik koyuyor;
    kırpılmazsa ilk ses o kadar gecikir."""
    ses_var = np.flatnonzero(np.abs(ornek) > esik)
    if not ses_var.size:
        return ornek
    return ornek[max(0, ses_var[0] - int(bas_pay * hz)): ses_var[-1] + int(son_pay * hz)]


def wavlari_birlestir(wavlar: list[bytes], ara_sn: float = 0.15, kirp: bool = False) -> bytes | None:
    """Aynı örnekleme hızındaki WAV'ları arka arkaya ekler (aralarına kısa sessizlik).
    WAV başlığındaki uzunluk akışlı yanıtlarda yanlış (0xFFFFFFFF) olabilir: veri sonuna kadar okunur."""
    parcalar, hz = [], None
    for w in wavlar:
        with wave.open(io.BytesIO(w)) as d:
            if d.getsampwidth() != 2:
                raise ValueError("16 bit olmayan WAV")
            kanal, h = d.getnchannels(), d.getframerate()
            ornek = np.frombuffer(d.readframes(d.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
        if kanal > 1:
            ornek = ornek.reshape(-1, kanal).mean(axis=1)
        if hz is not None and h != hz:
            raise ValueError("Farklı örnekleme hızı")
        hz = h
        if kirp:
            ornek = sessizligi_kirp(ornek, hz)
        if parcalar:
            parcalar.append(np.zeros(int(ara_sn * hz), dtype=np.float32))
        parcalar.append(ornek)
    return _wav_yaz(np.concatenate(parcalar), hz) if parcalar else None


# ---------- STT ----------

GROQ_STT_ADRES = "https://api.groq.com/openai/v1/audio/transcriptions"


def groq_yaziya_cevir(wav_baytlari: bytes, model: str, ipucu: str) -> tuple[str, str | None]:
    """Sesi Groq'un Whisper API'sine gönderip (metin, algılanan dil) döner (ses bilgisayardan çıkar).
    Dil sabitlenmez: Whisper sesten algılar (verbose_json'daki language alanı)."""
    import httpx
    anahtar = os.environ.get("GROQ_API_KEY", "").strip().strip("\"'`").strip()
    yanit = httpx.post(GROQ_STT_ADRES, headers={"Authorization": f"Bearer {anahtar}"}, timeout=20,
                       files={"file": ("ses.wav", wav_baytlari, "audio/wav")},
                       data={"model": model, "prompt": ipucu,
                             "response_format": "verbose_json", "temperature": "0"})
    if yanit.status_code >= 400:
        raise RuntimeError(f"Groq STT {yanit.status_code}: {yanit.text[:200]}")
    govde = yanit.json()
    return govde.get("text", "").strip(), govde.get("language")


class Kulak:
    """Konuşmayı yazıya çevirir (Speech-to-Text).

    STT_MOTORU: groq (Groq'un Whisper API'si, hızlı ve daha doğru; ses Groq'a gider) |
    yerel (bilgisayardaki Whisper) | kapali. Verilmezse GROQ_API_KEY varsa groq, yoksa yerel.
    Groq hata verirse o tur yerel Whisper'a düşülür; yerel model ancak o zaman belleğe yüklenir.
    """

    def __init__(self):
        self.motor = None        # groq | mlx | faster
        self.model = None
        self.yerel = None        # yerel Whisper: mlx | faster (yüklendiyse)
        self.groq_cevir = groq_yaziya_cevir  # testlerde sahtesiyle değiştirilir
        istenen = os.environ.get("STT_MOTORU", "").strip().lower()
        if istenen == "kapali":  # testlerde model indirilmesin diye
            return
        groq_anahtar = os.environ.get("GROQ_API_KEY", "").strip().strip("\"'`").strip()
        if istenen == "groq" or (not istenen and groq_anahtar):
            if groq_anahtar:
                self.motor = "groq"
                self.model = os.environ.get("STT_GROQ_MODEL", "whisper-large-v3")
                return
            print("[ses] STT_MOTORU=groq ama GROQ_API_KEY yok: yerel Whisper kullanılacak.")
        self._yerel_yukle()
        self.motor = self.yerel

    def _yerel_yukle(self) -> bool:
        if self.yerel:
            return True
        try:
            import mlx_whisper  # noqa: F401  (Apple çipli Mac)
            self.yerel = "mlx"
            self.yerel_model = os.environ.get("STT_MODEL", "mlx-community/whisper-large-v3-turbo")
        except ImportError:
            try:
                from faster_whisper import WhisperModel
                # Windows/Linux: NVIDIA GPU varsa "cuda" seçilebilir; varsayılan CPU'da int8 (her bilgisayarda çalışır).
                cihaz = os.environ.get("STT_CIHAZ", "cpu")
                self._fw = WhisperModel(os.environ.get("STT_MODEL_CPU", "small"), device=cihaz,
                                        compute_type="float16" if cihaz == "cuda" else "int8")
                self.yerel = "faster"
            except ImportError:
                print("[ses] Whisper kurulu değil: sesli giriş kapalı, yazıyla konuşulabilir.")
                return False
        if self.motor is None:
            self.model = getattr(self, "yerel_model", os.environ.get("STT_MODEL_CPU", "small"))
        return True

    @property
    def hazir(self) -> bool:
        return self.motor is not None

    @property
    def etiket(self) -> str:
        return {"groq": "Groq Whisper", "mlx": "Whisper, yerel", "faster": "Whisper, yerel"}.get(self.motor, "yok")

    def yaziya_cevir(self, wav_baytlari: bytes) -> str:
        """Tarayıcıdan gelen 16 kHz, tek kanal WAV sesini yazıya çevirir."""
        return self.yaziya_cevir_dilli(wav_baytlari)[0]

    def yaziya_cevir_dilli(self, wav_baytlari: bytes, onceki: str | None = None) -> tuple[str, str]:
        """(metin, dil): dil 'tr' ya da 'en'. Whisper'ın algıladığı dil, kısa ya da belirsiz ifadede
        metne ve önceki turun diline göre düzeltilir (ajan/dil.py)."""
        with wave.open(io.BytesIO(wav_baytlari)) as w:
            ses = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
        if ses.size < 1600:  # 0,1 saniyeden kısa
            return "", tur_dili("", None, onceki)
        if self.motor == "groq":
            try:
                sonuc = self.groq_cevir(wav_baytlari, self.model, stt_ipucu(onceki))
                metin, algilanan = sonuc if isinstance(sonuc, tuple) else (sonuc, None)
                return metin, tur_dili(metin, algilanan, onceki)
            except Exception as e:
                print(f"[ses] Groq STT hatası, yerel Whisper'a geçildi: {e!r}")
                if not self._yerel_yukle():
                    return "", tur_dili("", None, onceki)
        metin, algilanan = self._yerel_cevir(ses, onceki)
        return metin, tur_dili(metin, algilanan, onceki)

    def _yerel_cevir(self, ses: np.ndarray, onceki: str | None = None) -> tuple[str, str | None]:
        ipucu = stt_ipucu(onceki)
        if self.yerel == "mlx":
            import mlx_whisper
            sonuc = mlx_whisper.transcribe(ses, path_or_hf_repo=self.yerel_model, language=None,
                                           initial_prompt=ipucu, temperature=0.0)
            return sonuc["text"].strip(), sonuc.get("language")
        if self.yerel == "faster":
            parcalar, bilgi = self._fw.transcribe(ses, language=None, initial_prompt=ipucu, beam_size=1)
            return " ".join(p.text for p in parcalar).strip(), getattr(bilgi, "language", None)
        raise RuntimeError("STT motoru yok")

    def isit(self):
        """İlk istekte modelin indirilip yüklenmesini beklememek için sunucu açılırken bir kez çalıştırılır.
        Groq kullanılırken yerel model belleğe yüklenmez."""
        if self.hazir and self.motor != "groq":
            sessizlik = io.BytesIO()
            with wave.open(sessizlik, "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
                w.writeframes(np.zeros(16000, dtype=np.int16).tobytes())
            self.yaziya_cevir(sessizlik.getvalue())


# ---------- TTS ----------

FREYA_MODEL = "freyavoice/freya-tts"   # FreyaTTS-small, Apache-2.0
FREYA_HZ = 48000
_CUMLE = re.compile(r"(?<=[.!?…])\s+")


# Freya'da sesi gürültü tohumu belirler (9 = Leyla) ve hep 9 kullanılır. Ölçüm: küçük harfle
# başlayan metin ("altı taksitte…", parçalara bölünmüş "toplam…") sesi çökertip kalın/erkeksi
# yapıyor; aynı metin büyük harfle başlayınca Leyla. Bu yüzden her parça büyük harfle başlatılır.
SESLI_ORAN_MIN = 0.70   # iyi çıktılarda %87+, çökenlerde %15-59
KADIN_F0_MIN = 200.0    # Leyla ~270-300 Hz, çökenler ~100-160 Hz


def buyuk_harfle_baslat(metin: str) -> str:
    """Türkçe kurallı: i -> İ, ı -> I."""
    for i, ch in enumerate(metin):
        if ch.isalpha():
            buyuk = {"i": "İ", "ı": "I"}.get(ch, ch.upper())
            return metin[:i] + buyuk + metin[i + 1:]
    return metin


def ses_kalitesi(wav: np.ndarray, hz: int = FREYA_HZ) -> tuple[float, float]:
    """(sesli kare oranı, medyan F0 Hz). Otokorelasyonla ~10 ms; pyin'den ~100 kat hızlı."""
    adim = max(1, hz // 16000)
    y = np.asarray(wav, dtype=np.float32)
    y = y[: len(y) // adim * adim].reshape(-1, adim).mean(1)
    n, h = 640, 320  # 40 ms pencere, 20 ms kayma (16 kHz)
    if len(y) < n:
        return 0.0, 0.0
    kare = np.lib.stride_tricks.sliding_window_view(y, n)[::h]
    enerji = np.sqrt((kare ** 2).mean(1))
    aktif = enerji > max(1e-3, 0.05 * float(enerji.max()))
    if not aktif.any():
        return 0.0, 0.0
    kare = kare - kare.mean(1, keepdims=True)
    ac = np.fft.irfft(np.abs(np.fft.rfft(kare, 2 * n)) ** 2)[:, :n]
    ac = ac / (ac[:, :1] + 1e-9)
    gecikme = ac[:, 40:200]  # 80-400 Hz
    sesli = aktif & (gecikme.max(1) > 0.45)
    f0 = float(np.median(16000 / (gecikme.argmax(1)[sesli] + 40))) if sesli.any() else 0.0
    return float(sesli.sum() / aktif.sum()), f0


def leyla_mi(wav: np.ndarray, hz: int = FREYA_HZ) -> bool:
    oran, f0 = ses_kalitesi(wav, hz)
    return oran >= SESLI_ORAN_MIN and f0 >= KADIN_F0_MIN


def leyla_sentez(sentez, metin: str, steps: int, seed: int):
    """Tohum hiç değişmez (ses hep Leyla). Önce büyük harfli metin; yine çökerse noktalama
    değiştirilmiş hâli denenir, olmazsa en iyi çıkan kullanılır."""
    ana = buyuk_harfle_baslat(metin.strip())
    govde = ana.rstrip(",;:.!? ")
    denemeler = [ana] + [d for d in (govde + ".", govde + "!") if d != ana]
    en_iyi, en_iyi_puan = None, -1.0
    for d in denemeler:
        wav = sentez(d, steps=steps, seed=seed)
        oran, f0 = ses_kalitesi(wav)
        if oran >= SESLI_ORAN_MIN and f0 >= KADIN_F0_MIN:
            return wav
        puan = oran * min(1.0, f0 / KADIN_F0_MIN)
        if puan > en_iyi_puan:
            en_iyi, en_iyi_puan = wav, puan
    return en_iyi


def cumlelere_bol(metin: str) -> list[str]:
    """FreyaTTS'te akışlı (streaming) arayüz yok; uzun cevabı cümle cümle seslendiriyoruz."""
    return [c.strip() for c in _CUMLE.split(metin) if c.strip()]


def _wav_yaz(ornekler: np.ndarray, hz: int) -> bytes:
    """float32 [-1, 1] sesi 16 bit WAV baytlarına çevirir."""
    pcm = (np.clip(ornekler, -1.0, 1.0) * 32767).astype(np.int16)
    cikti = io.BytesIO()
    with wave.open(cikti, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(hz)
        w.writeframes(pcm.tobytes())
    return cikti.getvalue()


def _freya_cihazi() -> str:
    """FREYA_CIHAZ verilmemişse en hızlı cihazı seç: NVIDIA (cuda) > Apple çip (mps) > cpu."""
    istenen = os.environ.get("FREYA_CIHAZ", "").strip().lower()
    if istenen and istenen != "otomatik":
        return istenen
    os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")  # MPS'te olmayan işlem CPU'ya düşsün
    try:
        import torch
        if torch.cuda.is_available():
            return "cuda"
        if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
            return "mps"
    except Exception:
        pass
    return "cpu"


class Agiz:
    """Yazıyı konuşmaya çevirir (Text-to-Speech).

    Sıra: FreyaTTS (varsayılan) ya da EMA Lightning -> Piper (yedek) -> tarayıcının sesi.
    TTS_MOTORU ortam değişkeniyle seçilebilir: freya | ema | piper | tarayici
    """

    def __init__(self):
        self.motor = None
        self.ses = None
        istenen = os.environ.get("TTS_MOTORU", "freya")
        if istenen == "freya":
            self._freya_yukle()
        elif istenen == "ema":
            self._ema_yukle()
        if self.motor is None and istenen in ("freya", "ema", "piper"):
            self._piper_yukle()
        self._en_kur()

    # İngilizce ses: Türkçe modeller (EMA, FreyaTTS, Piper tr) İngilizceyi bozuk okuyor. Varsayılan Groq'un
    # Orpheus TTS API'si (GROQ_API_KEY ile, kurulum gerekmez); olmazsa tarayıcının İngilizce sesi.
    def _en_kur(self):
        self.en_motor = None
        self.en_hata = ""
        self.en_bekle_bitis = 0.0
        self.groq_seslendir = groq_seslendir  # testlerde sahtesiyle değiştirilir
        istenen = os.environ.get("TTS_EN_MOTORU", "").strip().lower()
        anahtar = os.environ.get("GROQ_API_KEY", "").strip().strip("\"'`").strip()
        if istenen in ("", "groq") and anahtar:
            self.en_motor = "groq"
            self.en_model = os.environ.get("TTS_EN_MODEL", "canopylabs/orpheus-v1-english").strip()
            self.en_ses = os.environ.get("TTS_EN_SES", "hannah").strip()
        elif istenen == "groq":
            print("[ses] TTS_EN_MOTORU=groq ama GROQ_API_KEY yok: İngilizceyi tarayıcı okuyacak.")

    def _konus_en(self, metin: str) -> bytes | None:
        import time as _t
        metin = ingilizce_seslendirmeye_hazirla(metin)
        if self.en_motor != "groq" or not metin or _t.time() < self.en_bekle_bitis:
            return None  # tarayıcı İngilizce sesiyle okur
        try:
            return wavlari_birlestir([self.groq_seslendir(p, self.en_model, self.en_ses) for p in _parcala(metin)],
                                     kirp=True)
        except Exception as e:
            kod = getattr(e, "kod", 0)
            mesaj = str(e)
            if "terms" in mesaj.lower():
                self.en_hata = ("Groq'ta Orpheus modelinin kullanım şartları onaylanmamış: "
                                "https://console.groq.com/playground?model=canopylabs%2Forpheus-v1-english")
                self.en_bekle_bitis = _t.time() + 600
            elif kod == 429:
                self.en_hata = "Groq TTS kotası doldu"
                self.en_bekle_bitis = _t.time() + max(getattr(e, "bekleme", 0), 60)
            else:
                self.en_hata = mesaj[:200]
            print(f"[ses] İngilizce TTS hatası, tarayıcı sesine düşüldü: {mesaj[:300]}")
            return None

    def _freya_yukle(self):
        # FreyaTTS pip paketi değil; repo projenin içine klonlanıyor (README'ye bak).
        repo = KOK / "FreyaTTS"
        if repo.exists() and str(repo) not in sys.path:
            sys.path.insert(0, str(repo))
        try:
            from freyatts import FreyaTTS
        except ImportError:
            print("[ses] FreyaTTS bulunamadı (FreyaTTS klasörü yok ya da bağımlılıklar eksik). Piper denenecek.")
            return
        model_adi = os.environ.get("FREYA_MODEL", FREYA_MODEL)
        cihaz = _freya_cihazi()
        try:
            try:
                self.ses = FreyaTTS.from_pretrained(model_adi, device=cihaz)
            except Exception:
                if cihaz == "cpu":
                    raise
                print(f"[ses] FreyaTTS {cihaz} üzerinde açılamadı, CPU'ya geçiliyor")
                cihaz = "cpu"
                self.ses = FreyaTTS.from_pretrained(model_adi, device=cihaz)
        except Exception as e:
            print(f"[ses] FreyaTTS yüklenemedi: {e!r}. Piper denenecek.")
            return
        # FreyaTTS'in kendi tekrar denemesi başka tohumlara (10-12, erkek sesler) geçiyordu: kapalı.
        # Yerine tohum hep 9 (Leyla) + büyük harf + hızlı çöküş kontrolü (leyla_sentez).
        self.ses._voiced_ok = lambda wav: True
        _asil = self.ses._synth_one
        self.ses._synth_one = lambda metin, steps=32, seed=None: leyla_sentez(
            _asil, metin, steps, self.ses.seed if seed is None else seed)
        # FreyaTTS sesi gürültüden adım adım "temizleyerek" üretir: az adım = hızlı, çok adım = biraz daha temiz ses.
        try:  # "4.5" gibi küsuratlı ya da hatalı değerde çökmesin
            self.freya_adim = max(1, round(float(os.environ.get("FREYA_ADIM", "16"))))
        except ValueError:
            print("[ses] FREYA_ADIM sayı değil, 16 kullanılıyor.")
            self.freya_adim = 16
        self.freya_cihaz = cihaz
        self.motor = "freya"
        try:
            self.ses.synthesize("Merhaba.", steps=self.freya_adim)  # ısınma
            print(f"[ses] FreyaTTS hazır ({cihaz}, {self.freya_adim} adım)")
        except Exception as e:
            print(f"[ses] FreyaTTS ısınma başarısız ({cihaz}): {e!r}")

    def _ema_yukle(self):
        # EMA Lightning: isteğe bağlı pip paketi (pip install ema-lightning), ağırlıklar ~34 MB HF'den iner.
        try:
            from ema_lightning import EMA
        except ImportError:
            print("[ses] EMA Lightning kurulu değil (pip install ema-lightning). Piper denenecek.")
            return
        # Ölçüm (M1): EMA küçük bir model; CPU'da mps'ten hızlı (selamlama 0,25 s'ye 1,1 s), yüklemesi de
        # 1 s'ye 11 s. Bu yüzden otomatikte NVIDIA varsa cuda, yoksa cpu; mps yalnızca EMA_CIHAZ=mps ile.
        cihaz = os.environ.get("EMA_CIHAZ", "").strip().lower() or "otomatik"
        if cihaz == "otomatik":
            cihaz = "cuda" if _freya_cihazi() == "cuda" else "cpu"
        try:
            try:
                self.ses = EMA(device=cihaz)
                self.ses.say("Merhaba.", seed=self.ema_tohum)  # ısınma; mps'te bir sorun varsa burada çıkar
            except Exception:
                if cihaz == "cpu":
                    raise
                print(f"[ses] EMA Lightning {cihaz} üzerinde çalışmadı, CPU'ya geçiliyor")
                cihaz = "cpu"
                self.ses = EMA(device=cihaz)
                self.ses.say("Merhaba.", seed=self.ema_tohum)
        except Exception as e:
            print(f"[ses] EMA Lightning yüklenemedi: {e!r}. Piper denenecek.")
            self.ses = None
            return
        self.ema_cihaz = cihaz
        self.motor = "ema"
        print(f"[ses] EMA Lightning hazır ({cihaz})")

    @property
    def ema_tohum(self) -> int:
        """EMA her çağrıda rastgele tohum seçiyor; sabit tohum = her cümlede aynı ses."""
        try:
            return int(os.environ.get("EMA_TOHUM", "1"))
        except ValueError:
            return 1

    def _piper_yukle(self):
        ad = os.environ.get("PIPER_SES", "tr_TR-dfki-medium")
        yol = KOK / "sesler" / f"{ad}.onnx"
        try:
            try:
                from piper_tts import PiperVoice  # yeni paket adı (piper-tts 1.9+)
            except ImportError:
                from piper import PiperVoice
        except ImportError:
            print("[ses] Piper kurulu değil: tarayıcının kendi sesi kullanılacak.")
            return
        if yol.exists():
            self.ses = PiperVoice.load(str(yol))
            self.motor = "piper"
        else:
            print(f"[ses] Piper ses modeli yok: {yol}. Tarayıcının kendi sesi kullanılacak.")

    @property
    def hazir(self) -> bool:
        return self.motor is not None

    def konus(self, metin: str, dil: str = "tr") -> bytes | None:
        """Metni WAV ses baytlarına çevirir. Hiçbir motor yoksa None döner (tarayıcı okur)."""
        if dil == "en":
            return self._konus_en(metin)
        metin = seslendirmeye_hazirla(metin)
        if self.motor == "freya":
            # Her cümle ayrı seslendirilir: tek parça verilince modelin süre tahmini kısa kalıp
            # cümleyi sıkıştırıyor ("ben Melodi" -> "de hoş gel"). Uzun cümleyi FreyaTTS kendisi böler.
            cumleler = cumlelere_bol(metin)
            if not cumleler:
                return None
            es = np.zeros(int(0.25 * FREYA_HZ), dtype=np.float32)
            parcalar = []
            for c in cumleler:
                parcalar += [np.asarray(self.ses.synthesize(c, steps=self.freya_adim), dtype=np.float32), es]
            return _wav_yaz(np.concatenate(parcalar[:-1]), FREYA_HZ)
        if self.motor == "ema":
            # Rakamları EMA kendi normalleştiricisiyle okuyor; tarih/saat/son 4 hane gibi bizim
            # kurallarımız seslendirmeye_hazirla'da yazıya döndüğü için çift dönüşüm olmuyor.
            if not metin.strip():
                return None
            konusma = self.ses.say(metin, seed=self.ema_tohum)
            return _wav_yaz(np.asarray(konusma.audio, dtype=np.float32), int(konusma.sample_rate))
        if self.motor == "piper":
            cikti = io.BytesIO()
            with wave.open(cikti, "wb") as w:
                self.ses.synthesize_wav(metin, w)
            return cikti.getvalue()
        return None
