"""Arayanın dilini (Türkçe / İngilizce) belirler.

Sesli turda Whisper'ın algıladığı dil kullanılır; yazılı turda ve Whisper'ın emin olamadığı
kısa ifadelerde basit bir sezgisel yöntem: Türkçe harfler ve sık geçen kelimeler.
Sadece "tr" ve "en" desteklenir; başka bir dil ya da kararsız durumda önceki turun dili kalır.
"""

import re

DILLER = ("tr", "en")
VARSAYILAN = "tr"

_TR_HARF = re.compile(r"[çğıöşüÇĞİÖŞÜ]")
_KELIME = re.compile(r"[a-zçğıöşü']+")

# Sık kullanılan, diğer dilde pek geçmeyen kelimeler (küçük harf, Türkçe karaktersiz yazılışlar dahil)
_TR_KELIMELER = {
    "merhaba", "evet", "hayir", "tamam", "tesekkur", "tesekkurler", "sagol", "lutfen", "bir", "iki", "uc",
    "ve", "ile", "bu", "su", "ne", "neden", "nasil", "nerede", "kac", "var", "yok", "mi", "mu", "mı", "mü",
    "ben", "sen", "biz", "siz", "benim", "sizin", "icin", "ama", "cok", "daha", "gibi", "kadar", "olur",
    "istiyorum", "siparis", "siparisim", "kargo", "kargom", "iade", "taksit", "numaram", "numarasi",
    "hanesi", "son", "dort", "alo", "pardon", "efendim", "gitar", "gitarim", "piyano", "stokta", "musun",
    "misiniz", "miyim", "abi", "hocam", "yardim", "bakar", "tl", "lira", "gun", "hafta", "bugun", "yarin",
}
_EN_KELIMELER = {
    "hello", "hi", "hey", "yes", "no", "yeah", "okay", "ok", "thanks", "thank", "you", "please", "the", "a",
    "an", "is", "are", "was", "do", "does", "did", "can", "could", "would", "will", "i", "i'm", "my", "me",
    "we", "your", "what", "where", "when", "how", "why", "which", "it", "this", "that", "of", "to", "for",
    "in", "on", "with", "and", "or", "but", "order", "number", "phone", "digits", "last", "four", "return",
    "refund", "shipping", "package", "cancel", "want", "like", "need", "have", "speak", "english", "guitar",
    "piano", "stock", "price", "installment", "installments", "card", "agent", "human", "bye", "goodbye",
    "sorry", "check", "is", "there", "any", "much", "many",
}
_ASCII = str.maketrans("çğıöşü", "cgiosu")


def _kucuk(metin: str) -> str:
    return metin.replace("I", "ı").replace("İ", "i").lower() if _TR_HARF.search(metin) else metin.lower()


def metin_dili(metin: str, onceki: str | None = None) -> str:
    """Yazıdan dil tahmini. Kararsızsa önceki dil (o da yoksa Türkçe)."""
    onceki = onceki if onceki in DILLER else VARSAYILAN
    if not metin or not metin.strip():
        return onceki
    if _TR_HARF.search(metin):
        return "tr"
    kelimeler = _KELIME.findall(_kucuk(metin))
    tr = sum(k.translate(_ASCII) in _TR_KELIMELER for k in kelimeler)
    en = sum(k in _EN_KELIMELER for k in kelimeler)
    if en > tr:
        return "en"
    if tr > en:
        return "tr"
    return onceki


def whisper_dili(kod: str | None) -> str | None:
    """Whisper'ın dil çıktısını ('english', 'en', 'Turkish' ...) tr/en'e çevirir; başka dilse None."""
    k = (kod or "").strip().lower()
    if k in ("en", "english"):
        return "en"
    if k in ("tr", "turkish"):
        return "tr"
    return None


def tur_dili(metin: str, algilanan: str | None, onceki: str | None = None) -> str:
    """Sesli turun dili. Whisper'ın kararı 3+ kelimelik ifadede geçerli; kısa ifadede ('yes', 'evet',
    '40103') ya da desteklenmeyen dilde metne bakılır, o da kararsızsa önceki dil kalır."""
    onceki = onceki if onceki in DILLER else VARSAYILAN
    dil = whisper_dili(algilanan)
    if dil and len(_KELIME.findall(_kucuk(metin or ""))) >= 3:
        # Whisper uzun ifadede güvenilir; yine de Türkçe harf varsa Türkçedir
        return "tr" if _TR_HARF.search(metin or "") else dil
    return metin_dili(metin, onceki)


# İngilizce söylenen rakam dizisi: "four oh one oh three" -> "40103" (iki ve daha fazla rakam)
_EN_RAKAM = {"zero": "0", "oh": "0", "o": "0", "one": "1", "two": "2", "three": "3", "four": "4",
             "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9"}
_EN_DIZI = re.compile(r"\b(?:(?:zero|oh|one|two|three|four|five|six|seven|eight|nine)[\s,-]+)+"
                      r"(?:zero|oh|one|two|three|four|five|six|seven|eight|nine)\b", re.IGNORECASE)


def ingilizce_rakamlar(metin: str) -> str:
    """İngilizce rakam kelimesi dizilerini rakama çevirir. Tek kelime ('one guitar') değişmez."""
    def cevir(m):
        return "".join(_EN_RAKAM[k.lower()] for k in re.findall(r"[A-Za-z]+", m.group()))
    return _EN_DIZI.sub(cevir, metin)
