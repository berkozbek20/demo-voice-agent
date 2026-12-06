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

KOK = Path(__file__).resolve().parent.parent
# Whisper'a alan kelimelerini önceden vermek, marka ve terimleri doğru yazmasına yardım eder.
STT_IPUCU = "Nota Müzik. Sipariş numaram 10234. Taksit, iade, Yamaha, Fender, Roland, Pearl, Korg, ukulele."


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


_PARA = re.compile(r"(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d{1,2}))?\s*(?:TL|₺|lira)\b")
# Harfe bitişik rakamlar (F310, FP-30X gibi model adları) olduğu gibi bırakılır.
_SAYI = re.compile(r"(?<![\w-])(?:\d{1,3}(?:\.\d{3})+|\d+)(?![\w-])")


def seslendirmeye_hazirla(metin: str) -> str:
    """'44.100 TL' -> 'kırk dört bin yüz lira'. Piper rakamları her zaman doğru okumadığı için."""
    def para(m):
        lira = sayi_oku(int(m.group(1).replace(".", "")))
        if m.group(2):
            kurus = int(m.group(2).ljust(2, "0"))
            return f"{lira} lira {sayi_oku(kurus)} kuruş" if kurus else f"{lira} lira"
        return f"{lira} lira"
    metin = _PARA.sub(para, metin)
    metin = re.sub(r"%\s*(\d+)", lambda m: f"yüzde {m.group(1)}", metin)
    metin = _SAYI.sub(lambda m: sayi_oku(int(m.group().replace(".", ""))), metin)
    return metin.replace("*", "")


# ---------- STT ----------

class Kulak:
    """Konuşmayı yazıya çevirir (Speech-to-Text)."""

    def __init__(self):
        self.motor = None
        self.model = None
        try:
            import mlx_whisper  # noqa: F401  (Apple çipli Mac)
            self.motor = "mlx"
            self.model = os.environ.get("STT_MODEL", "mlx-community/whisper-large-v3-turbo")
        except ImportError:
            try:
                from faster_whisper import WhisperModel
                self.motor = "faster"
                # Windows/Linux: NVIDIA GPU varsa "cuda" seçilebilir; varsayılan CPU'da int8 (her bilgisayarda çalışır).
                cihaz = os.environ.get("STT_CIHAZ", "cpu")
                self._fw = WhisperModel(os.environ.get("STT_MODEL_CPU", "small"), device=cihaz,
                                        compute_type="float16" if cihaz == "cuda" else "int8")
            except ImportError:
                print("[ses] Whisper kurulu değil: sesli giriş kapalı, yazıyla konuşulabilir.")

    @property
    def hazir(self) -> bool:
        return self.motor is not None

    def yaziya_cevir(self, wav_baytlari: bytes) -> str:
        """Tarayıcıdan gelen 16 kHz, tek kanal WAV sesini yazıya çevirir."""
        with wave.open(io.BytesIO(wav_baytlari)) as w:
            ses = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
        if ses.size < 1600:  # 0,1 saniyeden kısa
            return ""
        if self.motor == "mlx":
            import mlx_whisper
            sonuc = mlx_whisper.transcribe(ses, path_or_hf_repo=self.model, language="tr",
                                           initial_prompt=STT_IPUCU, temperature=0.0)
            return sonuc["text"].strip()
        if self.motor == "faster":
            parcalar, _ = self._fw.transcribe(ses, language="tr", initial_prompt=STT_IPUCU, beam_size=1)
            return " ".join(p.text for p in parcalar).strip()
        raise RuntimeError("STT motoru yok")

    def isit(self):
        """İlk istekte modelin indirilip yüklenmesini beklememek için sunucu açılırken bir kez çalıştırılır."""
        if self.hazir:
            sessizlik = io.BytesIO()
            with wave.open(sessizlik, "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
                w.writeframes(np.zeros(16000, dtype=np.int16).tobytes())
            self.yaziya_cevir(sessizlik.getvalue())


# ---------- TTS ----------

FREYA_MODEL = "freyavoice/freya-tts"   # FreyaTTS-small, Apache-2.0
FREYA_HZ = 48000
_CUMLE = re.compile(r"(?<=[.!?…])\s+")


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


class Agiz:
    """Yazıyı konuşmaya çevirir (Text-to-Speech).

    Sıra: FreyaTTS (varsayılan) -> Piper (yedek) -> tarayıcının sesi.
    TTS_MOTORU ortam değişkeniyle seçilebilir: freya | piper | tarayici
    """

    def __init__(self):
        self.motor = None
        self.ses = None
        istenen = os.environ.get("TTS_MOTORU", "freya")
        if istenen == "freya":
            self._freya_yukle()
        if self.motor is None and istenen in ("freya", "piper"):
            self._piper_yukle()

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
        try:
            cihaz = os.environ.get("FREYA_CIHAZ", "cpu")  # NVIDIA GPU varsa (Windows/Linux) cuda; Mac'te cpu
            self.ses = FreyaTTS.from_pretrained(os.environ.get("FREYA_MODEL", FREYA_MODEL), device=cihaz)
            self.freya_adim = int(os.environ.get("FREYA_ADIM", "32"))  # az adım = hızlı, biraz daha düşük kalite
            self.motor = "freya"
        except Exception as e:
            print(f"[ses] FreyaTTS yüklenemedi: {e!r}. Piper denenecek.")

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

    def konus(self, metin: str) -> bytes | None:
        """Metni WAV ses baytlarına çevirir. Hiçbir motor yoksa None döner."""
        metin = seslendirmeye_hazirla(metin)
        if self.motor == "freya":
            parcalar = []
            sessizlik = np.zeros(int(FREYA_HZ * 0.15), dtype=np.float32)  # cümleler arası kısa es
            for cumle in cumlelere_bol(metin):
                parcalar += [np.asarray(self.ses.synthesize(cumle, steps=self.freya_adim), dtype=np.float32), sessizlik]
            return _wav_yaz(np.concatenate(parcalar), FREYA_HZ) if parcalar else None
        if self.motor == "piper":
            cikti = io.BytesIO()
            with wave.open(cikti, "wb") as w:
                self.ses.synthesize_wav(metin, w)
            return cikti.getvalue()
        return None
