"""Yapılandırılmış idari yargı kararı ve RAG parça modelleri."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field

SourceType = Literal[
    "bedesten", "danistay", "danistay-yayin", "emsal-uyap", "uyusmazlik", "yerel"
]
PrecedentLevel = Literal["baglayici", "yuksek", "orta", "standart"]


class PrecedentInfo(BaseModel):
    """Kararın emsal niteliği ve öne çıkan ilkeleri."""

    emsal_mi: bool = False
    emsal_seviyesi: PrecedentLevel = "standart"
    emsal_skoru: int = Field(default=0, ge=0, le=100)
    emsal_vurgulari: List[str] = Field(default_factory=list)
    nedenler: List[str] = Field(default_factory=list)


class DecisionRecord(BaseModel):
    """Tek bir Danıştay veya idari yargı kararının kanonik JSON şeması."""

    karar_id: str
    kaynak: SourceType
    kaynak_belge_id: str
    kaynak_url: Optional[str] = None

    mahkeme: str
    mahkeme_slug: str
    daire: str = "Genel"
    daire_kodu: str = "GENEL"
    daire_slug: str = "genel"

    esas_no: str = ""
    karar_no: str = ""
    karar_tarihi: Optional[str] = None  # YYYY-MM-DD
    karar_tarihi_tr: Optional[str] = None  # DD.MM.YYYY
    yil: Optional[int] = None

    karar_turu: str = "Genel"
    sonuc: str = "Belirtilmemiş"

    konular: List[str] = Field(default_factory=list)
    anahtar_kelimeler: List[str] = Field(default_factory=list)
    mevzuat_atiflari: List[str] = Field(default_factory=list)

    ozet: str = ""
    emsal: PrecedentInfo = Field(default_factory=PrecedentInfo)

    metin: str
    bolumler: Dict[str, str] = Field(default_factory=dict)

    karakter_sayisi: int = 0
    kelime_sayisi: int = 0
    toplanma_tarihi: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    arama_sorgusu: Optional[str] = None


class RawDecisionPayload(BaseModel):
    """Toplayıcılardan (collectors) zenginleştirme hattına akan ham karar verisi."""

    kaynak: SourceType
    kaynak_belge_id: str
    kaynak_url: Optional[str] = None
    mahkeme: str = "Danıştay"
    daire: str = ""
    esas_no: str = ""
    karar_no: str = ""
    karar_tarihi_raw: str = ""
    karar_turu: str = ""
    metin: str
    arama_sorgusu: Optional[str] = None
    topic_hint: Optional[str] = None
    resmi_ozet: Optional[str] = None
    resmi_anahtar_kelimeler: List[str] = Field(default_factory=list)


class RagChunk(BaseModel):
    """RAG / vektör veritabanları için karar metin parçası."""

    chunk_id: str
    karar_id: str
    chunk_index: int
    total_chunks: int
    bolum: str
    metin: str
    karakter_sayisi: int

    # Metadata (filtreleme ve kaynak gösterimi için)
    mahkeme: str
    daire: str
    daire_kodu: str
    yil: Optional[int] = None
    karar_tarihi: Optional[str] = None
    esas_no: str = ""
    karar_no: str = ""
    sonuc: str = ""
    konular: List[str] = Field(default_factory=list)
    anahtar_kelimeler: List[str] = Field(default_factory=list)
    emsal_mi: bool = False
    emsal_seviyesi: PrecedentLevel = "standart"
    kaynak_url: Optional[str] = None
