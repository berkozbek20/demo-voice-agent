"""Terminalden yazıyla sohbet: ses katmanı olmadan ajanı denemek için.

Çalıştırma:  python sohbet.py
"""

import sys

# Windows konsolu Türkçe karakterlerde hata vermesin diye çıktıyı UTF-8'e çeviriyoruz.
for _akis in (sys.stdout, sys.stderr):
    if hasattr(_akis, "reconfigure"):
        _akis.reconfigure(encoding="utf-8", errors="replace")

from dotenv import load_dotenv

load_dotenv()

from ajan.beyin import Ajan  # noqa: E402
from magaza.kurallar import Magaza  # noqa: E402
from magaza.veri import veritabani_olustur  # noqa: E402


def main():
    ajan = Ajan(Magaza(veritabani_olustur()))
    print(f"Melodi: {ajan.selamla()}  (çıkmak için boş satır)\n")
    while True:
        metin = input("Siz: ").strip()
        if not metin:
            break
        tur = ajan.cevapla(metin)
        for c in tur.arac_cagrilari:
            print(f"   [araç] {c['ad']}({c['args']}) -> {c['sonuc']}")
        print(f"Melodi: {tur.cevap}   ({tur.llm_ms} ms)\n")


if __name__ == "__main__":
    main()
