"""Ajanın "beyni": dil modeli (Gemini ya da Groq) ile araç çağırma (tool calling) döngüsü.

Bir kullanıcı cümlesi için akış:
  1. Konuşma geçmişi + yeni cümle modele gider.
  2. Model ya düz cevap verir ya da "şu aracı şu parametreyle çağır" der.
  3. Araç çağrısı geldiyse aracı biz çalıştırır, sonucu modele geri veririz.
  4. Model sonucu okuyup cevabını yazar (gerekirse başka araç da çağırabilir).

Cevap akışlı (streaming) gelir: model yazarken her cümle biter bitmez maskelenip
dışarı verilir, böylece sunucu ilk cümleyi seslendirmeye hemen başlayabilir.
Model, LLM_MOTORU ortam değişkeniyle seçilir: gemini (varsayılan) | groq
"""

import json
import os
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from ajan.araclar import ARAC_TANIMLARI, araci_calistir, gorunur_args
from ajan.dil import ingilizce_rakamlar, metin_dili
from magaza.kurallar import Magaza, Oturum, kart_numarasi_ayikla, kvkk_maskele, sayilari_rakama, tarih_metin

MAKS_ARAC_TURU = 5  # bir cevap için en fazla kaç kez araç çağrılabilir (sonsuz döngü önlemi)
TALIMAT = (Path(__file__).parent / "talimat.md").read_text(encoding="utf-8")
VARSAYILAN_MODEL = "gemini-3.5-flash-lite"
GROQ_ADRES = "https://api.groq.com/openai/v1/chat/completions"
GROQ_VARSAYILAN_MODEL = "openai/gpt-oss-120b"
YEDEK_CEVAP = "Kusura bakmayın, şu an bir sorun yaşıyorum. Sizi bir müşteri temsilcisine aktarabilirim."
AKTARILDI_CEVAP = "Sizi müşteri temsilcimize aktardım, lütfen hatta kalın."
YEDEK_CEVAP_EN = "I'm sorry, I'm having a technical problem right now. I can transfer you to a customer representative."
AKTARILDI_CEVAP_EN = "I've transferred you to our customer representative, please stay on the line."
MIN_CUMLE = 20  # bundan kısa cümleler bir sonrakiyle birleştirilir (çok kısa parçaları seslendirmek verimsiz)
_CUMLE_SONU = re.compile(r"[.!?…](?=\s)")
# Bazı modeller (özellikle gpt-oss) iç düşüncesini cevaba sızdırabiliyor: "Need to respond properly." gibi.
# Bu kalıpları içeren cümle parçaları seslendirilmeden atılır.
_DUSUNCE = re.compile(
    r"[^.!?]*\b(?:Need to|We need|We should|We must|We have to|The user|User (?:asks|wants|says)|Let's|Let me|"
    r"I should|I need|I will|I'll|Now we|So we|Should respond|Must respond|analysis)\b[^.!?]*[.!?]*\s*")


# Türkçe cevapta olmayan, İngilizce düşüncede sık geçen kelimeler (en az ikisi varsa cümle İngilizcedir)
_INGILIZCE = {"the", "is", "are", "must", "should", "and", "with", "we", "output", "assistant", "user", "rule",
              "provide", "maybe", "that", "this", "not", "use", "need", "also", "by", "no", "of", "to", "be",
              "it", "violates", "exceed", "sentence", "sentences", "words", "name", "answer", "respond"}
_GORUNMEZ = re.compile("[\u200b\u200c\u200d\u2060\ufeff]")


def _ingilizce_mi(cumle: str) -> bool:
    kelimeler = re.findall(r"[A-Za-z']+", cumle.lower())
    if re.search(r"[çğıöşüÇĞİÖŞÜ]", cumle):
        return False
    return len(kelimeler) >= 3 and sum(k in _INGILIZCE for k in kelimeler) >= 2


# **kalın** yazı; maskeli numaradaki yıldızlara (*******4567) dokunmaz
_KALIN = re.compile(r"(?<!\*)\*\*([^*\s][^*]*?)\*\*(?!\*)")


