"""İdari yargı kararlarını yapısal zenginleştirme: bölümler, konu etiketleri, özet, mevzuat ve emsal vurgusu."""

from __future__ import annotations

import re
from collections import Counter
from typing import Dict, List, Tuple

from .chambers import CHAMBER_TOPIC_HINTS, normalize_court_and_chamber, slugify_tr
from .models import DecisionRecord, PrecedentInfo, PrecedentLevel, RawDecisionPayload
from .text_utils import extract_year_from_number, normalize_whitespace, parse_turkish_date

# Konu taksonomisi: slug -> eşleşen Türkçe hukuki ifadeler
TOPIC_TAXONOMY: Dict[str, List[str]] = {
    "imar-hukuku": [
        "imar planı",
        "nazım imar",
        "uygulama imar",
        "yapı ruhsatı",
        "yapı kullanma",
        "yıkım kararı",
        "imar para cezası",
        "3194 sayılı",
        "parselasyon",
        "kat mülkiyeti",
        "yapı kayıt belgesi",
    ],
    "vergi-hukuku": [
        "vergi ziyaı",
        "tarhiyat",
        "katma değer vergisi",
        "gelir vergisi",
        "kurumlar vergisi",
        "213 sayılı",
        "vergi usul kanunu",
        "ödeme emri",
        "matrah",
        "vergi inceleme",
        "özel usulsüzlük",
        "sahte fatura",
    ],
    "memur-disiplin": [
        "657 sayılı",
        "devlet memur",
        "disiplin cezası",
        "kınama cezası",
        "aylıktan kesme",
        "kademe ilerlemesinin durdurulması",
        "devlet memurluğundan çıkarma",
        "görevden uzaklaştırma",
        "atama işlemi",
        "naklen atama",
        "sicil",
    ],
    "kamu-ihale": [
        "4734 sayılı",
        "4735 sayılı",
        "kamu ihale",
        "ihale kararı",
        "ihalelere katılmaktan yasaklama",
        "aşırı düşük teklif",
        "teknik şartname",
        "idari şartname",
        "geçici teminat",
        "kesin teminat",
    ],
    "kamulastirma": [
        "2942 sayılı",
        "kamulaştırma",
        "kamulaştırmasız el atma",
        "acele kamulaştırma",
        "kamu yararı kararı",
    ],
    "tam-yargi-tazminat": [
        "tam yargı",
        "hizmet kusuru",
        "maddi tazminat",
        "manevi tazminat",
        "idarenin sorumluluğu",
        "kusursuz sorumluluk",
        "zararın tazmini",
    ],
    "yurutmenin-durdurulmasi": [
        "yürütmenin durdurulması",
        "telafisi güç",
        "açıkça hukuka aykırı",
        "2577 sayılı kanunun 27",
    ],
    "idari-para-cezasi": [
        "idari para cezası",
        "5326 sayılı",
        "kabahatler kanunu",
        "idari yaptırım",
    ],
    "belediye-yerel-yonetim": [
        "belediye meclisi",
        "belediye encümeni",
        "5393 sayılı",
        "5216 sayılı",
        "büyükşehir belediyesi",
        "işyeri açma ve çalışma ruhsatı",
        "ecrimisil",
    ],
    "yuksekogretim": [
        "2547 sayılı",
        "yükseköğretim",
        "öğretim üyesi",
        "doçentlik",
        "üniversite",
        "rektörlük",
        "akademik kadro",
    ],
    "saglik-hukuku": [
        "tıbbi müdahale",
        "malpraktis",
        "sağlık bakanlığı",
        "hastane",
        "hekim",
        "ilaç",
        "eczaneler",
    ],
    "cevre-enerji": [
        "çed",
        "çevresel etki değerlendirmesi",
        "2872 sayılı",
        "çevre kanunu",
        "maden",
        "epdk",
        "elektrik piyasası",
        "enerji",
        "sit alanı",
    ],
    "yabancilar-vatandaslik": [
        "6458 sayılı",
        "sınır dışı",
        "ikamet izni",
        "uluslararası koruma",
        "türk vatandaşlığı",
        "göç idaresi",
        "tahdit kodu",
    ],
    "sosyal-guvenlik": [
        "5510 sayılı",
        "5434 sayılı",
        "emekli sandığı",
        "sosyal güvenlik kurumu",
        "vazife malullüğü",
        "emeklilik",
    ],
    "rekabet-duzenleyici-kurumlar": [
        "4054 sayılı",
        "rekabet kurulu",
        "bddk",
        "spk",
        "btk",
        "rtük",
        "kvkk",
    ],
    "gorev-uyusmazligi": [
        "görev uyuşmazlığı",
        "2247 sayılı",
        "uyuşmazlık mahkemesi",
        "olumsuz görev",
        "olumlu görev",
        "adli yargı yerinin görevli",
        "idari yargı yerinin görevli",
    ],
}

