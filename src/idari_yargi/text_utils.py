"""HTML, PDF ve ham hukuki metin temizleme yardımcıları."""

from __future__ import annotations

import html
import io
import re
from typing import Optional, Tuple

from bs4 import BeautifulSoup
from pypdf import PdfReader


def clean_html_to_text(raw_html: str) -> str:
    """HTML karar metnini okunabilir, paragraf yapısı korunmuş düz metne dönüştürür."""
    if not raw_html or not raw_html.strip():
        return ""

    content = html.unescape(raw_html)
    content = (
        content.replace('\\"', '"')
        .replace("\\r\\n", "\n")
        .replace("\\n", "\n")
        .replace("\\t", " ")
    )

    soup = BeautifulSoup(content, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()

    # Paragraf ve satır sonlarını koru
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for block in soup.find_all(["p", "div", "li", "tr", "h1", "h2", "h3", "h4"]):
        block.append("\n")

    text = soup.get_text()
    return normalize_whitespace(text)


def extract_pdf_to_text(pdf_bytes: bytes) -> str:
    """PDF baytlarından düz metin çıkarır."""
    if not pdf_bytes:
        return ""
    reader = PdfReader(io.BytesIO(pdf_bytes))
    pages: list[str] = []
    for page in reader.pages:
        extracted = page.extract_text() or ""
        if extracted.strip():
            pages.append(extracted)
    return normalize_whitespace("\n\n".join(pages))


def normalize_whitespace(text: str) -> str:
    """Fazla boşlukları temizlerken paragraf ayrımını korur."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\u00a0", " ")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    cleaned = "\n".join(lines)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def parse_turkish_date(raw_date: str | None) -> Tuple[Optional[str], Optional[str], Optional[int]]:
    """
    DD.MM.YYYY, DD/MM/YYYY veya YYYY-MM-DD formatlı tarihi
    (iso_date, tr_date, year) üçlüsüne çevirir.
    """
    if not raw_date:
        return None, None, None
    s = raw_date.strip()

    # ISO format: YYYY-MM-DD...
    m_iso = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
    if m_iso:
        y, mo, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        if 1900 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{y:04d}-{mo:02d}-{d:02d}", f"{d:02d}.{mo:02d}.{y:04d}", y

    # TR format: DD.MM.YYYY veya DD/MM/YYYY
    m_tr = re.match(r"^(\d{1,2})[./-](\d{1,2})[./-](\d{4})", s)
    if m_tr:
        d, mo, y = int(m_tr.group(1)), int(m_tr.group(2)), int(m_tr.group(3))
        if 1900 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{y:04d}-{mo:02d}-{d:02d}", f"{d:02d}.{mo:02d}.{y:04d}", y

    # Sadece yıl varsa
    m_yr = re.search(r"\b(19\d{2}|20\d{2})\b", s)
    if m_yr:
        y = int(m_yr.group(1))
        return None, None, y

    return None, None, None


def extract_year_from_number(case_or_decision_no: str | None) -> Optional[int]:
    """'2024/1234' gibi esas/karar numarasından yılı çıkarır."""
    if not case_or_decision_no:
        return None
    m = re.match(r"^\s*(19\d{2}|20\d{2})\s*/", case_or_decision_no)
    if m:
        return int(m.group(1))
    return None
