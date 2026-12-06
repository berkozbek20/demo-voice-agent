# Melodi: tek komutla kurulum ve çalıştırma (Windows PowerShell).
#
#   powershell -ExecutionPolicy Bypass -File kur.ps1           her şeyi kurar ve sunucuyu açar; ilk seferde kurulum tipini sorar (varsayılan önerilen)
#   powershell -ExecutionPolicy Bypass -File kur.ps1 -Gemini   önerilen: Gemini LLM + Groq Whisper + EMA Lightning sesi (iki ücretsiz anahtar)
#   powershell -ExecutionPolicy Bypass -File kur.ps1 -Groq     tek anahtar: Groq LLM + Groq Whisper + EMA Lightning sesi (dakikalık sınır dar)
#   powershell -ExecutionPolicy Bypass -File kur.ps1 -Yerel    ses bilgisayarda kalır: Gemini LLM + yerel Whisper + FreyaTTS sesi
#   powershell -ExecutionPolicy Bypass -File kur.ps1 -Hafif    ses modellerini atlar (hızlı kurulum, tarayıcının sesi)
#   powershell -ExecutionPolicy Bypass -File kur.ps1 -Ema      yerel kurulumda da EMA Lightning'i kurar
#
# Tekrar çalıştırmak güvenli ve hızlıdır: biten adımlar atlanır.
# GROQ_API_KEY / GEMINI_API_KEY ortam değişkeni tanımlıysa anahtar sorulmaz.
# KUR_TARAYICI=0 ise tarayıcı otomatik açılmaz.

param([switch]$Hafif, [switch]$Groq, [switch]$Gemini, [switch]$Yerel, [switch]$Ema)

# "Stop" kullanılmıyor: PowerShell 5.1, stderr'e yazan programlarda (pip, py) yanlışlıkla hata fırlatır.
$ErrorActionPreference = "Continue"
Set-Location -LiteralPath $PSScriptRoot
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
$env:PYTHONUTF8 = "1"

function Adim($m)  { Write-Host "`n==> $m" -ForegroundColor Cyan }
function Uyari($m) { Write-Host "[uyarı] $m" -ForegroundColor Yellow }
function Hata($m)  { Write-Host "[hata] $m" -ForegroundColor Red; exit 1 }
function Ozet($yol) { (Get-FileHash -Algorithm SHA1 -LiteralPath $yol).Hash }
function Calistir([string]$exe, [string[]]$argumanlar) {
    & $exe @argumanlar | Out-Host
    return ($LASTEXITCODE -eq 0)
}

# 1) Python 3.10+ bul (3.12 / 3.13 tercih edilir)
Adim "Python aranıyor"
$PY = $null; $PYARG = @()
$kontrol = "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)"
if (Get-Command py -ErrorAction SilentlyContinue) {
    foreach ($s in "3.12", "3.13", "3.11", "3.14", "3.10") {
        & py "-$s" -c $kontrol 2>$null
        if ($LASTEXITCODE -eq 0) { $PY = "py"; $PYARG = @("-$s"); break }
    }
}
if (-not $PY) {
    foreach ($aday in "python", "python3") {
        $k = Get-Command $aday -ErrorAction SilentlyContinue
        # WindowsApps altındaki "python" Microsoft Store kısayoludur, gerçek Python değildir.
        if ($k -and $k.Source -notlike "*WindowsApps*") {
            & $aday -c $kontrol 2>$null
            if ($LASTEXITCODE -eq 0) { $PY = $aday; break }
        }
    }
}
if (-not $PY) { Hata "Python 3.10 veya üstü bulunamadı. Kur: winget install Python.Python.3.12  (ya da https://www.python.org/downloads/ , kurarken 'Add to PATH' kutusunu işaretle)" }
& $PY @PYARG --version

# 2) Sanal ortam
$VPY = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
$venvSaglam = $false
if (Test-Path $VPY) { & $VPY -c "import sys" 2>$null; $venvSaglam = ($LASTEXITCODE -eq 0) }
if (-not $venvSaglam) {
    Adim "Sanal ortam (.venv) oluşturuluyor"
    if (Test-Path .venv) { Remove-Item -Recurse -Force .venv }
    if (-not (Calistir $PY ($PYARG + @("-m", "venv", ".venv")))) { Hata "venv oluşturulamadı." }
    Calistir $VPY @("-m", "pip", "install", "-q", "--upgrade", "pip") | Out-Null
}