# Hukuki çok kelimeli terimler (anahtar kelime çıkarımında öncelikli)
LEGAL_KEYPHRASES: List[str] = [
    "idari işlem",
    "iptal davası",
    "tam yargı davası",
    "hizmet kusuru",
    "yürütmenin durdurulması",
    "telafisi güç veya imkansız zarar",
    "hukuki güvenlik ilkesi",
    "kazanılmış hak",
    "ölçülülük ilkesi",
    "kamu yararı",
    "yetki unsuru",
    "sebep unsuru",
    "konu unsuru",
    "amaç unsuru",
    "şekil unsuru",
    "takdir yetkisi",
    "imar planı",
    "yapı ruhsatı",
    "disiplin cezası",
    "savunma hakkı",
    "vergi ziyaı",
    "ödeme emri",
    "kamu ihale",
    "idari para cezası",
    "görev uyuşmazlığı",
    "kanun yararına temyiz",
    "içtihatların birleştirilmesi",
    "hak arama özgürlüğü",
    "adil yargılanma hakkı",
    "mülkiyet hakkı",
    "zamanaşımı",
    "dava açma süresi",
    "ehliyet",
    "kesin ve yürütülmesi gerekli işlem",
    "ecrimisil",
    "kamulaştırma",
    "sınır dışı",
    "çed olumlu",
]

_TR_STOPWORDS = {
    "ve", "veya", "ile", "bir", "bu", "şu", "o", "da", "de", "ki", "için",
    "gibi", "kadar", "olarak", "olan", "olduğu", "olup", "edilen", "eden",
    "tarafından", "üzerine", "göre", "ancak", "fakat", "lakin", "hem",
    "daha", "en", "her", "tüm", "bazı", "diğer", "aynı", "sonra", "önce",
    "ilgili", "ilişkin", "uyarınca", "gereğince", "nedeniyle", "sebebiyle",
    "hakkında", "karşı", "yönelik", "kapsamında", "hususu", "hususunda",
    "davacı", "davalı", "idare", "mahkemesi", "mahkeme", "karar", "kararı",
    "kararın", "kararının", "dava", "davasının", "sayılı", "tarihli",
    "tarih", "esas", "no", "madde", "maddesi", "maddesinde", "fıkrası",
    "kanun", "kanunun", "kanununun", "türk", "milleti", "adına", "danıştay",
    "daire", "dairesi", "kurulu", "istem", "istemi", "temyiz", "dosya",
    "incelenerek", "gereği", "görüşüldü", "verildi", "olduğundan", "bulunduğu",
    "bulunmadığı", "görüldüğünden", "anlaşıldığından", "belirtilen", "yapılan",
    "alınan", "verilen", "söz", "konusu", "şekilde", "halde", "durumda",
    "ise", "yani", "dolayısıyla", "buna", "bunun", "bu", "şeklinde",
}

_SECTION_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    ("istemin_konusu", re.compile(r"(?im)^\s*(?:İSTEMİN\s+KONUSU|DAVA(?:NIN)?\s+KONUSU|ÖZET)\s*:?\s*$")),
    ("yargilama_sureci", re.compile(r"(?im)^\s*YARGILAMA\s+SÜRECİ\s*:?\s*$")),
    ("temyiz_iddialari", re.compile(r"(?im)^\s*TEMYİZ\s+EDEN(?:İN)?\s+İDDİALARI\s*:?\s*$")),
    ("savunma", re.compile(r"(?im)^\s*KARŞI\s+TARAF(?:IN)?\s+SAVUNMASI\s*:?\s*$")),
    ("tetkik_hakimi", re.compile(r"(?im)^\s*DANIŞTAY\s+TETKİK\s+H[ÂA]KİM[İI].*$")),
    ("hukuki_degerlendirme", re.compile(r"(?im)^\s*(?:HUKUK[İI]\s+DEĞERLENDİRME|İNCELEME\s+VE\s+GEREKÇE|GEREKÇE)\s*:?\s*$")),
    ("karar_sonucu", re.compile(r"(?im)^\s*(?:KARAR\s+SONUCU|SONUÇ|HÜKÜM)\s*:?\s*$")),
]

