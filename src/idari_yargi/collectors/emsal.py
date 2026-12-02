"""UYAP Emsal Karar Arama (emsal.uyap.gov.tr) canlı toplayıcısı."""

from __future__ import annotations

import logging
from typing import Any, AsyncIterator, Dict, List, Optional, Set

import httpx

from ..models import RawDecisionPayload
from ..text_utils import clean_html_to_text
from .rate_limiter import CaptchaRequiredError, RateLimitError, TokenBucket

logger = logging.getLogger(__name__)


class EmsalUyapCollector:
    """
    https://emsal.uyap.gov.tr/ (UYAP Emsal Karar Arama) istemcisi.

    Desteklenen kategoriler:
    - Uyuşmazlık Mahkemesi (görev/hüküm uyuşmazlıkları)
    - İstinaf Hukuk (Bölge Adliye Mahkemeleri)
    - Yerel Hukuk (Asliye Ticaret / Fikri ve Sınai Haklar)
    - Kanun Yararına Bozma
    """

    BASE_URL = "https://emsal.uyap.gov.tr"
    SEARCH_ENDPOINT = "/aramadetaylist"
    DOCUMENT_ENDPOINT = "/getDokuman"

    def __init__(
        self,
        request_delay_s: float = 3.5,
        timeout_s: float = 35.0,
        verify_ssl: bool = False,
    ) -> None:
        self._bucket = TokenBucket(capacity=1, refill_seconds=request_delay_s)
        self._client = httpx.AsyncClient(
            base_url=self.BASE_URL,
            timeout=timeout_s,
            verify=verify_ssl,
            headers={
                "Content-Type": "application/json; charset=UTF-8",
                "Accept": "application/json, text/plain, */*",
                "X-Requested-With": "XMLHttpRequest",
                "Origin": self.BASE_URL,
                "Referer": f"{self.BASE_URL}/",
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/137.0.0.0 Safari/537.36"
                ),
            },
        )

    async def __aenter__(self) -> "EmsalUyapCollector":
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.close()

    async def close(self) -> None:
        await self._client.aclose()

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        for attempt in range(2):
            await self._bucket.acquire()
            resp = await self._client.request(method, path, **kwargs)
            if resp.status_code == 429:
                self._bucket.pause_for(25.0)
                if attempt == 0:
                    continue
                raise RateLimitError(
                    "UYAP Emsal hız sınırına ulaşıldı (HTTP 429).", retry_after=25.0
                )
            resp.raise_for_status()
            if "DisplayCaptcha" in resp.text[:500]:
                raise CaptchaRequiredError(
                    "UYAP Emsal sunucusu CAPTCHA doğrulaması istedi. İşlem güvenli şekilde durduruldu."
                )
            return resp
        raise RateLimitError("UYAP Emsal isteği hız sınırı nedeniyle tamamlanamadı.", retry_after=25.0)

    async def search_page(
        self,
        keyword: str,
        *,
        start_date: str = "",
        end_date: str = "",
        page_number: int = 1,
        page_size: int = 10,
    ) -> Dict[str, Any]:
        raw_data: Dict[str, Any] = {
            "arananKelime": keyword,
            "baslangicTarihi": start_date,
            "bitisTarihi": end_date,
            "siralama": "1",
            "siralamaDirection": "desc",
            "pageSize": min(max(page_size, 1), 10),
            "pageNumber": max(page_number, 1),
        }
        cleaned = {k: v for k, v in raw_data.items() if v != ""}
        resp = await self._request("POST", self.SEARCH_ENDPOINT, json={"data": cleaned})
        return resp.json()

    async def fetch_document_text(self, doc_id: str) -> str:
        resp = await self._request("GET", f"{self.DOCUMENT_ENDPOINT}?id={doc_id}")
        data_json = resp.json()
        html_raw = data_json.get("data")
        if not isinstance(html_raw, str) or not html_raw.strip():
            return ""
        return clean_html_to_text(html_raw)

    async def collect(
        self,
        keyword: str,
        *,
        court_filter: Optional[str] = None,
        start_date: str = "",
        end_date: str = "",
        limit: int = 5,
        skip_ids: Optional[Set[str]] = None,
    ) -> AsyncIterator[RawDecisionPayload]:
        """
        emsal.uyap.gov.tr üzerinden canlı emsal kararları çeker.
        court_filter: ör. 'uyusmazlik', 'bam', 'ticaret' (daire adında alt dize filtresi).
        """
        seen = set(skip_ids or set())
        fetched = 0
        page = 1
        filter_low = (court_filter or "").strip().lower()

        while fetched < limit and page <= 4:
            result = await self.search_page(
                keyword=keyword,
                start_date=start_date,
                end_date=end_date,
                page_number=page,
                page_size=10,
            )
            inner = result.get("data") or {}
            items: List[Dict[str, Any]] = inner.get("data") or []
            if not items:
                break

            for entry in items:
                if fetched >= limit:
                    break
                doc_id = str(entry.get("id") or "").strip()
                daire = str(entry.get("daire") or "").strip()
                if not doc_id or doc_id in seen:
                    continue
                if filter_low and filter_low not in daire.lower():
                    continue

                text = await self.fetch_document_text(doc_id)
                if not text:
                    continue

                mahkeme = "Uyuşmazlık Mahkemesi" if "uyuşmazlık" in daire.lower() else "UYAP Emsal"
                seen.add(doc_id)
                fetched += 1
                yield RawDecisionPayload(
                    kaynak="emsal-uyap",
                    kaynak_belge_id=doc_id,
                    kaynak_url=f"{self.BASE_URL}{self.DOCUMENT_ENDPOINT}?id={doc_id}",
                    mahkeme=mahkeme,
                    daire=daire,
                    esas_no=str(entry.get("esasNo") or ""),
                    karar_no=str(entry.get("kararNo") or ""),
                    karar_tarihi_raw=str(entry.get("kararTarihi") or ""),
                    karar_turu="UYAP Emsal",
                    metin=text,
                    arama_sorgusu=keyword,
                )

            total = int(inner.get("recordsTotal") or 0)
            if page * 10 >= total:
                break
            page += 1
