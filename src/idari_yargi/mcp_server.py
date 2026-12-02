"""Hibrit İdari Yargı & Danıştay MCP Sunucusu (GitHub Çekirdek Arşivi + Canlı Resmî Portallar)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastmcp import FastMCP

from .collectors import BedestenDanistayCollector, EmsalUyapCollector
from .enrichment import enrich_decision
from .evaluator import evaluate_legal_issue
from .search import LocalDecisionIndex
from .storage import DecisionRepository

mcp = FastMCP(
    name="idari-yargi-mcp",
    instructions=(
        "Türk idari yargı ve vergi hukuku değerlendirmeleri için hibrit MCP sunucusu. "
        "Bir olay veya hukuki soru değerlendirilirken önce 'hibrit_karar_degerlendir' aracını kullanın: "
        "bu araç hem yerel çekirdek arşivdeki bağlayıcı İBK + VDDK + Danıştay Kararlar Dergisi "
        "emsallerini tarar hem de mevzuat.adalet.gov.tr ve isteğe bağlı emsal.uyap.gov.tr "
        "üzerinden en güncel kararları canlı çeker."
    ),
)


def _get_data_dir() -> Path:
    env_dir = os.getenv("IDARI_YARGI_DATA_DIR")
    if env_dir:
        return Path(env_dir)
    # Paket kökündeki data/ klasörünü bul
    repo_root = Path(__file__).resolve().parents[2]
    candidate = repo_root / "data"
    return candidate if candidate.exists() else Path("data")


@mcp.tool()
async def hibrit_karar_degerlendir(
    konu: str,
    daireler: Optional[List[str]] = None,
    canli_danistay: bool = True,
    canli_emsal: bool = False,
    emsal_mahkeme_filtresi: Optional[str] = None,
    yerel_limit: int = 6,
    canli_limit: int = 4,
    baslangic_tarihi: Optional[str] = None,
    onbellege_kaydet: bool = True,
) -> Dict[str, Any]:
    """
    Hukuki bir soru/olayı hem yerel çekirdek arşiv (95 bağlayıcı İBK + 800+ VDDK + Danıştay Kararlar Dergisi)
    hem de canlı resmî portallar (mevzuat.adalet.gov.tr ve isteğe bağlı emsal.uyap.gov.tr) üzerinden değerlendirir.

    Args:
        konu: Değerlendirilecek hukuki olay veya soru (örn. 'sahte fatura nedeniyle KDV indiriminin reddi ve 3 kat vergi ziyaı').
        daireler: İsteğe bağlı daire kodları listesi (örn. ['VDDK', 'D3', 'D4', 'D7', 'D9', 'IBK']).
        canli_danistay: True ise mevzuat.adalet.gov.tr (Bedesten) üzerinden güncel Danıştay kararları canlı çekilir.
        canli_emsal: True ise emsal.uyap.gov.tr (Uyuşmazlık Mahkemesi / BAM / Yerel Hukuk) üzerinden canlı çekim yapılır.
        emsal_mahkeme_filtresi: emsal.uyap.gov.tr için isteğe bağlı mahkeme filtresi (örn. 'uyuşmazlık', 'ticaret').
        yerel_limit: Yerel çekirdek arşivden getirilecek azami karar sayısı (varsayılan 6).
        canli_limit: Her canlı portaldan getirilecek azami karar sayısı (varsayılan 4).
        baslangic_tarihi: Canlı Danıştay araması için ISO başlangıç tarihi (örn. '2023-01-01').
        onbellege_kaydet: True ise canlı çekilen yeni kararlar yerel arşive de kaydedilir.
    """
    report = await evaluate_legal_issue(
        konu,
        data_dir=_get_data_dir(),
        chambers=daireler,
        local_limit=min(max(yerel_limit, 1), 20),
        include_live_danistay=canli_danistay,
        include_live_emsal=canli_emsal,
        emsal_court_filter=emsal_mahkeme_filtresi,
        live_limit=min(max(canli_limit, 1), 10),
        start_date=baslangic_tarihi,
        save_to_cache=onbellege_kaydet,
    )
    return report.model_dump(mode="json")


@mcp.tool()
def yerel_arsiv_ara(
    sorgu: str,
    daire: Optional[str] = None,
    yil_baslangic: Optional[int] = None,
    sadece_emsal: bool = False,
    sadece_ibk: bool = False,
    limit: int = 10,
) -> List[Dict[str, Any]]:
    """
    GitHub/yerel çekirdek arşivde (İBK, VDDK Bültenleri, Danıştay Kararlar Dergisi, 3/4/7/9. Daire)
    sıfır ağ gecikmesiyle hızlı Türkçe BM25 araması yapar.
    """
    repo = DecisionRepository(_get_data_dir())
    index = LocalDecisionIndex.from_repository(repo)
    hits = index.search(
        sorgu,
        chambers=[daire] if daire else None,
        year_from=yil_baslangic,
        only_precedents=sadece_emsal,
        only_ibk=sadece_ibk,
        limit=min(max(limit, 1), 30),
    )
    return [
        {
            "karar_id": h.record.karar_id,
            "skor": h.score,
            "mahkeme": h.record.mahkeme,
            "daire": h.record.daire,
            "daire_kodu": h.record.daire_kodu,
            "yil": h.record.yil,
            "karar_tarihi": h.record.karar_tarihi,
            "esas_no": h.record.esas_no,
            "karar_no": h.record.karar_no,
            "sonuc": h.record.sonuc,
            "emsal_seviyesi": h.record.emsal.emsal_seviyesi,
            "ozet": h.record.ozet,
            "emsal_vurgulari": h.record.emsal.emsal_vurgulari[:2],
            "mevzuat_atiflari": h.record.mevzuat_atiflari[:6],
            "kaynak_url": h.record.kaynak_url,
        }
        for h in hits
    ]


@mcp.tool()
async def canli_danistay_ara(
    sorgu: str,
    daire: Optional[str] = None,
    baslangic_tarihi: Optional[str] = None,
    bitis_tarihi: Optional[str] = None,
    limit: int = 5,
    onbellege_kaydet: bool = True,
) -> List[Dict[str, Any]]:
    """
    Doğrudan mevzuat.adalet.gov.tr (Bedesten API — 429.826+ Danıştay kararı) üzerinden canlı arama yapar.
    daire örnekleri: 'VDDK', 'IDDK', 'D3', 'D4', 'D7', 'D9', 'D6', 'D13'.
    """
    repo = DecisionRepository(_get_data_dir())
    results: List[Dict[str, Any]] = []
    async with BedestenDanistayCollector(request_delay_s=3.5) as collector:
        async for raw in collector.collect(
            phrase=sorgu,
            chamber=daire,
            start_date=baslangic_tarihi,
            end_date=bitis_tarihi,
            limit=min(max(limit, 1), 10),
        ):
            rec = enrich_decision(raw)
            if onbellege_kaydet:
                repo.save(rec)
            results.append(
                {
                    "karar_id": rec.karar_id,
                    "daire": rec.daire,
                    "daire_kodu": rec.daire_kodu,
                    "karar_tarihi": rec.karar_tarihi,
                    "esas_no": rec.esas_no,
                    "karar_no": rec.karar_no,
                    "sonuc": rec.sonuc,
                    "ozet": rec.ozet,
                    "mevzuat_atiflari": rec.mevzuat_atiflari[:6],
                    "kaynak_url": rec.kaynak_url,
                }
            )
    return results


@mcp.tool()
async def canli_emsal_uyap_ara(
    sorgu: str,
    mahkeme_filtresi: Optional[str] = None,
    limit: int = 5,
    onbellege_kaydet: bool = False,
) -> List[Dict[str, Any]]:
    """
    Doğrudan emsal.uyap.gov.tr (Uyuşmazlık Mahkemesi, İstinaf Hukuk, Yerel Hukuk, KYB) üzerinden canlı arama yapar.
    """
    repo = DecisionRepository(_get_data_dir())
    results: List[Dict[str, Any]] = []
    async with EmsalUyapCollector(request_delay_s=3.5) as collector:
        async for raw in collector.collect(
            keyword=sorgu,
            court_filter=mahkeme_filtresi,
            limit=min(max(limit, 1), 10),
        ):
            rec = enrich_decision(raw)
            if onbellege_kaydet:
                repo.save(rec)
            results.append(
                {
                    "karar_id": rec.karar_id,
                    "mahkeme": rec.mahkeme,
                    "daire": rec.daire,
                    "karar_tarihi": rec.karar_tarihi,
                    "esas_no": rec.esas_no,
                    "karar_no": rec.karar_no,
                    "sonuc": rec.sonuc,
                    "ozet": rec.ozet,
                    "kaynak_url": rec.kaynak_url,
                }
            )
    return results


@mcp.tool()
def karar_detay_getir(karar_id: str, max_karakter: int = 12000) -> Dict[str, Any]:
    """
    Yerel çekirdek arşivdeki bir kararın tam metnini, bölümlerini, mevzuat atıflarını ve emsal vurgularını getirir.
    """
    repo = DecisionRepository(_get_data_dir())
    for rec in repo.load_all():
        if rec.karar_id == karar_id or rec.kaynak_belge_id == karar_id:
            data = rec.model_dump(mode="json")
            if len(data["metin"]) > max_karakter:
                data["metin"] = data["metin"][:max_karakter] + "\n...[kısaltıldı]"
            return data
    return {"hata": f"Karar bulunamadı: {karar_id}"}


@mcp.tool()
def arsiv_istatistikleri() -> Dict[str, Any]:
    """Yerel çekirdek arşivdeki güncel karar sayısını, daire/yıl/emsal dağılımını döndürür."""
    catalog_path = _get_data_dir() / "exports" / "catalog.json"
    if catalog_path.exists():
        return json.loads(catalog_path.read_text(encoding="utf-8"))
    repo = DecisionRepository(_get_data_dir())
    records = repo.load_all()
    return {"toplam_karar": len(records)}


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
