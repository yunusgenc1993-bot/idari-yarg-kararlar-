"""Süreli (örn. 30 dakika) ve kaldığı yerden devam eden Danıştay vergi kararları toplayıcısı."""

from __future__ import annotations

import asyncio
import json
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

from .collectors import BedestenDanistayCollector, CaptchaRequiredError, RateLimitError
from .enrichment import enrich_decision
from .models import RawDecisionPayload
from .storage import DecisionRepository

# 5 Danıştay vergi dairesi/kurulu arasında dengeli dönen 15 arama akışı
TAX_CRAWL_STREAMS: List[Tuple[str, str]] = [
    ("VDDK", "vergi"),
    ("D3", "vergi"),
    ("D4", "vergi"),
    ("D7", "vergi"),
    ("D9", "vergi"),
    ("VDDK", "katma değer vergisi"),
    ("D3", "katma değer vergisi"),
    ("D4", "gelir vergisi"),
    ("D7", "özel tüketim vergisi"),
    ("D9", "ödeme emri"),
    ("VDDK", "vergi ziyaı"),
    ("D3", "sahte fatura"),
    ("D4", "kurumlar vergisi"),
    ("D7", "gümrük"),
    ("D9", "zamanaşımı"),
]


def _stream_key(chamber: str, phrase: str) -> str:
    return f"{chamber}::{phrase}"


