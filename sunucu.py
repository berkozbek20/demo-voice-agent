"""Web sunucusu: tarayıcıdaki arayüzü sunar ve her konuşma turunu yönetir.

Bir tur: ses (WAV) -> STT -> ajan (Gemini/Groq + araçlar) -> TTS -> ses
Her adımın süresi ölçülür ve kayitlar/cagrilar.jsonl dosyasına yazılır.

/api/akis cevabı akışlı (NDJSON, satır satır JSON) döner: model bir cümleyi bitirir
bitirmez seslendirilip gönderilir, tarayıcı ilk cümleyi çalarken gerisi üretilir.

Çalıştırma:  uvicorn sunucu:app --port 8000   ->  http://localhost:8000
"""

import sys

# Windows konsolu Türkçe karakterlerde hata vermesin diye çıktıyı UTF-8'e çeviriyoruz.
for _akis in (sys.stdout, sys.stderr):
    if hasattr(_akis, "reconfigure"):
        _akis.reconfigure(encoding="utf-8", errors="replace")

import base64
import json
import queue
import threading
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

load_dotenv()

from ajan.beyin import Ajan  # noqa: E402  (.env yüklendikten sonra)
from ajan.dil import metin_dili  # noqa: E402
from ajan.ses import Agiz, Kulak  # noqa: E402
from magaza.kurallar import Magaza, kart_numarasi_ayikla, kvkk_maskele  # noqa: E402
from magaza.veri import veritabani_olustur  # noqa: E402

KOK = Path(__file__).parent
KAYIT = KOK / "kayitlar" / "cagrilar.jsonl"

magaza = Magaza(veritabani_olustur())
kulak = Kulak()
agiz = Agiz()
oturumlar: dict[str, Ajan] = {}
# Araç çağrılırken sessizlik olmasın diye söylenen ara cümle, dile göre
ARA_CUMLELER = {"tr": "Hemen bakıyorum.", "en": "One moment, let me check."}
ARA_CUMLE = ARA_CUMLELER["tr"]
_ara_ses: dict[str, bytes | None] = {}
# Karşılamanın ardından İngilizce konuşan arayan için kısa bir cümle. Karşılama turunun dili konuşmanın
# dilini belirlemez: dil ilk kullanıcı cümlesinden algılanır (varsayılan Türkçe).
KARSILAMA_EN = "Hello, you can also speak English."
_karsilama_ses: dict[str, bytes | None] = {}


def karsilama_sesi(metin: str, dil: str) -> bytes | None:
    """Karşılama cümlelerini bir kez seslendirip önbellekte tutar (her aramada beklenmesin)."""
    anahtar = f"{dil}:{metin}"
    if _karsilama_ses.get(anahtar) is None:
        _karsilama_ses[anahtar] = agiz.konus(metin, dil)
    return _karsilama_ses[anahtar]


def ara_cumle_sesi(dil: str = "tr") -> bytes | None:
    """Ara cümleyi dil başına bir kez seslendirip önbellekte tutar (İngilizce ses alınamadıysa
    tekrar denenir; o sırada tarayıcı okur)."""
    if _ara_ses.get(dil) is None:
        _ara_ses[dil] = agiz.konus(ARA_CUMLELER[dil], dil)
    return _ara_ses[dil]


@asynccontextmanager
async def yasam_dongusu(_app):
    print(f"[sunucu] STT: {kulak.motor or 'yok'} | TTS: {agiz.motor or 'tarayıcı'}")
    try:
        kulak.isit()  # Whisper modelini ilk istekten önce yükle
    except Exception as e:
        print(f"[sunucu] Whisper ısıtılamadı: {e!r}")
    try:  # karşılama ve ara cümleler önceden seslendirilir (Türkçe EMA, İngilizce Groq)
        ara_cumle_sesi()
        ara_cumle_sesi("en")
        karsilama_sesi(Ajan.KARSILAMA, "tr")
        karsilama_sesi(KARSILAMA_EN, "en")
    except Exception as e:
        print(f"[sunucu] Karşılama/ara cümle seslendirilemedi: {e!r}")
    yield


app = FastAPI(title="Melodi: Nota Müzik sesli asistanı", lifespan=yasam_dongusu)


def _ajan(oturum_id: str) -> Ajan:
    if oturum_id not in oturumlar:
        raise HTTPException(404, "Oturum bulunamadı, sayfayı yenileyin.")
    return oturumlar[oturum_id]


def _kaydet(oturum_id: str, ajan: Ajan, kullanici: str, tur, sureler: dict):
    """Her turu denetim kaydına yazar. Kullanıcının söylediği de maskelenir (KVKK)."""
    KAYIT.parent.mkdir(exist_ok=True)
    satir = {
        "zaman": datetime.now().isoformat(timespec="seconds"),
        "oturum": oturum_id,
        "kullanici": kart_numarasi_ayikla(kvkk_maskele(kullanici))[0],
        "ajan": tur.cevap,
        "araclar": [c["ad"] for c in tur.arac_cagrilari],
        "dil": getattr(tur, "dil", "tr"),
        "dogrulandi": ajan.oturum.dogrulandi,
        "aktarildi": ajan.oturum.aktarildi,
        "sureler_ms": sureler,
    }
    with KAYIT.open("a", encoding="utf-8") as f:
        f.write(json.dumps(satir, ensure_ascii=False) + "\n")


