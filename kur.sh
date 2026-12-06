#!/usr/bin/env bash
# Melodi: tek komutla kurulum ve çalıştırma (macOS / Linux).
#
#   ./kur.sh            her şeyi kurar ve sunucuyu açar; ilk seferde kurulum tipini sorar (varsayılan önerilen)
#   ./kur.sh --gemini   önerilen: Gemini LLM + Groq Whisper + EMA Lightning sesi (iki ücretsiz anahtar)
#   ./kur.sh --groq     tek anahtar: Groq LLM + Groq Whisper + EMA Lightning sesi (ücretsiz katman dakikalık sınırı dar)
#   ./kur.sh --yerel    ses bilgisayarda kalır: Gemini LLM + yerel Whisper + FreyaTTS sesi (tek anahtar)
#   ./kur.sh --hafif    ses modellerini (EMA, FreyaTTS, Piper) atlar; hızlı kurulum, tarayıcının sesi kullanılır
#   ./kur.sh --ema      yerel kurulumda da EMA Lightning'i kurar (.env'de TTS_MOTORU=ema ile seçilir)
#   ./kur.sh --yeniden  Melodi zaten çalışıyorsa onu kapatıp güncel kodla yeniden başlatır
#
# Tekrar çalıştırmak güvenli ve hızlıdır: biten adımlar atlanır.
# GROQ_API_KEY / GEMINI_API_KEY ortam değişkeni tanımlıysa anahtar sorulmaz.
# KUR_TARAYICI=0 ise tarayıcı otomatik açılmaz.

set -euo pipefail
cd "$(dirname "$0")"

HAFIF=0
EMA=0
YENIDEN=0
MOTOR="${MOTOR:-}"   # gemini | groq | yerel (boşsa .env'den ya da soruyla belirlenir)
for arg in "$@"; do
  case "$arg" in
    --hafif) HAFIF=1 ;;
    --ema) EMA=1 ;;
    --yeniden) YENIDEN=1 ;;
    --groq) MOTOR=groq ;;
    --gemini) MOTOR=gemini ;;
    --yerel) MOTOR=yerel ;;
    -h|--help) sed -n 2,14p "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Bilinmeyen seçenek: $arg (yardım: ./kur.sh --help)"; exit 1 ;;
  esac
done

adim()  { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
uyari() { printf '\033[1;33m[uyarı] %s\033[0m\n' "$*"; }
hata()  { printf '\033[1;31m[hata] %s\033[0m\n' "$*"; exit 1; }
ozet()  { (command -v shasum >/dev/null && shasum "$1" || sha1sum "$1") | cut -d' ' -f1; }

# 1) Python 3.10+ bul (3.12 / 3.13 tercih edilir)
adim "Python aranıyor"
PY=""
for aday in python3.12 python3.13 python3.11 python3.14 python3.10 python3 python; do
  if command -v "$aday" >/dev/null 2>&1 &&
     "$aday" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
    PY="$aday"; break
  fi
done
if [ -z "$PY" ]; then
  if [ "$(uname)" = "Darwin" ]; then
    hata "Python 3.10 veya üstü bulunamadı. Kur: brew install python@3.12  (ya da https://www.python.org/downloads/)"
  else
    hata "Python 3.10 veya üstü bulunamadı. Kur: sudo apt install python3 python3-venv  (dağıtımına göre)"
  fi
fi
echo "Kullanılan: $PY ($("$PY" --version 2>&1))"

# 2) Sanal ortam
VPY=".venv/bin/python"
if [ ! -x "$VPY" ] || ! "$VPY" -c 'import sys' 2>/dev/null; then
  adim "Sanal ortam (.venv) oluşturuluyor"
  rm -rf .venv
  "$PY" -m venv .venv || hata "venv oluşturulamadı. Linux'ta: sudo apt install python3-venv"
  "$VPY" -m pip install -q --upgrade pip
fi

# 3b) .env, dil modeli seçimi ve API anahtarı (kurulumdan önce: neyin kurulacağı seçime bağlı)
ayar_yaz() {
  # .env'de AD=değer satırını yazar ya da ekler. Değer ortam değişkeniyle geçer:
  # kabuk kaçış sorunları olmasın, anahtar süreç listesinde görünmesin.
  AYAR_AD="$1" AYAR_DEGER="$2" "$VPY" - <<'PYEOF'
import os, pathlib
p = pathlib.Path(".env")
satirlar = p.read_text(encoding="utf-8").splitlines()
ad, yeni = os.environ["AYAR_AD"], os.environ["AYAR_AD"] + "=" + os.environ["AYAR_DEGER"].strip()
for i, s in enumerate(satirlar):
    if s.startswith(ad + "="):
        satirlar[i] = yeni
        break
else:
    satirlar.append(yeni)
p.write_text("\n".join(satirlar) + "\n", encoding="utf-8")
PYEOF
}
ayar_oku() { grep -E "^$1=" .env 2>/dev/null | tail -1 | cut -d= -f2- | tr -d '[:space:]' || true; }
# .env.ornek'teki yer tutucu (buraya-anahtarin) anahtar sayılmaz.
anahtar_var() { local d; d="$(ayar_oku "$1")"; [ -n "$d" ] && [ "$d" != "buraya-anahtarin" ]; }

tty_var() { { : < /dev/tty; } 2>/dev/null; }  # soru sorulabilir mi (CI ya da boru hattında hayır)

ENV_YENI=0
if [ ! -f .env ]; then
  adim ".env hazırlanıyor"
  cp .env.ornek .env
  ENV_YENI=1
fi
if [ -z "$MOTOR" ] && [ "$ENV_YENI" = 0 ]; then
  # Daha önce kurulmuş: .env'deki seçim anahtarlarıyla birlikte duruyorsa tekrar sorma.
  case "$(ayar_oku LLM_MOTORU)" in
    groq) anahtar_var GROQ_API_KEY && MOTOR=groq ;;
    gemini)
      if [ "$(ayar_oku TTS_MOTORU)" = freya ] || [ "$(ayar_oku STT_MOTORU)" = yerel ]; then
        anahtar_var GEMINI_API_KEY && MOTOR=yerel
      else
        anahtar_var GEMINI_API_KEY && anahtar_var GROQ_API_KEY && MOTOR=gemini
      fi ;;
  esac
