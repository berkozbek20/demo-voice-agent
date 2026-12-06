# Melodi: Türkçe sesli müşteri asistanı

**Melodi**, hayalî bir müzik aleti mağazası olan *Nota Müzik* için yapılmış, Türkçe konuşan bir sesli ajandır. Cevaplarını Freya'nın açık kaynak Türkçe ses modeli **FreyaTTS** ile seslendirir. Müşteri tarayıcıdan konuşur; Melodi ürün ve stok sorar, siparişin nerede olduğunu söyler, taksit hesaplar, geciken taksidi hatırlatır ve kurallara uygun iade açar. Kişisel bilgi vermeden önce kimlik doğrular, hassas veriyi maskeler (KVKK) ve gerektiğinde görüşmeyi insan temsilciye aktarır.

> *English summary:* A Turkish voice agent for a fictional music store. Local Whisper (STT) → Gemini with tool calling → FreyaTTS-small (TTS, Piper as fallback). Business rules such as identity verification, the 14-day return window, installment math and PII masking live in code, not in the prompt, and are covered by tests.

<!-- Ekran görüntüsü: docs/ekran.png (eklenecek) -->
<!-- Demo videosu: (link eklenecek) -->

## Neler yapabiliyor?

| Senaryo | Örnek cümle | Arkada çalışan araç |
|---|---|---|
| Ürün, fiyat, stok | "Fender gitarınız var mı?" | `urun_ara` |
| Taksit hesabı | "42 bin liraya 6 taksit ne kadar?" | `taksit_secenekleri` |
| Kimlik doğrulama | "Sipariş numaram 10234, son dört hanem 4567" | `kimlik_dogrula` |
| Sipariş durumu | "Siparişim nerede?" | `siparis_durumu` |
| Taksit hatırlatma | "Borcum var mı?" | `taksit_borcu` |
| İade (14 gün kuralı) | "Gitarı iade etmek istiyorum" | `iade_talebi` |
| İnsana aktarma | "Bir temsilciyle görüşmek istiyorum" | `insana_aktar` |

## Mimari

```
Tarayıcı (mikrofon)
   │  16 kHz WAV
   ▼
FastAPI sunucusu ──────────────────────────────────────────────┐
   │                                                            │
   ├─ STT: Whisper (mlx-whisper / faster-whisper, yerel)        │ her adımın süresi
   ├─ Ajan: Gemini + araç çağırma döngüsü ──► Mağaza servisi    │ ölçülür ve
   │                                          (iş kuralları +   │ kayitlar/ altına
   │                                           SQLite)          │ yazılır
   ├─ KVKK maskeleme (cevap ve kayıtlarda)                      │
   └─ TTS: FreyaTTS-small (yerel, cümle cümle; yedek: Piper)    │
   │                                                            │
   ▼  ses + cevap + araç çağrıları + gecikmeler ◄───────────────┘
Tarayıcı (hoparlör + "ajanın arka planda yaptıkları" paneli)
```

**Temel tasarım kararı:** İş kuralları dil modelinde değil, `magaza/kurallar.py` içinde kodla uygulanır. Model sadece hangi aracı çağıracağını seçer. Kimliği doğrulanmamış biri sipariş bilgisi isterse, model ne kadar ikna edilirse edilsin araç bilgiyi vermez. Bu, bankacılık ve sigorta gibi düzenlenmiş sektörlerdeki yaklaşımla aynıdır.

Diğer kararlar:
- **Ses verisi dışarı çıkmaz:** STT ve TTS bilgisayarda çalışır, dışarıya sadece metin (Gemini'ye) gider.
- **Her katman tek başına çökebilir:** Whisper yoksa yazıyla, FreyaTTS yoksa Piper'la, o da yoksa tarayıcının sesiyle çalışmaya devam eder. Model hata verirse müşteriye temsilci önerilir.
- **Savunma katmanları:** Doğrulama hatasında hangi bilginin yanlış olduğu söylenmez, 3 hatalı denemeden sonra doğrulama kilitlenir, başkasının siparişi "bulunamadı" görünür, cevapta açık telefon/kart/TC numarası kalırsa maskelenir.
- **Ölçüm:** Her turun STT, model ve TTS süreleri ayrı ayrı ölçülür ve arayüzde gösterilir.

## Kurulum

macOS (Apple çip) ve Windows'ta çalışır. Python 3.10-3.12 önerilir. Mac'te konuşma tanıma `mlx-whisper` ile Apple GPU'sunda, Windows'ta `faster-whisper` ile CPU'da (NVIDIA varsa GPU'da) çalışır.

### macOS

