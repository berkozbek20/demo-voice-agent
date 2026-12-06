"""Web sunucusunun uçtan uca testi (sahte modelle, Whisper/Piper olmadan)."""

import os

os.environ.setdefault("GEMINI_API_KEY", "test-anahtari")

from fastapi.testclient import TestClient  # noqa: E402

import sunucu  # noqa: E402
from testler.test_ajan import SahteModel, yanit_arac, yanit_metin  # noqa: E402


def test_oturum_ve_metin_turu(tmp_path, monkeypatch):
    monkeypatch.setattr(sunucu, "KAYIT", tmp_path / "cagrilar.jsonl")
    with TestClient(sunucu.app) as c:
        assert c.get("/").status_code == 200
        r = c.post("/api/oturum").json()
        oid = r["oturum_id"]
        assert "Melodi" in r["cevap"]
        sunucu.oturumlar[oid].istemci = SahteModel([
            yanit_arac("urun_ara", {"sorgu": "ukulele"}),
            yanit_metin("Kala soprano ukulele 2.800 TL, stokta var."),
        ])
        r = c.post("/api/metin", json={"oturum_id": oid, "metin": "Ukulele var mı? Numaram 05321234567"}).json()
        assert r["cevap"].startswith("Kala")
        assert r["araclar"][0]["ad"] == "urun_ara"
        assert set(r["sureler_ms"]) == {"stt", "llm", "tts", "toplam"}
        # Kayıtta kullanıcının telefon numarası maskeli olmalı
        kayit = (tmp_path / "cagrilar.jsonl").read_text(encoding="utf-8")
        assert "05321234567" not in kayit and "*******4567" in kayit
        ist = c.get("/api/istatistik").json()
        assert ist["tur"] == 1 and ist["arac_kullanimi"] == {"urun_ara": 1}


def test_bilinmeyen_oturum_404():
    with TestClient(sunucu.app) as c:
        assert c.post("/api/metin", json={"oturum_id": "yok", "metin": "selam"}).status_code == 404
