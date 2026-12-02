"""Danıştay Yayınları toplayıcısı: VDDK Kararlar Bülteni, Danıştay Kararlar Dergisi ve Güncel Kararlar."""

from __future__ import annotations

import logging
import re
from typing import AsyncIterator, Dict, Iterable, List, Optional, Set

import httpx

from ..chambers import normalize_court_and_chamber, slugify_tr
from ..models import RawDecisionPayload
from ..text_utils import extract_pdf_to_text, normalize_whitespace
from .rate_limiter import TokenBucket

logger = logging.getLogger(__name__)

TAX_AND_IBK_CHAMBERS: Set[str] = {"VDDK", "D3", "D4", "D7", "D9", "IBK"}

_TAX_IBK_KEYWORDS = (
    "vergi",
    "vddk",
    "katma değer",
    "kdv",
    "gelir vergisi",
    "kurumlar vergisi",
    "özel tüketim",
    "ötv",
    "damga vergisi",
    "gümrük",
    "harç",
    "tarhiyat",
    "ödeme emri",
    "vergi ziyaı",
    "213 sayılı",
    "6183 sayılı",
    "3065 sayılı",
    "193 sayılı",
    "5520 sayılı",
    "3. daire",
    "4. daire",
    "7. daire",
    "9. daire",
    "üçüncü daire",
    "dördüncü daire",
    "yedinci daire",
    "dokuzuncu daire",
    "içtihatları birleştirme",
    "içtihatların birleştirilmesi",
    "aykırılığın giderilmesi",
)


def parse_vddk_bulletin_decisions(
    text: str,
    *,
    bulletin_title: str,
    bulletin_id: str,
    source_url: str,
) -> List[RawDecisionPayload]:
    """VDDK Kararlar Bülteni PDF metnini tekil VDDK kararlarına böler."""
    # Başlık kalıbı: "1- VDDK, E:2026/317, K:2026/438, 29/06/2026"
    pattern = re.compile(
        r"(?m)^\s*(\d{1,3})\s*[-–.]\s*(?:VDDK|Vergi\s+Dava\s+Daireleri\s+Kurulu)\s*,\s*"
        r"E\s*[:.]?\s*(\d{4}\s*/\s*\d+)\s*,\s*"
        r"K\s*[:.]?\s*(\d{4}\s*/\s*\d+)"
        r"(?:\s*,\s*(\d{1,2}[./-]\d{1,2}[./-]\d{4}))?",
        re.IGNORECASE,
    )
    matches = list(pattern.finditer(text))
    if not matches:
        return []

    results: List[RawDecisionPayload] = []
    for idx, m in enumerate(matches):
        start = m.start()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        block = normalize_whitespace(text[start:end])
        esas_no = re.sub(r"\s+", "", m.group(2))
        karar_no = re.sub(r"\s+", "", m.group(3))
        tarih = (m.group(4) or "").strip()

        # Parantez içi resmi konu/anahtar kelimeleri yakala
        after_header = normalize_whitespace(text[m.end() : end])
        official_kw: List[str] = []
        m_paren = re.match(r"^\(([^)]{5,500})\)", after_header)
        if m_paren:
            raw_kw = re.sub(r"\s+", " ", m_paren.group(1))
            official_kw = [k.strip(" ;.") for k in raw_kw.split(",") if k.strip()]

        # "Özet:" sonrası kısmı resmi özet olarak al
        m_ozet = re.search(r"Özet\s*:\s*(.+)$", block, re.IGNORECASE | re.DOTALL)
        ozet_text = normalize_whitespace(m_ozet.group(1)) if m_ozet else block

        doc_id = f"vddk-bulten-{bulletin_id}-e{slugify_tr(esas_no)}-k{slugify_tr(karar_no)}"
        full_text = (
            f"T.C.\nDANIŞTAY VERGİ DAVA DAİRELERİ KURULU\n"
            f"Kaynak Yayın: {bulletin_title}\n"
            f"Esas No: {esas_no}\nKarar No: {karar_no}\n"
            + (f"Karar Tarihi: {tarih}\n\n" if tarih else "\n")
            + block
        )

        results.append(
            RawDecisionPayload(
                kaynak="danistay-yayin",
                kaynak_belge_id=doc_id,
                kaynak_url=source_url,
                mahkeme="Danıştay",
                daire="Vergi Dava Daireleri Kurulu",
                esas_no=esas_no,
                karar_no=karar_no,
                karar_tarihi_raw=tarih,
                karar_turu="Temyiz / Bülten Özeti",
                metin=full_text,
                arama_sorgusu=bulletin_title,
                topic_hint="vergi-hukuku",
                resmi_ozet=ozet_text,
                resmi_anahtar_kelimeler=official_kw,
            )
        )

    return results


