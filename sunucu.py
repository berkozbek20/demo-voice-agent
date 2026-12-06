"""Web sunucusu: tarayıcıdaki arayüzü sunar ve her konuşma turunu yönetir.

Bir tur: ses (WAV) -> STT -> ajan (Gemini + araçlar) -> TTS -> ses
Her adımın süresi ölçülür ve kayitlar/cagrilar.jsonl dosyasına yazılır.

Çalıştırma:  uvicorn sunucu:app --port 8000   ->  http://localhost:8000
"""

import sys

# Windows konsolu Türkçe karakterlerde hata vermesin diye çıktıyı UTF-8'e çeviriyoruz.
for _akis in (sys.stdout, sys.stderr):
    if hasattr(_akis, "reconfigure"):
        _akis.reconfigure(encoding="utf-8", errors="replace")

import base64
import json
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

load_dotenv()

from ajan.beyin import Ajan  # noqa: E402  (.env yüklendikten sonra)
from ajan.ses import Agiz, Kulak  # noqa: E402
from magaza.kurallar import Magaza, kvkk_maskele  # noqa: E402
from magaza.veri import veritabani_olustur  # noqa: E402

KOK = Path(__file__).parent
KAYIT = KOK / "kayitlar" / "cagrilar.jsonl"

magaza = Magaza(veritabani_olustur())
kulak = Kulak()
agiz = Agiz()
oturumlar: dict[str, Ajan] = {}


@asynccontextmanager
async def yasam_dongusu(_app):
    print(f"[sunucu] STT: {kulak.motor or 'yok'} | TTS: {agiz.motor or 'tarayıcı'}")
    try:
        kulak.isit()  # Whisper modelini ilk istekten önce yükle
    except Exception as e:
        print(f"[sunucu] Whisper ısıtılamadı: {e!r}")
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
        "kullanici": kvkk_maskele(kullanici),
        "ajan": tur.cevap,
        "araclar": [c["ad"] for c in tur.arac_cagrilari],
        "dogrulandi": ajan.oturum.dogrulandi,
        "aktarildi": ajan.oturum.aktarildi,
        "sureler_ms": sureler,
    }
    with KAYIT.open("a", encoding="utf-8") as f:
        f.write(json.dumps(satir, ensure_ascii=False) + "\n")


def _tur_isle(oturum_id: str, metin: str, stt_ms: int = 0) -> dict:
    ajan = _ajan(oturum_id)
    tur = ajan.cevapla(metin)
    bas = time.perf_counter()
    ses = agiz.konus(tur.cevap)
    tts_ms = round((time.perf_counter() - bas) * 1000)
    sureler = {"stt": stt_ms, "llm": tur.llm_ms, "tts": tts_ms, "toplam": stt_ms + tur.llm_ms + tts_ms}
    _kaydet(oturum_id, ajan, metin, tur, sureler)
    return {
        "kullanici": metin,
        "cevap": tur.cevap,
        "ses": base64.b64encode(ses).decode() if ses else None,
        "araclar": [{"ad": c["ad"], "args": c["args"], "sonuc": c["sonuc"]} for c in tur.arac_cagrilari],
        "sureler_ms": sureler,
        "durum": {"dogrulandi": ajan.oturum.dogrulandi, "musteri": ajan.oturum.musteri_adi,
                  "aktarildi": ajan.oturum.aktarildi},
    }


@app.get("/")
def ana_sayfa():
    return FileResponse(KOK / "web" / "index.html")


@app.post("/api/oturum")
def oturum_ac():
    """Yeni çağrı başlatır ve karşılama mesajını döner."""
    oturum_id = uuid.uuid4().hex
    ajan = Ajan(magaza)
    oturumlar[oturum_id] = ajan
    karsilama = ajan.selamla()
    ses = agiz.konus(karsilama)
    return {"oturum_id": oturum_id, "cevap": karsilama,
            "ses": base64.b64encode(ses).decode() if ses else None,
            "stt_hazir": kulak.hazir, "tts_motoru": agiz.motor or "tarayıcı"}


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
    _ajan(oturum_id)
    bas = time.perf_counter()
    metin = kulak.yaziya_cevir(ses.file.read())
    stt_ms = round((time.perf_counter() - bas) * 1000)
    if not metin:
        return {"kullanici": "", "cevap": "", "ses": None, "araclar": [], "sureler_ms": {"stt": stt_ms}}
    return _tur_isle(oturum_id, metin, stt_ms)


@app.get("/api/istatistik")
def istatistik():
    """Basit panel verisi: kaç tur, ortalama gecikmeler, aktarım sayısı."""
    if not KAYIT.exists():
        return {"tur": 0}
    satirlar = [json.loads(s) for s in KAYIT.read_text(encoding="utf-8").splitlines() if s.strip()]
    ort = lambda k: round(sum(s["sureler_ms"].get(k, 0) for s in satirlar) / len(satirlar)) if satirlar else 0
    return {
        "tur": len(satirlar),
        "oturum": len({s["oturum"] for s in satirlar}),
        "ortalama_ms": {k: ort(k) for k in ("stt", "llm", "tts", "toplam")},
        "aktarilan_oturum": len({s["oturum"] for s in satirlar if s["aktarildi"]}),
        "arac_kullanimi": {a: sum(a in s["araclar"] for s in satirlar)
                           for a in sorted({a for s in satirlar for a in s["araclar"]})},
    }