# İngilizce cevapta "Let me check", "I'll send" gibi ifadeler doğal: sadece açık düşünce kalıpları atılır.
_DUSUNCE_EN = re.compile(
    r"[^.!?]*\b(?:Need to (?:respond|answer|call|use)|We need to (?:respond|answer|call)|The user|"
    r"User (?:asks|wants|says)|Should respond|Must respond|assistantanalysis)\b[^.!?]*[.!?]*\s*")


def dusunceyi_temizle(cumle: str, dil: str = "tr") -> str:
    """Cümleden modelin İngilizce iç düşünce parçalarını çıkarır; geriye anlamlı bir şey kalmazsa '' döner.
    dil='en' iken İngilizce cümle atılmaz (müşteriye cevap zaten İngilizce)."""
    cumle = cumle.replace("\u202f", " ").replace("\u00a0", " ")  # modelin dar/bölünmez boşlukları
    gorunmez = len(_GORUNMEZ.findall(cumle))
    cumle = _GORUNMEZ.sub("", cumle)
    if dil == "en":
        if gorunmez >= 3:
            return ""
        temiz = _DUSUNCE_EN.sub(" ", cumle.split("assistantfinal")[-1])
        temiz = re.sub(r"^[\s?!.,;:]+", "", re.sub(r"\s+", " ", temiz)).strip()
        if temiz != cumle.strip():
            print(f"[ajan] Modelin iç düşüncesi cevaptan atıldı: {cumle!r}")
        return temiz if re.search(r"\w", temiz) else ""
    if gorunmez >= 3 or _ingilizce_mi(cumle):  # bozuk üretim ya da İngilizce düşünce: tamamen at
        print(f"[ajan] Bozuk ya da İngilizce cümle cevaptan atıldı: {cumle[:120]!r}")
        return ""
    if "assistantfinal" not in cumle and not _DUSUNCE.search(cumle):
        return cumle.strip()
    temiz = cumle.split("assistantfinal")[-1]  # gpt-oss: "...analysis...assistantfinal<asıl cevap>"
    temiz = _DUSUNCE.sub(" ", temiz)
    temiz = re.sub(r"^[\s?!.,;:]+", "", re.sub(r"\s+", " ", temiz)).strip()
    if temiz != cumle.strip():
        print(f"[ajan] Modelin iç düşüncesi cevaptan atıldı: {cumle!r}")
    return temiz if re.search(r"\w", temiz) else ""


@dataclass
class Tur:
    """Bir konuşma turunun sonucu: ajanın cevabı ve ne yaptığı."""
    cevap: str
    arac_cagrilari: list = field(default_factory=list)  # [{"ad", "args", "sonuc"}]
    llm_ms: int = 0
    dil: str = "tr"


def _ortam(ad: str, varsayilan: str = "") -> str:
    """.env değerindeki boşluk ve tırnakları temizler."""
    return os.environ.get(ad, "").strip().strip("\"'`").strip() or varsayilan


# ---------- Model motorları ----------
# Her motor aynı küçük arayüzü sunar; Ajan hangisiyle konuştuğunu bilmez:
#   kullanici_ekle(metin), adim() -> üretici: metin parçaları verir, sonunda araç çağrılarını döner,
#   sonuclari_ekle(cagrilar), isaret() / geri_al(isaret)