def _strip_journal_running_headers(text: str) -> str:
    """Danıştay Kararlar Dergisi sayfa üst/alt bilgi satırlarını temizler."""
    text = re.sub(
        r"(?m)^\s*\d*\s*T\.C\.\s*Danıştay\s+Kararlar\s+Dergisi\s+Yıl\s*:\s*\d{4}\s+Sayı\s*:\s*\d+\s*\d*\s*$",
        "",
        text,
    )
    return normalize_whitespace(text)


def parse_kararlar_dergisi_decisions(
    text: str,
    *,
    issue_label: str,
    issue_id: str,
    source_url: str,
    allowed_chambers: Optional[Set[str]] = None,
) -> List[RawDecisionPayload]:
    """Danıştay Kararlar Dergisi PDF metnindeki Türkçe kararları tek tek ayrıştırır."""
    cleaned = _strip_journal_running_headers(text)

    # Türkçe karar başlığı: T.C. / D A N I Ş T A Y / <DAİRE> / Esas No : ... / Karar No : ...
    header_pat = re.compile(
        r"T\.C\.\s+D\s*A\s*N\s*I\s*Ş\s*T\s*A\s*Y\s+"
        r"([^\n]{3,90}(?:\n(?!(?:Esas|Karar)\s+No)[^\n]{3,90})?)\s+"
        r"Esas\s+No\s*:\s*(\d{4}\s*/\s*\d+)\s+"
        r"Karar\s+No\s*:\s*(\d{4}\s*/\s*\d+)",
        re.IGNORECASE,
    )
    matches = list(header_pat.finditer(cleaned))
    if not matches:
        return []

    # İlke-Kavram Dizini başlangıcında son kararı kes
    index_cut = cleaned.find("İLKE - KAVRAM DİZİNİ")
    if index_cut == -1:
        index_cut = cleaned.find("İlke-Kavram Dizini")

    results: List[RawDecisionPayload] = []
    for idx, m in enumerate(matches):
        raw_chamber = re.sub(r"\s+", " ", m.group(1)).strip()
        esas_no = re.sub(r"\s+", "", m.group(2))
        karar_no = re.sub(r"\s+", "", m.group(3))

        _, _, _, daire_kodu, _ = normalize_court_and_chamber("Danıştay", raw_chamber)
        if allowed_chambers is not None and daire_kodu not in allowed_chambers:
            continue

        start = m.start()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(cleaned)
        if index_cut != -1 and start < index_cut < end:
            end = index_cut

        body = normalize_whitespace(cleaned[start:end])
        if len(body) < 250:
            continue

        # Resmî Anahtar Kelimeler ve Özeti yakala
        official_kw: List[str] = []
        m_kw = re.search(
            r"Anahtar\s+Kelimeler\s*:\s*(.*?)(?=\n\s*Özeti?\s*:|\n\n)",
            body,
            re.IGNORECASE | re.DOTALL,
        )
        if m_kw:
            kw_raw = re.sub(r"\s+", " ", m_kw.group(1))
            for part in re.split(r"\s*,\s*-\s*|\s*,\s*|\s+-\s+", kw_raw):
                clean_p = part.strip(" -;,.")
                if len(clean_p) >= 3:
                    official_kw.append(clean_p)

        official_ozet: Optional[str] = None
        m_oz = re.search(
            r"Özeti?\s*:\s*(.*?)(?=\n\n|\n(?:İSTEMİN|TEMYİZ|DAVACI|…))",
            body,
            re.IGNORECASE | re.DOTALL,
        )
        if m_oz:
            official_ozet = re.sub(r"\s+", " ", m_oz.group(1)).strip()

        # Karar tarihi (genellikle karar sonu cümlesinde: "27/12/2024 tarihinde")
        tarih = ""
        m_date = re.search(
            r"(\d{1,2}[./]\d{1,2}[./]\d{4})\s+tarihinde",
            body[-1500:],
            re.IGNORECASE,
        )
        if m_date:
            tarih = m_date.group(1)

        doc_id = f"dkd-s{issue_id}-{slugify_tr(daire_kodu)}-e{slugify_tr(esas_no)}-k{slugify_tr(karar_no)}"
        topic_hint = "vergi-hukuku" if daire_kodu in {"VDDK", "D3", "D4", "D7", "D9"} else None
        if daire_kodu == "IBK":
            topic_hint = "ictihat-birlestirme"

        results.append(
            RawDecisionPayload(
                kaynak="danistay-yayin",
                kaynak_belge_id=doc_id,
                kaynak_url=source_url,
                mahkeme="Danıştay",
                daire=raw_chamber,
                esas_no=esas_no,
                karar_no=karar_no,
                karar_tarihi_raw=tarih,
                karar_turu="Kararlar Dergisi",
                metin=body,
                arama_sorgusu=issue_label,
                topic_hint=topic_hint,
                resmi_ozet=official_ozet,
                resmi_anahtar_kelimeler=official_kw[:12],
            )
        )

    return results


