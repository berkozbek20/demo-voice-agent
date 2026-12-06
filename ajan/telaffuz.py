"""Marka ve model adlarının Türkçe okunuşu (telaffuz sözlüğü).

Seslendiriciler (EMA, FreyaTTS) yabancı adları Türkçe harf kurallarıyla okur: "Stratocaster"
"stra-to-ca-ster" olur. Sese gitmeden hemen önce bu sözlükle Türkçe okunuşa çevrilir.
Ekranda ve konuşma dökümünde orijinal yazım kalır; sadece seslendirilecek metin değişir.

Genişletmek için TELAFFUZ'a "yazılış": "okunuş" satırı ekle. Eşleşme büyük/küçük harfe
duyarsızdır ve kelime sınırına bakar ("Boss" eşleşir, "Bossa" eşleşmez). Çok kelimeli adlar
("Les Paul") tek kelimelilerden önce uygulanır. Türkçe ekler korunur: "Fender'ı" -> "Fendır'ı".
"""

import re

# Türkçe harf kurallarıyla zaten doğru okunan adlar (Yamaha, Roland, Korg, Kala, Katana) eklenmez:
# "Kala" gibi Türkçe kelimeyle çakışanlar ("beş gün kala") yanlışlıkla değişmesin.
TELAFFUZ = {
    # Mağazadaki ürünler
    "Fender": "Fendır",
    "Player": "Pleyır",
    "Stratocaster": "Stratokastır",
    "Pearl": "Pörl",
    "Roadshow": "Roudşov",
    "Ernie Ball": "Örni Bol",
    # Sık sorulabilecek diğer markalar ve modeller
    "Telecaster": "Telekastır",
    "Squier": "Skuayır",
    "Gibson": "Gibsın",
    "Les Paul": "Les Pol",
    "Epiphone": "Epifon",
    "Ibanez": "İbanez",
    "Taylor": "Teylır",
    "Marshall": "Marşıl",
    "Boss": "Bos",
    "Casio": "Kasyo",
    "Shure": "Şur",
    "Sennheiser": "Zenhayzır",
    "Audio-Technica": "Odyo Teknika",
    "Behringer": "Beringır",
    "D'Addario": "Dadario",
    "Elixir": "İliksır",
    "Zildjian": "Zilciyan",
    "Vic Firth": "Vik Förs",
    "Steinway": "Ştaynvey",
    "Sony": "Soni",
    "Jazz Bass": "Caz Beys",
    "Precision": "Prisijın",
    "Wi-Fi": "Vay Fay",
    "Bluetooth": "Bluetut",
    "USB": "yu es bi",
}

_DESEN = re.compile(
    r"(?<![\w'])(" + "|".join(re.escape(k) for k in sorted(TELAFFUZ, key=len, reverse=True)) + r")(?![\w-])",
    re.IGNORECASE)
_ANAHTAR = {k.lower(): v for k, v in TELAFFUZ.items()}


def telaffuz_uygula(metin: str) -> str:
    """'Fender Player Stratocaster' -> 'Fendır Pleyır Stratokastır' (sadece sese giden metinde)."""
    def degistir(m):
        okunus = _ANAHTAR[m.group().lower()]
        # cümle başında büyük harf korunur, tamamı küçük yazılmışsa okunuş da küçük
        return okunus if m.group()[0].isupper() else okunus[0].lower() + okunus[1:]
    return _DESEN.sub(degistir, metin)