def _tur_isle(oturum_id: str, metin: str, stt_ms: int = 0, dil: str | None = None) -> dict:
    ajan = _ajan(oturum_id)
    tur = ajan.cevapla(metin, dil or metin_dili(metin, ajan.dil))
    bas = time.perf_counter()
    ses = agiz.konus(tur.cevap, tur.dil)
    tts_ms = round((time.perf_counter() - bas) * 1000)
    sureler = {"stt": stt_ms, "llm": tur.llm_ms, "tts": tts_ms, "toplam": stt_ms + tur.llm_ms + tts_ms}
    _kaydet(oturum_id, ajan, metin, tur, sureler)
    return {
        "kullanici": kart_numarasi_ayikla(kvkk_maskele(metin))[0],
        "cevap": tur.cevap,
        "ses": base64.b64encode(ses).decode() if ses else None,
        "araclar": [{"ad": c["ad"], "args": c["args"], "sonuc": c["sonuc"]} for c in tur.arac_cagrilari],
        "sureler_ms": sureler,
        "dil": tur.dil,
        "durum": {"dogrulandi": ajan.oturum.dogrulandi, "musteri": ajan.oturum.musteri_adi,
                  "aktarildi": ajan.oturum.aktarildi},
    }


@app.get("/")
def ana_sayfa():
    return FileResponse(KOK / "web" / "index.html")


@app.post("/api/sifirla")
def demo_sifirla():
    """Demo verisini ilk hâline döndürür (video çekiminde tekrar çekim için): iptal, iade, adres,
    randevu gibi değişiklikler silinir, açık oturumlar kapanır."""
    magaza.db = veritabani_olustur()
    oturumlar.clear()
    return {"sifirlandi": True}


@app.post("/api/oturum")
def oturum_ac():
    """Yeni çağrı başlatır ve karşılama mesajını döner."""
    oturum_id = uuid.uuid4().hex
    ajan = Ajan(magaza)
    oturumlar[oturum_id] = ajan
    karsilama = ajan.selamla()
    ses = karsilama_sesi(karsilama, "tr")
    ses_en = karsilama_sesi(KARSILAMA_EN, "en")
    return {"oturum_id": oturum_id, "cevap": karsilama,
            "ses": base64.b64encode(ses).decode() if ses else None,
            "cevap_en": KARSILAMA_EN, "ses_en": _b64(ses_en),
            "stt_hazir": kulak.hazir, "stt_motoru": kulak.etiket, "tts_motoru": agiz.motor or "tarayıcı",
            "tts_en_motoru": agiz.en_motor or "tarayıcı", "llm_motoru": ajan.motor.ad}


class MetinIstegi(BaseModel):
    oturum_id: str
    metin: str


@app.post("/api/metin")
def metin_turu(istek: MetinIstegi):
    metin = istek.metin.strip()
    if not metin:
        raise HTTPException(400, "Boş mesaj")
    return _tur_isle(istek.oturum_id, metin[:1000])


@app.post("/api/ses")
def ses_turu(oturum_id: str = Form(...), ses: UploadFile = File(...)):
    if not kulak.hazir:
        raise HTTPException(503, "Whisper kurulu değil, yazıyla deneyin.")
    ajan = _ajan(oturum_id)
    bas = time.perf_counter()
    metin, dil = kulak.yaziya_cevir_dilli(ses.file.read(), ajan.dil)
    stt_ms = round((time.perf_counter() - bas) * 1000)
    if not metin:
        return {"kullanici": "", "cevap": "", "ses": None, "araclar": [], "sureler_ms": {"stt": stt_ms}}
    return _tur_isle(oturum_id, metin, stt_ms, dil)


def _b64(ses: bytes | None):
    return base64.b64encode(ses).decode() if ses else None


def _satir(olay: dict) -> bytes:
    return (json.dumps(olay, ensure_ascii=False) + "\n").encode("utf-8")