# 3b) .env, dil modeli seçimi ve API anahtarı (kurulumdan önce: neyin kurulacağı seçime bağlı)
$envYol = Join-Path $PSScriptRoot ".env"
function AyarOku($ad) {
    $s = @(Get-Content $envYol -Encoding UTF8) | Where-Object { $_ -like "$ad=*" } | Select-Object -Last 1
    if ($s) { return $s.Substring($ad.Length + 1).Trim() } else { return "" }
}
function AyarYaz($ad, $deger) {
    $satirlar = @(Get-Content $envYol -Encoding UTF8)
    $yeni = "$ad=$deger"; $bulundu = $false
    for ($i = 0; $i -lt $satirlar.Count; $i++) {
        if ($satirlar[$i] -like "$ad=*") { $satirlar[$i] = $yeni; $bulundu = $true; break }
    }
    if (-not $bulundu) { $satirlar = $satirlar + @($yeni) }
    # BOM'suz UTF-8 yaz (python-dotenv BOM'u sevmez)
    [System.IO.File]::WriteAllLines($envYol, [string[]]$satirlar, [System.Text.UTF8Encoding]::new($false))
}
# .env.ornek'teki yer tutucu (buraya-anahtarin) anahtar sayılmaz.
function AnahtarVar($ad) { $d = AyarOku $ad; return ($d -and $d -ne "buraya-anahtarin") }

$envYeni = $false
if (-not (Test-Path .env)) { Adim ".env hazırlanıyor"; Copy-Item .env.ornek .env; $envYeni = $true }
$MOTOR = if ($Groq) { "groq" } elseif ($Yerel) { "yerel" } elseif ($Gemini) { "gemini" } else { "" }
if (-not $MOTOR -and -not $envYeni) {
    # Daha önce kurulmuş: .env'deki seçim anahtarlarıyla birlikte duruyorsa tekrar sorma.
    $eski = AyarOku "LLM_MOTORU"
    if ($eski -eq "groq" -and (AnahtarVar "GROQ_API_KEY")) { $MOTOR = "groq" }
    elseif ($eski -eq "gemini") {
        if ((AyarOku "TTS_MOTORU") -eq "freya" -or (AyarOku "STT_MOTORU") -eq "yerel") {
            if (AnahtarVar "GEMINI_API_KEY") { $MOTOR = "yerel" }
        } elseif ((AnahtarVar "GEMINI_API_KEY") -and (AnahtarVar "GROQ_API_KEY")) { $MOTOR = "gemini" }
    }
}
if (-not $MOTOR) {
    Write-Host ""
    Write-Host "Hangi kurulum?"
    Write-Host "  1) Önerilen: Gemini dil modeli + Groq konuşma tanıma + EMA Lightning sesi (iki ücretsiz anahtar)"
    Write-Host "  2) Sadece Groq: tek anahtar, ama ücretsiz katmanın dakikalık sınırı dar, cevaplar bekleyebilir"
    Write-Host "  3) Yerel ses: Gemini + bilgisayarda Whisper + FreyaTTS (ses dışarı çıkmaz, daha yavaş)"
    $secim = "$(Read-Host "Seçim [1]")".Trim()
    $MOTOR = if ($secim -in @("2", "groq", "Groq")) { "groq" } elseif ($secim -in @("3", "yerel")) { "yerel" } else { "gemini" }
}
function AnahtarIste($ad, $adres) {
    if (AnahtarVar $ad) { return }
    $anahtar = [Environment]::GetEnvironmentVariable($ad)
    if (-not $anahtar) {
        Write-Host "$ad gerekiyor. Ücretsiz al: $adres"
        $gizli = Read-Host "Anahtarı yapıştır (ekranda görünmez) ve Enter'a bas" -AsSecureString
        $anahtar = [System.Net.NetworkCredential]::new("", $gizli).Password
    }
    $anahtar = "$anahtar".Trim()
    if (-not $anahtar) { Hata "Anahtar girilmedi. .env dosyasındaki $ad= satırına yazıp kur.ps1'i tekrar çalıştır." }
    AyarYaz $ad $anahtar
    Write-Host "$ad .env dosyasına yazıldı."
}
if ($MOTOR -in @("gemini", "yerel")) { AnahtarIste "GEMINI_API_KEY" "https://aistudio.google.com/apikey" }
if ($MOTOR -in @("gemini", "groq")) { AnahtarIste "GROQ_API_KEY" "https://console.groq.com/keys" }
if ($MOTOR -eq "yerel") {
    AyarYaz "LLM_MOTORU" "gemini"; AyarYaz "STT_MOTORU" "yerel"
    if ($Ema) { AyarYaz "TTS_MOTORU" "ema" } else { AyarYaz "TTS_MOTORU" "freya" }
} else {
    AyarYaz "LLM_MOTORU" $(if ($MOTOR -eq "groq") { "groq" } else { "gemini" }); AyarYaz "STT_MOTORU" "groq"
    if (-not $Hafif) { AyarYaz "TTS_MOTORU" "ema"; $Ema = $true }
}
Write-Host "Kurulum: $MOTOR (değiştirmek için: kur.ps1 -Gemini, -Groq ya da -Yerel)"