_TR_LOWER_MAP = str.maketrans({"I": "ı", "İ": "i"})


def _tr_lower(text: str) -> str:
    return text.translate(_TR_LOWER_MAP).lower()


def _split_tr_legal_sentences(text: str) -> List[str]:
    """Türkçe hukuk metinlerinde '141. madde', 'E.', 'K.', 'B.' gibi kısaltmalardan bölmeden cümle ayırır."""
    # Tek satır içi kırılmaları birleştir, paragraf ayrımını koru
    normalized = re.sub(r"[ \t]+", " ", text)
    # Kısaltmalar ve sıra sayıları sonrası sahte cümle sonlarını koru
    protected = re.sub(r"(\b\d+)\.(?=\s)", r"\1<DOT>", normalized)
    protected = re.sub(
        r"\b(m|md|B|E|K|S|No|bkz|vb|vd|Av|Dr|Prof|T\.C)\.(?=\s)",
        r"\1<DOT>",
        protected,
        flags=re.IGNORECASE,
    )
    raw_sentences = re.split(r"(?<=[.!?])\s+(?=[A-ZÇĞİÖŞÜ\"«(])", protected)
    return [s.replace("<DOT>", ".").strip() for s in raw_sentences if s.strip()]


def _count_phrase(low_text: str, phrase: str) -> int:
    """Kısa kısaltmalarda kelime sınırı uygular, uzun ifadelerde alt dize eşler."""
    p = _tr_lower(phrase)
    if len(p) <= 5 and " " not in p:
        return len(re.findall(rf"(?<![a-zçğıöşü]){re.escape(p)}(?![a-zçğıöşü])", low_text))
    return low_text.count(p)


def extract_missing_header_fields(text: str) -> Dict[str, str]:
    """Karar metni başlığından Esas No, Karar No, Karar Tarihi ve Daire bilgisini yakalar."""
    head = text[:2000]
    found: Dict[str, str] = {}

    m_esas = re.search(r"(?:Esas\s*(?:No|Sayısı)?|\bE)\s*[:.]?\s*(\d{4}\s*/\s*\d+)", head, re.IGNORECASE)
    if m_esas:
        found["esas_no"] = re.sub(r"\s+", "", m_esas.group(1))

    m_karar = re.search(r"(?:Karar\s*(?:No|Sayısı)?|\bK)\s*[:.]?\s*(\d{4}\s*/\s*\d+)", head, re.IGNORECASE)
    if m_karar:
        found["karar_no"] = re.sub(r"\s+", "", m_karar.group(1))

    m_tarih = re.search(
        r"(?:Karar\s*Tarihi|Tarih)\s*[:.]?\s*(\d{1,2}[./-]\d{1,2}[./-]\d{4})",
        head,
        re.IGNORECASE,
    )
    if m_tarih:
        found["karar_tarihi"] = m_tarih.group(1)

    m_daire = re.search(
        r"((?:İdare|İdari|Vergi)\s+Dava\s+Daireleri\s+Kurulu|"
        r"İçtihatları\s+Birleştirme\s+Kurulu|"
        r"Büyük\s+Genel\s+Kurul|"
        r"(?:Birinci|İkinci|Üçüncü|Dördüncü|Beşinci|Altıncı|Yedinci|Sekizinci|Dokuzuncu|"
        r"Onuncu|On\s*birinci|On\s*ikinci|On\s*üçüncü|On\s*dördüncü|On\s*beşinci|\d{1,2}\.)\s*Daire(?:si)?)",
        head,
        re.IGNORECASE,
    )
    if m_daire:
        found["daire"] = re.sub(r"\s+", " ", m_daire.group(1)).strip()

    return found


