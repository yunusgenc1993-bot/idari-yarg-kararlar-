"""Zenginleştirme, klasör depolama ve dışa aktarım boru hattı birim testleri."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from idari_yargi.chambers import normalize_court_and_chamber, resolve_chamber_api_name, slugify_tr
from idari_yargi.collectors.danistay_yayinlari import (
    TAX_AND_IBK_CHAMBERS,
    parse_kararlar_dergisi_decisions,
    parse_vddk_bulletin_decisions,
)
from idari_yargi.collectors.local_importer import import_local_decisions
from idari_yargi.enrichment import enrich_decision
from idari_yargi.exporter import export_all_datasets
from idari_yargi.models import RawDecisionPayload
from idari_yargi.storage import DecisionRepository

SAMPLE_IDDK_TEXT = """
T.C.
DANIŞTAY
İDARE DAVA DAİRELERİ KURULU
Esas No: 2024/1120
Karar No: 2025/412
Karar Tarihi: 18.02.2025

İSTEMİN KONUSU
Ankara ili Çankaya ilçesi 1/1000 ölçekli uygulama imar planı değişikliğinin iptali istemiyle açılan davada,
bölge idare mahkemesi ısrar kararının temyizen incelenerek bozulması istenilmektedir.

YARGILAMA SÜRECİ
İlk derece mahkemesi 3194 sayılı İmar Kanunu'nun 8. maddesi uyarınca kamu yararı bulunmadığı gerekçesiyle
dava konusu işlemin iptaline karar vermiştir.

HUKUKİ DEĞERLENDİRME
2577 sayılı İdari Yargılama Usulü Kanunu'nun 2. maddesi ve Anayasa'nın 125. maddesi uyarınca idarenin her türlü
eylem ve işlemlerine karşı yargı yolu açıktır. Yerleşik içtihat gereği, imar planı değişikliklerinin şehircilik
ilkeleri, planlama esasları ve kamu yararı ölçütlerine uygun olması zorunludur. Hukuki güvenlik ilkesi ve
ölçülülük ilkesi gözetilmeksizin tesis edilen imar planı değişikliği hukuka aykırıdır.

