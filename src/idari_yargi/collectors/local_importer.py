"""Yerel klasördeki PDF, HTML, TXT veya JSON karar dosyalarını içe aktarıcı."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Iterator, Optional

from ..models import RawDecisionPayload
from ..text_utils import clean_html_to_text, extract_pdf_to_text, normalize_whitespace


def import_local_decisions(
    input_path: Path,
    *,
    default_court: str = "İdare Mahkemesi",
    default_chamber: str = "",
    topic_hint: Optional[str] = None,
) -> Iterator[RawDecisionPayload]:
    """
    Yerel dosya veya klasörden Bölge İdare, İdare, Vergi veya Danıştay kararlarını okur.
    Desteklenen biçimler: .txt, .html, .htm, .pdf, .json
    """
    files = [input_path] if input_path.is_file() else sorted(input_path.rglob("*"))
    supported = {".txt", ".html", ".htm", ".pdf", ".json"}

    for file_path in files:
        if not file_path.is_file() or file_path.suffix.lower() not in supported:
            continue

        ext = file_path.suffix.lower()
        file_hash = hashlib.sha1(str(file_path).encode("utf-8")).hexdigest()[:12]

        if ext == ".json":
            raw = json.loads(file_path.read_text(encoding="utf-8"))
            items = raw if isinstance(raw, list) else [raw]
            for idx, item in enumerate(items):
                metin = normalize_whitespace(str(item.get("metin") or item.get("text") or ""))
                if not metin:
                    continue
                yield RawDecisionPayload(
                    kaynak="yerel",
                    kaynak_belge_id=str(
                        item.get("kaynak_belge_id") or item.get("id") or f"{file_hash}-{idx}"
                    ),
                    kaynak_url=item.get("kaynak_url") or item.get("url"),
                    mahkeme=str(item.get("mahkeme") or default_court),
                    daire=str(item.get("daire") or default_chamber),
                    esas_no=str(item.get("esas_no") or ""),
                    karar_no=str(item.get("karar_no") or ""),
                    karar_tarihi_raw=str(item.get("karar_tarihi") or ""),
                    karar_turu=str(item.get("karar_turu") or ""),
                    metin=metin,
                    topic_hint=item.get("topic_hint") or topic_hint,
                )
            continue

        if ext == ".pdf":
            text = extract_pdf_to_text(file_path.read_bytes())
        elif ext in {".html", ".htm"}:
            text = clean_html_to_text(file_path.read_text(encoding="utf-8", errors="replace"))
        else:
            text = normalize_whitespace(file_path.read_text(encoding="utf-8", errors="replace"))

        if not text:
            continue

        yield RawDecisionPayload(
            kaynak="yerel",
            kaynak_belge_id=f"{file_path.stem}-{file_hash}",
            kaynak_url=None,
            mahkeme=default_court,
            daire=default_chamber,
            metin=text,
            topic_hint=topic_hint,
        )
