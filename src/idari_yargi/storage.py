"""Daire / Mahkeme ve Yıl bazlı klasör depolama yönetimi."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, List, Set

from .chambers import slugify_tr
from .models import DecisionRecord


def _safe_num_part(label: str, value: str) -> str:
    cleaned = re.sub(r"[^0-9A-Za-z]+", "-", value.strip()).strip("-")
    return f"{label}-{cleaned}" if cleaned else ""


class DecisionRepository:
    """Kararları data/kararlar/<mahkeme>/<daire>/<yil>/ altında JSON olarak saklar."""

    def __init__(self, base_dir: Path = Path("data")) -> None:
        self.base_dir = Path(base_dir)
        self.decisions_dir = self.base_dir / "kararlar"
        self.exports_dir = self.base_dir / "exports"
        self.decisions_dir.mkdir(parents=True, exist_ok=True)
        self.exports_dir.mkdir(parents=True, exist_ok=True)

    def decision_path(self, record: DecisionRecord) -> Path:
        year_dir = str(record.yil) if record.yil else "bilinmeyen-yil"
        folder = self.decisions_dir / record.mahkeme_slug / record.daire_slug / year_dir
        folder.mkdir(parents=True, exist_ok=True)

        parts = [
            _safe_num_part("E", record.esas_no),
            _safe_num_part("K", record.karar_no),
            slugify_tr(record.kaynak_belge_id)[:32],
        ]
        stem = "_".join(p for p in parts if p) or slugify_tr(record.karar_id)
        return folder / f"{stem}.json"

    def save(self, record: DecisionRecord) -> Path:
        path = self.decision_path(record)
        path.write_text(
            json.dumps(record.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return path

    def load_all(self) -> List[DecisionRecord]:
        records: List[DecisionRecord] = []
        seen_ids: Set[str] = set()
        if not self.decisions_dir.exists():
            return records

        for path in sorted(self.decisions_dir.rglob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                rec = DecisionRecord(**data)
                if rec.karar_id not in seen_ids:
                    seen_ids.add(rec.karar_id)
                    records.append(rec)
            except Exception:
                continue

        records.sort(
            key=lambda r: (r.karar_tarihi or "0000-00-00", r.karar_id),
            reverse=True,
        )
        return records

    def existing_source_ids(self, source: str) -> Set[str]:
        """Tekrar indirmeyi önlemek için belirtilen kaynaktan mevcut belge ID'lerini döndürür."""
        ids: Set[str] = set()
        for rec in self.load_all():
            if rec.kaynak == source:
                ids.add(rec.kaynak_belge_id)
        return ids

    def relative_paths_by_id(self) -> Dict[str, str]:
        mapping: Dict[str, str] = {}
        for path in self.decisions_dir.rglob("*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                kid = data.get("karar_id")
                if kid:
                    mapping[kid] = path.relative_to(self.base_dir).as_posix()
            except Exception:
                continue
        return mapping