class GeminiMotoru:
    ad = "gemini"

    def __init__(self, istemci=None, model: str | None = None, bugun: str = ""):
        from google import genai
        from google.genai import types
        self.types = types
        if istemci is None:
            anahtar = os.environ.get("GEMINI_API_KEY")
            if not anahtar:
                raise RuntimeError("GEMINI_API_KEY tanımlı değil. .env.ornek dosyasını .env olarak kopyalayıp anahtarı yaz.")
            istemci = genai.Client(api_key=anahtar)
        self.istemci = istemci
        self.model = model or _ortam("GEMINI_MODEL", VARSAYILAN_MODEL)
        self.gecmis: list = []
        self.ayar = types.GenerateContentConfig(
            system_instruction=TALIMAT.replace("{bugun}", bugun),
            tools=[types.Tool(function_declarations=[types.FunctionDeclaration(**t) for t in ARAC_TANIMLARI])],
            # Araçları SDK'nın otomatik çalıştırmasını kapatıyoruz: her çağrıyı kendimiz
            # çalıştırıp kaydetmek (denetim, gecikme ölçümü) istiyoruz.
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            temperature=0.3,
        )
        dusunme = os.environ.get("GEMINI_DUSUNME", "varsayilan").strip().lower()
        if dusunme and dusunme != "varsayilan":
            self.ayar.thinking_config = types.ThinkingConfig(thinking_level=dusunme.upper())

    def isaret(self):
        return len(self.gecmis)

    def geri_al(self, isaret):
        del self.gecmis[isaret:]

    def kullanici_ekle(self, metin: str):
        self.gecmis.append(self.types.Content(role="user", parts=[self.types.Part.from_text(text=metin)]))

    def _parcalar(self):
        """Modelden gelen parçaları akış halinde verir (akış yoksa tek seferde)."""
        modeller = self.istemci.models
        if hasattr(modeller, "generate_content_stream"):
            for yanit in modeller.generate_content_stream(model=self.model, contents=self.gecmis, config=self.ayar):
                yield from self._yanit_parcalari(yanit)
        else:
            yield from self._yanit_parcalari(modeller.generate_content(model=self.model, contents=self.gecmis, config=self.ayar))

    @staticmethod
    def _yanit_parcalari(yanit):
        if yanit.candidates and yanit.candidates[0].content and yanit.candidates[0].content.parts:
            yield from yanit.candidates[0].content.parts

    def adim(self):
        tum, cagrilar = [], []
        for p in self._parcalar():
            # Düz metin parçalarını birleştir; düşünce imzası olanları olduğu gibi sakla.
            if (p.text is not None and not p.thought and not p.thought_signature and tum
                    and tum[-1].text is not None and not tum[-1].thought and not tum[-1].thought_signature):
                tum[-1] = self.types.Part.from_text(text=tum[-1].text + p.text)
            else:
                tum.append(p)
            if p.function_call:
                cagrilar.append({"id": p.function_call.id, "ad": p.function_call.name,
                                 "args": dict(p.function_call.args or {})})
            elif p.text and not p.thought:
                yield p.text
        if tum:
            # Modelin cevabını (düşünce imzaları dahil) geçmişe ekle.
            self.gecmis.append(self.types.Content(role="model", parts=tum))
        return cagrilar

    def sonuclari_ekle(self, cagrilar):
        self.gecmis.append(self.types.Content(role="user", parts=[
            self.types.Part.from_function_response(name=c["ad"], response=c["sonuc"], id=c["id"]) for c in cagrilar]))


class GroqHatasi(RuntimeError):
    def __init__(self, mesaj: str, kod: str = "", bozuk_uretim: str = "", bekleme: float = 0.0):
        super().__init__(mesaj)
        self.kod = kod
        self.bozuk_uretim = bozuk_uretim  # tool_use_failed'da modelin ürettiği ham araç çağrısı
        self.bekleme = bekleme            # 429'da Groq'un "şu kadar saniye sonra dene" dediği süre


def _bekleme_suresi(yanit, govde_metni: str) -> float:
    """429 yanıtından beklenecek süre: retry-after başlığı ya da 'try again in 6.5s' / '1m2.3s'."""
    try:
        return float(yanit.headers.get("retry-after"))
    except (TypeError, ValueError):
        pass
    m = re.search(r"try again in (?:(\d+)m)?([\d.]+)(ms|s)", govde_metni)
    if not m:
        return 0.0
    sn = float(m.group(2)) / (1000 if m.group(3) == "ms" else 1)
    return sn + 60 * int(m.group(1) or 0)


GROQ_TEKRAR = 2
ESKI_SONUC_SINIRI = 300  # önceki turlardan kalan araç sonucu en fazla bu kadar karakter tekrar gönderilir
GROQ_MAKS_BEKLEME = float(os.environ.get("GROQ_MAKS_BEKLEME", "30"))  # 429'da en fazla bu kadar sn beklenip tekrar denenir  # model bozuk araç çağrısı üretirse (tool_use_failed) adım en fazla bu kadar tekrar denenir


