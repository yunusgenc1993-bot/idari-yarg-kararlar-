"""Adalet Bakanlığı Bedesten API üzerinden Danıştay kararları toplayıcısı."""

from __future__ import annotations

import base64
import logging
from typing import Any, AsyncIterator, Dict, List, Optional, Set

import httpx

from ..chambers import resolve_chamber_api_name
from ..models import RawDecisionPayload
from ..text_utils import clean_html_to_text, extract_pdf_to_text
from .rate_limiter import CaptchaRequiredError, RateLimitError, TokenBucket

logger = logging.getLogger(__name__)


def _to_iso_start(date_str: Optional[str]) -> Optional[str]:
    if not date_str:
        return None
    s = date_str.strip()
    if "T" in s:
        return s
    return f"{s}T00:00:00.000Z"


def _to_iso_end(date_str: Optional[str]) -> Optional[str]:
    if not date_str:
        return None
    s = date_str.strip()
    if "T" in s:
        return s
    return f"{s}T23:59:59.999Z"


class BedestenDanistayCollector:
    """
    Adalet Bakanlığı Bedesten Birleşik İçtihat API'si üzerinden Danıştay kararlarını toplar.

    Özellikler:
    - 27 Danıştay dairesi / kurulu filtreleme (D1-D17, IDDK, VDDK, IBK, DBGK, IIK, AYIM...)
    - Kesin cümle arama ("imar planı"), +, - ve AND/OR operatörleri
    - ISO 8601 tarih aralığı filtreleme
    - Sunucu hız limitlerine saygılı token-bucket (varsayılan 3.5 sn / istek)
    """

    BASE_URL = "https://bedesten.adalet.gov.tr"
    SEARCH_ENDPOINT = "/emsal-karar/searchDocuments"
    DOCUMENT_ENDPOINT = "/emsal-karar/getDocumentContent"

    def __init__(
        self,
        request_delay_s: float = 3.5,
        timeout_s: float = 45.0,
    ) -> None:
        self._bucket = TokenBucket(capacity=1, refill_seconds=request_delay_s)
        self._client = httpx.AsyncClient(
            base_url=self.BASE_URL,
            timeout=timeout_s,
            headers={
                "Accept": "*/*",
                "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
                "AdaletApplicationName": "UyapMevzuat",
                "Content-Type": "application/json; charset=utf-8",
                "Origin": "https://mevzuat.adalet.gov.tr",
                "Referer": "https://mevzuat.adalet.gov.tr/",
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/137.0.0.0 Safari/537.36"
                ),
            },
        )

    async def __aenter__(self) -> "BedestenDanistayCollector":
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.close()

    async def close(self) -> None:
        await self._client.aclose()

    async def _post_json(
        self, endpoint: str, payload: Dict[str, Any], *, max_retries: int = 2
    ) -> Dict[str, Any]:
        for attempt in range(max_retries + 1):
            await self._bucket.acquire()
            resp = await self._client.post(endpoint, json=payload)

            if resp.status_code == 429:
                retry_raw = resp.headers.get("Retry-After", "25")
                try:
                    retry_after = float(retry_raw)
                except ValueError:
                    retry_after = 25.0
                self._bucket.pause_for(retry_after + 1.0)
                if attempt < max_retries:
                    logger.info("Bedesten 429 -> %.1f sn beklenip tekrar deneniyor...", retry_after + 1.0)
                    continue
                raise RateLimitError(
                    f"Bedesten hız sınırına ulaşıldı (HTTP 429). {retry_after:.0f} sn bekleyin.",
                    retry_after=retry_after,
                )

            resp.raise_for_status()
            text_preview = resp.text[:500]
            if "DisplayCaptcha" in text_preview or "captcha" in text_preview.lower():
                raise CaptchaRequiredError(
                    "Bedesten sunucusu CAPTCHA doğrulaması istedi. İşlem güvenli şekilde durduruldu."
                )
            return resp.json()

        raise RateLimitError("Bedesten isteği hız sınırı nedeniyle tamamlanamadı.", retry_after=30.0)

    async def search_page(
        self,
        phrase: str,
        *,
        chamber: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        page_number: int = 1,
        page_size: int = 10,
        sort_direction: str = "desc",
    ) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "pageSize": min(max(page_size, 1), 10),
            "pageNumber": max(page_number, 1),
            "itemTypeList": ["DANISTAYKARAR"],
            "phrase": phrase,
            "sortFields": ["KARAR_TARIHI"],
            "sortDirection": sort_direction,
        }
        birim_adi = resolve_chamber_api_name(chamber)
        if birim_adi:
            data["birimAdi"] = birim_adi
        if start_date:
            data["kararTarihiStart"] = _to_iso_start(start_date)
        if end_date:
            data["kararTarihiEnd"] = _to_iso_end(end_date)

        payload = {
            "data": data,
            "applicationName": "UyapMevzuat",
            "paging": True,
        }
        return await self._post_json(self.SEARCH_ENDPOINT, payload)

    async def fetch_document_text(self, document_id: str) -> str:
        payload = {
            "data": {"documentId": document_id},
            "applicationName": "UyapMevzuat",
        }
        resp_json = await self._post_json(self.DOCUMENT_ENDPOINT, payload)
        doc_data = resp_json.get("data") or {}
        b64_content = doc_data.get("content")
        mime_type = (doc_data.get("mimeType") or "").lower()
        if not b64_content:
            return ""

        raw_bytes = base64.b64decode(b64_content)
        if "pdf" in mime_type:
            return extract_pdf_to_text(raw_bytes)
        html_text = raw_bytes.decode("utf-8", errors="replace")
        return clean_html_to_text(html_text)

    async def collect(
        self,
        phrase: str,
        *,
        chamber: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        limit: int = 10,
        skip_ids: Optional[Set[str]] = None,
        topic_hint: Optional[str] = None,
    ) -> AsyncIterator[RawDecisionPayload]:
        """Belirtilen kriterlerle Danıştay kararlarını sayfalı olarak çeker."""
        seen = set(skip_ids or set())
        fetched = 0
        page = 1
        page_size = min(10, max(1, limit))

        while fetched < limit:
            result = await self.search_page(
                phrase=phrase,
                chamber=chamber,
                start_date=start_date,
                end_date=end_date,
                page_number=page,
                page_size=page_size,
            )
            data_block = result.get("data") or {}
            items: List[Dict[str, Any]] = data_block.get("emsalKararList") or []
            if not items:
                break

            for entry in items:
                if fetched >= limit:
                    break
                doc_id = str(entry.get("documentId") or "").strip()
                if not doc_id or doc_id in seen:
                    continue

                text = await self.fetch_document_text(doc_id)
                if not text:
                    logger.warning("Boş belge atlandı: bedesten/%s", doc_id)
                    continue

                seen.add(doc_id)
                fetched += 1
                yield RawDecisionPayload(
                    kaynak="bedesten",
                    kaynak_belge_id=doc_id,
                    kaynak_url=f"https://mevzuat.adalet.gov.tr/ictihat/{doc_id}",
                    mahkeme="Danıştay",
                    daire=str(entry.get("birimAdi") or chamber or ""),
                    esas_no=str(entry.get("esasNo") or ""),
                    karar_no=str(entry.get("kararNo") or ""),
                    karar_tarihi_raw=str(
                        entry.get("kararTarihiStr") or entry.get("kararTarihi") or ""
                    ),
                    karar_turu=str(entry.get("kararTuru") or ""),
                    metin=text,
                    arama_sorgusu=phrase,
                    topic_hint=topic_hint,
                )

            total = int(data_block.get("total") or 0)
            if page * page_size >= total:
                break
            page += 1
