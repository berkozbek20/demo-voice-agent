"""Ajanın araçları (tools).

Her araç iki parçadan oluşur:
1. Tanım (JSON şeması): LLM'e "böyle bir fonksiyon var, şu parametreleri alır" diye anlatır.
2. Çalıştırıcı: LLM aracı çağırınca gerçek işi yapan kod (magaza/kurallar.py).

LLM sadece hangi aracı hangi parametreyle çağıracağını seçer; sonucu biz üretiriz.
"""

from magaza.kurallar import Magaza, Oturum

ARAC_TANIMLARI = [
    {
        "name": "urun_ara",
        "description": "Mağazadaki ürünleri isim veya kategoriye göre arar; fiyat ve stok durumunu döner.",
        "parameters_json_schema": {
            "type": "object",
            "properties": {"sorgu": {"type": "string", "description": "Ürün adı, marka veya kategori. Örn: 'akustik gitar', 'Yamaha'"}},
            "required": ["sorgu"],
        },
    },
    {
        "name": "taksit_secenekleri",
        "description": "Verilen tutar için 1, 3, 6 ve 9 taksit seçeneklerini ve aylık tutarları hesaplar.",
        "parameters_json_schema": {
            "type": "object",
            "properties": {"tutar": {"type": "number", "description": "Türk lirası cinsinden tutar"}},
            "required": ["tutar"],
        },
    },
    {
        "name": "kimlik_dogrula",
        "description": "Arayan müşteriyi sipariş numarası ve kayıtlı telefonunun son 4 hanesiyle doğrular. "
                       "Sipariş, taksit ve iade işlemlerinden önce zorunludur.",
        "parameters_json_schema": {
            "type": "object",
            "properties": {
                "siparis_no": {"type": "string", "description": "5 haneli sipariş numarası"},
                "telefon_son4": {"type": "string", "description": "Kayıtlı telefonun son 4 hanesi"},
            },
            "required": ["siparis_no", "telefon_son4"],
        },
    },
    {
        "name": "siparis_durumu",
        "description": "Doğrulanmış müşterinin siparişinin durumunu (hazırlanıyor, kargoda, teslim edildi) döner.",
        "parameters_json_schema": {
            "type": "object",
            "properties": {"siparis_no": {"type": "string"}},
            "required": ["siparis_no"],
        },
    },
    {
        "name": "taksit_borcu",
        "description": "Doğrulanmış müşterinin ödenmemiş ve geciken taksitlerini, sıradaki taksidi döner.",
        "parameters_json_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "iade_talebi",
        "description": "Doğrulanmış müşteri için iade talebi açar. Kurallara uymuyorsa gerekçesiyle reddeder.",
        "parameters_json_schema": {
            "type": "object",
            "properties": {
                "siparis_no": {"type": "string"},
                "sebep": {"type": "string", "description": "Müşterinin söylediği iade sebebi"},
            },
            "required": ["siparis_no", "sebep"],
        },
    },
    {
        "name": "insana_aktar",
        "description": "Görüşmeyi insan müşteri temsilcisine aktarır. Müşteri isterse, sinirliyse, "
                       "doğrulama 3 kez başarısız olursa ya da konu senin yetkin dışındaysa kullan.",
        "parameters_json_schema": {
            "type": "object",
            "properties": {"sebep": {"type": "string"}},
            "required": ["sebep"],
        },
    },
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