def groq_akisi(govde: dict):
    """Groq'un OpenAI uyumlu uç noktasına akışlı istek atar, her parçayı (dict) verir."""
    import httpx
    anahtar = _ortam("GROQ_API_KEY")
    if not anahtar:
        raise RuntimeError("GROQ_API_KEY tanımlı değil. console.groq.com'dan ücretsiz anahtar alıp .env dosyasına yaz.")
    with httpx.stream("POST", GROQ_ADRES, json=govde, timeout=60,
                      headers={"Authorization": f"Bearer {anahtar}"}) as yanit:
        if yanit.status_code == 429:
            govde_metni = yanit.read().decode(errors="replace")
            raise GroqHatasi("429 kota doldu: " + govde_metni[:300], "rate_limit",
                             bekleme=_bekleme_suresi(yanit, govde_metni))
        if yanit.status_code >= 400:
            raise GroqHatasi(f"{yanit.status_code}: " + yanit.read().decode(errors="replace")[:300])
        for satir in yanit.iter_lines():
            if not satir.startswith("data:"):
                continue
            veri = satir[5:].strip()
            if veri == "[DONE]":
                break
            parca = json.loads(veri)
            if "error" in parca:  # akışın ortasında gelen hata (ör. modelin bozuk araç çağrısı)
                hata = parca["error"] or {}
                raise GroqHatasi(f"{hata.get('code')}: {hata.get('message', '')[:200]}", hata.get("code") or "",
                                 hata.get("failed_generation") or "")
            yield parca


