"""Ajanın araçları (tools).

Her araç iki parçadan oluşur:
1. Tanım (JSON şeması): LLM'e "böyle bir fonksiyon var, şu parametreleri alır" diye anlatır.
2. Çalıştırıcı: LLM aracı çağırınca gerçek işi yapan kod (magaza/kurallar.py).

LLM sadece hangi aracı hangi parametreyle çağıracağını seçer; sonucu biz üretiriz.
"""

from magaza.kurallar import Magaza, Oturum, adres_maskele


def _evet(deger) -> bool:
    """Modeller onayı bazen "true"/"evet" metni olarak gönderiyor."""
    return deger is True or str(deger).strip().lower() in ("true", "evet", "1", "yes")


def gorunur_args(ad: str, args: dict) -> dict:
    """Araç panelinde ve kayıtlarda gösterilecek parametreler: adres sadece ilçe/il."""
    args = dict(args or {})
    if ad == "adres_guncelle" and args.get("yeni_adres"):
        args["yeni_adres"] = adres_maskele(args["yeni_adres"])
    return args

def _arac(ad, aciklama, zorunlu=(), /, **alanlar):
    """Kısa araç tanımı. Groq'un ücretsiz katmanı dakikada ~8K token: her istekte bütün araçlar
    gönderildiği için açıklamalar bilerek kısa. alan=tip ya da alan=(tip, açıklama)."""
    ozellikler = {}
    for alan, tip in alanlar.items():
        tip, not_ = tip if isinstance(tip, tuple) else (tip, None)
        ozellikler[alan] = {"type": tip, **({"description": not_} if not_ else {})}
    return {"name": ad, "description": aciklama,
            "parameters_json_schema": {"type": "object", "properties": ozellikler,
                                       **({"required": list(zorunlu)} if zorunlu else {})}}


S, N, I, B = "string", "number", "integer", "boolean"
ARAC_TANIMLARI = [
    _arac("urun_ara", "Ürün, fiyat, stok, seviye.", ["sorgu"], sorgu=S),
    _arac("taksit_secenekleri", "Mağaza taksit tablosu (1/3/6/9).", ["tutar"], tutar=N),
    _arac("kart_kampanyalari", "Anlaşmalı kartlarla taksit ve kampanya.", urun_adi=S, tutar=N, kart=S),
    _arac("kredi_hesapla", "Alışveriş kredisi hesabı; banka yoksa en uygun 3. Başvuru yapmaz.",
          ["tutar", "vade_ay"], tutar=N, vade_ay=I, banka=S),
    _arac("stok_bildirimi", "Stoğa gelince haber kaydı.", ["urun"], urun=S, telefon_son4=S),
    _arac("kimlik_dogrula", "Sipariş no ve telefonun son 4 hanesiyle doğrulama.",
          ["siparis_no", "telefon_son4"], siparis_no=S, telefon_son4=S),
    _arac("siparis_durumu", "Sipariş durumu.", ["siparis_no"], siparis_no=S),
    _arac("kargo_takip", "Kargo firması, son hareket, tahmini teslim.", ["siparis_no"], siparis_no=S),
    _arac("taksit_borcu", "Ödenmemiş ve geciken taksitler."),
    _arac("gecikmis_taksit_odeme", "Gecikmiş taksit + gecikme bedeli; gonder=true SMS ödeme bağlantısı yollar.",
          gonder=B),
    _arac("iade_talebi", "İade açar (14 gün kuralı).", ["siparis_no", "sebep"], siparis_no=S, sebep=S),
    _arac("iade_durumu", "İade aşaması ve para iadesi tarihi.", iade_no=S),
    _arac("siparis_iptal", "Hazırlanan siparişi iptal; önce onaysız özet, sonra onay=true.",
          ["siparis_no"], siparis_no=S, onay=B),
    _arac("uzatilmis_garanti", "Nota Güvence teklifi; siparis_no+sure_yil+onay=true ile poliçe.",
          urun=S, siparis_no=S, sure_yil=I, onay=B),
    _arac("adres_guncelle", "Teslimat adresi; önce onaysız, adresi okuyup onay=true.",
          ["yeni_adres"], yeni_adres=S, onay=B),
    _arac("servis_randevusu", "Atölye: saat yoksa ücret ve boş saatler; tarih+saat ile ayırır.",
          ["hizmet"], hizmet=S, tarih=(S, "yarın, cuma, 15 Aralık"), saat=(S, "SS:DD")),
    _arac("magaza_bilgisi", "Saatler, şubeler, otopark, kargo süresi, iade politikası.", konu=S),
    _arac("sikayet_kaydi", "Şikayet kaydı, 48 saatte dönüş.", ["konu"], konu=S, aciklama=S),
    _arac("geri_arama_talebi", "Geri arama kaydı (09-21).", ["zaman_araligi"], zaman_araligi=S, telefon_son4=S),
    _arac("insana_aktar", "İnsan temsilciye aktar.", ["sebep"], sebep=S),
]


