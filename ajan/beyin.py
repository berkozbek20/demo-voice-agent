"""Ajanın "beyni": Gemini ile araç çağırma (tool calling) döngüsü.

Bir kullanıcı cümlesi için akış:
  1. Konuşma geçmişi + yeni cümle Gemini'ye gider.
  2. Gemini ya düz cevap verir ya da "şu aracı şu parametreyle çağır" der.
  3. Araç çağrısı geldiyse aracı biz çalıştırır, sonucu Gemini'ye geri veririz.
  4. Gemini sonucu okuyup cevabını yazar (gerekirse başka araç da çağırabilir).
"""

import os
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from google import genai
from google.genai import types

from ajan.araclar import ARAC_TANIMLARI, araci_calistir
from magaza.kurallar import Magaza, Oturum, kvkk_maskele, tarih_metin

MAKS_ARAC_TURU = 5  # bir cevap için en fazla kaç kez araç çağrılabilir (sonsuz döngü önlemi)
TALIMAT = (Path(__file__).parent / "talimat.md").read_text(encoding="utf-8")
YEDEK_CEVAP = "Kusura bakmayın, şu an bir sorun yaşıyorum. Sizi bir müşteri temsilcisine aktarabilirim."


@dataclass
class Tur:
    """Bir konuşma turunun sonucu: ajanın cevabı ve ne yaptığı."""
    cevap: str
    arac_cagrilari: list = field(default_factory=list)  # [{"ad", "args", "sonuc"}]
    llm_ms: int = 0


def gemini_istemcisi() -> genai.Client:
    anahtar = os.environ.get("GEMINI_API_KEY")
    if not anahtar:
        raise RuntimeError("GEMINI_API_KEY tanımlı değil. .env.ornek dosyasını .env olarak kopyalayıp anahtarı yaz.")
    return genai.Client(api_key=anahtar)


class Ajan:
    def __init__(self, magaza: Magaza, istemci=None, model: str | None = None):
        self.magaza = magaza
        self.oturum = Oturum()
        self.istemci = istemci or gemini_istemcisi()
        self.model = model or os.environ.get("GEMINI_MODEL", "gemini-flash-latest")
        self.gecmis: list[types.Content] = []
        self.ayar = types.GenerateContentConfig(
            system_instruction=TALIMAT.replace("{bugun}", tarih_metin(magaza.bugun.isoformat())),
            tools=[types.Tool(function_declarations=[types.FunctionDeclaration(**t) for t in ARAC_TANIMLARI])],
            # Araçları SDK'nın otomatik çalıştırmasını kapatıyoruz: her çağrıyı kendimiz
            # çalıştırıp kaydetmek (denetim, gecikme ölçümü) istiyoruz.
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            temperature=0.3,
        )

    def cevapla(self, kullanici_metni: str) -> Tur:
        bas = time.perf_counter()
        tur = Tur(cevap="")
        if self.oturum.aktarildi:
            tur.cevap = "Sizi müşteri temsilcimize aktardım, lütfen hatta kalın."
            return tur

        gecmis_uzunlugu = len(self.gecmis)
        self.gecmis.append(types.Content(role="user", parts=[types.Part.from_text(text=kullanici_metni)]))
        try:
            for _ in range(MAKS_ARAC_TURU + 1):
                yanit = self.istemci.models.generate_content(
                    model=self.model, contents=self.gecmis, config=self.ayar)
                aday = yanit.candidates[0].content if yanit.candidates else None
                if aday is None:
                    break
                # Modelin cevabını (düşünce imzaları dahil) olduğu gibi geçmişe ekle.
                self.gecmis.append(aday)
                cagrilar = yanit.function_calls or []
                if not cagrilar:
                    tur.cevap = (yanit.text or "").strip()
                    break
                parcalar = []
                for c in cagrilar:
                    sonuc = araci_calistir(self.magaza, self.oturum, c.name, dict(c.args or {}))
                    tur.arac_cagrilari.append({"ad": c.name, "args": dict(c.args or {}), "sonuc": sonuc})
                    parcalar.append(types.Part.from_function_response(name=c.name, response=sonuc, id=c.id))
                self.gecmis.append(types.Content(role="user", parts=parcalar))
        except Exception as e:
            print(f"[ajan] LLM hatası: {e!r}")
            tur.cevap = ""
        if not tur.cevap:
            # Yarım kalan turu geçmişten sil ki sonraki cümlede geçmiş tutarlı kalsın.
            del self.gecmis[gecmis_uzunlugu:]
            tur.cevap = YEDEK_CEVAP
        # Son savunma hattı: model bir şekilde tam numara söylerse maskele.
        tur.cevap = kvkk_maskele(tur.cevap)
        tur.llm_ms = round((time.perf_counter() - bas) * 1000)
        return tur

    def selamla(self) -> str:
        return "Nota Müzik'e hoş geldiniz, ben Melodi. Size nasıl yardımcı olabilirim?"