class GroqMotoru:
    ad = "groq"

    def __init__(self, akis=None, model: str | None = None, bugun: str = ""):
        self.akis = akis or groq_akisi  # testlerde sahte akış verilir
        self.model = model or _ortam("GROQ_MODEL", GROQ_VARSAYILAN_MODEL)
        self.sistem = {"role": "system", "content": TALIMAT.replace("{bugun}", bugun)}
        self.gecmis: list[dict] = []
        self.araclar = [{"type": "function", "function": {
            "name": t["name"], "description": t["description"], "parameters": t["parameters_json_schema"]}}
            for t in ARAC_TANIMLARI]
        self.dusunme = _ortam("GROQ_DUSUNME", "medium")  # gpt-oss: low | medium | high (medium araçları daha güvenilir çağırıyor)

    def isaret(self):
        return len(self.gecmis)

    def geri_al(self, isaret):
        del self.gecmis[isaret:]

    def kullanici_ekle(self, metin: str):
        # Ücretsiz katman dakikada ~8K token: önceki turların araç sonuçları her çağrıda tekrar gidiyordu.
        # Yeni tur başlarken eski araç sonuçlarını kısaltırız; model cevabını zaten vermiş, özü yeter.
        for m in self.gecmis:
            if m.get("role") == "tool" and len(m.get("content", "")) > ESKI_SONUC_SINIRI:
                m["content"] = m["content"][:ESKI_SONUC_SINIRI] + "…"
        self.gecmis.append({"role": "user", "content": metin})

    def adim(self):
        govde = {"model": self.model, "messages": [self.sistem, *self.gecmis], "tools": self.araclar,
                 "temperature": 0.3, "stream": True}
        if "gpt-oss" in self.model:
            # Düşünce metni cevapla birlikte gelmesin (gpt-oss'ta reasoning_format desteklenmez, bu kullanılır)
            govde["include_reasoning"] = False
            if self.dusunme:
                govde["reasoning_effort"] = self.dusunme
        elif "qwen" in self.model:
            govde["reasoning_format"] = "hidden"  # Qwen'in <think> metni cevaba karışmasın
        bekleme_hakki = 2  # dakikalık token sınırına takılırsa (429) kısa bekleyip tekrar dener
        deneme = 0
        while deneme <= GROQ_TEKRAR:
            metin, cagrilar = "", {}
            try:
                for parca in self.akis(govde):
                    if not parca.get("choices"):
                        continue
                    d = parca["choices"][0].get("delta") or {}
                    # Sadece content alınır; reasoning / reasoning_content alanları asla cevaba eklenmez.
                    if d.get("content"):
                        metin += d["content"]
                        yield d["content"]
                    for tc in d.get("tool_calls") or []:  # araç çağrısı parça parça gelir, sıra numarasıyla birleştir
                        c = cagrilar.setdefault(tc.get("index", 0), {"id": "", "ad": "", "args_metin": ""})
                        c["id"] = tc.get("id") or c["id"]
                        fn = tc.get("function") or {}
                        c["ad"] += fn.get("name") or ""
                        c["args_metin"] += fn.get("arguments") or ""
                break
            except GroqHatasi as e:
                if e.kod == "rate_limit" and not metin and bekleme_hakki and e.bekleme <= GROQ_MAKS_BEKLEME:
                    bekleme_hakki -= 1
                    print(f"[ajan] Groq dakikalık token sınırı: {e.bekleme:.1f} sn bekleyip tekrar deneniyor")
                    time.sleep(e.bekleme + 0.3)
                    continue
                if e.kod == "rate_limit":
                    print("[ajan] Groq kotası doldu (429). Biraz bekleyip tekrar deneyin ya da GROQ_MODEL'i değiştirin.")
                    raise
                # Model bozuk bir araç çağrısı ürettiyse (Groq reddeder) ve henüz bir şey söylenmediyse:
                # önce kısaltılmış adı ('tak...') tek bir araca eşleyip kurtarmayı, olmazsa tekrar denemeyi dene.
                if e.kod != "tool_use_failed" or metin:
                    raise
                kurtarilan = self._bozuk_cagriyi_kurtar(e.bozuk_uretim)
                if kurtarilan:
                    print(f"[ajan] Groq bozuk araç çağrısı kurtarıldı: {kurtarilan['ad']}")
                    cagrilar = {0: kurtarilan}
                    break
                if deneme == GROQ_TEKRAR:
                    raise
                print(f"[ajan] Groq bozuk araç çağrısı üretti, tekrar deneniyor ({deneme + 1}/{GROQ_TEKRAR})")
                deneme += 1
        return self._adimi_kaydet(metin, cagrilar)

    def _bozuk_cagriyi_kurtar(self, ham: str):
        """'{"name": "tak...", "arguments": {...}}' -> tek bir araca eşleşirse çağrıyı döner."""
        try:
            veri = json.loads(ham)
        except (json.JSONDecodeError, TypeError):
            return None
        ad = str(veri.get("name", "")).split(".")[-1] if "..." not in str(veri.get("name", "")) else str(veri.get("name")).replace("...", "")
        args = veri.get("arguments", {})
        try:
            anahtarlar = set(json.loads(args) if isinstance(args, str) else args or {})
        except (json.JSONDecodeError, TypeError):
            return None
        # Ad öneki ve argüman adları aynı anda tutan tek araç varsa onu seç ('tak...' + tutar -> taksit_secenekleri)
        adaylar = [t["function"]["name"] for t in self.araclar
                   if ad and t["function"]["name"].startswith(ad)
                   and anahtarlar <= set(t["function"]["parameters"].get("properties", {}))
                   and set(t["function"]["parameters"].get("required", [])) <= anahtarlar]
        if len(adaylar) != 1:
            return None
        args_metin = args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)
        return {"id": f"kurtarilan{len(self.gecmis)}", "ad": adaylar[0], "args_metin": args_metin}

    def _adimi_kaydet(self, metin, cagrilar):
        sonuc = []
        for i in sorted(cagrilar):
            c = cagrilar[i]
            try:
                args = json.loads(c["args_metin"] or "{}")
            except json.JSONDecodeError:
                args = {}
            sonuc.append({"id": c["id"] or f"cagri{i}", "ad": c["ad"], "args": args, "args_metin": c["args_metin"] or "{}"})
        mesaj = {"role": "assistant", "content": metin or None}
        if sonuc:
            mesaj["tool_calls"] = [{"id": c["id"], "type": "function",
                                    "function": {"name": c["ad"], "arguments": c["args_metin"]}} for c in sonuc]
        if metin or sonuc:
            self.gecmis.append(mesaj)
        return sonuc

    def sonuclari_ekle(self, cagrilar):
        for c in cagrilar:
            self.gecmis.append({"role": "tool", "tool_call_id": c["id"],
                                "content": json.dumps(c["sonuc"], ensure_ascii=False)})