def araci_calistir(magaza: Magaza, oturum: Oturum, ad: str, args: dict) -> dict:
    """LLM'in istediği aracı çalıştırır. Bilinmeyen araç ya da eksik parametre
    hatası ajanı çökertmez; LLM'e hata olarak geri döner."""
    args = dict(args or {})
    try:
        if ad == "urun_ara":
            return magaza.urun_ara(args.get("sorgu", ""))
        if ad == "taksit_secenekleri":
            return magaza.taksit_secenekleri(args.get("tutar"))
        if ad == "kart_kampanyalari":
            return magaza.kart_kampanyalari(args.get("urun_adi"), args.get("tutar"), args.get("kart"))
        if ad == "kredi_hesapla":
            return magaza.kredi_hesapla(args.get("tutar"), args.get("vade_ay"), args.get("banka"))
        if ad == "stok_bildirimi":
            return magaza.stok_bildirimi(oturum, args.get("urun", ""), args.get("telefon_son4"))
        if ad == "servis_randevusu":
            return magaza.servis_randevusu(oturum, args.get("hizmet", ""), args.get("tarih"), args.get("saat"))
        if ad == "kargo_takip":
            return magaza.kargo_takip(oturum, args.get("siparis_no", ""))
        if ad == "siparis_iptal":
            return magaza.siparis_iptal(oturum, args.get("siparis_no", ""), _evet(args.get("onay")))
        if ad == "iade_durumu":
            return magaza.iade_durumu(oturum, args.get("iade_no"))
        if ad == "gecikmis_taksit_odeme":
            return magaza.gecikmis_taksit_odeme(oturum, _evet(args.get("gonder")))
        if ad == "uzatilmis_garanti":
            return magaza.uzatilmis_garanti(oturum, args.get("urun"), args.get("siparis_no"),
                                            args.get("sure_yil"), _evet(args.get("onay")))
        if ad == "adres_guncelle":
            return magaza.adres_guncelle(oturum, args.get("yeni_adres", ""), _evet(args.get("onay")))
        if ad == "sikayet_kaydi":
            return magaza.sikayet_kaydi(oturum, args.get("konu", ""), args.get("aciklama", ""))
        if ad == "magaza_bilgisi":
            return magaza.magaza_bilgisi(args.get("konu"))
        if ad == "geri_arama_talebi":
            return magaza.geri_arama_talebi(oturum, args.get("zaman_araligi", ""), args.get("telefon_son4"))
        if ad == "kimlik_dogrula":
            return magaza.kimlik_dogrula(oturum, args.get("siparis_no", ""), args.get("telefon_son4", ""))
        if ad == "siparis_durumu":
            return magaza.siparis_durumu(oturum, args.get("siparis_no", ""))
        if ad == "taksit_borcu":
            return magaza.taksit_borcu(oturum)
        if ad == "iade_talebi":
            return magaza.iade_talebi(oturum, args.get("siparis_no", ""), args.get("sebep", ""))
        if ad == "insana_aktar":
            return magaza.insana_aktar(oturum, args.get("sebep", ""))
    except Exception as e:  # araç hatası konuşmayı bitirmesin
        return {"hata": "arac_hatasi", "detay": type(e).__name__}
    return {"hata": "bilinmeyen_arac", "arac": ad}
