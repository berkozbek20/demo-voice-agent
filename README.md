# Melodi: Türkçe sesli müşteri asistanı

![Python](https://img.shields.io/badge/python-3.10–3.14-3776AB?logo=python&logoColor=white)
![Testler](https://img.shields.io/badge/testler-140%20geçiyor-2ea44f)
![Dil](https://img.shields.io/badge/dil-Türkçe-e30a17)

**Melodi**, hayalî müzik aleti mağazası *Nota Müzik*'in telefon hattını yöneten, Türkçe konuşan bir sesli ajandır. Tarayıcıdan telefonda konuşur gibi konuşursun; Melodi ürün ve stok sorar, taksit ve kredi hesaplar, kargonu bulur, gecikmiş taksit için ödeme bağlantısı yollar, iade açar, şikayet kaydeder, gerekince seni insan temsilciye aktarır.

Asıl fikir şu: **iş kuralları dil modelinde değil, kodda.** Model sadece hangi aracı çağıracağını seçer. Kimlik doğrulama, 14 günlük iade süresi, geri alınamaz işlemlerde onay ve kart numarası maskeleme kodla uygulanır ve 140 çevrimdışı testle doğrulanır. Model ne kadar ikna edilirse edilsin, kimliği doğrulanmamış birine sipariş bilgisi veremez.

> *English:* A Turkish voice agent for a fictional music store. Browser mic → VAD → Groq Whisper → Gemini Flash-Lite with 20 tools → EMA Lightning TTS, streamed sentence by sentence (~1.3 s to first audio). Identity checks, return windows, two-step confirmation for irreversible actions and PII masking are enforced in code, not the prompt, and covered by 140 offline tests. Callers can also speak English: the language is detected every turn and Melodi answers (and speaks) in the caller's language.

## Demo

<!-- VİDEO: GitHub'da bu dosyayı düzenle (kalem), melodi-demo.mp4'ü bu satırın altına sürükle bırak, kaydet. -->


https://github.com/user-attachments/assets/fbc17352-f097-45b8-a9ee-95a0a8a3a6e0




![Melodi arama ekranı: solda konuşma ve canlı altyazı, sağda ajanın çağırdığı araç, sonucu ve ölçülen gecikmeler](docs/ekran.jpg)

Sağdaki **"Ajanın arka planda yaptıkları"** paneli her turda hangi aracın hangi argümanla çağrıldığını, ne döndüğünü ve her adımın kaç milisaniye sürdüğünü gösterir.

## Öne çıkanlar

- **Doğal Türkçe telefon konuşması:** araya girme (Melodi konuşurken konuşursan susar), canlı altyazı, cümle cümle akan cevap, marka adlarının Türkçe okunuşu ("Stratocaster" → "Stratokastır"), söylenen sayıların ("kırk bin yüz üç") rakama çevrilmesi.
- **20 araç, gerçek müşteri hizmetleri işleri:** ürün, kampanya, kredi, kargo, iade, iptal, adres, taksit, garanti, randevu, şikayet, geri arama, aktarma.
- **Güvenlik kodda:** kimlik doğrulama, 3 hatalı denemede kilit ve aktarma, iki adımlı onay, KVKK maskeleme. Aşağıda ayrıntılı.
- **Ölçülebilir:** her turun yazıya çevirme, model ve seslendirme süresi ayrı ölçülür, ekranda ve `kayitlar/` altında tutulur.
- **Türkçe ve İngilizce:** arayanın dili her turda otomatik algılanır; Melodi o dilde cevap verir ve konuşur, konuşmanın ortasında dil değişse de takip eder.
- **Her katmanın yedeği var:** Groq Whisper düşerse yerel Whisper, EMA yoksa Piper, o da yoksa tarayıcının sesi; model hata verirse müşteriye temsilci önerilir.

## Mimari

```mermaid
flowchart LR
    M["🎙️ Tarayıcı<br/>mikrofon + VAD<br/>(sessizlikte gönderir,<br/>araya girmeyi algılar)"]
    STT["Groq Whisper<br/>whisper-large-v3<br/>yazıya çevirme"]
    N["Sayı ve kart normalize<br/>'kırk bin yüz üç' → 40103<br/>kart no → maskeli"]
    LLM["Gemini 3.5 Flash-Lite<br/>sistem talimatı + 20 araç"]
    K["Mağaza servisi<br/>magaza/kurallar.py<br/>iş kuralları + SQLite"]
    TTS["EMA Lightning<br/>cümle cümle seslendirme"]
    H["🔊 Tarayıcı<br/>ses + altyazı +<br/>araç paneli"]
    M -- "16 kHz WAV" --> STT --> N --> LLM
    LLM -- "araç çağrısı" --> K
    K -- "sonuç (maskeli)" --> LLM
    LLM -- "akan metin (NDJSON)" --> TTS --> H
```

- Sunucu FastAPI; cevap `/api/akis` üzerinden NDJSON olarak akar. İlk cümle seslendirilip çalınırken model geri kalanını yazmaya devam eder.
- Model katmanı değiştirilebilir: `LLM_MOTORU=gemini` (varsayılan) ya da `groq` (`gpt-oss`). Araçlar, kurallar ve kayıtlar iki motorda da aynıdır.
- Demo veritabanı bellekte, her açılışta bugünün tarihine göre yeniden üretilir.

## Ölçülmüş gecikmeler

Demo videosundaki aramanın 12 turundan (MacBook Air M1, ev interneti). Değerler tur başına **ortanca**, parantez içinde en düşük ve en yüksek.

| Adım | Süre |
|---|---|
| Yazıya çevirme (Groq Whisper) | 0,47 sn (0,30–0,64) |
| Model + araçlar (Gemini 3.5 Flash-Lite, araçlı turlarda iki model çağrısı dahil) | 1,58 sn (0,88–2,67) |
| **İlk ses** (müşteri sustuktan sonra ilk cümlenin çalmaya başlaması) | **1,27 sn (1,04–1,67)** |
| Turun tamamı (son cümle seslendirilene kadar) | 2,84 sn (1,68–4,39) |

İlk ses, model cevabın tamamını bitirmeden başlar: ilk cümle hazır olur olmaz seslendirilir. Konuşmanın bittiğine karar vermek için beklenen 1,3 sn sessizlik (`SESSIZLIK_MS`) bu sürelere dahil değildir; numara söylerken düşünme aralarında kesmesin diye bu kadar uzun tutuldu.

## İngilizce desteği

Arayan İngilizce konuşursa Melodi İngilizce cevap verir; dil her turda yeniden belirlenir, konuşma ortasında Türkçeye ya da İngilizceye geçilebilir.

- **Algılama:** sesli turda Whisper dili sesten algılar (`verbose_json`'daki `language`). Sadece Türkçe ve İngilizce kabul edilir; "yes", "evet", "40103" gibi kısa ifadelerde ya da başka bir dil algılandığında metne bakılır, o da kararsızsa önceki turun dili kalır. Klavyeyle yazılan turda dil Türkçe harflerden ve sık kelimelerden tahmin edilir (`ajan/dil.py`). Whisper'a verilen ipucu metni bir önceki turun dilindedir.
- **Cevap:** modele turun dili bir sistem notuyla bildirilir; araç sonuçları Türkçe kalır, model çevirir. İş kuralları ve güvenlik iki dilde de aynıdır. İngilizce söylenen rakamlar ("four oh one oh three") rakama çevrilir.
- **Ses:** Türkçe ses modelleri (EMA, FreyaTTS) İngilizceyi bozuk okuduğu için İngilizce cümleler Groq'un Orpheus TTS API'siyle (`canopylabs/orpheus-v1-english`, kadın ses `hannah`) seslendirilir; ayrı kurulum gerekmez, aynı `GROQ_API_KEY` kullanılır. Türkçe okunuş kuralları (marka telaffuz sözlüğü, sayıların Türkçe okunuşu) İngilizce metne uygulanmaz. Groq TTS hata verir ya da kota dolarsa İngilizceyi tarayıcının sesi okur. Seçim `.env` içinde `TTS_EN_MOTORU=groq | tarayici`.
- **İlk kullanımda:** Groq, Orpheus modeli için hesap sahibinin kullanım şartlarını bir kez onaylamasını ister: https://console.groq.com/playground?model=canopylabs%2Forpheus-v1-english adresinde modeli seçip şartları kabul et. Onaylanana kadar İngilizceyi tarayıcı okur, ekranda uyarı görünür.
- **Karşılama iki dilli:** Türkçe karşılamanın ardından "Hello, you can also speak English." söylenir; karşılama konuşmanın dilini belirlemez, dili arayanın ilk cümlesi belirler.
- **Arayüz:** her kullanıcı balonunda ve gecikme satırında turun dili (TR/EN) görünür; Senaryolar panelinde kısa bir İngilizce ve dil değiştirme senaryosu var.

## Neler yapabiliyor?

20 araç. Yıldızlılar (\*) geri alınamaz işlemlerdir ve iki adımlı onay ister. 🔒 olanlar kimlik doğrulaması gerektirir.

| Grup | Araç | Örnek cümle |
|---|---|---|
| **Ürün ve satış** | `urun_ara` | "Fender gitarınız stokta var mı?" |
| | `taksit_secenekleri` | "42 bin liraya 6 taksit ne kadar?" |
| | `kart_kampanyalari` | "Liman Kart'la kaç taksit olur?" |
| | `kredi_hesapla` | "40 bin liralık kredi 12 ay vadede aylık ne tutar?" |
| | `stok_bildirimi` | "Roland piyano gelince haber verir misiniz?" |
| **Mağaza ve servis** | `magaza_bilgisi` | "Kadıköy şubesi kaçta kapanıyor?" |
| | `servis_randevusu` | "Gitarıma bakım randevusu almak istiyorum" (ayırmak 🔒) |
| **Kimlik** | `kimlik_dogrula` | "Sipariş numaram 40103, son dört hanem 2026" |
| **Sipariş ve kargo** 🔒 | `siparis_durumu` | "Siparişim ne durumda?" |
| | `kargo_takip` | "Amfim kargoda nerede?" |
| | `siparis_iptal` \* | "Mikrofon siparişimi iptal etmek istiyorum" |
| | `adres_guncelle` \* | "Teslimat adresimi değiştirmek istiyorum" |
| **Ödeme** 🔒 | `taksit_borcu` | "Borcum var mı?" |
| | `gecikmis_taksit_odeme` \* | "Geciken taksidimi ödemek istiyorum" (SMS ödeme bağlantısı) |
| **İade ve garanti** 🔒 | `iade_talebi` | "Gitarı iade etmek istiyorum" (14 gün kuralı) |
| | `iade_durumu` | "İadem ne aşamada?" |
| | `uzatilmis_garanti` \* | "Piyanoya uzatılmış garanti alabilir miyim?" |
| **Destek** | `sikayet_kaydi` | "Siparişim hâlâ gelmedi, çok sinirliyim!" |
| | `geri_arama_talebi` | "Akşam altıdan sonra arayabilir misiniz?" |
| | `insana_aktar` | "Bir temsilciyle görüşmek istiyorum" |

## Güvenlik ve KVKK

Hepsi `magaza/kurallar.py` ve `ajan/beyin.py` içinde kodla uygulanır; talimata güvenilmez.

- **Kimlik doğrulama:** sipariş numarası + kayıtlı telefonun son 4 hanesi. Hatada hangi bilginin yanlış olduğu söylenmez. 3 hatalı denemeden sonra doğrulama kilitlenir ve müşteri insan temsilciye aktarılır. Başkasının siparişi "bulunamadı" görünür.
- **Tahmin yok:** konuşma tanıma bir numarayı eksik duyarsa (örneğin 40103 yerine 4103) sistem benzer numarayı kendisi eşleştirmez; müşteriden rakam rakam tekrar etmesini ister.
- **Ürün sorusu kimlik istemez:** stok, fiyat, kampanya ve kredi soruları kimliksiz cevaplanır; kimlik sadece kişisel işlem istenince sorulur.
- **Geri alınamaz işlemlerde zorunlu onay:** iptal, adres değişikliği, ödeme bağlantısı ve garanti satışında araç önce özet döner, Melodi "Onaylıyor musunuz?" diye sorar. Model özeti söylemeden "onaylandı" göndermeye çalışırsa kod bunu onay saymaz.
- **Kart numarası telefonda alınmaz:** müşteri söylerse numara modele ve kayda gitmeden maskelenir, altyazıda da maskeli görünür; ödeme SMS bağlantısıyla yapılır.
- **Maskeleme:** cevapta ya da kayıtta açık telefon, kart veya TC kimlik numarası kalırsa maskelenir; takip numaraları ve adresler kısaltılarak gösterilir.
- **Ses verisi:** önerilen kurulumda ses, yazıya çevrilmek için Groq'a gider; seslendirme bilgisayarda yapılır. Sesin bilgisayardan hiç çıkmaması istenirse yerel kurulum (`./kur.sh --yerel`) kullanılır; o zaman dışarıya sadece metin gider.

> **Veriler hayalîdir.** Mağaza, müşteriler, banka, kart, kargo ve sigorta adları (Liman Bank, Çınar Finans, Pusula Katılım, Ova Bank, Liman Kart, Çınar Plus, Pusula Kart, Martı Kargo, Nota Güvence), faiz oranları ve kampanyalar demo için uydurulmuştur; gerçek kurumlarla ilgisi yoktur. Kredi hesabı yaklaşıktır, ajan kredi başvurusu yapmaz.

## Kurulum

Ön koşul: Python 3.10–3.14 ve git. İki **ücretsiz** anahtar (kart istemez):

- Gemini: https://aistudio.google.com/apikey
- Groq: https://console.groq.com/keys

**macOS / Linux**

```bash
git clone https://github.com/berkozbek20/demo-voice-agent.git && cd demo-voice-agent && ./kur.sh
```

**Windows (PowerShell)**

```powershell
git clone https://github.com/berkozbek20/demo-voice-agent.git; cd demo-voice-agent; powershell -ExecutionPolicy Bypass -File kur.ps1
```

Betik kurulum tipini sorar (Enter = önerilen), anahtarları ekranda göstermeden alıp `.env` dosyasına yazar, sanal ortamı ve paketleri kurar, sunucuyu başlatır ve http://localhost:8000 adresini açar. İlk kurulum PyTorch indirdiği için 5–20 dakika sürebilir; sonraki çalıştırmalar sadece sunucuyu açar.

| Kurulum | Dil modeli | Konuşma tanıma | Ses | Anahtar | Komut |
|---|---|---|---|---|---|
| **Önerilen** | Gemini 3.5 Flash-Lite | Groq Whisper | EMA Lightning | Gemini + Groq | `./kur.sh --gemini` · `kur.ps1 -Gemini` |
| Sadece Groq | Groq `gpt-oss-120b` | Groq Whisper | EMA Lightning | Groq | `./kur.sh --groq` · `kur.ps1 -Groq` |
| Yerel ses | Gemini 3.5 Flash-Lite | yerel Whisper | FreyaTTS | Gemini | `./kur.sh --yerel` · `kur.ps1 -Yerel` |

- `--hafif`: ses modelleri atlanır, cevapları tarayıcının sesi okur (hızlı kurulum).
- `--yeniden`: çalışan sunucuyu kapatıp güncel kodla başlatır.
- **`.env` repoya girmez.** Anahtarlar sadece senin bilgisayarındaki `.env` dosyasında durur; örnek ayarlar `.env.ornek` içinde.

<details>
<summary><b>Elle kurulum</b></summary>


#### macOS

```bash
git clone https://github.com/berkozbek20/demo-voice-agent.git && cd demo-voice-agent
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# Seslendirme: EMA Lightning (ağırlıklar ilk çalıştırmada Hugging Face'ten iner)
pip install ema-lightning==1.1.2

# İsteğe bağlı yedek ses: Piper (~60 MB)
python -m piper_tts.download_voices tr_TR-dfki-medium --data-dir sesler

# Anahtarlar (ücretsiz): https://aistudio.google.com/apikey ve https://console.groq.com/keys
cp .env.ornek .env   # sonra .env içinde GEMINI_API_KEY= ve GROQ_API_KEY= satırlarına anahtarları yaz

uvicorn sunucu:app --port 8000
# Tarayıcıda http://localhost:8000 aç, mikrofona izin ver
```

#### Windows (PowerShell)

```powershell
git clone https://github.com/berkozbek20/demo-voice-agent.git; cd demo-voice-agent
py -3.12 -m venv .venv; .venv\Scripts\Activate.ps1
pip install -r requirements.txt

pip install ema-lightning==1.1.2

python -m piper_tts.download_voices tr_TR-dfki-medium --data-dir sesler   # isteğe bağlı

copy .env.ornek .env   # sonra notepad .env ile GEMINI_API_KEY ve GROQ_API_KEY yaz

uvicorn sunucu:app --port 8000
```

PowerShell betik çalıştırmaya izin vermezse önce `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` çalıştır. Sesin bilgisayarda kaldığı yerel kurulumu (FreyaTTS) elle yapmak için `pip install ema-lightning` yerine `git clone https://github.com/freyavoiceai/FreyaTTS.git` ve `pip install -r FreyaTTS/requirements.txt` çalıştır, `.env` içinde `STT_MOTORU=yerel` ve `TTS_MOTORU=freya` yaz. NVIDIA ekran kartı varsa `.env` içinde `STT_CIHAZ=cuda`, `FREYA_CIHAZ=cuda` ve `EMA_CIHAZ=cuda` ile hepsi GPU'da çalışır (PyTorch'un CUDA sürümü kurulu olmalı).

</details>

## Kullanım

1. Tarayıcıda http://localhost:8000 adresini aç ve yeşil **Ara** düğmesine dokun (ilk seferde mikrofon izni ister).
2. "Bağlanıyor…" yazarken yarım saniye sessiz kal (ortam gürültüsü ölçülür), Melodi seni karşılar.
3. Telefonda konuşur gibi konuş. Sustuğunda (~1,3 sn) Melodi cevaplar; cevabı cümle cümle akarak gelir, ilk cümleyi söylerken gerisi hazırlanır. Bitirmek için kırmızı **Kapat**.

- **Araya girme her zaman açık**, hoparlörde de: Melodi konuşurken konuşmaya başlarsan susar ve seni dinler. Karşılama çalarken hoparlörden mikrofona ne kadar ses sızdığı ölçülür; Melodi'nin kendi sesi onu kesmez. Kulaklıkla daha da hassas çalışır.
- Ekranda görüşme süresi, durum (Dinliyor / Konuşuyorsunuz / Düşünüyor / Konuşuyor), sese göre nabız atan halka ve canlı altyazı var. Tüm konuşma "Konuşma dökümü" altında, sağdaki panelde araç çağrıları ve gecikmeler (ilk ses dahil) görünür.
- Mikrofon düğmesi sessize alır, klavye düğmesi yazarak konuşmak için küçük bir satır açar.
- Konuşma algılama ve araya girme ayarları `web/index.html` başındaki `VAD` sabitlerindedir (gürültülü ortamda `GURULTU_KAT`, erken kesiyorsa `SESSIZLIK_MS` artırılabilir).

## Deneme müşterileri

Kimlik doğrulama için sipariş numarası ve telefonun son 4 hanesi söylenir. Bütün kişiler, telefonlar ve adresler uydurmadır.

**Berk Özbek** (demo müşterisi, telefon son 4 hane **2026**): her senaryo tek müşteriyle denenebilir.

| Sipariş | Ürün | Durum | Ne denenir |
|---|---|---|---|
| 40101 | Yamaha P-45 dijital piyano | 30 gün önce teslim, 6 taksit, 1 taksit gecikmiş | gecikmiş taksit ve ödeme bağlantısı, iade süresi geçmiş, uzatılmış garanti |
| 40102 | Squier Sonic Stratocaster elektro gitar | 6 gün önce teslim | iade (14 gün içinde) |
| 40103 | Boss Katana 50 amfi | Martı Kargo'da yolda | kargo takibi; iptal ve adres değişikliği olmaz |
| 40104 | Shure SM58 mikrofon | hazırlanıyor | adres güncelleme, sipariş iptali |

Örnek arama: "Fender Stratocaster stokta var mı, Liman Kart'la kaç taksit olur?" → "Amfimin kargosu nerede? Sipariş numaram 40103, son dört hane 2026." → "Taksidimi geciktirmişim, ödemek istiyorum." → "Tamam, bağlantıyı gönderin." → "Geçen hafta aldığım elektro gitarı iade etmek istiyorum, sipariş 40102." → "Bir yetkiliyle görüşmek istiyorum." Arayüzdeki **Senaryolar** panelinde beş ayrı senaryo daha var.

<details>
<summary>Diğer müşteriler</summary>

| Müşteri | Sipariş | Telefon son 4 | Durum |
|---|---|---|---|
| Ayşe | 10234 | 4567 | 5 gün önce teslim, iade edilebilir, 6 taksit |
| Ayşe | 10235 | 4567 | Kargoda |
| Ayşe | 10236 | 4567 | Hazırlanıyor |
| Mehmet | 20411 | 6543 | 20 gün önce teslim (iade süresi geçmiş), 1 taksit gecikmiş |
| Mehmet | 20412 | 6543 | İade incelemede |
| Zeynep | 30587 | 2233 | Hazırlanıyor (iptal edilebilir) |

</details>

## Testler

```bash
pytest
```

140 test, 1,5 saniyede; LLM ve internet gerektirmez, gerçek Groq ya da Gemini çağrılmaz. Kapsam: iş kuralları (iade süresi, doğrulama kilidi, başkasının siparişine erişim, taksit ve kredi hesabı, onaysız işlem yapılmaması, kart numarası ve KVKK maskeleme, sayı kelimelerinin rakama çevrilmesi), dil algılama ve İngilizce turlar (Türkçe okunuş kurallarının İngilizceye uygulanmaması, Groq TTS hatasında tarayıcıya düşme), seslendirme hazırlığı (sayı ve marka okunuşu), ajan döngüsü (sahte bir modelle: araç sonucunun doğru id ile dönmesi, model hata verince geçmişin bozulmaması) ve sunucu uçtan uca.

## Sınırlamalar

- **Ücretsiz katman kotaları:** Groq'un ücretsiz katmanında `gpt-oss` modelleri için dakikada yaklaşık 8.000 token sınırı var. Sistem talimatı ve 20 araç şeması her çağrıda yaklaşık 2.000–2.500 token, araç kullanan bir tur iki çağrı yapıyor; hızlı bir konuşmada birkaç turda sınıra gelinip saniyelerce bekleniyor. Bu yüzden varsayılan dil modeli Gemini Flash-Lite; Groq'ta sadece hızlı ve ucuz olan konuşma tanıma kalıyor. Gemini'nin ücretsiz katmanının da günlük istek sınırı var.
- **Konuşma tanıma rakamları kaçırabiliyor:** Whisper bazen "40103"ü "4103" duyuyor. İpucu metni ve sayı normalizasyonu bunu azaltıyor; yine de olursa Melodi tahmin etmeden tekrar istiyor.
- **Gerçek telefon hattı yok:** arama tarayıcıdan yapılıyor; Twilio/SIP bağlantısı yok.
- **Sıra alma basit:** konuşmanın bitişi sessizlik süresiyle (VAD) anlaşılıyor; düşünerek konuşan biri arada 1,3 sn susarsa erken gönderilebilir.
- **İngilizce ses kotası:** Groq Orpheus'un ücretsiz katmanı çok dar (dakikada 10, günde yaklaşık 100 istek; her cümle bir istek). Uzun İngilizce görüşmelerde kota dolunca İngilizceyi tarayıcının sesi okur. İngilizce turlarda ses gecikmesi Türkçeden yüksek olabilir.
- **Dil algılama sadece Türkçe ve İngilizce:** başka bir dilde konuşan arayana Melodi önceki dilde devam eder.
- **Demo verisi:** ödeme, SMS ve kargo sorgusu gerçek değil; veritabanı her açılışta sıfırlanıyor.

## Proje yapısı

```
magaza/     veri.py (demo verisi, SQLite) · kurallar.py (iş kuralları, KVKK, onay kapısı)
ajan/       beyin.py (Gemini/Groq döngüsü, akışlı cevap) · araclar.py (20 araç tanımı) · talimat.md (sistem talimatı)
            ses.py (Whisper, EMA Lightning, Groq Orpheus, FreyaTTS, Piper) · telaffuz.py (marka okunuşları) · dil.py (TR/EN algılama)
web/        index.html (arama ekranı, VAD, araç paneli, senaryolar)
sunucu.py   FastAPI sunucusu, akış, gecikme ölçümü, kayıt
sohbet.py   terminalden yazılı sohbet
kur.sh      tek komutla kurulum (macOS/Linux) · kur.ps1 (Windows)
testler/    pytest testleri
docs/       ekran görüntüsü
```

<details>
<summary><b>Ayrıntılı notlar ve ayarlar</b></summary>


- İlk açılışta ses modelinin ağırlıkları (EMA ~34 MB, FreyaTTS daha büyük) ve yerel Whisper kullanılıyorsa Whisper modeli indirilir, birkaç dakika sürebilir.
- FreyaTTS'in cihazı `FREYA_CIHAZ` ile seçilir; varsayılan `otomatik`: Mac'te Apple GPU (mps), NVIDIA varsa cuda, ikisi de yoksa CPU. `FREYA_ADIM`: FreyaTTS sesi gürültüden adım adım "temizleyerek" üretir; adım sayısı az = hızlı, çok = biraz daha temiz (varsayılan 16, 32'de ses üretimi yaklaşık iki kat uzar). FreyaTTS kurulamazsa Piper'a, o da yoksa tarayıcının sesine geçilir.
- **Marka okunuşları:** Yabancı marka ve model adları (Fender, Stratocaster, Ernie Ball, Pearl…) seslendirilmeden önce `ajan/telaffuz.py` içindeki sözlükle Türkçe okunuşa çevrilir ("Stratocaster" → "Stratokastır"). Ekranda ve dökümde orijinal yazım kalır. Yeni marka eklemek için `TELAFFUZ` sözlüğüne `"Yazılış": "Okunuş"` satırı ekle; Türkçe kurallarla zaten doğru okunanları (Yamaha, Roland) ekleme. Tireler (FP-30X, 2-3 gün, modelin yazdığı Unicode tire çeşitleri), "/", "&", "#", "x" gibi işaretler de okunacak hâle getirilir.
- **Sunucu zaten açıksa:** `./kur.sh` ikinci bir sunucu açmaz, "Melodi zaten çalışıyor" deyip tarayıcıyı ona açar. Kod değiştiyse `./kur.sh --yeniden` çalışanı kapatıp güncel kodla başlatır.
- **Demo verisi her açılışta sıfırlanır:** Veritabanı bellekte, bugünün tarihine göre yeniden üretilir. Bir denemede iade ya da iptal yaptıysan aynı denemeyi tekrarlamak için sunucuyu yeniden başlat.
- **Ses: EMA Lightning** (Apache-2.0, [canberk7/ema-lightning](https://github.com/canberk7/ema-lightning)). Önerilen ve Groq kurulumlarının sesidir, betik onu kurar ve `.env` içine `TTS_MOTORU=ema` yazar. Yerel kurulumda da istersen `./kur.sh --ema` ya da `.venv/bin/python -m pip install ema-lightning==1.1.2` ile kurulur (requirements.txt'te değil, çünkü PyTorch getirir ve `--hafif` kurulumda gerekmez). Ağırlıklar (~34 MB) ilk açılışta Hugging Face'ten iner. `EMA_CIHAZ` (varsayılan otomatik: NVIDIA varsa cuda, yoksa cpu; M1'de CPU, mps'ten ~4 kat hızlı) ve `EMA_TOHUM` (sabit ses) ayarlanabilir. Yüklenemezse Piper'a, o da yoksa tarayıcının sesine geçilir.
- Windows'ta Türkçe tanıma daha doğru olsun istersen `.env` içinde `STT_MODEL_CPU=medium` (daha yavaş) kullan.
- Sadece yazıyla denemek için: `python sohbet.py`.

</details>

## Sonraki adımlar

- Gerçek telefon hattı (Twilio ya da SIP)
- Akışlı konuşma tanıma ve modelle sıra alma (sessizlik süresi yerine)
- Talimat ve araç şemalarını kısaltıp tur başına token'ı azaltmak
- Yapay bir "müşteri" ajanıyla otomatik konuşma senaryosu testleri

## Teşekkür ve lisanslar

- Dil modeli: [Google Gemini](https://ai.google.dev) (Flash-Lite) ve [Groq](https://groq.com) üzerinde `gpt-oss`
- Konuşma tanıma: [Groq](https://groq.com) üzerinde `whisper-large-v3`; yerelde [Whisper](https://github.com/openai/whisper) / [mlx-whisper](https://github.com/ml-explore/mlx-examples) / faster-whisper
- Seslendirme: [EMA Lightning](https://github.com/canberk7/ema-lightning) (Apache-2.0); İngilizce: [Groq](https://groq.com) üzerinde Canopy Labs Orpheus
- Alternatif seslendirme: [FreyaTTS-small](https://huggingface.co/freyavoice/freya-tts) (Apache-2.0)
- Yedek seslendirme: [Piper](https://github.com/OHF-Voice/piper1-gpl)