KARAR SONUCU
Açıklanan nedenlerle, davalı idarenin temyiz isteminin reddine, ısrar kararının ONANMASINA oybirliği ile karar verildi.
""".strip()


def test_chamber_normalization_and_slugs() -> None:
    assert resolve_chamber_api_name("D6") == "6. Daire"
    assert resolve_chamber_api_name("IDDK") == "İdare Dava Daireleri Kurulu"
    assert slugify_tr("İdare Dava Daireleri Kurulu") == "idare-dava-daireleri-kurulu"

    mahkeme, m_slug, daire, code, d_slug = normalize_court_and_chamber(
        "Danıştay", "İdare Dava Daireleri Kurulu"
    )
    assert (mahkeme, m_slug, daire, code, d_slug) == (
        "Danıştay",
        "danistay",
        "İdare Dava Daireleri Kurulu",
        "IDDK",
        "iddk",
    )

    m2, m2_slug, d2, c2, d2_slug = normalize_court_and_chamber("Danıştay", "6. Daire")
    assert (m2, m2_slug, d2, c2, d2_slug) == ("Danıştay", "danistay", "6. Daire", "D6", "6-daire")


def test_enrichment_pipeline_extracts_metadata_topics_summary_and_precedent() -> None:
    raw = RawDecisionPayload(
        kaynak="bedesten",
        kaynak_belge_id="99887766",
        kaynak_url="https://mevzuat.adalet.gov.tr/ictihat/99887766",
        mahkeme="Danıştay",
        daire="İdare Dava Daireleri Kurulu",
        metin=SAMPLE_IDDK_TEXT,
        arama_sorgusu='"imar planı" iptal',
    )

    rec = enrich_decision(raw)
    assert rec.daire_kodu == "IDDK"
    assert rec.daire_slug == "iddk"
    assert rec.esas_no == "2024/1120"
    assert rec.karar_no == "2025/412"
    assert rec.karar_tarihi == "2025-02-18"
    assert rec.yil == 2025
    assert rec.sonuc == "Onama"
    assert "imar-hukuku" in rec.konular
    assert any("3194 sayılı" in c for c in rec.mevzuat_atiflari)
    assert any("2577 sayılı" in c for c in rec.mevzuat_atiflari)
    assert any("Anayasa m. 125" in c for c in rec.mevzuat_atiflari)
    assert rec.emsal.emsal_mi is True
    assert rec.emsal.emsal_seviyesi in {"yuksek", "baglayici"}
    assert rec.emsal.emsal_skoru >= 82
    assert len(rec.emsal.emsal_vurgulari) >= 1
    assert "Konu:" in rec.ozet


def test_storage_and_export_all_formats(tmp_path: Path) -> None:
    repo = DecisionRepository(tmp_path / "data")
    raw = RawDecisionPayload(
        kaynak="bedesten",
        kaynak_belge_id="doc-001",
        kaynak_url="https://mevzuat.adalet.gov.tr/ictihat/doc-001",
        mahkeme="Danıştay",
        daire="İdare Dava Daireleri Kurulu",
        metin=SAMPLE_IDDK_TEXT,
    )
    rec = enrich_decision(raw)
    saved_path = repo.save(rec)

    assert saved_path.exists()
    assert "danistay" in saved_path.parts
    assert "iddk" in saved_path.parts
    assert "2025" in saved_path.parts
    assert "doc-001" in repo.existing_source_ids("bedesten")

    res = export_all_datasets(repo, chunk_size=400, chunk_overlap=60)
    assert res["karar_sayisi"] == 1
    assert res["chunk_sayisi"] >= 2
    assert res["emsal_sayisi"] == 1

    # JSONL doğrulama
    jsonl_lines = (tmp_path / "data/exports/kararlar.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(jsonl_lines) == 1
    assert json.loads(jsonl_lines[0])["karar_id"] == rec.karar_id

    # CSV doğrulama (UTF-8 BOM)
    with (tmp_path / "data/exports/kararlar.csv").open("r", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 1
    assert rows[0]["daire_kodu"] == "IDDK"
    assert rows[0]["emsal_mi"] == "True"

    # RAG chunks doğrulama
    chunk_lines = (
        (tmp_path / "data/exports/rag_chunks.jsonl").read_text(encoding="utf-8").splitlines()
    )
    first_chunk = json.loads(chunk_lines[0])
    assert first_chunk["karar_id"] == rec.karar_id
    assert first_chunk["emsal_mi"] is True
    assert "imar-hukuku" in first_chunk["konular"]


def test_local_importer_reads_txt(tmp_path: Path) -> None:
    sample_file = tmp_path / "idare_karar.txt"
    sample_file.write_text(SAMPLE_IDDK_TEXT, encoding="utf-8")

    items = list(
        import_local_decisions(
            tmp_path, default_court="İdare Mahkemesi", default_chamber="Ankara 5. İdare Mahkemesi"
        )
    )
    assert len(items) == 1
    assert items[0].kaynak == "yerel"
    assert items[0].mahkeme == "İdare Mahkemesi"


def test_danistay_yayinlari_parsers_and_spelled_chambers() -> None:
    assert normalize_court_and_chamber("Danıştay", "ÜÇÜNCÜ DAİRE")[3] == "D3"
    assert normalize_court_and_chamber("Danıştay", "DOKUZUNCU DAİRE")[3] == "D9"

    bulletin_sample = """
    1- VDDK, E:2026/317, K:2026/438, 29/06/2026
    (2577 sayılı İdari Yargılama Usulü Kanunu, 4760 sayılı ÖTV Kanunu)
    Özet:
    i. Yanlış maddi olayın incelenmesi suretiyle verilen kararda hukuka uygunluk bulunmadığı.

    2- VDDK, E:2026/224, K:2026/557, 29/06/2026
    (Vergi ziyaı cezası, faiz istemi)
    Özet:
    i. Davacının faiz istemi hakkında hüküm kurulmamasının usule aykırı olduğu.
    """
    b_items = parse_vddk_bulletin_decisions(
        bulletin_sample,
        bulletin_title="29/06/2026 VDDK Bülteni",
        bulletin_id="65",
        source_url="https://www.danistay.gov.tr/assets/pdf/yayinlar/kararlarBulteni/test.pdf",
    )
    assert len(b_items) == 2
    assert b_items[0].esas_no == "2026/317"
    assert b_items[0].karar_no == "2026/438"
    assert len(b_items[0].resmi_anahtar_kelimeler) == 2

    journal_sample = """
    T.C.
    D A N I Ş T A Y
    ÜÇÜNCÜ DAİRE
    Esas No : 2024/101
    Karar No : 2025/202

    Anahtar Kelimeler : -Katma Değer Vergisi, -Sahte Fatura, -Vergi Ziyaı

    Özeti : Katma değer vergisi indirimlerinin reddi suretiyle yapılan cezalı tarhiyata ilişkin karar özeti.

    İSTEMİN KONUSU : Davacı şirket adına düzenlenen vergi inceleme raporu uyarınca salınan üç kat vergi ziyaı
    cezalı katma değer vergisinin iptali istemiyle açılan davada 213 sayılı Vergi Usul Kanunu uyarınca
    verilen kararın 15/03/2025 tarihinde oybirliği ile bozulmasına karar verildi.
    """
    j_items = parse_kararlar_dergisi_decisions(
        journal_sample,
        issue_label="T.C. Danıştay Kararlar Dergisi Sayı 19",
        issue_id="19",
        source_url="https://www.danistay.gov.tr/assets/pdf/yayinlar/dergi/test.pdf",
        allowed_chambers=TAX_AND_IBK_CHAMBERS,
    )
    assert len(j_items) == 1
    assert j_items[0].esas_no == "2024/101"
    assert j_items[0].karar_tarihi_raw == "15/03/2025"
    assert "Katma Değer Vergisi" in j_items[0].resmi_anahtar_kelimeler
    rec = enrich_decision(j_items[0])
    assert rec.daire_kodu == "D3"
    assert "vergi-hukuku" in rec.konular


async def test_local_bm25_search_and_hybrid_evaluator(tmp_path: Path) -> None:
    from idari_yargi.evaluator import evaluate_legal_issue
    from idari_yargi.search import LocalDecisionIndex, extract_live_search_phrase

    repo = DecisionRepository(tmp_path / "data")
    ibk_raw = RawDecisionPayload(
        kaynak="danistay-yayin",
        kaynak_belge_id="ibk-001",
        kaynak_url="https://www.danistay.gov.tr/assets/pdf/upload/ibk.pdf",
        mahkeme="Danıştay",
        daire="İçtihatları Birleştirme Kurulu",
        esas_no="2018/2",
        karar_no="2019/1",
        karar_tarihi_raw="20.06.2019",
        metin=(
            "İçtihatları Birleştirme Kurulu kararı: Sahte fatura kullanımı nedeniyle "
            "213 sayılı Vergi Usul Kanunu m. 344 uyarınca kesilen üç kat vergi ziyaı "
            "cezası ve katma değer vergisi indiriminin reddine ilişkin bağlayıcı içtihat."
        ),
    )
    vddk_raw = RawDecisionPayload(
        kaynak="danistay-yayin",
        kaynak_belge_id="vddk-001",
        mahkeme="Danıştay",
        daire="Vergi Dava Daireleri Kurulu",
        esas_no="2025/100",
        karar_no="2026/55",
        karar_tarihi_raw="10.02.2026",
        metin=(
            "Vergi Dava Daireleri Kurulu kararı: 3065 sayılı Katma Değer Vergisi Kanunu "
            "uyarınca sahte fatura nedeniyle indirimin reddi ve vergi ziyaı tarhiyatının bozulmasına."
        ),
    )
    repo.save(enrich_decision(ibk_raw))
    repo.save(enrich_decision(vddk_raw))

    phrase = extract_live_search_phrase("Sahte fatura nedeniyle KDV indiriminin reddi nasıl değerlendirilir?")
    assert "Sahte" in phrase and "fatura" in phrase

    idx = LocalDecisionIndex.from_repository(repo)
    hits = idx.search("sahte fatura katma değer vergisi ziyaı", limit=5)
    assert len(hits) == 2
    assert hits[0].record.daire_kodu == "IBK"

    report = await evaluate_legal_issue(
        "sahte fatura nedeniyle katma değer vergisi indirimi ve vergi ziyaı",
        data_dir=tmp_path / "data",
        include_live_danistay=False,
        include_live_emsal=False,
    )
    assert len(report.baglayici_ibk_kararlari) == 1
    assert len(report.yerel_emsal_kararlar) == 1
    assert "Bağlayıcı İçtihatları Birleştirme Kurulu" in report.markdown_rapor


def test_github_safe_jsonl_sharding_and_crawler_state(tmp_path: Path) -> None:
    from idari_yargi.timed_crawler import load_crawler_state, save_crawler_state

    repo = DecisionRepository(tmp_path / "data")
    for idx in range(3):
        raw = RawDecisionPayload(
            kaynak="bedesten",
            kaynak_belge_id=f"doc-{idx}",
            mahkeme="Danıştay",
            daire="3. Daire",
            esas_no=f"2025/{100 + idx}",
            karar_no=f"2026/{200 + idx}",
            karar_tarihi_raw="10.02.2026",
            metin=SAMPLE_IDDK_TEXT,
        )
        repo.save(enrich_decision(raw))

    # Küçük limit ile otomatik parçalamayı doğrula
    export_all_datasets(repo, max_jsonl_bytes=2500)
    shards = sorted((tmp_path / "data/exports").glob("kararlar_part_*.jsonl"))
    assert len(shards) >= 2
    assert not (tmp_path / "data/exports/kararlar.jsonl").exists()

    catalog = json.loads((tmp_path / "data/exports/catalog.json").read_text(encoding="utf-8"))
    assert len(catalog["export_dosyalari"]["kararlar_jsonl"]) == len(shards)

    # Crawler state kalıcılığını doğrula
    state_file = tmp_path / "data/state/vergi_crawler_state.json"
    st = load_crawler_state(state_file)
    st["stream_index"] = 4
    st["pages"]["D3::vergi"] = 7
    save_crawler_state(state_file, st)
    reloaded = load_crawler_state(state_file)
    assert reloaded["stream_index"] == 4
    assert reloaded["pages"]["D3::vergi"] == 7


async def test_timed_crawler_preserves_cursors_on_bedesten_api_error(
    tmp_path: Path, monkeypatch
) -> None:
    from idari_yargi import timed_crawler

    state_file = tmp_path / "data/state/vergi_crawler_state.json"
    timed_crawler.save_crawler_state(
        state_file,
        {
            "stream_index": 0,
            "pages": {"VDDK::vergi": 21, "D3::vergi": 21},
            "total_collected": 1350,
        },
    )

    class FailingBedestenCollector:
        def __init__(self, request_delay_s: float = 3.8) -> None:
            self.request_delay_s = request_delay_s

        async def __aenter__(self) -> "FailingBedestenCollector":
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def search_page(self, **kwargs: object) -> dict:
            return {
                "data": None,
                "metadata": {
                    "FMTY": "ERROR",
                    "FMTE": "emsal-karar-service null",
                },
            }

    monkeypatch.setattr(timed_crawler, "BedestenDanistayCollector", FailingBedestenCollector)

    result = await timed_crawler.run_timed_tax_crawl(
        data_dir=tmp_path / "data",
        duration_minutes=1.0,
        delay_s=0.0,
    )
    assert result["durum"] == "api_hatasi_durduruldu"
    assert result["eklenen_karar"] == 0
    assert len(result["uyarilar"]) >= 5

    # Kesinti sırasında sayfa imleçleri 1'e sıfırlanmamalı
    st_after = timed_crawler.load_crawler_state(state_file)
    assert st_after["pages"]["VDDK::vergi"] == 21
    assert st_after["pages"]["D3::vergi"] == 21




