"""Danıştay daireleri, kurulları ve idari yargı mahkeme eşlemeleri."""

from __future__ import annotations

import re
from typing import Dict, Tuple

# Bedesten API ve kullanıcı dostu kısa kodlar -> tam Türkçe daire adları
DANISTAY_CHAMBERS: Dict[str, str] = {
    "ALL": "",
    "D1": "1. Daire",
    "D2": "2. Daire",
    "D3": "3. Daire",
    "D4": "4. Daire",
    "D5": "5. Daire",
    "D6": "6. Daire",
    "D7": "7. Daire",
    "D8": "8. Daire",
    "D9": "9. Daire",
    "D10": "10. Daire",
    "D11": "11. Daire",
    "D12": "12. Daire",
    "D13": "13. Daire",
    "D14": "14. Daire",
    "D15": "15. Daire",
    "D16": "16. Daire",
    "D17": "17. Daire",
    "DBGK": "Büyük Gen.Kur.",
    "IDDK": "İdare Dava Daireleri Kurulu",
    "VDDK": "Vergi Dava Daireleri Kurulu",
    "IBK": "İçtihatları Birleştirme Kurulu",
    "IIK": "İdari İşler Kurulu",
    "DBK": "Başkanlar Kurulu",
    "AYIM": "Askeri Yüksek İdare Mahkemesi",
    "AYIMDK": "Askeri Yüksek İdare Mahkemesi Daireler Kurulu",
    "AYIMB": "Askeri Yüksek İdare Mahkemesi Başsavcılığı",
    "AYIM1": "Askeri Yüksek İdare Mahkemesi 1. Daire",
    "AYIM2": "Askeri Yüksek İdare Mahkemesi 2. Daire",
    "AYIM3": "Askeri Yüksek İdare Mahkemesi 3. Daire",
}

# Danıştay dairelerinin geleneksel uzmanlık alanları (ek konu etiketi desteği)
CHAMBER_TOPIC_HINTS: Dict[str, list[str]] = {
    "D3": ["vergi-hukuku"],
    "D4": ["vergi-hukuku"],
    "D6": ["imar-hukuku", "kamulastirma"],
    "D7": ["vergi-hukuku", "gumruk-hukuku"],
    "D8": ["yuksekogretim", "meslek-kuruluslari", "belediye-yerel-yonetim"],
    "D9": ["vergi-hukuku"],
    "D10": ["tam-yargi-tazminat", "yabancilar-vatandaslik", "saglik-hukuku"],
    "D12": ["memur-disiplin"],
    "D13": ["kamu-ihale", "rekabet-duzenleyici-kurumlar"],
    "VDDK": ["vergi-hukuku"],
    "IBK": ["ictihat-birlestirme"],
}

_TR_SLUG_MAP = str.maketrans(
    {
        "ç": "c",
        "Ç": "c",
        "ğ": "g",
        "Ğ": "g",
        "ı": "i",
        "İ": "i",
        "I": "i",
        "ö": "o",
        "Ö": "o",
        "ş": "s",
        "Ş": "s",
        "ü": "u",
        "Ü": "u",
    }
)


def slugify_tr(value: str) -> str:
    """Türkçe karakterleri ASCII'ye çevirip güvenli klasör/dosya adı üretir."""
    text = value.strip().translate(_TR_SLUG_MAP).lower()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    text = text.strip("-")
    return text or "genel"


def resolve_chamber_api_name(chamber_code_or_name: str | None) -> str:
    """Kısa kodu (örn. 'D6', 'IDDK') Bedesten/Danıştay tam daire adına çevirir."""
    if not chamber_code_or_name:
        return ""
    key = chamber_code_or_name.strip().upper()
    if key in DANISTAY_CHAMBERS:
        return DANISTAY_CHAMBERS[key]
    return chamber_code_or_name.strip()


