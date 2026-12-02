"""Yerel çekirdek karar arşivi (İBK + VDDK + Kararlar Dergisi + Daireler) için hızlı Türkçe BM25 arama motoru."""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence

from .chambers import normalize_court_and_chamber
from .models import DecisionRecord
from .storage import DecisionRepository

_TR_FOLD = str.maketrans(
    {
        "ç": "c", "Ç": "c",
        "ğ": "g", "Ğ": "g",
        "ı": "i", "İ": "i", "I": "i",
        "ö": "o", "Ö": "o",
        "ş": "s", "Ş": "s",
        "ü": "u", "Ü": "u",
    }
)

_QUERY_STOPWORDS = {
    "ve", "veya", "ile", "bir", "bu", "su", "da", "de", "ki", "icin", "gibi",
    "kadar", "olarak", "olan", "ilgili", "iliskin", "hakkinda", "karsi",
    "gore", "sonra", "once", "nasil", "nedir", "mi", "mu", "mı", "mü",
    "karar", "karari", "kararlari", "danistay", "mahkeme", "mahkemesi",
    "degerlendir", "degerlendirme", "uyarinca", "kapsaminda",
}

_PRECEDENT_BOOST: Dict[str, float] = {
    "baglayici": 1.35,  # İBK bağlayıcı içtihat önceliği
    "yuksek": 1.18,     # VDDK / İDDK / Uyuşmazlık
    "orta": 1.05,
    "standart": 1.0,
}


def fold_tr(text: str) -> str:
    """Türkçe karakterleri normalize ederek aksan/büyük-küçük harf bağımsız eşleme sağlar."""
    return text.translate(_TR_FOLD).lower()


def tokenize_tr(text: str, *, drop_stopwords: bool = False) -> List[str]:
    """Metni arama token'larına ayırır (sayılar ve 2+ harfli kelimeler dahil)."""
    folded = fold_tr(text)
    tokens = re.findall(r"[a-z0-9]{2,}", folded)
    if drop_stopwords:
        tokens = [t for t in tokens if t not in _QUERY_STOPWORDS]
    return tokens


def extract_live_search_phrase(question: str, max_terms: int = 5) -> str:
    """Doğal dildeki hukuki sorudan canlı portallar (Bedesten/Emsal) için odaklanmış arama ifadesi çıkarır."""
    # Önce metindeki kanun numaralarını (213, 3065, 6183 vb.) ve kritik hukuk kelimelerini koru
    raw_words = re.findall(r"[A-Za-zÇĞİÖŞÜçğıöşü0-9]{3,}", question)
    selected: List[str] = []
    seen = set()
    for w in raw_words:
        f = fold_tr(w)
        if f in _QUERY_STOPWORDS or f in seen:
            continue
        if f in {"vergi", "karar", "dava", "islem", "kanun", "madde"} and len(raw_words) > 6:
            # Çok genel tekil kelimeleri sonraya bırak
            continue
        seen.add(f)
        selected.append(w)
        if len(selected) >= max_terms:
            break

    if len(selected) < 2:
        for w in raw_words:
            f = fold_tr(w)
            if f not in _QUERY_STOPWORDS and f not in seen:
                seen.add(f)
                selected.append(w)
            if len(selected) >= max_terms:
                break

    return " ".join(selected) if selected else question.strip()[:80]


@dataclass
class SearchHit:
    record: DecisionRecord
    score: float
    matched_terms: List[str]