def split_legal_sections(text: str) -> Dict[str, str]:
    """Karar metnini bilinen Türk idari yargı başlıklarına göre bölümlere ayırır."""
    matches: List[Tuple[int, int, str]] = []
    for key, pattern in _SECTION_PATTERNS:
        for m in pattern.finditer(text):
            matches.append((m.start(), m.end(), key))

    if not matches:
        # Satır içi "İSTEMİN KONUSU :" gibi kalıpları da kontrol et
        inline_patterns = [
            ("istemin_konusu", re.compile(r"İSTEMİN\s+KONUSU\s*:", re.IGNORECASE)),
            ("yargilama_sureci", re.compile(r"YARGILAMA\s+SÜRECİ\s*:", re.IGNORECASE)),
            ("hukuki_degerlendirme", re.compile(r"HUKUK[İI]\s+DEĞERLENDİRME\s*:", re.IGNORECASE)),
            ("karar_sonucu", re.compile(r"KARAR\s+SONUCU\s*:", re.IGNORECASE)),
        ]
        for key, pat in inline_patterns:
            m = pat.search(text)
            if m:
                matches.append((m.start(), m.end(), key))

    if not matches:
        return {"tam_metin": text}

    matches.sort(key=lambda item: item[0])
    sections: Dict[str, str] = {}

    if matches[0][0] > 30:
        sections["baslik"] = text[: matches[0][0]].strip()

    for idx, (start, end, key) in enumerate(matches):
        next_start = matches[idx + 1][0] if idx + 1 < len(matches) else len(text)
        body = text[end:next_start].strip()
        if body:
            if key in sections:
                sections[key] = f"{sections[key]}\n\n{body}"
            else:
                sections[key] = body

    return sections


def extract_statute_citations(text: str) -> List[str]:
    """Metinde atıf yapılan kanun ve mevzuat maddelerini çıkarır."""
    citations: List[str] = []
    seen = set()

    # Örn: "2577 sayılı İdari Yargılama Usulü Kanunu'nun 2. maddesi"
    pattern = re.compile(
        r"\b(\d{3,4})\s+sayılı\s+([A-ZÇĞİÖŞÜa-zçğıöşü\s]{3,75}?(?:Kanun[a-zçğıöşü']*|"
        r"KHK|Kanun\s+Hükmünde\s+Kararname[a-zçğıöşü']*))"
        r"(?:\s*(?:nun|nın|nün|nin|'nun|'nın|'nin|'nün)?\s*(\d{1,3})\s*\.?\s*madde)?",
        re.IGNORECASE,
    )
    for m in pattern.finditer(text):
        law_no = m.group(1)
        law_name = re.sub(r"\s+", " ", m.group(2)).strip(" ,.;:'\"")
        # Ekleri kısalt
        law_name = re.sub(r"Kanunu(?:nun|na|nda|ndan|nu|'nun|'na|'nda)?$", "Kanunu", law_name, flags=re.IGNORECASE)
        article = m.group(3)
        label = f"{law_no} sayılı {law_name}" + (f" m. {article}" if article else "")
        norm_key = _tr_lower(label)
        if norm_key not in seen and len(label) <= 110:
            seen.add(norm_key)
            citations.append(label)

    # Anayasa madde atıfları
    for m in re.finditer(r"Anayasa(?:'nın|nın)?\s*(\d{1,3})\s*\.?\s*madde", text, re.IGNORECASE):
        label = f"Anayasa m. {m.group(1)}"
        norm_key = _tr_lower(label)
        if norm_key not in seen:
            seen.add(norm_key)
            citations.append(label)

    return citations[:20]


def detect_topics(
    text: str,
    daire_kodu: str,
    mahkeme_slug: str,
    topic_hint: str | None = None,
) -> List[str]:
    """Kararın ait olduğu idari yargı konu etiketlerini tespit eder."""
    low = _tr_lower(text)
    scores: Counter[str] = Counter()

    for topic, phrases in TOPIC_TAXONOMY.items():
        for phrase in phrases:
            count = _count_phrase(low, phrase)
            if count > 0:
                scores[topic] += min(count, 5) * (2 if " " in phrase else 1)

    if mahkeme_slug == "uyusmazlik-mahkemesi":
        scores["gorev-uyusmazligi"] += 6

    if topic_hint:
        scores[slugify_tr(topic_hint)] += 4

    # Sadece en güçlü eşleşen konuları al (en fazla 4)
    ranked = [topic for topic, score in scores.most_common(4) if score >= 2]

    if not ranked and daire_kodu in CHAMBER_TOPIC_HINTS:
        ranked = list(CHAMBER_TOPIC_HINTS[daire_kodu][:2])

    return ranked or ["genel-idare-hukuku"]


