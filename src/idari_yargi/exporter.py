"""JSONL, CSV, RAG parçaları (chunks), emsal indeksi ve katalog dışa aktarıcısı."""

from __future__ import annotations

import csv
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Tuple

from .models import DecisionRecord, RagChunk
from .storage import DecisionRepository


def _split_text_with_overlap(
    text: str,
    chunk_size: int = 1200,
    chunk_overlap: int = 180,
) -> List[str]:
    """Paragraf ve cümle sınırlarını mümkün olduğunca koruyarak örtüşmeli parçalama yapar."""
    cleaned = text.strip()
    if not cleaned:
        return []
    if len(cleaned) <= chunk_size:
        return [cleaned]

    chunks: List[str] = []
    start = 0
    length = len(cleaned)

    while start < length:
        end = min(start + chunk_size, length)
        if end < length:
            # Önce paragraf, sonra satır, sonra cümle sonu ara
            break_pos = cleaned.rfind("\n\n", start + chunk_size // 2, end)
            if break_pos == -1:
                break_pos = cleaned.rfind(". ", start + chunk_size // 2, end)
                if break_pos != -1:
                    break_pos += 1
            if break_pos == -1:
                break_pos = cleaned.rfind(" ", start + chunk_size // 2, end)
            if break_pos > start:
                end = break_pos

        piece = cleaned[start:end].strip()
        if piece:
            chunks.append(piece)

        if end >= length:
            break
        start = max(end - chunk_overlap, start + 1)

    return chunks


def build_rag_chunks(
    records: List[DecisionRecord],
    *,
    chunk_size: int = 1200,
    chunk_overlap: int = 180,
) -> List[RagChunk]:
    """Kararları hukuki bölümlerine göre RAG dostu parçalara böler."""
    all_chunks: List[RagChunk] = []

    for rec in records:
        section_pieces: List[Tuple[str, str]] = []
        sections = rec.bolumler or {"tam_metin": rec.metin}
        for sec_name, sec_text in sections.items():
            for piece in _split_text_with_overlap(
                sec_text, chunk_size=chunk_size, chunk_overlap=chunk_overlap
            ):
                section_pieces.append((sec_name, piece))

        if not section_pieces:
            section_pieces = [("tam_metin", rec.metin)]

        total = len(section_pieces)
        header_prefix = (
            f"[{rec.mahkeme} - {rec.daire} | E. {rec.esas_no or '-'} K. {rec.karar_no or '-'} | "
            f"Tarih: {rec.karar_tarihi_tr or rec.karar_tarihi or '-'}]"
        )

        for idx, (sec_name, piece) in enumerate(section_pieces):
            enriched_text = f"{header_prefix}\nBölüm: {sec_name}\n\n{piece}"
            all_chunks.append(
                RagChunk(
                    chunk_id=f"{rec.karar_id}::chunk-{idx:03d}",
                    karar_id=rec.karar_id,
                    chunk_index=idx,
                    total_chunks=total,
                    bolum=sec_name,
                    metin=enriched_text,
                    karakter_sayisi=len(enriched_text),
                    mahkeme=rec.mahkeme,
                    daire=rec.daire,
                    daire_kodu=rec.daire_kodu,
                    yil=rec.yil,
                    karar_tarihi=rec.karar_tarihi,
                    esas_no=rec.esas_no,
                    karar_no=rec.karar_no,
                    sonuc=rec.sonuc,
                    konular=rec.konular,
                    anahtar_kelimeler=rec.anahtar_kelimeler,
                    emsal_mi=rec.emsal.emsal_mi,
                    emsal_seviyesi=rec.emsal.emsal_seviyesi,
                    kaynak_url=rec.kaynak_url,
                )
            )

    return all_chunks


def _write_jsonl_github_safe(
    exports_dir: Path,
    base_name: str,
    lines: List[str],
    max_bytes: int = 35 * 1024 * 1024,
) -> List[Path]:
    """
    JSONL çıktılarını GitHub'ın 50 MB uyarı / 100 MB ret sınırının altında tutar.
    Toplam boyut max_bytes altındaysa tek `<base_name>.jsonl`, üzerindeyse
    `<base_name>_part_001.jsonl`, `<base_name>_part_002.jsonl` şeklinde böler.
    """
    single_path = exports_dir / f"{base_name}.jsonl"
    for old_shard in exports_dir.glob(f"{base_name}_part_*.jsonl"):
        old_shard.unlink(missing_ok=True)

    encoded_lines = [(ln + "\n").encode("utf-8") for ln in lines]
    total_size = sum(len(b) for b in encoded_lines)

    if total_size <= max_bytes:
        with single_path.open("wb") as f:
            for b in encoded_lines:
                f.write(b)
        return [single_path]

    # Tekil dosya limiti aşıyorsa temizle ve parçalara böl
    single_path.unlink(missing_ok=True)
    written: List[Path] = []
    part_idx = 1
    current_bytes = 0
    current_buf: List[bytes] = []

    for b in encoded_lines:
        if current_buf and (current_bytes + len(b) > max_bytes):
            part_path = exports_dir / f"{base_name}_part_{part_idx:03d}.jsonl"
            with part_path.open("wb") as f:
                for item in current_buf:
                    f.write(item)
            written.append(part_path)
            part_idx += 1
            current_buf = []
            current_bytes = 0
        current_buf.append(b)
        current_bytes += len(b)

    if current_buf:
        part_path = exports_dir / f"{base_name}_part_{part_idx:03d}.jsonl"
        with part_path.open("wb") as f:
            for item in current_buf:
                f.write(item)
        written.append(part_path)

    return written


def export_all_datasets(
    repo: DecisionRepository,
    *,
    chunk_size: int = 1200,
    chunk_overlap: int = 180,
    max_jsonl_bytes: int = 35 * 1024 * 1024,
) -> Dict[str, Path | int | List[Path]]:
    """
    Tüm kararları derleyip exports/ altına standart çıktıları üretir:
    - kararlar.jsonl (veya >35 MB ise kararlar_part_001.jsonl...)
    - kararlar.csv (UTF-8 BOM, Excel uyumlu)
    - rag_chunks.jsonl (veya >35 MB ise rag_chunks_part_001.jsonl...)
    - emsal_kararlar.json
    - catalog.json
    """
    records = repo.load_all()
    rel_paths = repo.relative_paths_by_id()
    exports_dir = repo.exports_dir
    exports_dir.mkdir(parents=True, exist_ok=True)

    # 1. kararlar.jsonl (GitHub-safe otomatik parçalama)
    record_lines = [
        json.dumps(rec.model_dump(mode="json"), ensure_ascii=False) for rec in records
    ]
    jsonl_paths = _write_jsonl_github_safe(
        exports_dir, "kararlar", record_lines, max_bytes=max_jsonl_bytes
    )
    jsonl_path = jsonl_paths[0]

    # 2. kararlar.csv (UTF-8-SIG -> Türkçe karakterler Excel'de bozulmaz)
    csv_path = exports_dir / "kararlar.csv"
    fieldnames = [
        "karar_id",
        "kaynak",
        "mahkeme",
        "daire",
        "daire_kodu",
        "yil",
        "karar_tarihi",
        "esas_no",
        "karar_no",
        "karar_turu",
        "sonuc",
        "konular",
        "anahtar_kelimeler",
        "mevzuat_atiflari",
        "emsal_mi",
        "emsal_seviyesi",
        "emsal_skoru",
        "ozet",
        "emsal_vurgulari",
        "kelime_sayisi",
        "kaynak_url",
        "dosya_yolu",
    ]
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for rec in records:
            writer.writerow(
                {
                    "karar_id": rec.karar_id,
                    "kaynak": rec.kaynak,
                    "mahkeme": rec.mahkeme,
                    "daire": rec.daire,
                    "daire_kodu": rec.daire_kodu,
                    "yil": rec.yil or "",
                    "karar_tarihi": rec.karar_tarihi or "",
                    "esas_no": rec.esas_no,
                    "karar_no": rec.karar_no,
                    "karar_turu": rec.karar_turu,
                    "sonuc": rec.sonuc,
                    "konular": "; ".join(rec.konular),
                    "anahtar_kelimeler": "; ".join(rec.anahtar_kelimeler),
                    "mevzuat_atiflari": "; ".join(rec.mevzuat_atiflari),
                    "emsal_mi": rec.emsal.emsal_mi,
                    "emsal_seviyesi": rec.emsal.emsal_seviyesi,
                    "emsal_skoru": rec.emsal.emsal_skoru,
                    "ozet": rec.ozet,
                    "emsal_vurgulari": " | ".join(rec.emsal.emsal_vurgulari),
                    "kelime_sayisi": rec.kelime_sayisi,
                    "kaynak_url": rec.kaynak_url or "",
                    "dosya_yolu": rel_paths.get(rec.karar_id, ""),
                }
            )

    # 3. rag_chunks.jsonl (GitHub-safe otomatik parçalama)
    chunks = build_rag_chunks(records, chunk_size=chunk_size, chunk_overlap=chunk_overlap)
    chunk_lines = [json.dumps(ch.model_dump(mode="json"), ensure_ascii=False) for ch in chunks]
    chunks_paths = _write_jsonl_github_safe(
        exports_dir, "rag_chunks", chunk_lines, max_bytes=max_jsonl_bytes
    )
    chunks_path = chunks_paths[0]

    # 4. emsal_kararlar.json
    precedents = [r for r in records if r.emsal.emsal_mi]
    precedents.sort(key=lambda r: (-r.emsal.emsal_skoru, r.karar_tarihi or ""), reverse=False)
    emsal_payload = [
        {
            "karar_id": r.karar_id,
            "mahkeme": r.mahkeme,
            "daire": r.daire,
            "daire_kodu": r.daire_kodu,
            "yil": r.yil,
            "karar_tarihi": r.karar_tarihi,
            "esas_no": r.esas_no,
            "karar_no": r.karar_no,
            "sonuc": r.sonuc,
            "konular": r.konular,
            "anahtar_kelimeler": r.anahtar_kelimeler,
            "mevzuat_atiflari": r.mevzuat_atiflari,
            "ozet": r.ozet,
            "emsal": r.emsal.model_dump(mode="json"),
            "kaynak_url": r.kaynak_url,
            "dosya_yolu": rel_paths.get(r.karar_id, ""),
        }
        for r in precedents
    ]
    emsal_path = exports_dir / "emsal_kararlar.json"
    emsal_path.write_text(
        json.dumps(emsal_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    # 5. catalog.json
    by_court = Counter(r.mahkeme for r in records)
    by_chamber = Counter(f"{r.mahkeme} / {r.daire}" for r in records)
    by_year = Counter(str(r.yil or "Bilinmeyen") for r in records)
    by_topic = Counter(t for r in records for t in r.konular)
    by_outcome = Counter(r.sonuc for r in records)
    by_precedent = Counter(r.emsal.emsal_seviyesi for r in records)

    catalog = {
        "guncelleme_tarihi": datetime.now(timezone.utc).isoformat(),
        "toplam_karar": len(records),
        "toplam_rag_chunk": len(chunks),
        "toplam_emsal_karar": len(precedents),
        "toplam_kelime": sum(r.kelime_sayisi for r in records),
        "export_dosyalari": {
            "kararlar_jsonl": [p.name for p in jsonl_paths],
            "rag_chunks_jsonl": [p.name for p in chunks_paths],
            "kararlar_csv": csv_path.name,
            "emsal_kararlar_json": emsal_path.name,
        },
        "mahkeme_dagilimi": dict(by_court.most_common()),
        "daire_dagilimi": dict(by_chamber.most_common()),
        "yil_dagilimi": dict(sorted(by_year.items(), reverse=True)),
        "konu_dagilimi": dict(by_topic.most_common()),
        "sonuc_dagilimi": dict(by_outcome.most_common()),
        "emsal_seviyesi_dagilimi": dict(by_precedent.most_common()),
    }
    catalog_path = exports_dir / "catalog.json"
    catalog_path.write_text(
        json.dumps(catalog, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    return {
        "karar_sayisi": len(records),
        "chunk_sayisi": len(chunks),
        "emsal_sayisi": len(precedents),
        "jsonl": jsonl_path,
        "csv": csv_path,
        "rag_chunks": chunks_path,
        "emsal_json": emsal_path,
        "catalog": catalog_path,
    }