class LocalDecisionIndex:
    """
    Yerel data/kararlar/ arşivini bellekte BM25 + alan ağırlıkları + emsal önceliğiyle arar.
    1.400+ karar üzerinde milisaniyeler içinde sonuç üretir.
    """

    def __init__(self, records: Sequence[DecisionRecord]) -> None:
        self.records: List[DecisionRecord] = list(records)
        self._doc_tfs: List[Counter[str]] = []
        self._doc_lens: List[int] = []
        self._df: Counter[str] = Counter()
        self._avg_len: float = 1.0
        self._build()

    @classmethod
    def from_repository(cls, repo: DecisionRepository) -> "LocalDecisionIndex":
        return cls(repo.load_all())

    def _build(self) -> None:
        total_len = 0
        for rec in self.records:
            # Başlık, özet, anahtar kelimeler, mevzuat atıfları ve konu etiketlerine 3x ağırlık ver
            meta_blob = " ".join(
                [
                    rec.daire,
                    rec.daire_kodu,
                    rec.esas_no,
                    rec.karar_no,
                    rec.ozet,
                    " ".join(rec.anahtar_kelimeler),
                    " ".join(rec.konular),
                    " ".join(rec.mevzuat_atiflari),
                    " ".join(rec.emsal.emsal_vurgulari),
                ]
            )
            meta_tokens = tokenize_tr(meta_blob, drop_stopwords=True)
            body_tokens = tokenize_tr(rec.metin[:18000], drop_stopwords=True)

            tf: Counter[str] = Counter(body_tokens)
            for t in meta_tokens:
                tf[t] += 3

            doc_len = sum(tf.values()) or 1
            self._doc_tfs.append(tf)
            self._doc_lens.append(doc_len)
            total_len += doc_len
            for term in tf.keys():
                self._df[term] += 1

        if self.records:
            self._avg_len = total_len / len(self.records)

    def search(
        self,
        query: str,
        *,
        chambers: Optional[Sequence[str]] = None,
        year_from: Optional[int] = None,
        year_to: Optional[int] = None,
        only_precedents: bool = False,
        only_ibk: bool = False,
        limit: int = 10,
    ) -> List[SearchHit]:
        if not self.records:
            return []

        q_tokens = tokenize_tr(query, drop_stopwords=True)
        if not q_tokens:
            q_tokens = tokenize_tr(query, drop_stopwords=False)
        if not q_tokens:
            return []

        # Kısa kök önekleri (Türkçe ekler için: "faturası" -> "fatur", "tarhiyatı" -> "tarhiyat")
        unique_q = list(dict.fromkeys(q_tokens))
        q_stems = [t[:6] if len(t) >= 7 else t for t in unique_q]

        allowed_codes = None
        if chambers:
            allowed_codes = set()
            for ch in chambers:
                _, _, _, code, _ = normalize_court_and_chamber("Danıştay", ch)
                allowed_codes.add(code.upper())
                allowed_codes.add(ch.strip().upper())

        n_docs = len(self.records)
        k1 = 1.5
        b = 0.75
        q_folded = fold_tr(query)

        hits: List[SearchHit] = []
        for idx, rec in enumerate(self.records):
            if only_ibk and rec.daire_kodu != "IBK":
                continue
            if only_precedents and not rec.emsal.emsal_mi:
                continue
            if allowed_codes is not None and rec.daire_kodu.upper() not in allowed_codes:
                continue
            if year_from is not None and (rec.yil is None or rec.yil < year_from):
                continue
            if year_to is not None and (rec.yil is None or rec.yil > year_to):
                continue

            tf = self._doc_tfs[idx]
            doc_len = self._doc_lens[idx]
            score = 0.0
            matched: List[str] = []

            for raw_t, stem in zip(unique_q, q_stems):
                freq = tf.get(raw_t, 0)
                if freq == 0 and len(stem) >= 5:
                    # Kök eşleşmesi (Türkçe eklemeli yapı desteği)
                    freq = sum(cnt for tok, cnt in tf.items() if tok.startswith(stem))
                    if freq > 0:
                        freq = max(1, int(freq * 0.7))

                if freq > 0:
                    df = self._df.get(raw_t, 1)
                    idf = math.log(1.0 + (n_docs - df + 0.5) / (df + 0.5))
                    denom = freq + k1 * (1.0 - b + b * (doc_len / self._avg_len))
                    score += idf * ((freq * (k1 + 1.0)) / denom)
                    matched.append(raw_t)

            if score <= 0.0:
                continue

            # Tam ifade eşleşmesi bonusu
            if len(q_folded) >= 8 and q_folded in fold_tr(rec.ozet + " " + rec.metin[:6000]):
                score *= 1.35

            # Çoklu terim kapsamı bonusu
            coverage = len(matched) / max(1, len(unique_q))
            score *= 0.65 + 0.7 * coverage

            # Emsal öncelik katsayısı (İBK / VDDK öne çıkar)
            score *= _PRECEDENT_BOOST.get(rec.emsal.emsal_seviyesi, 1.0)

            hits.append(SearchHit(record=rec, score=round(score, 3), matched_terms=matched))

        hits.sort(key=lambda h: (-h.score, -(h.record.yil or 0)))
        return hits[:limit]