def detect_decision_type(raw_type: str, daire_kodu: str, text: str, mahkeme_slug: str) -> str:
    """Karar türünü belirler (Temyiz, Yürütmenin Durdurulması, İBK, Görev Uyuşmazlığı vb.)."""
    if daire_kodu == "IBK":
        return "İçtihatların Birleştirilmesi"
    if mahkeme_slug == "uyusmazlik-mahkemesi":
        return "Görev Uyuşmazlığı"

    combined = _tr_lower(f"{raw_type} {text[:2000]}")
    if "kanun yararına temyiz" in combined or "kanun yararına boz" in combined:
        return "Kanun Yararına Temyiz"
    if "yürütmenin durdurulması" in combined and ("itiraz" in combined or "yd " in combined):
        return "Yürütmenin Durdurulması"
    if "karar düzeltme" in combined:
        return "Karar Düzeltme"
    if "aykırılığın giderilmesi" in combined:
        return "Aykırılığın Giderilmesi"
    if "temyiz" in combined:
        return "Temyiz"
    if "istinaf" in combined:
        return "İstinaf"
    return raw_type.strip() or "İptal / Tam Yargı"


def detect_outcome(text: str, sections: Dict[str, str]) -> str:
    """Kararın hüküm/sonuç bölümünden karar sonucunu çıkarır."""
    tail = _tr_lower(sections.get("karar_sonucu") or text[-1800:])

    if "idari yargı yerinin görevli" in tail or "idari yargının görevli" in tail:
        return "İdari Yargının Görevli Olduğuna"
    if "adli yargı yerinin görevli" in tail or "adli yargının görevli" in tail:
        return "Adli Yargının Görevli Olduğuna"
    if "içtihatların birleştirilmesine" in tail:
        return "İçtihatların Birleştirilmesine"

    has_onama = "onanmasına" in tail or "onama" in tail
    has_bozma = "bozulmasına" in tail or "bozma" in tail
    has_iptal = "iptaline" in tail
    has_red = "reddine" in tail or "reddedilmesine" in tail

    if has_onama and has_bozma:
        return "Kısmen Onama / Kısmen Bozma"
    if has_bozma:
        return "Bozma"
    if has_onama:
        return "Onama"
    if has_iptal and has_red:
        return "Kısmen İptal / Kısmen Red"
    if has_iptal:
        return "İptal"
    if "yürütmenin durdurulması isteminin kabulüne" in tail or "yürütülmesinin durdurulmasına" in tail:
        return "Yürütmenin Durdurulması Kabul"
    if "yürütmenin durdurulması isteminin reddine" in tail:
        return "Yürütmenin Durdurulması Red"
    if has_red:
        return "Red"
    return "Belirtilmemiş"


def extract_keywords(text: str, citations: List[str], max_keywords: int = 10) -> List[str]:
    """Hukuki terimler ve yüksek frekanslı anahtar kelimeleri çıkarır."""
    low = _tr_lower(text)
    keywords: List[str] = []
    seen = set()

    # 1. Öncelikli hukuki çok kelimeli terimler
    phrase_hits = []
    for phrase in LEGAL_KEYPHRASES:
        cnt = low.count(_tr_lower(phrase))
        if cnt > 0:
            phrase_hits.append((cnt, phrase))
    phrase_hits.sort(key=lambda x: (-x[0], x[1]))

    for _, phrase in phrase_hits:
        if len(keywords) >= max_keywords - 2:
            break
        seen.add(phrase)
        keywords.append(phrase)

    # 2. En sık geçen anlamlı tekil kelimelerle tamamla
    tokens = re.findall(r"[a-zçğıöşü]{4,}", low)
    counts = Counter(t for t in tokens if t not in _TR_STOPWORDS)
    for token, cnt in counts.most_common(25):
        if len(keywords) >= max_keywords:
            break
        if cnt < 2:
            break
        if token not in seen and not any(token in k for k in keywords):
            seen.add(token)
            keywords.append(token)

    # 3. Öne çıkan ilk kanun numarasını ekle (yer varsa)
    if citations and len(keywords) < max_keywords:
        first_law = citations[0].split(" m.")[0]
        if _tr_lower(first_law) not in seen:
            keywords.append(first_law)

    return keywords[:max_keywords]