def motor_olustur(istemci=None, model=None, bugun=""):
    secim = _ortam("LLM_MOTORU", "gemini").lower()
    if secim == "groq" and istemci is None:
        return GroqMotoru(model=model, bugun=bugun)
    return GeminiMotoru(istemci=istemci, model=model, bugun=bugun)


# ---------- Ajan ----------

KART_NOTU = ("\n[Sistem notu: Müşteri kart numarası söyledi, numara maskelendi. Kart bilgisini telefonda "
             "almadığımızı nazikçe söyle, numarayı tekrarlama; ödeme için SMS ile güvenli bağlantı öner.]")
DIL_NOTU_EN = ("\n[Sistem notu: Müşteri İngilizce konuşuyor. Bu turu İngilizce cevapla; araç sonuçlarındaki Türkçe "
               "bilgileri İngilizceye çevir. Tutarları '3,666.67 lira', tarihleri 'December 27' gibi yaz. "
               "Ürün, kart, banka ve kargo adlarını çevirme.]")
DIL_NOTU_TR = "\n[Sistem notu: Müşteri Türkçe konuşuyor, Türkçe cevap ver.]"


def _sade(cumle: str) -> str:
    return re.sub(r"[^\w]", "", cumle.lower())


def _cumle_ayir(tampon: str, son: bool = False):
    """Tampondaki tamamlanmış cümleleri ayırır: (cümleler, kalan)."""
    # Model bazen cümleleri boşluksuz yapıştırıyor ("...miyim?Başka"): ayırabilmek için boşluk ekle
    tampon = re.sub(r"(?<=[a-zçğıöşü])([.!?])(?=[A-ZÇĞİÖŞÜ])", r"\1 ", tampon)
    cumleler, bas = [], 0
    for m in _CUMLE_SONU.finditer(tampon):
        if m.end() - bas >= MIN_CUMLE:
            cumleler.append(tampon[bas:m.end()].strip())
            bas = m.end()
    kalan = tampon[bas:]
    if son and kalan.strip():
        cumleler.append(kalan.strip())
        kalan = ""
    return cumleler, kalan


