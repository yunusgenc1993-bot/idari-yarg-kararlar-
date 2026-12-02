"""Danıştay Resmî Karar Arama Portalı (karararama.danistay.gov.tr) toplayıcısı."""

from __future__ import annotations

import logging
from typing import Any, AsyncIterator, Dict, List, Optional, Set

import httpx

from ..chambers import resolve_chamber_api_name
from ..models import RawDecisionPayload
from ..text_utils import clean_html_to_text
from .rate_limiter import CaptchaRequiredError, RateLimitError, TokenBucket

logger = logging.getLogger(__name__)


class DanistayPortalCollector:
    """
    Doğrudan karararama.danistay.gov.tr uç noktalarını (/aramalist, /aramadetaylist, /getDokuman)
    kullanan yedek/tamamlayıcı Danıştay karar toplayıcısı.
    """

    BASE_URL = "https://karararama.danistay.gov.tr"
    KEYWORD_ENDPOINT = "/aramalist"
    DETAILED_ENDPOINT = "/aramadetaylist"
    DOCUMENT_ENDPOINT = "/getDokuman"

    def __init__(
        self,
        request_delay_s: float = 3.0,
        timeout_s: float = 40.0,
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
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/137.0.0.0 Safari/537.36"
                ),
            },
        )

    async def __aenter__(self) -> "DanistayPortalCollector":
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.close()

    async def close(self) -> None:
        await self._client.aclose()

    @staticmethod
    def _quote_keywords(keywords: List[str]) -> List[str]:
        return [f'"{k.strip().strip(chr(34))}"' for k in keywords if k and k.strip()]

    async def _post_search(self, endpoint: str, data_dict: Dict[str, Any]) -> Dict[str, Any]:
        await self._bucket.acquire()
        resp = await self._client.post(endpoint, json={"data": data_dict})
        if resp.status_code == 429:
            self._bucket.pause_for(30.0)
            raise RateLimitError(
                "Danıştay portalı hız sınırına ulaşıldı (HTTP 429).", retry_after=30.0
            )
        resp.raise_for_status()
        if "DisplayCaptcha" in resp.text[:500]:
            raise CaptchaRequiredError(
                "Danıştay portalı CAPTCHA doğrulaması istedi. İşlem güvenli şekilde durduruldu."
            )
        return resp.json()

    async def fetch_document_text(self, doc_id: str) -> str:
        await self._bucket.acquire()
        url = f"{self.DOCUMENT_ENDPOINT}?id={doc_id}&arananKelime="
        resp = await self._client.get(url)
        if resp.status_code == 429:
            self._bucket.pause_for(30.0)
            raise RateLimitError("Danıştay belge indirme hız sınırı (HTTP 429).", retry_after=30.0)
        resp.raise_for_status()
        if "DisplayCaptcha" in resp.text[:500]:
            raise CaptchaRequiredError("Danıştay belge ekranında CAPTCHA istendi.")
        return clean_html_to_text(resp.text)

    async def collect(
        self,
        phrase: str = "",
        *,
        chamber: Optional[str] = None,
        decision_year: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        law_number: Optional[str] = None,
        article: Optional[str] = None,
        limit: int = 10,
        skip_ids: Optional[Set[str]] = None,
        topic_hint: Optional[str] = None,
    ) -> AsyncIterator[RawDecisionPayload]:
        """Anahtar kelime veya detaylı kriterlere göre Danıştay kararlarını toplar."""
        seen = set(skip_ids or set())
        fetched = 0
        page = 1
        page_size = min(10, max(1, limit))

        use_detailed = any([chamber, decision_year, start_date, end_date, law_number, article])

        while fetched < limit:
            if use_detailed:
                raw_data: Dict[str, Any] = {
                    "daire": resolve_chamber_api_name(chamber),
                    "kararYil": decision_year or "",
                    "baslangicTarihi": start_date or "",
                    "bitisTarihi": end_date or "",
                    "mevzuatNumarasi": law_number or "",
                    "madde": article or "",
                    "siralama": "1",
                    "siralamaDirection": "desc",
                    "pageSize": page_size,
                    "pageNumber": page,
                }
                cleaned = {k: v for k, v in raw_data.items() if v != ""}
                result = await self._post_search(self.DETAILED_ENDPOINT, cleaned)
            else:
                terms = [t for t in phrase.split() if t.strip()]
                payload = {
                    "andKelimeler": self._quote_keywords(terms or [phrase]),
                    "orKelimeler": [],
                    "notAndKelimeler": [],
                    "notOrKelimeler": [],
                    "pageSize": page_size,
                    "pageNumber": page,
                }
                result = await self._post_search(self.KEYWORD_ENDPOINT, payload)

            inner = result.get("data") or {}
            items: List[Dict[str, Any]] = inner.get("data") or []
            if not items:
                break

            for entry in items:
                if fetched >= limit:
                    break
                doc_id = str(entry.get("id") or "").strip()
                if not doc_id or doc_id in seen:
                    continue

                text = await self.fetch_document_text(doc_id)
                if not text:
                    logger.warning("Boş belge atlandı: danistay/%s", doc_id)
                    continue

                seen.add(doc_id)
                fetched += 1
                daire_name = str(entry.get("daire") or entry.get("daireKurul") or chamber or "")
                yield RawDecisionPayload(
                    kaynak="danistay",
                    kaynak_belge_id=doc_id,
                    kaynak_url=f"{self.BASE_URL}{self.DOCUMENT_ENDPOINT}?id={doc_id}&arananKelime=",
                    mahkeme="Danıştay",
                    daire=daire_name,
                    esas_no=str(entry.get("esasNo") or ""),
                    karar_no=str(entry.get("kararNo") or ""),
                    karar_tarihi_raw=str(entry.get("kararTarihi") or ""),
                    karar_turu="",
                    metin=text,
                    arama_sorgusu=phrase or f"daire:{daire_name}",
                    topic_hint=topic_hint,
                )

            total = int(inner.get("recordsTotal") or 0)
            if page * page_size >= total:
                break
            page += 1