def build_summary(sections: Dict[str, str], text: str, max_chars: int = 620) -> str:
    """Karar bölümlerinden okunabilir, yapılandırılmış bir kısa özet üretir."""
    parts: List[str] = []

    istem = sections.get("istemin_konusu", "").strip()
    if istem:
        first_para = istem.split("\n\n")[0].strip()
        parts.append(f"Konu: {first_para[:260].rstrip(' ,;:')}")

    degerlendirme = sections.get("hukuki_degerlendirme", "").strip()
    if degerlendirme:
        sentences = _split_tr_legal_sentences(degerlendirme)
        chosen = ""
        for sent in sentences:
            s_clean = re.sub(r"\s+", " ", sent).strip()
            if 75 <= len(s_clean) <= 320 and not s_clean.startswith(("MADDİ OLAY", "İLGİLİ MEVZUAT")):
                chosen = s_clean
                break
        if not chosen and sentences:
            chosen = re.sub(r"\s+", " ", sentences[0])[:240].strip()
        if chosen:
            parts.append(f"Değerlendirme: {chosen}")

    sonuc_sec = sections.get("karar_sonucu", "").strip()
    if sonuc_sec:
        sonuc_flat = re.sub(r"\s+", " ", sonuc_sec).strip()
        parts.append(f"Sonuç: {sonuc_flat[:210].rstrip(' ,;:')}")

    if not parts:
        # Başlıksız metinlerde ilk anlamlı paragrafı al
        paragraphs = [p.strip() for p in text.split("\n\n") if len(p.strip()) > 60]
        fallback = " ".join(paragraphs[:2]) if paragraphs else text
        summary = fallback[:max_chars].strip()
    else:
        summary = " | ".join(parts)

    if len(summary) > max_chars:
        summary = summary[: max_chars - 3].rstrip(" ,;:") + "..."
    return summary


def analyze_precedent(
    daire_kodu: str,
    mahkeme_slug: str,
    karar_turu: str,
    text: str,
    sections: Dict[str, str],
) -> PrecedentInfo:
    """Kararın emsal değerini (bağlayıcı/yüksek/orta/standart) ve emsal ilkelerini tespit eder."""
    low = _tr_lower(text)
    score = 15
    reasons: List[str] = []

    if daire_kodu == "IBK":
        score = 98
        reasons.append("Danıştay İçtihatları Birleştirme Kurulu kararı (bağlayıcı içtihat)")
    elif daire_kodu in {"IDDK", "VDDK", "DBGK"}:
        score = 82
        reasons.append(f"Danıştay üst kurul kararı ({daire_kodu})")
    elif mahkeme_slug == "uyusmazlik-mahkemesi":
        score = 78
        reasons.append("Uyuşmazlık Mahkemesi görev uyuşmazlığı kararı")

    if karar_turu in {"Kanun Yararına Temyiz", "Aykırılığın Giderilmesi"}:
        score = max(score, 76)
        reasons.append(f"{karar_turu} niteliğinde emsal karar")

    signal_rules = [
        ("yerleşik içtihat", 10, "Yerleşik içtihat vurgusu içeriyor"),
        ("anayasa mahkemesi", 10, "Anayasa Mahkemesi içtihadına atıf içeriyor"),
        ("avrupa insan hakları", 10, "AİHM / AİHS ilkelerine atıf içeriyor"),
        ("aihm", 8, "AİHM içtihadına atıf içeriyor"),
        ("hukuki güvenlik", 6, "Hukuki güvenlik / belirlilik ilkesi değerlendirmesi"),
        ("kazanılmış hak", 6, "Kazanılmış hak ilkesi değerlendirmesi"),
        ("ölçülülük", 6, "Ölçülülük ilkesi değerlendirmesi"),
        ("emsal", 6, "Emsal karar değerlendirmesi içeriyor"),
        ("ilke olarak", 5, "Genel hukuk ilkesi ortaya koyuyor"),
    ]
    for phrase, pts, desc in signal_rules:
        if phrase in low:
            score = min(100, score + pts)
            if desc not in reasons:
                reasons.append(desc)

    level: PrecedentLevel
    if daire_kodu == "IBK":
        level = "baglayici"
    elif score >= 75:
        level = "yuksek"
        score = min(score, 94)
    elif score >= 45:
        level = "orta"
    else:
        level = "standart"

    # Emsal vurgusu niteliğinde cümleler çıkar
    target_text = sections.get("hukuki_degerlendirme") or text
    sentences = _split_tr_legal_sentences(target_text)
    highlight_triggers = (
        "ilke",
        "yerleşik",
        "anayasa",
        "hukuka aykırı",
        "hukuki güvenlik",
        "ölçülülük",
        "kamu yararı",
        "emsal",
        "kazanılmış hak",
        "içtihat",
        "görevli olduğu",
    )
    highlights: List[str] = []
    for sent in sentences:
        s_clean = re.sub(r"\s+", " ", sent).strip()
        if not (65 <= len(s_clean) <= 360):
            continue
        s_low = _tr_lower(s_clean)
        if any(trig in s_low for trig in highlight_triggers):
            highlights.append(s_clean)
        if len(highlights) >= 3:
            break

    return PrecedentInfo(
        emsal_mi=level in {"baglayici", "yuksek", "orta"},
        emsal_seviyesi=level,
        emsal_skoru=score,
        emsal_vurgulari=highlights,
        nedenler=reasons[:5],
    )