class Ajan:
    def __init__(self, magaza: Magaza, istemci=None, model: str | None = None, motor=None):
        self.magaza = magaza
        self.oturum = Oturum()
        self.motor = motor or motor_olustur(istemci, model, tarih_metin(magaza.bugun.isoformat()))
        self.model = self.motor.model
        self.kilit = threading.Lock()  # aynı oturumda iki tur aynı anda geçmişi değiştirmesin
        self.dil = "tr"  # son turun dili: tr | en (ajan/dil.py)

    @property
    def gecmis(self):
        return self.motor.gecmis

    @property
    def istemci(self):
        return getattr(self.motor, "istemci", None)

    @istemci.setter
    def istemci(self, yeni):  # testlerde Gemini istemcisini sahtesiyle değiştirmek için
        self.motor.istemci = yeni

    def akis(self, kullanici_metni: str, dil: str | None = None):
        """Cevabı olay olay üretir:
        {"tip": "arac_basladi"}, {"tip": "arac", ad, args, sonuc}, {"tip": "cumle", "metin"} ve
        en sonda {"tip": "tur", "tur": Tur}. Cümleler dışarı verilmeden önce maskelenir (KVKK)."""
        with self.kilit:
            yield from self._akis(kullanici_metni, dil)

    def _akis(self, kullanici_metni: str, dil: str | None = None):
        bas = time.perf_counter()
        tur = Tur(cevap="")
        onceki = self.dil
        self.dil = dil if dil in ("tr", "en") else metin_dili(kullanici_metni, onceki)
        tur.dil = self.dil
        en = self.dil == "en"
        if self.oturum.aktarildi:
            tur.cevap = AKTARILDI_CEVAP_EN if en else AKTARILDI_CEVAP
            yield {"tip": "cumle", "metin": tur.cevap}
            yield {"tip": "tur", "tur": tur}
            return

        isaret = self.motor.isaret()
        # Yazıyla gelen sayı dizileri rakama ("dört sıfır bir sıfır üç" -> "40103"). Maskelemeden ÖNCE:
        # yazıyla söylenmiş bir kart numarası da rakama dönüp aşağıda maskelensin.
        # İngilizcede "four oh one oh three" -> "40103"; Türkçe sayı kelimeleri İngilizce metne uygulanmaz.
        kullanici_metni = ingilizce_rakamlar(kullanici_metni) if en else sayilari_rakama(kullanici_metni)
        # Müşteri kart numarası söylerse numara modele ve kayda hiç gitmez; modele uyarı notu düşülür.
        kullanici_metni, kart_var = kart_numarasi_ayikla(kullanici_metni)
        if kart_var:
            self.oturum.olaylar.append("kart_numarasi_maskelendi")
            kullanici_metni += KART_NOTU
        if en:
            kullanici_metni += DIL_NOTU_EN
        elif onceki == "en":  # İngilizceden Türkçeye dönüş: geçmiş İngilizce, modele açıkça söyle
            kullanici_metni += DIL_NOTU_TR
        self.motor.kullanici_ekle(kullanici_metni)
        soylenen, tampon, hata = [], "", False

        def hazirla(cumleler):  # düşünce sızıntısını at, maskele (KVKK), söylenenlere ekle
            for c in cumleler:
                c = _KALIN.sub(r"\1", kvkk_maskele(dusunceyi_temizle(c, self.dil))).strip()  # markdown kalın yazı sese/altyazıya gitmesin
                # Model bazen cevabın tamamını iki kez yazıyor: aynı turda söylenen cümle tekrar söylenmez
                if c and _sade(c) in {_sade(x) for x in soylenen}:
                    continue
                if c:
                    c = c[0].upper() + c[1:] if c[0] not in "iı" else {"i": "İ", "ı": "I"}[c[0]] + c[1:]
                    soylenen.append(c)
                    yield {"tip": "cumle", "metin": c}

        try:
            for i in range(MAKS_ARAC_TURU + 1):
                adim = self.motor.adim()
                while True:
                    try:
                        parca = next(adim)
                    except StopIteration as bitis:
                        cagrilar = bitis.value or []
                        break
                    tampon += parca
                    cumleler, tampon = _cumle_ayir(tampon)
                    yield from hazirla(cumleler)
                if not cagrilar or i == MAKS_ARAC_TURU:
                    break
                # Araç çağrısından önce yazılıp henüz söylenmemiş ara metin atılır; yerine sunucu
                # "Hemen bakıyorum." der, aracın ardından gelen cevap söylenir.
                tampon = ""
                yield {"tip": "arac_basladi"}
                for c in cagrilar:
                    c["sonuc"] = araci_calistir(self.magaza, self.oturum, c["ad"], c["args"])
                    gorunen = gorunur_args(c["ad"], c["args"])  # panel ve kayıtta adres maskeli
                    tur.arac_cagrilari.append({"ad": c["ad"], "args": gorunen, "sonuc": c["sonuc"]})
                    yield {"tip": "arac", "ad": c["ad"], "args": gorunen, "sonuc": c["sonuc"]}
                self.motor.sonuclari_ekle(cagrilar)
        except Exception as e:
            print(f"[ajan] LLM hatası ({self.motor.ad}): {e!r}")
            hata = True
        cumleler, _ = _cumle_ayir(tampon, son=True)
        yield from hazirla(cumleler)
        if not soylenen:
            # Yarım kalan turu geçmişten sil ki sonraki cümlede geçmiş tutarlı kalsın.
            self.motor.geri_al(isaret)
            yedek = YEDEK_CEVAP_EN if en else YEDEK_CEVAP
            soylenen.append(yedek)
            yield {"tip": "cumle", "metin": yedek}
        elif hata:
            self.motor.geri_al(isaret)
        tur.cevap = " ".join(soylenen)
        tur.llm_ms = round((time.perf_counter() - bas) * 1000)
        yield {"tip": "tur", "tur": tur}

    def cevapla(self, kullanici_metni: str, dil: str | None = None) -> Tur:
        """Akışsız kullanım: tüm cevabı tek seferde döner."""
        tur = None
        for olay in self.akis(kullanici_metni, dil):
            if olay["tip"] == "tur":
                tur = olay["tur"]
        return tur

    KARSILAMA = "Nota Müzik'e hoş geldiniz, ben Melodi. Size nasıl yardımcı olabilirim?"

    def selamla(self) -> str:
        return self.KARSILAMA