@app.post("/api/akis")
def akis_turu(oturum_id: str = Form(...), metin: str | None = Form(None), ses: UploadFile | None = File(None)):
    """Akışlı tur. Olaylar (her satır bir JSON):
    kullanici {metin} -> arac {ad, args, sonuc} -> cumle {metin, ses} ... -> bitti {durum, sureler_ms}"""
    ajan = _ajan(oturum_id)
    bas = time.perf_counter()
    ses_baytlari = ses.file.read() if ses is not None else None
    if ses_baytlari is not None and not kulak.hazir:
        raise HTTPException(503, "Whisper kurulu değil, yazıyla deneyin.")
    if ses_baytlari is None and not (metin or "").strip():
        raise HTTPException(400, "Boş mesaj")

    def uret():
        nonlocal metin
        stt_ms = 0
        dil = None
        if ses_baytlari is not None:
            metin, dil = kulak.yaziya_cevir_dilli(ses_baytlari, ajan.dil)
            stt_ms = round((time.perf_counter() - bas) * 1000)
        metin = (metin or "").strip()[:1000]
        if dil is None:  # klavyeyle yazılan tur: dil metinden tahmin edilir
            dil = metin_dili(metin, ajan.dil)
        # Ekranda ve kayıtta kart/telefon numarası görünmesin (ajan da maskeli metni alır)
        gorunen = kart_numarasi_ayikla(kvkk_maskele(metin))[0]
        yield _satir({"tip": "kullanici", "metin": gorunen, "dil": dil})
        if not metin:
            yield _satir({"tip": "bitti", "durum": None, "sureler_ms": {"stt": stt_ms}})
            return

        # Model ayrı bir iş parçacığında çalışır; biz cümleleri seslendirirken o sonraki cümleleri yazar.
        kuyruk: queue.Queue = queue.Queue()

        def model_calistir():
            try:
                for olay in ajan.akis(metin, dil):
                    kuyruk.put(olay)
            except Exception as e:  # ajan kendi hatalarını yakalar; bu sadece emniyet
                print(f"[sunucu] Akış hatası: {e!r}")
                kuyruk.put({"tip": "tur", "tur": None})

        threading.Thread(target=model_calistir, daemon=True).start()
        tts_ms, ilk_ses_ms, tur, ara_dendi, cumle_var = 0, None, None, False, False
        while True:
            olay = kuyruk.get()
            if olay["tip"] == "tur":
                tur = olay["tur"]
                break
            if olay["tip"] == "arac_basladi":
                if not cumle_var and not ara_dendi:  # henüz bir şey söylenmediyse "Hemen bakıyorum."
                    ara_dendi = True
                    satir = _satir({"tip": "cumle", "metin": ARA_CUMLELER[dil], "ses": _b64(ara_cumle_sesi(dil)),
                                    "ara": True, "dil": dil})
                    ilk_ses_ms = ilk_ses_ms or round((time.perf_counter() - bas) * 1000)
                    yield satir
                continue
            if olay["tip"] == "arac":
                yield _satir({"tip": "arac", "ad": olay["ad"], "args": olay["args"], "sonuc": olay["sonuc"]})
                continue
            if olay["tip"] == "cumle":
                t = time.perf_counter()
                try:
                    cumle_sesi = agiz.konus(olay["metin"], dil)
                except Exception as e:  # tek cümlenin hatası konuşmayı kesmesin
                    print(f"[ses] seslendirme hatası: {e!r} | {olay['metin'][:60]}")
                    cumle_sesi = None
                tts_ms += round((time.perf_counter() - t) * 1000)
                cumle_var = True
                satir = _satir({"tip": "cumle", "metin": olay["metin"], "ses": _b64(cumle_sesi), "dil": dil})
                ilk_ses_ms = ilk_ses_ms or round((time.perf_counter() - bas) * 1000)
                yield satir
        if tur is None:
            yield _satir({"tip": "bitti", "durum": None, "sureler_ms": {"stt": stt_ms}})
            return
        toplam = round((time.perf_counter() - bas) * 1000)
        sureler = {"stt": stt_ms, "llm": tur.llm_ms, "tts": tts_ms, "ilk_ses": ilk_ses_ms or toplam, "toplam": toplam}
        _kaydet(oturum_id, ajan, metin, tur, sureler)
        yield _satir({"tip": "bitti", "sureler_ms": sureler, "dil": dil, "tts_en_hata": agiz.en_hata or None,
                      "durum": {"dogrulandi": ajan.oturum.dogrulandi, "musteri": ajan.oturum.musteri_adi,
                                "aktarildi": ajan.oturum.aktarildi}})

    return StreamingResponse(uret(), media_type="application/x-ndjson")


@app.get("/api/istatistik")
def istatistik():
    """Basit panel verisi: kaç tur, ortalama gecikmeler, aktarım sayısı."""
    if not KAYIT.exists():
        return {"tur": 0}
    satirlar = [json.loads(s) for s in KAYIT.read_text(encoding="utf-8").splitlines() if s.strip()]
    def ort(k):  # eski kayıtlarda olmayan ölçümler (ör. ilk_ses) ortalamayı sıfıra çekmesin
        degerler = [s["sureler_ms"][k] for s in satirlar if k in s["sureler_ms"]]
        return round(sum(degerler) / len(degerler)) if degerler else None
    return {
        "tur": len(satirlar),
        "oturum": len({s["oturum"] for s in satirlar}),
        "ortalama_ms": {k: ort(k) for k in ("stt", "llm", "tts", "ilk_ses", "toplam")},
        "aktarilan_oturum": len({s["oturum"] for s in satirlar if s["aktarildi"]}),
        "arac_kullanimi": {a: sum(a in s["araclar"] for s in satirlar)
                           for a in sorted({a for s in satirlar for a in s["araclar"]})},
    }