# 3) Temel paketler (requirements.txt değiştiyse yeniden kurulur)
$iz = ".venv\.kur_temel"
if (-not (Test-Path $iz) -or (Get-Content $iz) -ne (Ozet "requirements.txt")) {
    Adim "Temel paketler kuruluyor (requirements.txt)"
    if (-not (Calistir $VPY @("-m", "pip", "install", "-r", "requirements.txt"))) { Hata "Paketler kurulamadı (yukarıdaki hataya bak)." }
    Ozet "requirements.txt" | Set-Content $iz
} else { Write-Host "Temel paketler hazır." }

# 4) FreyaTTS (yerel kurulumun sesi). Önerilen ve Groq kurulumları EMA Lightning kullanır, FreyaTTS'i atlar.
#    Başarısız olursa uygulama Piper'a / tarayıcı sesine geçer.
if (-not $Hafif) {
    $iz = ".venv\.kur_freya"
    if ($MOTOR -eq "yerel" -and -not (Test-Path FreyaTTS)) {
        Adim "FreyaTTS indiriliyor"
        if (Get-Command git -ErrorAction SilentlyContinue) {
            if (-not (Calistir "git" @("clone", "--depth", "1", "https://github.com/freyavoiceai/FreyaTTS.git", "FreyaTTS"))) {
                Uyari "FreyaTTS indirilemedi, tarayıcının sesiyle devam edilecek."
                if (Test-Path FreyaTTS) { Remove-Item -Recurse -Force FreyaTTS }
            }
        } else { Uyari "git bulunamadı, FreyaTTS atlandı (kur: winget install Git.Git)." }
    }
    if ($MOTOR -eq "yerel" -and (Test-Path "FreyaTTS\requirements.txt")) {
        if (-not (Test-Path $iz) -or (Get-Content $iz) -ne (Ozet "FreyaTTS\requirements.txt")) {
            Adim "FreyaTTS paketleri kuruluyor (PyTorch dahil, birkaç dakika sürebilir)"
            if (Calistir $VPY @("-m", "pip", "install", "-r", "FreyaTTS\requirements.txt")) {
                Ozet "FreyaTTS\requirements.txt" | Set-Content $iz
            } else { Uyari "FreyaTTS paketleri kurulamadı. Uygulama Piper'la ya da tarayıcının sesiyle çalışacak." }
        } else { Write-Host "FreyaTTS hazır." }
    }

    # 5) Piper yedek sesi (~60 MB)
    if (-not (Test-Path "sesler\tr_TR-dfki-medium.onnx")) {
        Adim "Piper yedek sesi indiriliyor"
        if (-not (Calistir $VPY @("-m", "piper_tts.download_voices", "tr_TR-dfki-medium", "--data-dir", "sesler"))) {
            Uyari "Piper sesi indirilemedi (isteğe bağlı, devam ediliyor)."
        }
    }
} else { Write-Host "Hafif mod: FreyaTTS, EMA ve Piper atlandı, cevapları tarayıcının sesi okuyacak." }

# 5b) EMA Lightning (Groq kurulumunun sesi; ~34 MB ağırlık ilk çalıştırmada iner)
if ($Ema) {
    & $VPY -c "import ema_lightning" 2>$null
    if ($LASTEXITCODE -ne 0) {
        Adim "EMA Lightning kuruluyor (PyTorch dahil, birkaç dakika sürebilir)"
        if (-not (Calistir $VPY @("-m", "pip", "install", "-q", "ema-lightning==1.1.2"))) {
            Uyari "EMA Lightning kurulamadı. Uygulama Piper'la ya da tarayıcının sesiyle çalışacak."
        }
    }
}

# 7) Boş port bul ve sunucuyu başlat
$PORT = if ($env:PORT) { [int]$env:PORT } else { 8000 }
while ($true) {
    $c = New-Object System.Net.Sockets.TcpClient
    try { $c.Connect("127.0.0.1", $PORT); $c.Close(); Uyari "$PORT portu dolu, $($PORT + 1) deneniyor."; $PORT++ }
    catch { break }
}
$URL = "http://localhost:$PORT"

Adim "Sunucu başlatılıyor: $URL"
Write-Host "İlk açılışta Whisper modeli indirilir, birkaç dakika sürebilir. Durdurmak için Ctrl+C."

if ($env:KUR_TARAYICI -ne "0") {
    # Sunucu cevap verince tarayıcıyı aç (en fazla 30 dk bekler).
    Start-Job -ArgumentList $URL -ScriptBlock {
        param($u)
        for ($i = 0; $i -lt 900; $i++) {
            Start-Sleep -Seconds 2
            try { Invoke-WebRequest -Uri $u -UseBasicParsing -TimeoutSec 2 | Out-Null; Start-Process $u; return } catch {}
        }
    } | Out-Null
}

& $VPY -m uvicorn sunucu:app --port $PORT
Get-Job | Remove-Job -Force -ErrorAction SilentlyContinue