```bash
git clone https://github.com/berkozbek20/demo-voice-agent.git && cd demo-voice-agent
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# FreyaTTS (seslendirme). Model ilk çalıştırmada Hugging Face'ten indirilir.
git clone https://github.com/freyavoiceai/FreyaTTS.git
pip install -r FreyaTTS/requirements.txt

# İsteğe bağlı yedek ses: Piper (~60 MB)
python -m piper_tts.download_voices tr_TR-dfki-medium --data-dir sesler

# Gemini anahtarı (ücretsiz: https://aistudio.google.com/apikey)
cp .env.ornek .env   # sonra .env içine anahtarı yaz

uvicorn sunucu:app --port 8000
# Tarayıcıda http://localhost:8000 aç, mikrofona izin ver
```

### Windows (PowerShell)

```powershell
git clone https://github.com/berkozbek20/demo-voice-agent.git; cd demo-voice-agent
py -3.12 -m venv .venv; .venv\Scripts\Activate.ps1
pip install -r requirements.txt

git clone https://github.com/freyavoiceai/FreyaTTS.git
pip install -r FreyaTTS\requirements.txt

python -m piper_tts.download_voices tr_TR-dfki-medium --data-dir sesler   # isteğe bağlı

copy .env.ornek .env   # sonra notepad .env ile anahtarı yaz

uvicorn sunucu:app --port 8000
```

PowerShell betik çalıştırmaya izin vermezse önce `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` çalıştır. NVIDIA ekran kartı varsa `.env` içinde `STT_CIHAZ=cuda` ve `FREYA_CIHAZ=cuda` ile ikisi de GPU'da çalışır (PyTorch'un CUDA sürümü kurulu olmalı).

### Notlar

- İlk açılışta Whisper ve FreyaTTS modelleri indirilir, birkaç dakika sürebilir.
- FreyaTTS GPU yoksa CPU'da çalışır. Daha hızlı ama biraz daha düşük kaliteli ses için `.env` içinde `FREYA_ADIM=16` denenebilir. FreyaTTS kurulamazsa Piper'a, o da yoksa tarayıcının sesine geçilir.
- Windows'ta Türkçe tanıma daha doğru olsun istersen `.env` içinde `STT_MODEL_CPU=medium` (daha yavaş) kullan.
- Sadece yazıyla denemek için: `python sohbet.py`.

**Deneme müşterileri**

| Müşteri | Sipariş | Telefon son 4 | Durum |
|---|---|---|---|
| Ayşe | 10234 | 4567 | 5 gün önce teslim, iade edilebilir, 6 taksit |
| Ayşe | 10235 | 4567 | Kargoda |
| Mehmet | 20411 | 6543 | 20 gün önce teslim (iade süresi geçmiş), 1 taksit gecikmiş |
| Zeynep | 30587 | 2233 | Hazırlanıyor |

## Testler

```bash
pytest
```

37 test; LLM ve internet gerektirmez. İş kuralları (iade süresi, doğrulama kilidi, başkasının siparişine erişim, taksit hesabı, KVKK maskeleme), ajan döngüsü (sahte bir modelle: araç sonucunun doğru id ile modele dönmesi, model hata verdiğinde geçmişin bozulmaması) ve sunucu uçtan uca test edilir.

## Klasör yapısı

```
magaza/     veri.py (sahte veri, SQLite) · kurallar.py (iş kuralları, KVKK)
ajan/       beyin.py (Gemini döngüsü) · araclar.py (araç tanımları) · talimat.md (sistem talimatı) · ses.py (Whisper, FreyaTTS, Piper)
web/        index.html (bas-konuş arayüzü)
sunucu.py   FastAPI sunucusu, gecikme ölçümü, kayıt
sohbet.py   terminalden yazılı sohbet
testler/    pytest testleri
```

## Sonraki adımlar

- Pipecat ile gerçek zamanlı akış (sürekli dinleme, VAD ile sıra alma, araya girme)
- Twilio veya SIP ile gerçek telefon hattı
- FreyaTTS'i Core ML ile çalıştırmak (model kartına göre Apple çipte CPU'dan yaklaşık 6 kat hızlı) ve cümleleri tarayıcıya hazır oldukça göndermek
- Yapay bir "müşteri" ajanıyla otomatik konuşma senaryosu testleri

## Teşekkür ve lisanslar

- Seslendirme: [FreyaTTS-small](https://huggingface.co/freyavoice/freya-tts) (Freya, Apache-2.0)
- Konuşma tanıma: [Whisper](https://github.com/openai/whisper) / [mlx-whisper](https://github.com/ml-explore/mlx-examples)
- Yedek seslendirme: [Piper](https://github.com/OHF-Voice/piper1-gpl)