def normalize_court_and_chamber(
    raw_court: str, raw_chamber: str
) -> Tuple[str, str, str, str, str]:
    """Ham mahkeme ve daire bilgisini (mahkeme, mahkeme_slug, daire, daire_kodu, daire_slug) olarak döndürür."""
    court_text = (raw_court or "").strip()
    chamber_text = (raw_chamber or "").strip()
    combined_low = f"{court_text} {chamber_text}".translate(_TR_SLUG_MAP).lower()

    # Mahkeme tespiti
    if "uyusmazlik" in combined_low:
        mahkeme = "Uyuşmazlık Mahkemesi"
        mahkeme_slug = "uyusmazlik-mahkemesi"
    elif "askeri yuksek idare" in combined_low or "ayim" in combined_low:
        mahkeme = "Askeri Yüksek İdare Mahkemesi"
        mahkeme_slug = "ayim"
    elif "bolge idare" in combined_low or "bim" in combined_low:
        mahkeme = "Bölge İdare Mahkemesi"
        mahkeme_slug = "bolge-idare"
    elif "vergi mahkemesi" in combined_low:
        mahkeme = "Vergi Mahkemesi"
        mahkeme_slug = "vergi-mahkemesi"
    elif "idare mahkemesi" in combined_low and "danistay" not in combined_low:
        mahkeme = "İdare Mahkemesi"
        mahkeme_slug = "idare-mahkemesi"
    else:
        mahkeme = "Danıştay"
        mahkeme_slug = "danistay"

    # Daire normalizasyonu
    chamber_clean = re.sub(r"\s+", " ", chamber_text).strip()
    chamber_low = chamber_clean.translate(_TR_SLUG_MAP).lower()

    if not chamber_clean:
        if mahkeme_slug == "uyusmazlik-mahkemesi":
            return mahkeme, mahkeme_slug, "Hukuk Bölümü", "UM-HUKUK", "hukuk-bolumu"
        return mahkeme, mahkeme_slug, "Genel", "GENEL", "genel"

    if "ictihatlari birlestirme" in chamber_low or "ibk" == chamber_low:
        return mahkeme, mahkeme_slug, "İçtihatları Birleştirme Kurulu", "IBK", "ibk"
    if (
        "idare dava daireleri" in chamber_low
        or "idari dava daireleri" in chamber_low
        or "iddk" == chamber_low
    ):
        return mahkeme, mahkeme_slug, "İdare Dava Daireleri Kurulu", "IDDK", "iddk"
    if "vergi dava daireleri" in chamber_low or "vddk" == chamber_low:
        return mahkeme, mahkeme_slug, "Vergi Dava Daireleri Kurulu", "VDDK", "vddk"
    if "buyuk gen" in chamber_low or "dbgk" == chamber_low:
        return mahkeme, mahkeme_slug, "Büyük Genel Kurul", "DBGK", "buyuk-genel-kurul"
    if "idari isler kurulu" in chamber_low or "iik" == chamber_low:
        return mahkeme, mahkeme_slug, "İdari İşler Kurulu", "IIK", "idari-isler-kurulu"
    if "baskanlar kurulu" in chamber_low or "dbk" == chamber_low:
        return mahkeme, mahkeme_slug, "Başkanlar Kurulu", "DBK", "baskanlar-kurulu"

    # "6. Daire", "Danıştay 6. Dairesi", "D6" vb.
    m = re.search(r"\b(\d{1,2})\s*\.?\s*daire", chamber_low)
    if m and mahkeme_slug == "danistay":
        num = int(m.group(1))
        return mahkeme, mahkeme_slug, f"{num}. Daire", f"D{num}", f"{num}-daire"

    # Yazıyla daire adları ("Üçüncü Daire", "Dokuzuncu Daire", "Onüçüncü Daire" vb.)
    spelled_map = {
        "birinci": 1, "ikinci": 2, "ucuncu": 3, "dorduncu": 4, "besinci": 5,
        "altinci": 6, "yedinci": 7, "sekizinci": 8, "dokuzuncu": 9, "onuncu": 10,
        "onbirinci": 11, "on birinci": 11, "onikinci": 12, "on ikinci": 12,
        "onucuncu": 13, "on ucuncu": 13, "ondorduncu": 14, "on dorduncu": 14,
        "onbesinci": 15, "on besinci": 15, "onaltinci": 16, "onyedinci": 17,
    }
    if mahkeme_slug == "danistay" and "daire" in chamber_low:
        for word, num in sorted(spelled_map.items(), key=lambda kv: -len(kv[0])):
            if re.search(rf"\b{re.escape(word)}\s+daire", chamber_low):
                return mahkeme, mahkeme_slug, f"{num}. Daire", f"D{num}", f"{num}-daire"

    m_code = re.fullmatch(r"d(\d{1,2})", chamber_low)
    if m_code and mahkeme_slug == "danistay":
        num = int(m_code.group(1))
        return mahkeme, mahkeme_slug, f"{num}. Daire", f"D{num}", f"{num}-daire"

    # Diğer mahkeme daireleri (BİM / İdare / Vergi / Uyuşmazlık)
    slug = slugify_tr(chamber_clean)
    code = slug.upper().replace("-", "_")[:24]
    return mahkeme, mahkeme_slug, chamber_clean, code, slug