fi
if [ -z "$MOTOR" ]; then
  MOTOR=gemini
  if tty_var; then
    echo
    echo "Hangi kurulum?"
    echo "  1) Önerilen: Gemini dil modeli + Groq konuşma tanıma + EMA Lightning sesi (iki ücretsiz anahtar)"
    echo "  2) Sadece Groq: tek anahtar, ama ücretsiz katmanın dakikalık sınırı dar, cevaplar bekleyebilir"
    echo "  3) Yerel ses: Gemini + bilgisayarda Whisper + FreyaTTS (ses dışarı çıkmaz, daha yavaş)"
    printf "Seçim [1]: "
    read -r SECIM < /dev/tty || SECIM=""
    case "$SECIM" in 2|groq|Groq) MOTOR=groq ;; 3|yerel) MOTOR=yerel ;; esac
  fi
fi

anahtar_iste() {
  # $1 = .env'deki ad, $2 = anahtarın alınacağı adres. Ortam değişkeni varsa onu kullanır.
  local ad="$1" adres="$2" deger
  anahtar_var "$ad" && return 0
  deger="${!ad:-}"
  if [ -z "$deger" ]; then
    echo "$ad gerekiyor. Ücretsiz al: $adres"
    if tty_var; then
      printf "Anahtarı yapıştır (ekranda görünmez) ve Enter'a bas: "
      read -rs deger < /dev/tty || deger=""; echo
    fi
  fi
  [ -n "$deger" ] || hata "Anahtar girilmedi. .env dosyasındaki $ad= satırına yazıp ./kur.sh'ı tekrar çalıştır."
  ayar_yaz "$ad" "$deger"
  echo "$ad .env dosyasına yazıldı."
}
case "$MOTOR" in
  gemini|yerel) anahtar_iste GEMINI_API_KEY "https://aistudio.google.com/apikey" ;;
esac
case "$MOTOR" in
  gemini|groq) anahtar_iste GROQ_API_KEY "https://console.groq.com/keys" ;;
esac

case "$MOTOR" in
  gemini)
    ayar_yaz LLM_MOTORU gemini; ayar_yaz STT_MOTORU groq
    [ "$HAFIF" = 1 ] || { ayar_yaz TTS_MOTORU ema; EMA=1; } ;;
  groq)
    ayar_yaz LLM_MOTORU groq; ayar_yaz STT_MOTORU groq
    [ "$HAFIF" = 1 ] || { ayar_yaz TTS_MOTORU ema; EMA=1; } ;;
  yerel)
    ayar_yaz LLM_MOTORU gemini; ayar_yaz STT_MOTORU yerel
    if [ "$EMA" = 1 ]; then ayar_yaz TTS_MOTORU ema; else ayar_yaz TTS_MOTORU freya; fi ;;
esac
echo "Kurulum: $MOTOR (değiştirmek için: ./kur.sh --gemini, --groq ya da --yerel)"

# 3) Temel paketler (requirements.txt değiştiyse yeniden kurulur)
IZ=".venv/.kur_temel"
if [ ! -f "$IZ" ] || [ "$(cat "$IZ")" != "$(ozet requirements.txt)" ]; then
  adim "Temel paketler kuruluyor (requirements.txt)"
  "$VPY" -m pip install -r requirements.txt || hata "Paketler kurulamadı (yukarıdaki hataya bak)."
  ozet requirements.txt > "$IZ"
else
  echo "Temel paketler hazır."
fi

