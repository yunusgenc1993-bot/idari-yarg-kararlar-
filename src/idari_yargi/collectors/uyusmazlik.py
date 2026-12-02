"""Uyuşmazlık Mahkemesi (kararlar.uyusmazlik.gov.tr) idari/adli görev uyuşmazlığı toplayıcısı."""

from __future__ import annotations

import logging
import re
from typing import AsyncIterator, Dict, List, Optional, Set
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

from ..models import RawDecisionPayload
from ..text_utils import extract_pdf_to_text
from .rate_limiter import TokenBucket

logger = logging.getLogger(__name__)
_HIDDEN_FIELDS = ("__VIEWSTATE", "__VIEWSTATEGENERATOR", "__EVENTVALIDATION")


class UyusmazlikCollector:
    """
    Uyuşmazlık Mahkemesi karar arama sitesinden idari yargı görev uyuşmazlığı
    kararlarını (PDF -> metin) toplar.
    """

    BASE_URL = "https://kararlar.uyusmazlik.gov.tr"

    def __init__(self, request_delay_s: float = 2.0, timeout_s: float = 40.0) -> None:
        self._bucket = TokenBucket(capacity=1, refill_seconds=request_delay_s)
        self._client = httpx.AsyncClient(
            base_url=self.BASE_URL,
            timeout=timeout_s,
            verify=False,
            follow_redirects=True,
            headers={
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "tr-TR,tr;q=0.9",
                "Origin": self.BASE_URL,
                "Referer": f"{self.BASE_URL}/",
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/137.0.0.0 Safari/537.36"
                ),
            },
        )

    async def __aenter__(self) -> "UyusmazlikCollector":
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.close()

    async def close(self) -> None:
        await self._client.aclose()

    @staticmethod
    def _extract_hidden_fields(html_content: str) -> Dict[str, str]:
        soup = BeautifulSoup(html_content, "html.parser")
        fields: Dict[str, str] = {}
        for name in _HIDDEN_FIELDS:
            tag = soup.find("input", attrs={"name": name})
            fields[name] = tag["value"] if tag and tag.has_attr("value") else ""
        return fields

    @classmethod
    def _parse_grid(cls, html_content: str) -> List[Dict[str, str]]:
        soup = BeautifulSoup(html_content, "html.parser")
        grid = soup.find("table", id="GridView1")
        if not grid:
            return []

        results: List[Dict[str, str]] = []
        for row in grid.find_all("tr")[1:]:
            cells = row.find_all("td")
            if len(cells) < 4:
                continue
            link = cells[3].find(
                "a",
                href=lambda h: h and not h.strip().lower().startswith("javascript:"),
            )
            if not link:
                continue
            href = link["href"].strip()
            if "uploads" not in href.lower() and not href.lower().endswith(".pdf"):
                continue
            doc_url = urljoin(cls.BASE_URL + "/", href)
            results.append(
                {
                    "esas_no": cells[0].get_text(strip=True),
                    "karar_no": cells[1].get_text(strip=True),
                    "karar_tarihi": cells[2].get_text(strip=True),
                    "document_url": doc_url,
                }
            )
        return results

    async def collect(
        self,
        phrase: str,
        *,
        limit: int = 10,
        skip_ids: Optional[Set[str]] = None,
        topic_hint: Optional[str] = "gorev-uyusmazligi",
    ) -> AsyncIterator[RawDecisionPayload]:
        seen = set(skip_ids or set())
        fetched = 0

        await self._bucket.acquire()
        landing = await self._client.get("/")
        landing.raise_for_status()
        form_data = self._extract_hidden_fields(landing.text)
        form_data.update(
            {
                "txtSearch": phrase,
                "rblSearchScope": "Hepsi",
                "btnSearch": "Ara",
            }
        )

        await self._bucket.acquire()
        resp = await self._client.post(
            "/",
            data=form_data,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        resp.raise_for_status()
        page_html = resp.text
        page_num = 1

        while fetched < limit:
            entries = self._parse_grid(page_html)
            if not entries:
                break

            for item in entries:
                if fetched >= limit:
                    break
                doc_id = re.sub(
                    r"[^a-zA-Z0-9_-]+",
                    "-",
                    f"{item['esas_no']}_{item['karar_no']}".strip("_"),
                )
                if not doc_id or doc_id in seen:
                    continue

                await self._bucket.acquire()
                pdf_resp = await self._client.get(
                    item["document_url"], headers={"Accept": "application/pdf,*/*"}
                )
                pdf_resp.raise_for_status()
                text = extract_pdf_to_text(pdf_resp.content)
                if not text:
                    continue

                seen.add(doc_id)
                fetched += 1
                yield RawDecisionPayload(
                    kaynak="uyusmazlik",
                    kaynak_belge_id=doc_id,
                    kaynak_url=item["document_url"],
                    mahkeme="Uyuşmazlık Mahkemesi",
                    daire="Hukuk Bölümü",
                    esas_no=item["esas_no"],
                    karar_no=item["karar_no"],
                    karar_tarihi_raw=item["karar_tarihi"],
                    karar_turu="Görev Uyuşmazlığı",
                    metin=text,
                    arama_sorgusu=phrase,
                    topic_hint=topic_hint,
                )

            if fetched >= limit:
                break
            page_num += 1
            next_fields = self._extract_hidden_fields(page_html)
            next_fields.update(
                {
                    "txtSearch": phrase,
                    "rblSearchScope": "Hepsi",
                    "__EVENTTARGET": "GridView1",
                    "__EVENTARGUMENT": f"Page${page_num}",
                }
            )
            await self._bucket.acquire()
            next_resp = await self._client.post(
                "/",
                data=next_fields,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            next_resp.raise_for_status()
            if next_resp.text == page_html:
                break
            page_html = next_resp.text