class DanistayYayinlariCollector:
    """
    Danıştay Resmî Yayınları (danistay.gov.tr / api.danistay.gov.tr) toplayıcısı:
    - Vergi Dava Daireleri Kurulu (VDDK) Kararlar Bülteni (49+ sayı)
    - T.C. Danıştay Kararlar Dergisi (2019–Günümüz, tam metin + resmî özet + anahtar kelimeler)
    - Danıştay Güncel Kararlar Arşivi (resmî özet + tam karar PDF)
    """

    API_BASE = "https://api.danistay.gov.tr/api/v1"
    WEB_BASE = "https://www.danistay.gov.tr"
    IBK_BULLETIN_URL = (
        "https://www.danistay.gov.tr/assets/images/yayinlar/dergi/2025-10-09-02-08-8628769.pdf"
    )

    def __init__(self, request_delay_s: float = 1.0, timeout_s: float = 60.0) -> None:
        self._bucket = TokenBucket(capacity=2, refill_seconds=request_delay_s)
        self._client = httpx.AsyncClient(
            timeout=timeout_s,
            verify=False,
            follow_redirects=True,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/137.0.0.0 Safari/537.36"
                ),
                "Accept-Language": "tr-TR,tr;q=0.9",
            },
        )

    async def __aenter__(self) -> "DanistayYayinlariCollector":
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.close()

    async def close(self) -> None:
        await self._client.aclose()

    async def _get_json(self, path: str) -> object:
        await self._bucket.acquire()
        resp = await self._client.get(f"{self.API_BASE}{path}", headers={"Accept": "application/json"})
        resp.raise_for_status()
        return resp.json()

    async def _get_pdf_text(self, url: str) -> str:
        await self._bucket.acquire()
        resp = await self._client.get(url, headers={"Accept": "application/pdf,*/*"})
        resp.raise_for_status()
        return extract_pdf_to_text(resp.content)

    async def collect_vddk_bulletins(
        self,
        *,
        max_issues: int = 20,
        skip_ids: Optional[Set[str]] = None,
    ) -> AsyncIterator[RawDecisionPayload]:
        """VDDK Kararlar Bülteni sayılarından tekil vergi kararlarını toplar."""
        seen = set(skip_ids or set())
        bulletins: List[Dict] = await self._get_json("/tr/yayin/kararlarBultenler")  # type: ignore[assignment]
        for item in bulletins[:max_issues]:
            dokuman = str(item.get("dokuman") or "").strip()
            if not dokuman:
                continue
            pdf_url = f"{self.WEB_BASE}/assets/pdf/yayinlar/kararlarBulteni/{dokuman}"
            title = str(item.get("baslik") or f"VDDK Bülten #{item.get('id')}")
            bid = str(item.get("id") or slugify_tr(dokuman))
            if any(sid.startswith(f"vddk-bulten-{bid}-") for sid in seen):
                continue
            try:
                text = await self._get_pdf_text(pdf_url)
            except Exception as exc:
                logger.warning("VDDK bülten PDF indirilemedi (%s): %s", pdf_url, exc)
                continue

            for payload in parse_vddk_bulletin_decisions(
                text, bulletin_title=title, bulletin_id=bid, source_url=pdf_url
            ):
                if payload.kaynak_belge_id in seen:
                    continue
                seen.add(payload.kaynak_belge_id)
                yield payload

    async def collect_kararlar_dergisi(
        self,
        *,
        max_issues: int = 4,
        allowed_chambers: Optional[Iterable[str]] = TAX_AND_IBK_CHAMBERS,
        skip_ids: Optional[Set[str]] = None,
    ) -> AsyncIterator[RawDecisionPayload]:
        """T.C. Danıştay Kararlar Dergisi (2019-Günümüz) sayılarından kararları ayrıştırıp toplar."""
        seen = set(skip_ids or set())
        chamber_filter = (
            {c.upper() for c in allowed_chambers} if allowed_chambers is not None else None
        )
        issues: List[Dict] = await self._get_json("/tr/yayin/dergiler/5")  # type: ignore[assignment]
        for item in issues[:max_issues]:
            dokuman = str(item.get("dokuman") or "").strip()
            sayi = str(item.get("sayi") or item.get("id") or "")
            if not dokuman:
                continue
            pdf_url = f"{self.WEB_BASE}/assets/pdf/yayinlar/dergi/{dokuman}"
            issue_slug = slugify_tr(sayi)
            if any(sid.startswith(f"dkd-s{issue_slug}-") for sid in seen):
                continue
            issue_label = f"T.C. Danıştay Kararlar Dergisi Sayı {sayi}"
            try:
                text = await self._get_pdf_text(pdf_url)
            except Exception as exc:
                logger.warning("Kararlar Dergisi PDF indirilemedi (%s): %s", pdf_url, exc)
                continue

            for payload in parse_kararlar_dergisi_decisions(
                text,
                issue_label=issue_label,
                issue_id=slugify_tr(sayi),
                source_url=pdf_url,
                allowed_chambers=chamber_filter,
            ):
                if payload.kaynak_belge_id in seen:
                    continue
                seen.add(payload.kaynak_belge_id)
                yield payload

    async def collect_guncel_kararlar(
        self,
        *,
        only_tax_or_ibk: bool = True,
        limit: int = 40,
        skip_ids: Optional[Set[str]] = None,
    ) -> AsyncIterator[RawDecisionPayload]:
        """Danıştay Güncel Kararlar arşivinden (özellikle Vergi / İBK) tam karar PDF'lerini toplar."""
        seen = set(skip_ids or set())
        items: List[Dict] = await self._get_json("/tr/guncelKararlar")  # type: ignore[assignment]
        collected = 0

        for item in items:
            if collected >= limit:
                break
            gid = str(item.get("id") or "").strip()
            dokuman = str(item.get("dokuman") or "").strip()
            ozet = str(item.get("ozet") or "").strip()
            if not gid or not dokuman:
                continue

            if only_tax_or_ibk:
                low_ozet = ozet.lower()
                if not any(kw in low_ozet for kw in _TAX_IBK_KEYWORDS):
                    continue

            doc_id = f"guncel-karar-{gid}"
            if doc_id in seen:
                continue

            pdf_url = f"{self.WEB_BASE}/assets/pdf/guncelKararlar/{dokuman}"
            try:
                text = await self._get_pdf_text(pdf_url)
            except Exception as exc:
                logger.warning("Güncel karar PDF indirilemedi (%s): %s", pdf_url, exc)
                continue

            if not text:
                continue

            seen.add(doc_id)
            collected += 1
            tarih = str(item.get("tarih") or "").replace(" ", ".")
            yield RawDecisionPayload(
                kaynak="danistay-yayin",
                kaynak_belge_id=doc_id,
                kaynak_url=pdf_url,
                mahkeme="Danıştay",
                daire="",
                karar_tarihi_raw=tarih,
                karar_turu="Güncel Emsal Karar",
                metin=text,
                arama_sorgusu="Danıştay Güncel Kararlar Arşivi",
                topic_hint="vergi-hukuku" if "vergi" in ozet.lower() else None,
                resmi_ozet=ozet,
            )

    async def collect_ibk_bulteni(
        self,
        *,
        limit: int = 120,
        skip_ids: Optional[Set[str]] = None,
    ) -> AsyncIterator[RawDecisionPayload]:
        """
        Danıştay İçtihatları Birleştirme Kurulu Karar Bülteni (1965–2024) PDF'indeki
        tüm bağlayıcı İBK kararlarının tam metin PDF'lerini indirip toplar.
        """
        seen = set(skip_ids or set())
        bulletin_text = await self._get_pdf_text(self.IBK_BULLETIN_URL)
        pdf_urls = list(
            dict.fromkeys(
                re.findall(
                    r"https?://(?:www\.)?danistay\.gov\.tr/assets/[A-Za-z0-9_./-]+\.pdf",
                    bulletin_text,
                )
            )
        )

        # Bülten içindeki kısa özetleri URL ile eşleştirmeye çalış
        url_summaries: Dict[str, str] = {}
        chunks = re.split(
            r"(https?://(?:www\.)?danistay\.gov\.tr/assets/[A-Za-z0-9_./-]+\.pdf)",
            bulletin_text,
        )
        for i in range(1, len(chunks), 2):
            u = chunks[i]
            after = chunks[i + 1] if i + 1 < len(chunks) else ""
            # /gid... artefaktlarını temizle
            cleaned_after = re.sub(r"/gid\d+", " ", after)
            cleaned_after = re.sub(r"İçtihatları Birleştirme Kurulu", "", cleaned_after)
            cleaned_after = normalize_whitespace(cleaned_after)
            m_hakkinda = re.search(r"(.{25,550}?hakkında\.)", cleaned_after, re.IGNORECASE)
            if m_hakkinda:
                url_summaries[u] = re.sub(r"\s+", " ", m_hakkinda.group(1)).strip()

        collected = 0
        for idx, pdf_url in enumerate(pdf_urls, start=1):
            if collected >= limit:
                break
            slug_name = slugify_tr(pdf_url.rsplit("/", 1)[-1].replace(".pdf", ""))
            doc_id = f"ibk-bulten-{idx:03d}-{slug_name}"
            if doc_id in seen:
                continue

            try:
                text = await self._get_pdf_text(pdf_url)
            except Exception as exc:
                logger.warning("İBK karar PDF indirilemedi (%s): %s", pdf_url, exc)
                continue

            # Bazı çok eski 1960'lar taranmış PDF'lerde OCR katmanı zayıf olabilir;
            # yine de bülten özeti varsa kaydı koru
            resmi_ozet = url_summaries.get(pdf_url)
            if len(text.strip()) < 60:
                if not resmi_ozet:
                    continue
                text = (
                    f"T.C.\nDANIŞTAY İÇTİHATLARI BİRLEŞTİRME KURULU\n"
                    f"Kaynak PDF: {pdf_url}\n\n"
                    f"ÖZET:\n{resmi_ozet}\n\n"
                    f"(Not: Orijinal Resmî Gazete PDF'i taranmış görüntü biçimindedir; tam metin için kaynak PDF'e bakınız.)"
                )

            seen.add(doc_id)
            collected += 1
            yield RawDecisionPayload(
                kaynak="danistay-yayin",
                kaynak_belge_id=doc_id,
                kaynak_url=pdf_url,
                mahkeme="Danıştay",
                daire="İçtihatları Birleştirme Kurulu",
                karar_turu="İçtihatların Birleştirilmesi",
                metin=text,
                arama_sorgusu="Danıştay İBK Karar Bülteni (1965-2024)",
                topic_hint="ictihat-birlestirme",
                resmi_ozet=resmi_ozet,
            )
