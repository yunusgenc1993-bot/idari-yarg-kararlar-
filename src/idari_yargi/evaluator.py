"""Hibrit hukuki değerlendirme motoru: Yerel çekirdek arşiv (İBK/VDDK/Dergi) + Canlı resmî portallar."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from pydantic import BaseModel, Field

from .collectors import (
    BedestenDanistayCollector,
    CaptchaRequiredError,
    EmsalUyapCollector,
    RateLimitError,
)
from .enrichment import enrich_decision
from .models import DecisionRecord
from .search import LocalDecisionIndex, extract_live_search_phrase
from .storage import DecisionRepository


class EvaluatedDecisionItem(BaseModel):
    """Değerlendirme raporundaki kompakt, atıf yapılabilir karar özeti."""

    karar_id: str
    kaynak_katmani: str  # "yerel-ibk" | "yerel-cekirdek" | "canli-mevzuat-adalet" | "canli-emsal-uyap"
    mahkeme: str
    daire: str
    daire_kodu: str
    yil: Optional[int] = None
    karar_tarihi: Optional[str] = None
    esas_no: str = ""
    karar_no: str = ""
    sonuc: str = ""
    emsal_seviyesi: str = "standart"
    emsal_skoru: int = 0
    ozet: str = ""
    emsal_vurgulari: List[str] = Field(default_factory=list)
    mevzuat_atiflari: List[str] = Field(default_factory=list)
    kaynak_url: Optional[str] = None
    eslesme_skoru: Optional[float] = None


class HybridEvaluationReport(BaseModel):
    """Hibrit (yerel çekirdek + canlı portal) hukuki değerlendirme çıktısı."""

    konu: str
    canli_arama_ifadesi: str
    baglayici_ibk_kararlari: List[EvaluatedDecisionItem] = Field(default_factory=list)
    yerel_emsal_kararlar: List[EvaluatedDecisionItem] = Field(default_factory=list)
    canli_danistay_kararlari: List[EvaluatedDecisionItem] = Field(default_factory=list)
    canli_emsal_kararlari: List[EvaluatedDecisionItem] = Field(default_factory=list)
    ortak_mevzuat_atiflari: List[str] = Field(default_factory=list)
    sonuc_dagilimi: Dict[str, int] = Field(default_factory=dict)
    onbellege_eklenen_sayisi: int = 0
    uyarilar: List[str] = Field(default_factory=list)
    markdown_rapor: str = ""


def _to_item(
    rec: DecisionRecord, *, layer: str, score: Optional[float] = None
) -> EvaluatedDecisionItem:
    return EvaluatedDecisionItem(
        karar_id=rec.karar_id,
        kaynak_katmani=layer,
        mahkeme=rec.mahkeme,
        daire=rec.daire,
        daire_kodu=rec.daire_kodu,
        yil=rec.yil,
        karar_tarihi=rec.karar_tarihi,
        esas_no=rec.esas_no,
        karar_no=rec.karar_no,
        sonuc=rec.sonuc,
        emsal_seviyesi=rec.emsal.emsal_seviyesi,
        emsal_skoru=rec.emsal.emsal_skoru,
        ozet=rec.ozet,
        emsal_vurgulari=rec.emsal.emsal_vurgulari[:2],
        mevzuat_atiflari=rec.mevzuat_atiflari[:6],
        kaynak_url=rec.kaynak_url,
        eslesme_skoru=score,
    )


def _format_item_md(item: EvaluatedDecisionItem, idx: int) -> str:
    kunye = (
        f"**{idx}. {item.mahkeme} {item.daire}** — "
        f"E. `{item.esas_no or '-'}` / K. `{item.karar_no or '-'}` "
        f"({item.karar_tarihi or item.yil or '-'})"
    )
    meta = f"Sonuç: `{item.sonuc}` | Emsal: `{item.emsal_seviyesi}` ({item.emsal_skoru})"
    if item.kaynak_url:
        meta += f" | [Kaynak]({item.kaynak_url})"
    lines = [kunye, f"- {meta}"]
    if item.ozet:
        lines.append(f"- **Özet:** {item.ozet}")
    if item.emsal_vurgulari:
        lines.append(f"- **Öne Çıkan İlke:** {item.emsal_vurgulari[0]}")
    if item.mevzuat_atiflari:
        lines.append(f"- **Mevzuat:** {', '.join(item.mevzuat_atiflari[:4])}")
    return "\n".join(lines)


def render_evaluation_markdown(report: HybridEvaluationReport) -> str:
    """Değerlendirme sonucunu okunabilir ve kaynaklı Markdown raporuna dönüştürür."""
    parts: List[str] = [
        f"# Yargı Kararları Kapsamında Hibrit Hukuki Değerlendirme",
        "",
        f"**Değerlendirilen Konu / Olay:** {report.konu}",
        f"**Canlı Portal Arama İfadesi:** `{report.canli_arama_ifadesi}`",
        "",
    ]

    if report.uyarilar:
        parts.append("> **Notlar / Uyarılar:** " + " | ".join(report.uyarilar))
        parts.append("")

    # 1. Bağlayıcı İBK
    parts.append(f"## 1. Bağlayıcı İçtihatları Birleştirme Kurulu (İBK) Kararları ({len(report.baglayici_ibk_kararlari)})")
    if report.baglayici_ibk_kararlari:
        for i, it in enumerate(report.baglayici_ibk_kararlari, 1):
            parts.append(_format_item_md(it, i))
            parts.append("")
    else:
        parts.append("_Bu konuda yerel arşivde doğrudan eşleşen bağlayıcı İBK kararı bulunamadı._\n")

    # 2. Yerel çekirdek arşiv (VDDK + Kararlar Dergisi + Daireler)
    parts.append(f"## 2. Çekirdek Arşiv Emsalleri — VDDK, Kararlar Dergisi ve Daireler ({len(report.yerel_emsal_kararlar)})")
    if report.yerel_emsal_kararlar:
        for i, it in enumerate(report.yerel_emsal_kararlar, 1):
            parts.append(_format_item_md(it, i))
            parts.append("")
    else:
        parts.append("_Yerel çekirdek arşivde eşleşen karar bulunamadı._\n")

    # 3. Canlı mevzuat.adalet.gov.tr (Danıştay)
    parts.append(f"## 3. Canlı Danıştay Sorgusu (`mevzuat.adalet.gov.tr`) ({len(report.canli_danistay_kararlari)})")
    if report.canli_danistay_kararlari:
        for i, it in enumerate(report.canli_danistay_kararlari, 1):
            parts.append(_format_item_md(it, i))
            parts.append("")
    else:
        parts.append("_Canlı Danıştay sorgusu çalıştırılmadı veya yeni karar dönmedi._\n")

    # 4. Canlı emsal.uyap.gov.tr
    if report.canli_emsal_kararlari:
        parts.append(f"## 4. Canlı UYAP Emsal Sorgusu (`emsal.uyap.gov.tr`) ({len(report.canli_emsal_kararlari)})")
        for i, it in enumerate(report.canli_emsal_kararlari, 1):
            parts.append(_format_item_md(it, i))
            parts.append("")

    # 5. Mevzuat ve eğilim özeti
    parts.append("## 5. Ortak Mevzuat Atıfları ve İçtihat Eğilimi")
    if report.ortak_mevzuat_atiflari:
        parts.append("- **Sık Atıf Yapılan Mevzuat:** " + ", ".join(report.ortak_mevzuat_atiflari))
    if report.sonuc_dagilimi:
        dist_str = ", ".join(f"{k}: {v}" for k, v in report.sonuc_dagilimi.items())
        parts.append(f"- **Karar Sonucu Dağılımı:** {dist_str}")
    if report.onbellege_eklenen_sayisi > 0:
        parts.append(
            f"- **Arşiv Güncellemesi:** Canlı sorgudan gelen `{report.onbellege_eklenen_sayisi}` yeni karar yerel önbelleğe (`data/kararlar/`) kaydedildi."
        )

    return "\n".join(parts).strip() + "\n"


async def evaluate_legal_issue(
    question: str,
    *,
    data_dir: Path = Path("data"),
    chambers: Optional[Sequence[str]] = None,
    local_limit: int = 6,
    include_live_danistay: bool = True,
    include_live_emsal: bool = False,
    emsal_court_filter: Optional[str] = None,
    live_limit: int = 4,
    start_date: Optional[str] = None,
    save_to_cache: bool = True,
    live_delay_s: float = 3.5,
) -> HybridEvaluationReport:
    """
    Hukuki bir soru/olay için:
    1. Yerel çekirdek arşivde (İBK + VDDK + Kararlar Dergisi) anında arama yapar,
    2. Canlı mevzuat.adalet.gov.tr (Bedesten Danıştay) ve isteğe bağlı emsal.uyap.gov.tr sorgular,
    3. Sonuçları tek bir kaynaklı değerlendirme raporunda birleştirir.
    """
    repo = DecisionRepository(data_dir)
    index = LocalDecisionIndex.from_repository(repo)
    live_phrase = extract_live_search_phrase(question)

    # 1. Yerel çekirdek: önce bağlayıcı İBK
    ibk_hits = index.search(question, only_ibk=True, limit=3)
    ibk_items = [_to_item(h.record, layer="yerel-ibk", score=h.score) for h in ibk_hits]
    seen_ids = {h.record.karar_id for h in ibk_hits}

    # 2. Yerel çekirdek: VDDK + Kararlar Dergisi + Daireler
    local_hits = index.search(question, chambers=chambers, limit=local_limit + 3)
    local_items: List[EvaluatedDecisionItem] = []
    for h in local_hits:
        if h.record.karar_id in seen_ids:
            continue
        seen_ids.add(h.record.karar_id)
        local_items.append(_to_item(h.record, layer="yerel-cekirdek", score=h.score))
        if len(local_items) >= local_limit:
            break

    live_danistay_items: List[EvaluatedDecisionItem] = []
    live_emsal_items: List[EvaluatedDecisionItem] = []
    warnings: List[str] = []
    cached_count = 0

    # 3. Canlı mevzuat.adalet.gov.tr (Bedesten Danıştay)
    if include_live_danistay and live_limit > 0:
        target_chamber = chambers[0] if chambers and len(chambers) == 1 else None
        try:
            async with BedestenDanistayCollector(request_delay_s=live_delay_s) as collector:
                async for raw in collector.collect(
                    phrase=live_phrase,
                    chamber=target_chamber,
                    start_date=start_date,
                    limit=live_limit,
                ):
                    rec = enrich_decision(raw)
                    if save_to_cache and rec.karar_id not in seen_ids:
                        repo.save(rec)
                        cached_count += 1
                    seen_ids.add(rec.karar_id)
                    live_danistay_items.append(
                        _to_item(rec, layer="canli-mevzuat-adalet")
                    )
        except (RateLimitError, CaptchaRequiredError) as exc:
            warnings.append(f"Canlı Danıştay (mevzuat.adalet.gov.tr): {exc}")
        except Exception as exc:
            warnings.append(f"Canlı Danıştay erişim hatası: {exc}")

    # 4. Canlı emsal.uyap.gov.tr (isteğe bağlı — ör. Uyuşmazlık Mahkemesi / Hukuk)
    if include_live_emsal and live_limit > 0:
        try:
            async with EmsalUyapCollector(request_delay_s=live_delay_s) as emsal_collector:
                async for raw in emsal_collector.collect(
                    keyword=live_phrase,
                    court_filter=emsal_court_filter,
                    limit=live_limit,
                ):
                    rec = enrich_decision(raw)
                    if save_to_cache and rec.karar_id not in seen_ids:
                        repo.save(rec)
                        cached_count += 1
                    seen_ids.add(rec.karar_id)
                    live_emsal_items.append(_to_item(rec, layer="canli-emsal-uyap"))
        except (RateLimitError, CaptchaRequiredError) as exc:
            warnings.append(f"Canlı UYAP Emsal (emsal.uyap.gov.tr): {exc}")
        except Exception as exc:
            warnings.append(f"Canlı UYAP Emsal erişim hatası: {exc}")

    all_items = [*ibk_items, *local_items, *live_danistay_items, *live_emsal_items]
    statute_counts = Counter(st for it in all_items for st in it.mevzuat_atiflari)
    outcome_counts = Counter(
        it.sonuc for it in all_items if it.sonuc and it.sonuc != "Belirtilmemiş"
    )

    report = HybridEvaluationReport(
        konu=question,
        canli_arama_ifadesi=live_phrase,
        baglayici_ibk_kararlari=ibk_items,
        yerel_emsal_kararlar=local_items,
        canli_danistay_kararlari=live_danistay_items,
        canli_emsal_kararlari=live_emsal_items,
        ortak_mevzuat_atiflari=[s for s, _ in statute_counts.most_common(10)],
        sonuc_dagilimi=dict(outcome_counts.most_common()),
        onbellege_eklenen_sayisi=cached_count,
        uyarilar=warnings,
    )
    report.markdown_rapor = render_evaluation_markdown(report)
    return report
