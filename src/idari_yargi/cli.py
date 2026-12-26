"""Danıştay ve İdari Yargı Kararları komut satırı arayüzü (CLI)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Optional

import typer
import yaml
from rich.console import Console
from rich.table import Table

from .chambers import DANISTAY_CHAMBERS
from .collectors import (
    TAX_AND_IBK_CHAMBERS,
    BedestenDanistayCollector,
    CaptchaRequiredError,
    DanistayPortalCollector,
    DanistayYayinlariCollector,
    RateLimitError,
    UyusmazlikCollector,
    import_local_decisions,
)
from .enrichment import enrich_decision
from .evaluator import evaluate_legal_issue
from .exporter import export_all_datasets
from .storage import DecisionRepository
from .timed_crawler import run_timed_tax_crawl

app = typer.Typer(
    name="idari-yargi",
    help="Danıştay ve İdari Yargı kararlarını toplayıp AI/RAG ve veri analizi setlerine dönüştürür.",
    no_args_is_help=True,
)
console = Console()


async def _run_collect(
    *,
    source: str,
    query: str,
    chamber: Optional[str],
    start_date: Optional[str],
    end_date: Optional[str],
    limit: int,
    topic_hint: Optional[str],
    delay: float,
    data_dir: Path,
) -> int:
    repo = DecisionRepository(data_dir)
    skip_ids = repo.existing_source_ids(source)
    saved = 0

    try:
        if source == "bedesten":
            async with BedestenDanistayCollector(request_delay_s=delay) as collector:
                async for raw in collector.collect(
                    phrase=query,
                    chamber=chamber,
                    start_date=start_date,
                    end_date=end_date,
                    limit=limit,
                    skip_ids=skip_ids,
                    topic_hint=topic_hint,
                ):
                    record = enrich_decision(raw)
                    out_path = repo.save(record)
                    saved += 1
                    console.print(
                        f"[green]✓[/green] {record.mahkeme} / {record.daire} "
                        f"({record.yil or '-'}) E.{record.esas_no or '-'} K.{record.karar_no or '-'} "
                        f"[cyan]{', '.join(record.konular)}[/cyan] -> {out_path}"
                    )
        elif source == "danistay":
            async with DanistayPortalCollector(request_delay_s=delay) as collector:
                async for raw in collector.collect(
                    phrase=query,
                    chamber=chamber,
                    start_date=start_date,
                    end_date=end_date,
                    limit=limit,
                    skip_ids=skip_ids,
                    topic_hint=topic_hint,
                ):
                    record = enrich_decision(raw)
                    out_path = repo.save(record)
                    saved += 1
                    console.print(
                        f"[green]✓[/green] {record.mahkeme} / {record.daire} "
                        f"E.{record.esas_no or '-'} K.{record.karar_no or '-'} -> {out_path}"
                    )
        elif source == "uyusmazlik":
            async with UyusmazlikCollector(request_delay_s=delay) as collector:
                async for raw in collector.collect(
                    phrase=query,
                    limit=limit,
                    skip_ids=skip_ids,
                    topic_hint=topic_hint or "gorev-uyusmazligi",
                ):
                    record = enrich_decision(raw)
                    out_path = repo.save(record)
                    saved += 1
                    console.print(
                        f"[green]✓[/green] {record.mahkeme} "
                        f"E.{record.esas_no or '-'} K.{record.karar_no or '-'} -> {out_path}"
                    )
        else:
            raise typer.BadParameter("Kaynak 'bedesten', 'danistay' veya 'uyusmazlik' olmalıdır.")
    except CaptchaRequiredError as exc:
        console.print(f"[bold red]CAPTCHA Uyarısı:[/bold red] {exc}")
    except RateLimitError as exc:
        console.print(f"[bold yellow]Hız Sınırı (429):[/bold yellow] {exc}")

    return saved


@app.command("collect")
def collect_cmd(
    query: str = typer.Option(..., "--query", "-q", help='Arama ifadesi (örn. \'"imar planı" iptal\')'),
    source: str = typer.Option(
        "bedesten", "--source", "-s", help="Kaynak: bedesten | danistay | uyusmazlik"
    ),
    chamber: Optional[str] = typer.Option(
        None, "--chamber", "-c", help="Daire kodu (örn. D6, D12, IDDK, VDDK, IBK)"
    ),
    start_date: Optional[str] = typer.Option(
        None, "--start-date", help="Başlangıç tarihi (Bedesten: YYYY-MM-DD, Danıştay: DD.MM.YYYY)"
    ),
    end_date: Optional[str] = typer.Option(
        None, "--end-date", help="Bitiş tarihi (Bedesten: YYYY-MM-DD, Danıştay: DD.MM.YYYY)"
    ),
    limit: int = typer.Option(10, "--limit", "-n", min=1, max=200, help="Çekilecek azami karar sayısı"),
    topic_hint: Optional[str] = typer.Option(
        None, "--topic-hint", help="İsteğe bağlı konu etiketi ipucu (örn. imar-hukuku)"
    ),
    delay: float = typer.Option(3.5, "--delay", help="İstekler arası bekleme süresi (saniye)"),
    data_dir: Path = typer.Option(Path("data"), "--data-dir", help="Veri klasörü"),
    no_export: bool = typer.Option(False, "--no-export", help="Toplama sonrası otomatik export yapma"),
) -> None:
    """Açık resmî kaynaklardan Danıştay veya Uyuşmazlık Mahkemesi kararları toplar."""
    console.print(
        f"[bold blue]Toplama başlıyor:[/bold blue] kaynak={source}, sorgu={query!r}, "
        f"daire={chamber or 'TÜMÜ'}, limit={limit}"
    )
    saved = asyncio.run(
        _run_collect(
            source=source.lower(),
            query=query,
            chamber=chamber,
            start_date=start_date,
            end_date=end_date,
            limit=limit,
            topic_hint=topic_hint,
            delay=delay,
            data_dir=data_dir,
        )
    )
    console.print(f"[bold green]Tamamlandı:[/bold green] {saved} yeni karar kaydedildi.")

    if not no_export and saved > 0:
        summary = export_all_datasets(DecisionRepository(data_dir))
        console.print(
            f"[bold cyan]Veri setleri güncellendi:[/bold cyan] "
            f"{summary['karar_sayisi']} karar, {summary['chunk_sayisi']} RAG parçası, "
            f"{summary['emsal_sayisi']} emsal karar."
        )


@app.command("collect-vergi-sureli")
def collect_vergi_sureli_cmd(
    dakika: float = typer.Option(
        30.0, "--dakika", "-m", min=0.5, max=180.0, help="Toplama süresi (dakika, varsayılan 30)"
    ),
    delay: float = typer.Option(3.8, "--delay", help="İstekler arası bekleme süresi (saniye)"),
    data_dir: Path = typer.Option(Path("data"), "--data-dir", help="Veri klasörü"),
    no_export: bool = typer.Option(False, "--no-export", help="Bitişte otomatik export yapma"),
) -> None:
    """Belirtilen süre boyunca (örn. 30 dk) kaldığı yerden devam ederek Danıştay vergi kararları toplar."""
    console.print(
        f"[bold blue]Süreli Danıştay vergi taraması başlıyor:[/bold blue] "
        f"süre={dakika} dk, aralık={delay} sn"
    )
    res = asyncio.run(
        run_timed_tax_crawl(
            data_dir=data_dir,
            duration_minutes=dakika,
            delay_s=delay,
        )
    )
    console.print(
        f"[bold green]Tamamlandı ({res['durum']}):[/bold green] "
        f"{res['eklenen_karar']} yeni vergi kararı ({res['gecen_saniye']} sn), "
        f"daire dağılımı={res['daire_dagilimi']}"
    )
    if res["uyarilar"]:
        for w in res["uyarilar"][:5]:
            console.print(f"  [yellow]Uyarı:[/yellow] {w}")

    if not no_export and res["eklenen_karar"] > 0:
        summary = export_all_datasets(DecisionRepository(data_dir))
        console.print(
            f"[bold cyan]Veri setleri güncellendi:[/bold cyan] "
            f"{summary['karar_sayisi']} karar, {summary['chunk_sayisi']} RAG parçası."
        )


@app.command("collect-preset")
def collect_preset_cmd(
    preset: str = typer.Option(
        "danistay-emsal-baslangic", "--preset", "-p", help="YAML içindeki şablon adı"
    ),
    config: Path = typer.Option(
        Path("configs/default_queries.yaml"), "--config", help="Sorgu şablonu YAML dosyası"
    ),
    delay: float = typer.Option(3.5, "--delay", help="İstekler arası bekleme süresi (saniye)"),
    data_dir: Path = typer.Option(Path("data"), "--data-dir", help="Veri klasörü"),
) -> None:
    """YAML yapılandırma dosyasındaki birden çok sorguyu sırayla toplar ve dışa aktarır."""
    cfg = yaml.safe_load(config.read_text(encoding="utf-8"))
    presets = cfg.get("presets", {})
    if preset not in presets:
        available = ", ".join(presets.keys())
        raise typer.BadParameter(f"Şablon bulunamadı: {preset}. Mevcut şablonlar: {available}")

    spec = presets[preset]
    source = spec.get("source", "bedesten")
    default_limit = int(spec.get("limit_per_query", 10))
    total_saved = 0

    for item in spec.get("queries", []):
        phrase = item["phrase"]
        chamber = item.get("chamber")
        limit = int(item.get("limit", default_limit))
        topic_hint = item.get("topic_hint")
        console.print(f"\n[bold]Sorgu:[/bold] {phrase} (Daire: {chamber or 'TÜMÜ'})")
        total_saved += asyncio.run(
            _run_collect(
                source=source,
                query=phrase,
                chamber=chamber,
                start_date=item.get("start_date"),
                end_date=item.get("end_date"),
                limit=limit,
                topic_hint=topic_hint,
                delay=delay,
                data_dir=data_dir,
            )
        )

    summary = export_all_datasets(DecisionRepository(data_dir))
    console.print(
        f"\n[bold green]Şablon tamamlandı:[/bold green] {total_saved} yeni karar eklendi. "
        f"Toplam veri seti: {summary['karar_sayisi']} karar / {summary['chunk_sayisi']} RAG parçası."
    )


@app.command("collect-yayinlar")
def collect_yayinlar_cmd(
    vddk_bulten: int = typer.Option(
        20, "--vddk-bulten", min=0, max=60, help="İndirilecek VDDK Kararlar Bülteni sayısı"
    ),
    kararlar_dergisi: int = typer.Option(
        4, "--kararlar-dergisi", min=0, max=25, help="İndirilecek Danıştay Kararlar Dergisi sayısı"
    ),
    guncel_kararlar: int = typer.Option(
        30, "--guncel-kararlar", min=0, max=250, help="İndirilecek Güncel Kararlar azami sayısı"
    ),
    ibk_bulten: int = typer.Option(
        120, "--ibk-bulten", min=0, max=200, help="İBK Karar Bülteninden (1965-2024) indirilecek azami karar sayısı"
    ),
    sadece_vergi_ve_ibk: bool = typer.Option(
        True,
        "--sadece-vergi-ve-ibk/--tum-daireler",
        help="Dergi ve güncel kararlarda yalnızca Vergi Daireleri (VDDK, D3, D4, D7, D9) ve İBK kararlarını al",
    ),
    delay: float = typer.Option(1.0, "--delay", help="İstekler arası bekleme süresi (saniye)"),
    data_dir: Path = typer.Option(Path("data"), "--data-dir", help="Veri klasörü"),
) -> None:
    """Danıştay Yayınları (VDDK Bültenleri, Kararlar Dergisi, Güncel Kararlar) üzerinden karar toplar."""

    async def _run() -> int:
        repo = DecisionRepository(data_dir)
        skip_ids = repo.existing_source_ids("danistay-yayin")
        saved = 0

        async with DanistayYayinlariCollector(request_delay_s=delay) as collector:
            if vddk_bulten > 0:
                console.print(
                    f"[bold blue]1/3 VDDK Kararlar Bültenleri[/bold blue] (son {vddk_bulten} sayı)..."
                )
                b_cnt = 0
                async for raw in collector.collect_vddk_bulletins(
                    max_issues=vddk_bulten, skip_ids=skip_ids
                ):
                    rec = enrich_decision(raw)
                    repo.save(rec)
                    skip_ids.add(raw.kaynak_belge_id)
                    saved += 1
                    b_cnt += 1
                console.print(f"  [green]✓[/green] VDDK Bültenlerinden {b_cnt} karar eklendi.")

            if guncel_kararlar > 0:
                console.print(
                    f"[bold blue]2/3 Danıştay Güncel Kararlar[/bold blue] (limit={guncel_kararlar})..."
                )
                g_cnt = 0
                async for raw in collector.collect_guncel_kararlar(
                    only_tax_or_ibk=sadece_vergi_ve_ibk,
                    limit=guncel_kararlar,
                    skip_ids=skip_ids,
                ):
                    rec = enrich_decision(raw)
                    repo.save(rec)
                    skip_ids.add(raw.kaynak_belge_id)
                    saved += 1
                    g_cnt += 1
                console.print(f"  [green]✓[/green] Güncel Kararlardan {g_cnt} karar eklendi.")

            if kararlar_dergisi > 0:
                console.print(
                    f"[bold blue]3/3 Danıştay Kararlar Dergisi[/bold blue] (son {kararlar_dergisi} sayı)..."
                )
                d_cnt = 0
                allowed = TAX_AND_IBK_CHAMBERS if sadece_vergi_ve_ibk else None
                async for raw in collector.collect_kararlar_dergisi(
                    max_issues=kararlar_dergisi,
                    allowed_chambers=allowed,
                    skip_ids=skip_ids,
                ):
                    rec = enrich_decision(raw)
                    repo.save(rec)
                    skip_ids.add(raw.kaynak_belge_id)
                    saved += 1
                    d_cnt += 1
                console.print(f"  [green]✓[/green] Kararlar Dergisinden {d_cnt} karar eklendi.")

            if ibk_bulten > 0:
                console.print(
                    f"[bold blue]4/4 Danıştay İBK Karar Bülteni (1965-2024)[/bold blue] (limit={ibk_bulten})..."
                )
                i_cnt = 0
                async for raw in collector.collect_ibk_bulteni(
                    limit=ibk_bulten, skip_ids=skip_ids
                ):
                    rec = enrich_decision(raw)
                    repo.save(rec)
                    skip_ids.add(raw.kaynak_belge_id)
                    saved += 1
                    i_cnt += 1
                console.print(f"  [green]✓[/green] İBK Bülteninden {i_cnt} bağlayıcı karar eklendi.")

        return saved

    saved = asyncio.run(_run())
    summary = export_all_datasets(DecisionRepository(data_dir))
    console.print(
        f"[bold green]Danıştay Yayınları tamamlandı:[/bold green] {saved} yeni karar eklendi. "
        f"Toplam: {summary['karar_sayisi']} karar, {summary['chunk_sayisi']} RAG parçası, "
        f"{summary['emsal_sayisi']} emsal."
    )


@app.command("import-local")
def import_local_cmd(
    path: Path = typer.Argument(..., exists=True, help="PDF, HTML, TXT veya JSON dosya/klasörü"),
    court: str = typer.Option(
        "İdare Mahkemesi",
        "--court",
        help="Varsayılan mahkeme (örn. 'Bölge İdare Mahkemesi', 'İdare Mahkemesi', 'Vergi Mahkemesi')",
    ),
    chamber: str = typer.Option("", "--chamber", help="Varsayılan daire adı"),
    topic_hint: Optional[str] = typer.Option(None, "--topic-hint", help="Konu etiketi ipucu"),
    data_dir: Path = typer.Option(Path("data"), "--data-dir", help="Veri klasörü"),
) -> None:
    """Yerel dosyalardaki idari yargı kararlarını standart veri setine aktarır."""
    repo = DecisionRepository(data_dir)
    count = 0
    for raw in import_local_decisions(
        path, default_court=court, default_chamber=chamber, topic_hint=topic_hint
    ):
        rec = enrich_decision(raw)
        repo.save(rec)
        count += 1
    summary = export_all_datasets(repo)
    console.print(
        f"[green]✓[/green] {count} yerel karar içe aktarıldı. "
        f"Toplam: {summary['karar_sayisi']} karar."
    )


@app.command("refresh")
def refresh_cmd(
    data_dir: Path = typer.Option(Path("data"), "--data-dir", help="Veri klasörü"),
) -> None:
    """Kayıtlı kararları internetten tekrar indirmeden yeniden zenginleştirir ve export eder."""
    from .models import RawDecisionPayload

    repo = DecisionRepository(data_dir)
    records = repo.load_all()
    for rec in records:
        raw = RawDecisionPayload(
            kaynak=rec.kaynak,
            kaynak_belge_id=rec.kaynak_belge_id,
            kaynak_url=rec.kaynak_url,
            mahkeme=rec.mahkeme,
            daire=rec.daire,
            esas_no=rec.esas_no,
            karar_no=rec.karar_no,
            karar_tarihi_raw=rec.karar_tarihi_tr or rec.karar_tarihi or "",
            karar_turu="",
            metin=rec.metin,
            arama_sorgusu=rec.arama_sorgusu,
        )
        updated = enrich_decision(raw)
        repo.save(updated)

    res = export_all_datasets(repo)
    console.print(
        f"[bold green]Yeniden zenginleştirme tamamlandı:[/bold green] "
        f"{res['karar_sayisi']} karar, {res['chunk_sayisi']} RAG parçası, {res['emsal_sayisi']} emsal."
    )


@app.command("export")
def export_cmd(
    data_dir: Path = typer.Option(Path("data"), "--data-dir", help="Veri klasörü"),
    chunk_size: int = typer.Option(1200, "--chunk-size", help="RAG parça karakter hedefi"),
    chunk_overlap: int = typer.Option(180, "--chunk-overlap", help="RAG parça örtüşme karakteri"),
) -> None:
    """data/kararlar/ altındaki tüm kararları JSONL, CSV, RAG chunks ve emsal indeksine derler."""
    repo = DecisionRepository(data_dir)
    res = export_all_datasets(repo, chunk_size=chunk_size, chunk_overlap=chunk_overlap)
    console.print(f"[bold green]Dışa aktarım tamamlandı:[/bold green]")
    console.print(f"  • Toplam karar: {res['karar_sayisi']}")
    console.print(f"  • RAG parçası : {res['chunk_sayisi']}")
    console.print(f"  • Emsal karar : {res['emsal_sayisi']}")
    console.print(f"  • JSONL       : {res['jsonl']}")
    console.print(f"  • CSV         : {res['csv']}")
    console.print(f"  • RAG Chunks  : {res['rag_chunks']}")
    console.print(f"  • Emsal JSON  : {res['emsal_json']}")
    console.print(f"  • Katalog     : {res['catalog']}")


@app.command("stats")
def stats_cmd(
    data_dir: Path = typer.Option(Path("data"), "--data-dir", help="Veri klasörü"),
) -> None:
    """Mevcut karar veri setinin daire, yıl, konu ve emsal istatistiklerini gösterir."""
    repo = DecisionRepository(data_dir)
    records = repo.load_all()
    if not records:
        console.print("[yellow]Henüz kayıtlı karar bulunamadı.[/yellow]")
        raise typer.Exit(code=0)

    table = Table(title=f"İdari Yargı Veri Seti Özeti ({len(records)} Karar)")
    table.add_column("Mahkeme / Daire", style="cyan")
    table.add_column("Yıl", style="magenta")
    table.add_column("Esas / Karar", style="white")
    table.add_column("Konular", style="green")
    table.add_column("Emsal", style="yellow")

    for rec in records[:25]:
        table.add_row(
            f"{rec.mahkeme} / {rec.daire}",
            str(rec.yil or "-"),
            f"E.{rec.esas_no or '-'} K.{rec.karar_no or '-'}",
            ", ".join(rec.konular[:3]),
            f"{rec.emsal.emsal_seviyesi} ({rec.emsal.emsal_skoru})",
        )
    console.print(table)


@app.command("degerlendir")
def degerlendir_cmd(
    konu: str = typer.Argument(..., help="Değerlendirilecek hukuki olay veya soru"),
    daire: Optional[str] = typer.Option(
        None, "--daire", "-c", help="İsteğe bağlı daire kodu (örn. VDDK, D3, D4, D7, D9, IBK)"
    ),
    canli_danistay: bool = typer.Option(
        True, "--canli/--sadece-yerel", help="Canlı mevzuat.adalet.gov.tr Danıştay sorgusu yap"
    ),
    canli_emsal: bool = typer.Option(
        False, "--canli-emsal", help="Canlı emsal.uyap.gov.tr sorgusu da ekle"
    ),
    yerel_limit: int = typer.Option(6, "--yerel-limit", min=1, max=20),
    canli_limit: int = typer.Option(4, "--canli-limit", min=1, max=10),
    out: Optional[Path] = typer.Option(
        None, "--out", "-o", help="Markdown değerlendirme raporunu dosyaya kaydet"
    ),
    data_dir: Path = typer.Option(Path("data"), "--data-dir", help="Veri klasörü"),
) -> None:
    """Hibrit hukuki değerlendirme: yerel çekirdek (İBK/VDDK/Dergi) + canlı resmî portallar."""
    report = asyncio.run(
        evaluate_legal_issue(
            konu,
            data_dir=data_dir,
            chambers=[daire] if daire else None,
            local_limit=yerel_limit,
            include_live_danistay=canli_danistay,
            include_live_emsal=canli_emsal,
            live_limit=canli_limit,
        )
    )
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(report.markdown_rapor, encoding="utf-8")
        console.print(f"[green]✓[/green] Değerlendirme raporu kaydedildi: {out}")
    else:
        console.print(report.markdown_rapor)


@app.command("chambers")
def chambers_cmd() -> None:
    """Desteklenen Danıştay daire ve kurul kodlarını listeler."""
    table = Table(title="Danıştay Daire / Kurul Kodları")
    table.add_column("Kod", style="bold cyan")
    table.add_column("Tam Adı", style="white")
    for code, name in DANISTAY_CHAMBERS.items():
        if code == "ALL":
            continue
        table.add_row(code, name)
    console.print(table)


if __name__ == "__main__":
    app()
