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
    telefon TEXT NOT NULL,
    adres TEXT NOT NULL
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
    durum TEXT NOT NULL,              -- hazirlaniyor | kargoda | teslim_edildi | iptal_edildi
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
CREATE TABLE policeler (
    police_no TEXT PRIMARY KEY,
    siparis_no TEXT NOT NULL UNIQUE REFERENCES siparisler(siparis_no),
    sure_yil INTEGER NOT NULL,
    prim REAL NOT NULL,
    baslangic TEXT NOT NULL,
    bitis TEXT NOT NULL
);
CREATE TABLE sikayetler (
    kayit_no TEXT PRIMARY KEY,
    musteri_id INTEGER REFERENCES musteriler(id),
    konu TEXT NOT NULL,
    aciklama TEXT NOT NULL,
    tarih TEXT NOT NULL
);
CREATE TABLE geri_aramalar (
    kayit_no TEXT PRIMARY KEY,
    musteri_id INTEGER REFERENCES musteriler(id),
    iletisim TEXT NOT NULL,
    zaman TEXT NOT NULL,
    tarih TEXT NOT NULL
);
CREATE TABLE odeme_baglantilari (
    baglanti_no TEXT PRIMARY KEY,
    musteri_id INTEGER NOT NULL REFERENCES musteriler(id),
    tutar REAL NOT NULL,
    tarih TEXT NOT NULL
);
CREATE TABLE stok_bildirimleri (
    bildirim_no TEXT PRIMARY KEY,
    urun_id INTEGER NOT NULL REFERENCES urunler(id),
    musteri_id INTEGER REFERENCES musteriler(id),   -- doğrulanmışsa müşteriye bağlı
    iletisim TEXT NOT NULL,                          -- sadece maskeli: 'sonu 4567 ile biten numara'
    tarih TEXT NOT NULL
);
CREATE TABLE randevular (
    randevu_kodu TEXT PRIMARY KEY,
    hizmet TEXT NOT NULL,
    tarih TEXT NOT NULL,
    saat TEXT NOT NULL,
    musteri_id INTEGER REFERENCES musteriler(id),
    UNIQUE (tarih, saat)                             -- atölyede aynı saate tek randevu
);
CREATE TABLE kargolar (
    siparis_no TEXT PRIMARY KEY REFERENCES siparisler(siparis_no),
    firma TEXT NOT NULL,
    takip_no TEXT NOT NULL,
    son_hareket TEXT NOT NULL,
    son_hareket_tarihi TEXT NOT NULL,
    tahmini_teslim TEXT
);
"""

# ---------- Hayalî finans ve hizmet verileri ----------
# DİKKAT: Banka, kart ve kargo adları hayalîdir. Gerçek bir kurumun adıyla uydurma faiz ya da
# kampanya göstermek yanıltıcı olur; bu yüzden demo yalnızca uydurma kurumlar kullanır.

# Mağazanın kartla taksit tablosu: kart -> {taksit sayısı: toplam vade farkı oranı} + kampanya
KART_PROGRAMLARI = [
    {"kart": "Liman Kart", "banka": "Liman Bank",
     "vade_farki": {1: 0.0, 3: 0.0, 6: 0.05, 9: 0.08},
     "kampanya": {"tur": "ek_taksit", "ek": 3, "min_tutar": 20000.0,
                  "aciklama": "20.000 TL ve üzeri alışverişe 3 ek taksit"}},
    {"kart": "Çınar Plus", "banka": "Çınar Finans",
     "vade_farki": {1: 0.0, 3: 0.0, 6: 0.04, 9: 0.07, 12: 0.12},
     "kampanya": {"tur": "vade_farksiz", "taksit": 6, "min_tutar": 10000.0,
                  "aciklama": "10.000 TL ve üzeri alışverişte 6 taksit vade farksız"}},
    {"kart": "Pusula Kart", "banka": "Pusula Katılım",
     "vade_farki": {1: 0.0, 3: 0.0, 6: 0.04},
     "kampanya": {"tur": "puan", "oran": 0.02, "ust_sinir": 1000.0,
                  "aciklama": "alışverişin yüzde 2'si kadar puan, en fazla 1.000 TL"}},
]

# Alışveriş kredisi teklifleri (aylık faiz / kâr payı oranı, vade ve tutar sınırları, dosya masrafı)
KREDI_TEKLIFLERI = [
    {"banka": "Liman Bank", "aylik_oran": 0.0349, "vade": (3, 24), "tutar": (5000.0, 150000.0),
     "dosya_orani": 0.005, "dosya_sabit": 0.0},
    {"banka": "Çınar Finans", "aylik_oran": 0.0329, "vade": (3, 12), "tutar": (10000.0, 100000.0),
     "dosya_orani": 0.0, "dosya_sabit": 250.0},
    {"banka": "Pusula Katılım", "aylik_oran": 0.0339, "vade": (6, 24), "tutar": (5000.0, 200000.0),
     "dosya_orani": 0.0, "dosya_sabit": 0.0, "kar_payi": True},
    {"banka": "Ova Bank", "aylik_oran": 0.0369, "vade": (3, 36), "tutar": (2000.0, 75000.0),
     "dosya_orani": 0.01, "dosya_sabit": 0.0},
]

# Atölye hizmetleri: anahtar kelimeler konuşmadaki ifadeyi hizmete bağlar
HIZMETLER = {
    "gitar_bakimi": {"ad": "gitar bakımı ve ayarı", "ucret": 900.0,
                     "kelimeler": ["gitar", "ayar", "perde", "sap"]},
    "tel_degisimi": {"ad": "tel değişimi", "ucret": 250.0, "not": "tel ücreti hariç",
                     "kelimeler": ["tel"]},
    "piyano_akordu": {"ad": "piyano akordu", "ucret": 1500.0, "not": "adreste yapılır",
                      "kelimeler": ["piyano", "akort", "akord"]},
    "davul_bakimi": {"ad": "davul bakımı", "ucret": 700.0, "kelimeler": ["davul", "deri"]},
}
ATOLYE_SAATLERI = ["10:00", "11:00", "12:00", "14:00", "15:00", "16:00", "17:00"]
ATOLYE_KAPALI_GUNLER = {0, 6}  # Pazartesi ve Pazar

# Stokta olmayan ürünlerin tahmini geliş süresi (gün)
TEDARIK_GUN = {3: 10}  # Roland FP-30X

MUSTERILER = [
    (1, "Ayşe", "Yılmaz", "05321234567", "Bahariye Caddesi No 20 Daire 4, Kadıköy, İstanbul"),
    (2, "Mehmet", "Demir", "05449876543", "Atatürk Bulvarı No 101 Daire 7, Çankaya, Ankara"),
    (3, "Zeynep", "Kaya", "05051112233", "Kordon Boyu No 3 Daire 2, Konak, İzmir"),
    # Demo videosu için; telefon ve adres tamamen uydurma
    (4, "Berk", "Özbek", "05337772026", "Bağdat Caddesi No 250 Daire 9, Kadıköy, İstanbul"),
]

URUNLER = [
    (1, "Yamaha F310 akustik gitar", "gitar", 6500.0, 12),
    (2, "Fender Player Stratocaster elektro gitar", "gitar", 42000.0, 3),
    (3, "Roland FP-30X dijital piyano", "piyano", 31500.0, 0),
    (4, "Pearl Roadshow davul seti", "davul", 24000.0, 2),
    (5, "Korg CA-50 akort cihazı", "aksesuar", 650.0, 40),
    (6, "Ernie Ball elektro gitar teli", "aksesuar", 450.0, 100),
    (7, "Kala soprano ukulele", "ukulele", 2800.0, 7),
    (8, "Yamaha P-45 dijital piyano", "piyano", 22000.0, 4),
    (9, "Squier Sonic Stratocaster elektro gitar", "gitar", 11500.0, 6),
    (10, "Boss Katana 50 gitar amfisi", "amfi", 13700.0, 5),
    (11, "Shure SM58 mikrofon", "mikrofon", 4250.0, 9),
    (12, "Yamaha PSR-E373 klavye", "klavye", 9500.0, 8),
]

# Ürün önerisi için seviye ve kısa açıklama (ürün id -> (seviye, neden))
URUN_PROFILI = {
    1: ("başlangıç", "sağlam, sesi dengeli; ilk akustik gitar için en çok tercih edilen"),
    2: ("profesyonel", "sahne ve stüdyo için; Meksika yapımı, çok yönlü ton"),
    3: ("orta", "ağırlıklı tuşe, Bluetooth; ev çalışması için çok iyi"),
    4: ("başlangıç", "komple set, zil ve sehpalar dahil"),
    5: ("başlangıç", "her enstrümanla kullanılır"),
    6: ("başlangıç", "en yaygın elektro gitar teli"),
    7: ("başlangıç", "küçük ve hafif; çocuklar için de uygun"),
    8: ("başlangıç", "ağırlıklı 88 tuş, uygun fiyatlı ilk dijital piyano"),
    9: ("başlangıç", "hafif ve kolay çalınır; ilk elektro gitar için ideal"),
    10: ("orta", "evde ve provada kullanılır, içinde efektler var"),
    11: ("orta", "sahnenin standart vokal mikrofonu"),
    12: ("başlangıç", "61 tuş, ritimler ve sesler; çocuklar ve yeni başlayanlar için"),
}
GARANTI_YIL = 2

# Hayalî uzatılmış garanti paketi "Nota Güvence": süre (yıl) -> ürün fiyatının yüzdesi
GUVENCE_ORANLARI = {1: 0.06, 2: 0.10, 3: 0.13}
GUVENCE_KAPSAM = "üretim hatası ve elektronik arızalar, parça ve işçilik dahil"
GUVENCE_KAPSAM_DISI = "düşme, sıvı teması, kozmetik hasar; tel, deri gibi sarf malzemeleri"
GUVENCE_SATIN_ALMA_GUN = 60    # teslimden sonra en geç bu kadar gün içinde alınabilir
CAYMA_HAKKI_GUN = 14
GECIKME_BEDELI_AYLIK = 0.03    # gecikmiş taksitte basit gecikme bedeli (demo kuralı)

# Mağaza bilgisi (hayalî şube adresleri)
MAGAZA_BILGISI = {
    "subeler": [
        {"ad": "Kadıköy şubesi", "adres": "Moda Caddesi No 12, Kadıköy, İstanbul", "atolye": True},
        {"ad": "Beşiktaş şubesi", "adres": "Barbaros Bulvarı No 45, Beşiktaş, İstanbul", "atolye": False},
        {"ad": "Çankaya şubesi", "adres": "Tunalı Hilmi Caddesi No 88, Çankaya, Ankara", "atolye": False},
    ],
    "calisma_saatleri": "Mağazalar her gün 10:00 ile 20:00 arası açık. Atölye salıdan cumartesiye 10:00 ile 18:00 arası.",
    "otopark": "Kadıköy şubesinin karşısında ücretli otopark var.",
    "iletisim": "Telefon ve web sitesindeki canlı destek her gün 09:00 ile 21:00 arası açık.",
}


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
    db.executemany("INSERT INTO musteriler VALUES (?,?,?,?,?)", MUSTERILER)
    db.executemany("INSERT INTO urunler VALUES (?,?,?,?,?)", URUNLER)

    g = lambda n: (bugun - timedelta(days=n)).isoformat()  # n gün önce
    siparisler = [
        # Ayşe: 5 gün önce teslim edilen gitar -> iade edilebilir; 6 taksit
        ("10234", 1, 2, 44100.0, 6, g(9), "teslim_edildi", g(5)),
        # Ayşe: yolda olan akort cihazı
        ("10235", 1, 5, 650.0, 1, g(2), "kargoda", None),
        # Ayşe: dün verilen klavye, henüz hazırlanıyor -> adres değişikliği bu siparişe uygulanır
        ("10236", 1, 12, 9500.0, 1, g(1), "hazirlaniyor", None),
        # Mehmet: 20 gün önce teslim edilen piyano -> iade süresi geçti; 9 taksit, 1 taksit gecikmiş
        ("20411", 2, 3, 34020.0, 9, g(65), "teslim_edildi", g(20)),
        # Mehmet: 12 gün önce teslim edilen ukulele; 4 gün önce iade açılmış -> incelemede
        ("20412", 2, 7, 2800.0, 1, g(16), "teslim_edildi", g(12)),
        # Zeynep: hazırlanan davul seti, peşin
        ("30587", 3, 4, 24000.0, 1, g(1), "hazirlaniyor", None),
        # Berk: bütün senaryolar tek müşteriyle oynanabilsin diye her durumdan bir sipariş
        # 30 gün önce teslim edilen piyano -> iade süresi geçti, güvence alınabilir; 6 taksit, 1 taksit gecikmiş
        ("40101", 4, 8, 22000.0, 6, g(45), "teslim_edildi", g(30)),
        # 6 gün önce teslim edilen elektro gitar -> 14 gün içinde, iade olur
        ("40102", 4, 9, 11500.0, 1, g(10), "teslim_edildi", g(6)),
        # Yolda olan amfi -> kargo takip; adres değişmez, iptal olmaz
        ("40103", 4, 10, 13700.0, 1, g(2), "kargoda", None),
        # Hazırlanan mikrofon -> iptal ve adres güncelleme
        ("40104", 4, 11, 4250.0, 1, g(1), "hazirlaniyor", None),
    ]
    db.executemany("INSERT INTO siparisler VALUES (?,?,?,?,?,?,?,?)", siparisler)

    taksitler = []
    # Ayşe: ilk taksit 21 gün sonra
    taksitler += _taksitleri_uret("10234", 44100.0, 6, bugun + timedelta(days=21), 0)
    # Mehmet: ilk vade 35 gün önce (ödendi), ikincisi 5 gün önce (ÖDENMEDİ -> gecikmiş)
    taksitler += _taksitleri_uret("20411", 34020.0, 9, bugun - timedelta(days=35), 1)
    # Berk: ilk vade 40 gün önce (ödendi), ikincisi 10 gün önce (ÖDENMEDİ -> gecikmiş)
    taksitler += _taksitleri_uret("40101", 22000.0, 6, bugun - timedelta(days=40), 1)
    db.executemany("INSERT INTO taksitler VALUES (?,?,?,?,?)", taksitler)

    db.execute("INSERT INTO iadeler VALUES (?,?,?,?)", ("IA204120", "20412", "beğenmedim", g(4)))

    # Kargo hareketleri (Martı Kargo hayalîdir)
    ileri = lambda n: (bugun + timedelta(days=n)).isoformat()  # n gün sonra
    db.executemany("INSERT INTO kargolar VALUES (?,?,?,?,?,?)", [
        ("10234", "Martı Kargo", "MK7731904415", "Teslim edildi", g(5), g(5)),
        ("10235", "Martı Kargo", "MK7731988123", "Ankara aktarma merkezinden çıktı", g(1), ileri(2)),
        ("20411", "Martı Kargo", "MK7730551209", "Teslim edildi", g(20), g(20)),
        ("20412", "Martı Kargo", "MK7730611877", "Teslim edildi", g(12), g(12)),
        ("40101", "Martı Kargo", "MK7732040101", "Teslim edildi", g(30), g(30)),
        ("40102", "Martı Kargo", "MK7732040102", "Teslim edildi", g(6), g(6)),
        ("40103", "Martı Kargo", "MK7732040103", "İzmir aktarma merkezinden çıktı", g(1), ileri(1)),
    ])

    # Atölyede önceden dolu saatler: ilk iki açık günün sabah saatleri
    acik = [bugun + timedelta(days=n) for n in range(1, 10)
            if (bugun + timedelta(days=n)).weekday() not in ATOLYE_KAPALI_GUNLER][:2]
    db.executemany("INSERT INTO randevular VALUES (?,?,?,?,?)", [
        ("RV10001", "gitar_bakimi", acik[0].isoformat(), "10:00", None),
        ("RV10002", "tel_degisimi", acik[0].isoformat(), "11:00", None),
        ("RV10003", "piyano_akordu", acik[1].isoformat(), "10:00", None),
    ])
    db.commit()
    return db
