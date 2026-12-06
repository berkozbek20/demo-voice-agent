"""Nota Müzik mağazasının sahte (örnek) verisi ve SQLite veritabanı.

Gerçek hayatta bu veri mağazanın kendi sisteminden (ERP, ödeme altyapısı) gelir.
Burada her açılışta bugünün tarihine göre yeniden üretilir; böylece
"5 gün önce teslim edildi" gibi senaryolar demo gününde de doğru çalışır.
"""

import sqlite3
from datetime import date, timedelta

SEMA = """
CREATE TABLE musteriler (
    id INTEGER PRIMARY KEY,
    ad TEXT NOT NULL,
    soyad TEXT NOT NULL,
    telefon TEXT NOT NULL
);
CREATE TABLE urunler (
    id INTEGER PRIMARY KEY,
    ad TEXT NOT NULL,
    kategori TEXT NOT NULL,
    fiyat REAL NOT NULL,
    stok INTEGER NOT NULL
);
CREATE TABLE siparisler (
    siparis_no TEXT PRIMARY KEY,
    musteri_id INTEGER NOT NULL REFERENCES musteriler(id),
    urun_id INTEGER NOT NULL REFERENCES urunler(id),
    tutar REAL NOT NULL,
    taksit_sayisi INTEGER NOT NULL,
    siparis_tarihi TEXT NOT NULL,
    durum TEXT NOT NULL,              -- hazirlaniyor | kargoda | teslim_edildi
    teslim_tarihi TEXT                -- teslim edildiyse dolu
);
CREATE TABLE taksitler (
    siparis_no TEXT NOT NULL REFERENCES siparisler(siparis_no),
    taksit_no INTEGER NOT NULL,
    tutar REAL NOT NULL,
    vade_tarihi TEXT NOT NULL,
    odendi INTEGER NOT NULL,
    PRIMARY KEY (siparis_no, taksit_no)
);
CREATE TABLE iadeler (
    iade_no TEXT PRIMARY KEY,
    siparis_no TEXT NOT NULL UNIQUE REFERENCES siparisler(siparis_no),
    sebep TEXT NOT NULL,
    tarih TEXT NOT NULL
);
"""

MUSTERILER = [
    (1, "Ayşe", "Yılmaz", "05321234567"),
    (2, "Mehmet", "Demir", "05449876543"),
    (3, "Zeynep", "Kaya", "05051112233"),
]

URUNLER = [
    (1, "Yamaha F310 akustik gitar", "gitar", 6500.0, 12),
    (2, "Fender Player Stratocaster elektro gitar", "gitar", 42000.0, 3),
    (3, "Roland FP-30X dijital piyano", "piyano", 31500.0, 0),
    (4, "Pearl Roadshow davul seti", "davul", 24000.0, 2),
    (5, "Korg CA-50 akort cihazı", "aksesuar", 650.0, 40),
    (6, "Ernie Ball elektro gitar teli", "aksesuar", 450.0, 100),
    (7, "Kala soprano ukulele", "ukulele", 2800.0, 7),
]


def _taksitleri_uret(siparis_no, toplam, sayi, ilk_vade, odenen_sayisi):
    """Toplam tutarı eşit taksitlere böler, her ay bir vade koyar."""
    aylik = round(toplam / sayi, 2)
    satirlar = []
    for i in range(sayi):
        vade = ilk_vade + timedelta(days=30 * i)
        satirlar.append((siparis_no, i + 1, aylik, vade.isoformat(), 1 if i < odenen_sayisi else 0))
    return satirlar


def veritabani_olustur(bugun: date | None = None) -> sqlite3.Connection:
    """Bellekte bir SQLite veritabanı kurar ve örnek veriyle doldurur."""
    bugun = bugun or date.today()
    db = sqlite3.connect(":memory:", check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.executescript(SEMA)
    db.executemany("INSERT INTO musteriler VALUES (?,?,?,?)", MUSTERILER)
    db.executemany("INSERT INTO urunler VALUES (?,?,?,?,?)", URUNLER)

    g = lambda n: (bugun - timedelta(days=n)).isoformat()  # n gün önce
    siparisler = [
        # Ayşe: 5 gün önce teslim edilen gitar -> iade edilebilir; 6 taksit
        ("10234", 1, 2, 44100.0, 6, g(9), "teslim_edildi", g(5)),
        # Ayşe: yolda olan akort cihazı
        ("10235", 1, 5, 650.0, 1, g(2), "kargoda", None),
        # Mehmet: 20 gün önce teslim edilen piyano -> iade süresi geçti; 9 taksit, 1 taksit gecikmiş
        ("20411", 2, 3, 34020.0, 9, g(65), "teslim_edildi", g(20)),
        # Zeynep: hazırlanan davul seti, peşin
        ("30587", 3, 4, 24000.0, 1, g(1), "hazirlaniyor", None),
    ]
    db.executemany("INSERT INTO siparisler VALUES (?,?,?,?,?,?,?,?)", siparisler)

    taksitler = []
    # Ayşe: ilk taksit 21 gün sonra
    taksitler += _taksitleri_uret("10234", 44100.0, 6, bugun + timedelta(days=21), 0)
    # Mehmet: ilk vade 35 gün önce (ödendi), ikincisi 5 gün önce (ÖDENMEDİ -> gecikmiş)
    taksitler += _taksitleri_uret("20411", 34020.0, 9, bugun - timedelta(days=35), 1)
    db.executemany("INSERT INTO taksitler VALUES (?,?,?,?,?)", taksitler)
    db.commit()
    return db
