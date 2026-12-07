"""Web sunucusunun uçtan uca testi (sahte modelle, Whisper/Piper olmadan)."""

import os

os.environ.setdefault("GEMINI_API_KEY", "test-anahtari")
# Testte gerçek Whisper ve FreyaTTS yüklenmesin (indirme ve yükleme dakikalar sürer)
os.environ["STT_MOTORU"] = "kapali"
os.environ["TTS_MOTORU"] = "tarayici"
os.environ["TTS_EN_MOTORU"] = "tarayici"  # İngilizce ses için Groq TTS API'sine gidilmesin
# .env'de Groq seçili olsa bile testler sahte Gemini ile ve internete çıkmadan çalışsın
os.environ["LLM_MOTORU"] = "gemini"

from fastapi.testclient import TestClient  # noqa: E402

import sunucu  # noqa: E402
from testler.test_ajan import SahteModel, yanit_arac, yanit_metin  # noqa: E402


def test_oturum_ve_metin_turu(tmp_path, monkeypatch):
    monkeypatch.setattr(sunucu, "KAYIT", tmp_path / "cagrilar.jsonl")
    with TestClient(sunucu.app) as c:
        assert c.get("/").status_code == 200
        r = c.post("/api/oturum").json()
        oid = r["oturum_id"]
        assert "Melodi" in r["cevap"] and r["cevap_en"].startswith("Hello")
        assert sunucu.oturumlar[oid].dil == "tr"  # karşılama konuşma dilini belirlemez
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


def test_akisli_tur_olaylari(tmp_path, monkeypatch):
    import json

    monkeypatch.setattr(sunucu, "KAYIT", tmp_path / "cagrilar.jsonl")
    with TestClient(sunucu.app) as c:
        oid = c.post("/api/oturum").json()["oturum_id"]
        sunucu.oturumlar[oid].istemci = SahteModel([
            yanit_arac("urun_ara", {"sorgu": "ukulele"}),
            yanit_metin("Kala soprano ukulele 2.800 TL. Stokta var, ister misiniz?"),
        ])
        r = c.post("/api/akis", data={"oturum_id": oid, "metin": "Ukulele var mı?"})
        olaylar = [json.loads(s) for s in r.text.splitlines()]
        assert [o["tip"] for o in olaylar] == ["kullanici", "cumle", "arac", "cumle", "cumle", "bitti"]
        assert olaylar[1]["metin"] == sunucu.ARA_CUMLE and olaylar[1]["ara"]
        assert olaylar[3]["metin"] == "Kala soprano ukulele 2.800 TL."
        assert {"stt", "llm", "tts", "ilk_ses", "toplam"} == set(olaylar[-1]["sureler_ms"])
        ist = c.get("/api/istatistik").json()
        assert ist["tur"] == 1 and ist["ortalama_ms"]["ilk_ses"] is not None


def test_ingilizce_akis_dil_olaylari_ve_ingilizce_ara_cumle(tmp_path, monkeypatch):
    import json

    monkeypatch.setattr(sunucu, "KAYIT", tmp_path / "cagrilar.jsonl")
    with TestClient(sunucu.app) as c:
        oid = c.post("/api/oturum").json()["oturum_id"]
        sunucu.oturumlar[oid].istemci = SahteModel([
            yanit_arac("urun_ara", {"sorgu": "ukulele"}),
            yanit_metin("The Kala soprano ukulele is in stock for 2,800 lira."),
            yanit_metin("Tabii, Türkçe devam edelim."),
        ])
        r = c.post("/api/akis", data={"oturum_id": oid, "metin": "Hi, do you have a ukulele in stock?"})
        olaylar = [json.loads(s) for s in r.text.splitlines()]
        assert olaylar[0]["dil"] == "en" and olaylar[-1]["dil"] == "en"
        assert olaylar[1]["metin"] == sunucu.ARA_CUMLELER["en"] and olaylar[1]["dil"] == "en"
        assert all(o["dil"] == "en" for o in olaylar if o["tip"] == "cumle")
        r = c.post("/api/akis", data={"oturum_id": oid, "metin": "Türkçe konuşalım lütfen"})
        assert json.loads(r.text.splitlines()[-1])["dil"] == "tr"
        kayit = [json.loads(s) for s in (tmp_path / "cagrilar.jsonl").read_text(encoding="utf-8").splitlines()]
        assert [k["dil"] for k in kayit] == ["en", "tr"]