def load_crawler_state(state_path: Path) -> Dict[str, Any]:
    if state_path.exists():
        try:
            data = json.loads(state_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("stream_index", 0)
                data.setdefault("pages", {})
                data.setdefault("total_collected", 0)
                return data
        except Exception:
            pass
    return {"stream_index": 0, "pages": {}, "total_collected": 0, "last_run": None}


def save_crawler_state(state_path: Path, state: Dict[str, Any]) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state["last_run"] = datetime.now(timezone.utc).isoformat()
    state_path.write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


async def run_timed_tax_crawl(
    *,
    data_dir: Path = Path("data"),
    duration_minutes: float = 30.0,
    delay_s: float = 3.8,
    pages_per_stream_turn: int = 2,
) -> Dict[str, Any]:
    """
    Belirtilen süre boyunca (varsayılan 30 dakika) Bedesten API üzerinden
    Danıştay vergi daireleri (VDDK, 3., 4., 7., 9. Daire) kararlarını çeker.

    - Kaldığı sayfa ve daireyi data/state/vergi_crawler_state.json dosyasında saklar.
    - Tüm vergi daireleri arasında sırayla dönerek dengeli veri toplar.
    - Mevcut belge ID'lerini otomatik atlar.
    - HTTP 429'da saygılı bekler, CAPTCHA tespitinde işlemi güvenle sonlandırır.
    """
    repo = DecisionRepository(data_dir)
    state_path = data_dir / "state" / "vergi_crawler_state.json"
    state = load_crawler_state(state_path)
    seen_ids = repo.existing_source_ids("bedesten")

    start_mono = time.monotonic()
    deadline = start_mono + max(0.5, duration_minutes) * 60.0

    added = 0
    by_chamber: Counter[str] = Counter()
    warnings: List[str] = []
    consecutive_429 = 0
    consecutive_api_errors = 0

    async with BedestenDanistayCollector(request_delay_s=delay_s) as collector:
        while time.monotonic() < deadline:
            idx = int(state.get("stream_index", 0)) % len(TAX_CRAWL_STREAMS)
            chamber, phrase = TAX_CRAWL_STREAMS[idx]
            skey = _stream_key(chamber, phrase)
            page = int(state["pages"].get(skey, 1))
            pages_checked_this_turn = 0

            while time.monotonic() < deadline and pages_checked_this_turn < pages_per_stream_turn:
                try:
                    result = await collector.search_page(
                        phrase=phrase,
                        chamber=chamber,
                        page_number=page,
                        page_size=10,
                        sort_direction="desc",
                    )
                    consecutive_429 = 0
                except CaptchaRequiredError as exc:
                    warnings.append(str(exc))
                    save_crawler_state(state_path, state)
                    return {
                        "eklenen_karar": added,
                        "gecen_saniye": round(time.monotonic() - start_mono, 1),
                        "daire_dagilimi": dict(by_chamber),
                        "uyarilar": warnings,
                        "durum": "captcha_durduruldu",
                    }
                except RateLimitError as exc:
                    consecutive_429 += 1
                    warnings.append(f"{chamber} sayfa {page}: {exc}")
                    if consecutive_429 >= 3 or (time.monotonic() + exc.retry_after + 5) >= deadline:
                        save_crawler_state(state_path, state)
                        return {
                            "eklenen_karar": added,
                            "gecen_saniye": round(time.monotonic() - start_mono, 1),
                            "daire_dagilimi": dict(by_chamber),
                            "uyarilar": warnings,
                            "durum": "hiz_siniri_durduruldu",
                        }
                    await asyncio.sleep(min(exc.retry_after + 2.0, 45.0))
                    continue
                except Exception as exc:
                    warnings.append(f"{chamber} sayfa {page} arama hatası: {exc}")
                    break

                metadata = result.get("metadata") or {}
                raw_data = result.get("data")
                if metadata.get("FMTY") == "ERROR" or not isinstance(raw_data, dict):
                    consecutive_api_errors += 1
                    err_msg = metadata.get("FMTE") or metadata.get("FMU") or "Bedesten bos/hatali yanit"
                    warnings.append(f"{chamber} sayfa {page} API hatası: {err_msg}")
                    # Kesinti/bakım sırasında sayfa imlecini 1'e sıfırlama!
                    if consecutive_api_errors >= 5:
                        if added > 0:
                            save_crawler_state(state_path, state)
                        return {
                            "eklenen_karar": added,
                            "gecen_saniye": round(time.monotonic() - start_mono, 1),
                            "daire_dagilimi": dict(by_chamber),
                            "uyarilar": warnings,
                            "durum": "api_hatasi_durduruldu",
                        }
                    break

                consecutive_api_errors = 0
                data_block = raw_data
                items = data_block.get("emsalKararList") or []
                total = int(data_block.get("total") or 0)

                if not items:
                    # Bu akışın sonuna gelindi; bir dahaki turda başa sar (yeni kararlar için)
                    state["pages"][skey] = 1
                    break

                for entry in items:
                    if time.monotonic() >= deadline:
                        break
                    doc_id = str(entry.get("documentId") or "").strip()
                    if not doc_id or doc_id in seen_ids:
                        continue

                    try:
                        text = await collector.fetch_document_text(doc_id)
                        consecutive_429 = 0
                    except CaptchaRequiredError as exc:
                        warnings.append(str(exc))
                        save_crawler_state(state_path, state)
                        return {
                            "eklenen_karar": added,
                            "gecen_saniye": round(time.monotonic() - start_mono, 1),
                            "daire_dagilimi": dict(by_chamber),
                            "uyarilar": warnings,
                            "durum": "captcha_durduruldu",
                        }
                    except RateLimitError as exc:
                        consecutive_429 += 1
                        warnings.append(f"Belge {doc_id}: {exc}")
                        if consecutive_429 >= 3 or (time.monotonic() + exc.retry_after + 5) >= deadline:
                            save_crawler_state(state_path, state)
                            return {
                                "eklenen_karar": added,
                                "gecen_saniye": round(time.monotonic() - start_mono, 1),
                                "daire_dagilimi": dict(by_chamber),
                                "uyarilar": warnings,
                                "durum": "hiz_siniri_durduruldu",
                            }
                        await asyncio.sleep(min(exc.retry_after + 2.0, 45.0))
                        continue
                    except Exception as exc:
                        warnings.append(f"Belge {doc_id} indirme hatası: {exc}")
                        continue

                    if not text:
                        continue

                    raw = RawDecisionPayload(
                        kaynak="bedesten",
                        kaynak_belge_id=doc_id,
                        kaynak_url=f"https://mevzuat.adalet.gov.tr/ictihat/{doc_id}",
                        mahkeme="Danıştay",
                        daire=str(entry.get("birimAdi") or chamber),
                        esas_no=str(entry.get("esasNo") or ""),
                        karar_no=str(entry.get("kararNo") or ""),
                        karar_tarihi_raw=str(
                            entry.get("kararTarihiStr") or entry.get("kararTarihi") or ""
                        ),
                        karar_turu=str(entry.get("kararTuru") or ""),
                        metin=text,
                        arama_sorgusu=phrase,
                        topic_hint="vergi-hukuku",
                    )
                    rec = enrich_decision(raw)
                    repo.save(rec)
                    seen_ids.add(doc_id)
                    added += 1
                    by_chamber[rec.daire_kodu] += 1
                    state["total_collected"] = int(state.get("total_collected", 0)) + 1

                pages_checked_this_turn += 1
                if page * 10 >= total:
                    state["pages"][skey] = 1
                    break
                page += 1
                state["pages"][skey] = page
                save_crawler_state(state_path, state)

            # Bir sonraki daire/konu akışına geç (API kesintisi yoksa durumu kaydet)
            state["stream_index"] = (idx + 1) % len(TAX_CRAWL_STREAMS)
            if consecutive_api_errors == 0:
                save_crawler_state(state_path, state)

    return {
        "eklenen_karar": added,
        "gecen_saniye": round(time.monotonic() - start_mono, 1),
        "daire_dagilimi": dict(by_chamber),
        "uyarilar": warnings,
        "durum": "tamamlandi",
    }