# 4) FreyaTTS (yerel kurulumun sesi). Önerilen ve Groq kurulumları EMA Lightning kullanır, FreyaTTS'i atlar.
#    Başarısız olursa uygulama Piper'a / tarayıcı sesine geçer.
if [ "$HAFIF" = 0 ]; then
  if [ "$MOTOR" = yerel ]; then
  IZ=".venv/.kur_freya"
  if [ ! -d FreyaTTS ]; then
    adim "FreyaTTS indiriliyor"
    if command -v git >/dev/null 2>&1; then
      git clone --depth 1 https://github.com/freyavoiceai/FreyaTTS.git FreyaTTS ||
        { uyari "FreyaTTS indirilemedi, tarayıcının sesiyle devam edilecek."; rm -rf FreyaTTS; }
    else
      uyari "git bulunamadı, FreyaTTS atlandı."
    fi
  fi
  if [ -f FreyaTTS/requirements.txt ]; then
    if [ ! -f "$IZ" ] || [ "$(cat "$IZ")" != "$(ozet FreyaTTS/requirements.txt)" ]; then
      adim "FreyaTTS paketleri kuruluyor (PyTorch dahil, birkaç dakika sürebilir)"
      if "$VPY" -m pip install -r FreyaTTS/requirements.txt; then
        ozet FreyaTTS/requirements.txt > "$IZ"
      else
        uyari "FreyaTTS paketleri kurulamadı. Uygulama Piper'la ya da tarayıcının sesiyle çalışacak."
      fi
    else
      echo "FreyaTTS hazır."
    fi
  fi

  fi

  # 5) Piper yedek sesi (~60 MB)
  if [ ! -f sesler/tr_TR-dfki-medium.onnx ]; then
    adim "Piper yedek sesi indiriliyor"
    "$VPY" -m piper_tts.download_voices tr_TR-dfki-medium --data-dir sesler ||
      uyari "Piper sesi indirilemedi (isteğe bağlı, devam ediliyor)."
  fi
else
  echo "Hafif mod: FreyaTTS, EMA ve Piper atlandı, cevapları tarayıcının sesi okuyacak."
fi

# 5b) İsteğe bağlı: EMA Lightning (alternatif Türkçe ses, ~34 MB ağırlık ilk çalıştırmada iner)
if [ "$EMA" = 1 ] && ! "$VPY" -c "import ema_lightning" 2>/dev/null; then
  adim "EMA Lightning kuruluyor (PyTorch dahil, birkaç dakika sürebilir)"
  "$VPY" -m pip install -q "ema-lightning==1.1.2" ||
    uyari "EMA Lightning kurulamadı (isteğe bağlı, devam ediliyor)."
fi

# 7) Boş port bul ve sunucuyu başlat
PORT="${PORT:-8000}"
tarayici_ac() {
  if [ "${KUR_TARAYICI:-1}" != 0 ]; then
    if command -v open >/dev/null; then open "$1"
    elif command -v xdg-open >/dev/null; then xdg-open "$1" >/dev/null 2>&1
    fi
  fi
}
# Port doluysa ve orada zaten Melodi çalışıyorsa ikinci bir sunucu açma (eski kodla çalışan
# ikinci sunucu kafa karıştırıyor): ya onu kullan ya da --yeniden ile kapatıp yeniden başlat.
if "$VPY" -c "import urllib.request,sys; sys.exit(0 if b'Melodi' in urllib.request.urlopen('http://127.0.0.1:$PORT', timeout=2).read() else 1)" 2>/dev/null; then
  if [ "$YENIDEN" = 1 ]; then
    adim "Çalışan Melodi ($PORT) kapatılıyor, güncel kodla yeniden başlatılacak"
    kill $(lsof -tiTCP:"$PORT" -sTCP:LISTEN) 2>/dev/null || true
    for _ in $(seq 1 20); do lsof -tiTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1 || break; sleep 0.5; done
  else
    echo "Melodi zaten çalışıyor: http://localhost:$PORT"
    echo "Kod değiştiyse yeniden başlatmak için: ./kur.sh --yeniden"
    tarayici_ac "http://localhost:$PORT"
    exit 0
  fi
fi
while "$VPY" -c "import socket,sys; s=socket.socket(); sys.exit(s.connect_ex(('127.0.0.1',$PORT))!=0)" 2>/dev/null; do
  uyari "$PORT portu dolu, $((PORT + 1)) deneniyor."
  PORT=$((PORT + 1))
done
URL="http://localhost:$PORT"

adim "Sunucu başlatılıyor: $URL"
echo "İlk açılışta Whisper modeli (~1.5 GB) indirilir, birkaç dakika sürebilir. Durdurmak için Ctrl+C."

if [ "${KUR_TARAYICI:-1}" != 0 ]; then
  # Sunucu cevap verince tarayıcıyı aç (en fazla 30 dk bekler, sunucu kapanırsa vazgeçer).
  (
    for _ in $(seq 1 900); do
      sleep 2
      kill -0 $$ 2>/dev/null || exit 0
      if "$VPY" -c "import urllib.request; urllib.request.urlopen('$URL', timeout=2)" 2>/dev/null; then
        if command -v open >/dev/null; then open "$URL"
        elif command -v xdg-open >/dev/null; then xdg-open "$URL" >/dev/null 2>&1
        fi
        echo; echo "Hazır: $URL (tarayıcıda açıldı, mikrofon iznini ver)"
        exit 0
      fi
    done
  ) &
fi

exec "$VPY" -m uvicorn sunucu:app --port "$PORT"