def enrich_decision(raw: RawDecisionPayload) -> DecisionRecord:
    """Ham karar verisini tam yapılandırılmış ve zenginleştirilmiş DecisionRecord nesnesine dönüştürür."""
    text = normalize_whitespace(raw.metin)
    header_fields = extract_missing_header_fields(text)

    daire_raw = raw.daire or header_fields.get("daire", "")
    mahkeme, mahkeme_slug, daire, daire_kodu, daire_slug = normalize_court_and_chamber(
        raw.mahkeme, daire_raw
    )

    esas_no = (raw.esas_no or header_fields.get("esas_no", "")).strip()
    karar_no = (raw.karar_no or header_fields.get("karar_no", "")).strip()

    tarih_raw = raw.karar_tarihi_raw or header_fields.get("karar_tarihi", "")
    karar_tarihi_iso, karar_tarihi_tr, yil = parse_turkish_date(tarih_raw)
    if yil is None:
        yil = extract_year_from_number(karar_no) or extract_year_from_number(esas_no)

    sections = split_legal_sections(text)
    citations = extract_statute_citations(text)
    konular = detect_topics(text, daire_kodu, mahkeme_slug, raw.topic_hint)
    karar_turu = detect_decision_type(raw.karar_turu, daire_kodu, text, mahkeme_slug)
    sonuc = detect_outcome(text, sections)
    anahtar_kelimeler = extract_keywords(text, citations)
    if raw.resmi_anahtar_kelimeler:
        merged_kw: List[str] = []
        seen_kw = set()
        for kw in [*raw.resmi_anahtar_kelimeler, *anahtar_kelimeler]:
            k_clean = re.sub(r"\s+", " ", kw).strip(" -;,.")
            k_low = _tr_lower(k_clean)
            if k_clean and k_low not in seen_kw:
                seen_kw.add(k_low)
                merged_kw.append(k_clean)
        anahtar_kelimeler = merged_kw[:12]

    if raw.resmi_ozet and raw.resmi_ozet.strip():
        ozet = re.sub(r"\s+", " ", raw.resmi_ozet).strip()
        if len(ozet) > 750:
            ozet = ozet[:747].rstrip(" ,;:") + "..."
    else:
        ozet = build_summary(sections, text)

    emsal = analyze_precedent(daire_kodu, mahkeme_slug, karar_turu, text, sections)

    safe_doc_id = slugify_tr(raw.kaynak_belge_id)
    karar_id = f"{raw.kaynak}-{mahkeme_slug}-{safe_doc_id}"

    return DecisionRecord(
        karar_id=karar_id,
        kaynak=raw.kaynak,
        kaynak_belge_id=raw.kaynak_belge_id,
        kaynak_url=raw.kaynak_url,
        mahkeme=mahkeme,
        mahkeme_slug=mahkeme_slug,
        daire=daire,
        daire_kodu=daire_kodu,
        daire_slug=daire_slug,
        esas_no=esas_no,
        karar_no=karar_no,
        karar_tarihi=karar_tarihi_iso,
        karar_tarihi_tr=karar_tarihi_tr,
        yil=yil,
        karar_turu=karar_turu,
        sonuc=sonuc,
        konular=konular,
        anahtar_kelimeler=anahtar_kelimeler,
        mevzuat_atiflari=citations,
        ozet=ozet,
        emsal=emsal,
        metin=text,
        bolumler=sections,
        karakter_sayisi=len(text),
        kelime_sayisi=len(text.split()),
        arama_sorgusu=raw.arama_sorgusu,
    )
