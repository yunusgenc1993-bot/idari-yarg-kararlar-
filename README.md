# Danıştay ve İdari Yargı Kararları — Açık Veri Seti & RAG Aracı

Türk idari yargı kararlarını (**Danıştay**, **Uyuşmazlık Mahkemesi** ve yerel/istinaf idari yargı dosyaları) resmî açık kaynaklardan hız sınırlarına saygılı şekilde toplayan, **daire/yıl bazlı** klasörleyen, **konu etiketi, mevzuat atıfları, özet, anahtar kelime ve emsal karar vurguları** ile zenginleştirerek **JSONL / CSV / RAG parçaları** hâline getiren açık kaynak Python projesi ve veri seti şablonudur.

---

## Temel Özellikler

- **Çoklu Açık Kaynak Toplayıcılar**
  - **Danıştay Yayınları (`collect-yayinlar`)**:
    - **VDDK Kararlar Bültenleri** (Vergi Dava Daireleri Kurulu resmi karar özet bültenleri — 49+ sayı)
    - **İçtihatları Birleştirme Kurulu (İBK) Karar Bülteni (1965–2024)** (bağlayıcı İBK tam metin karar PDF arşivi)
    - **T.C. Danıştay Kararlar Dergisi** (2019–Günümüz, tam metin kararlar + resmî `Anahtar Kelimeler` ve `Özeti`)
    - **Danıştay Güncel Kararlar Arşivi** (resmî özet + tam karar PDF)
  - **Adalet Bakanlığı Bedesten API (`bedesten`)**: Danıştay'ın 27 dairesi ve kurulu (`D1`–`D17`, `IDDK`, `VDDK`, `IBK`, `DBGK`, `IIK`, `AYIM`), kesin cümle arama ve ISO 8601 tarih aralığı filtreleme.
  - **Danıştay Karar Arama Portalı (`danistay`)**: `karararama.danistay.gov.tr` üzerinden anahtar kelime, daire, mevzuat numarası ve madde filtreleme.
  - **Uyuşmazlık Mahkemesi (`uyusmazlik`)**: İdari yargı / adli yargı görev uyuşmazlığı kararlarını PDF'ten tam metne dönüştürme.
  - **Yerel İçe Aktarım (`import-local`)**: Elinizdeki Bölge İdare, İdare veya Vergi Mahkemesi `.pdf`, `.html`, `.txt` ve `.json` kararlarını aynı şemaya aktarma.
- **Hız Sınırı & Güvenli Çalışma**: Token-bucket tabanlı istek aralığı (varsayılan 3.5 sn), HTTP 429 `Retry-After` beklemesi ve CAPTCHA tespitinde işlemi güvenli durdurma.
- **Otomatik Hukuki Zenginleştirme**
  - Hukuki bölüm ayrıştırma (`istemin_konusu`, `yargilama_sureci`, `hukuki_degerlendirme`, `karar_sonucu`)
  - 16 idari hukuk dalında otomatik konu etiketleme (`imar-hukuku`, `vergi-hukuku`, `memur-disiplin`, `kamu-ihale`, `tam-yargi-tazminat`, `yurutmenin-durdurulmasi`, `gorev-uyusmazligi`, vb.)
  - Mevzuat ve Anayasa madde atıflarını çıkarma (`2577 sayılı İYUK`, `3194 sayılı İmar Kanunu`, vb.)
  - Kısa yapısal karar özeti, anahtar kelimeler ve **emsal karar skoru / emsal vurguları** (`baglayici`, `yuksek`, `orta`, `standart`)
- **Yapay Zeka (RAG) ve Veri Analizi Çıktıları**
  - `data/exports/kararlar.jsonl` — Tüm kararlar (Hugging Face `datasets`, `pandas`, LLM fine-tuning)
  - `data/exports/kararlar.csv` — UTF-8 BOM Excel uyumlu özet + metadata tablosu
  - `data/exports/rag_chunks.jsonl` — Bölüm farkındalıklı, örtüşmeli ve zengin metaverili RAG parçaları
  - `data/exports/emsal_kararlar.json` — Emsal niteliği taşıyan kararlar ve öne çıkan hukuki ilkeler
  - `data/exports/catalog.json` — Daire, yıl, konu, sonuç ve emsal istatistik kataloğu

---

## Klasör Yapısı

```text
idari-yargi-kararlari/
├── configs/
│   └── default_queries.yaml         # Toplu veri çekme şablonları (presets)
├── data/
│   ├── kararlar/                    # Daire / Mahkeme ve Yıl bazlı yapılandırılmış kararlar
│   │   ├── danistay/
│   │   │   ├── iddk/2025/
│   │   │   ├── vddk/2025/
│   │   │   ├── ibk/2024/
│   │   │   └── 6-daire/2025/
│   │   ├── uyusmazlik-mahkemesi/
│   │   ├── bolge-idare/
│   │   ├── idare-mahkemesi/
│   │   └── vergi-mahkemesi/
│   └── exports/                     # Derlenmiş AI / RAG ve analiz veri setleri
│       ├── kararlar.jsonl
│       ├── kararlar.csv
│       ├── rag_chunks.jsonl
│       ├── emsal_kararlar.json
│       └── catalog.json
├── src/idari_yargi/
│   ├── collectors/                  # Bedesten, Danıştay, Uyuşmazlık ve yerel içe aktarıcı
│   ├── chambers.py                  # 27 Danıştay dairesi & mahkeme eşlemeleri
│   ├── enrichment.py                # Bölümleme, konu etiketi, mevzuat, özet, emsal analizi
│   ├── storage.py                   # Daire/yıl klasör yönetimi ve tekilleştirme
│   ├── exporter.py                  # JSONL, CSV, RAG chunks, emsal ve katalog üreticisi
│   └── cli.py                       # `idari-yargi` komut satırı aracı
└── tests/
    └── test_pipeline.py
```

---

## Kurulum

Proje [uv](https://docs.astral.sh/uv/) ile yönetilir (Python 3.11+):

```bash
uv sync --extra dev
```

---

## Kullanım

### 1. Danıştay Kararları Toplama (Bedesten API — Önerilen)

```bash
# 6. Daire'den 2024 sonrası imar planı iptal kararları (10 adet)
uv run idari-yargi collect --source bedesten --query "imar planı iptal" --chamber D6 --start-date 2024-01-01 --limit 10

# İdare Dava Daireleri Kurulu (IDDK) emsal kararları
uv run idari-yargi collect --source bedesten --query "hizmet kusuru tazminat" --chamber IDDK --limit 10
```

Desteklenen tüm daire kodlarını görmek için:

```bash
uv run idari-yargi chambers
```

### 2. Danıştay Yayınları'ndan Karar Toplama (VDDK Bültenleri + İBK Bülteni + Kararlar Dergisi + Güncel Kararlar)

```bash
# Vergi Daireleri (VDDK, 3., 4., 7., 9. Daire) ve İBK kararlarını Danıştay Yayınları'ndan çek
uv run idari-yargi collect-yayinlar --vddk-bulten 49 --ibk-bulten 120 --kararlar-dergisi 5 --guncel-kararlar 40 --sadece-vergi-ve-ibk

# Tüm daireleri (idari + vergi) çekmek için
uv run idari-yargi collect-yayinlar --vddk-bulten 10 --ibk-bulten 120 --kararlar-dergisi 3 --guncel-kararlar 30 --tum-daireler
```

### 3. Hazır Şablonla Çoklu Konu Toplama

`configs/default_queries.yaml` içindeki hazır sorgu setlerini çalıştırabilirsiniz:

```bash
uv run idari-yargi collect-preset --preset vergi-ve-ibk
uv run idari-yargi collect-preset --preset danistay-ibk
uv run idari-yargi collect-preset --preset danistay-emsal-baslangic
uv run idari-yargi collect-preset --preset uyusmazlik-gorev
```

### 3. Danıştay Portalı veya Uyuşmazlık Mahkemesi

```bash
# Doğrudan karararama.danistay.gov.tr
uv run idari-yargi collect --source danistay --query "disiplin cezası" --limit 5

# Uyuşmazlık Mahkemesi görev uyuşmazlığı kararları
uv run idari-yargi collect --source uyusmazlik --query "idari yargı" --limit 5
```

### 4. Yerel İdare / Bölge İdare / Vergi Mahkemesi Dosyalarını Ekleme

```bash
uv run idari-yargi import-local ./yerel_pdf_klasoru \
  --court "Bölge İdare Mahkemesi" \
  --chamber "Ankara BİM 4. İdari Dava Dairesi"
```

### 5. Hibrit Hukuki Değerlendirme (Yerel Çekirdek + Canlı Resmî Portallar)

Bir hukuki soru veya olayı hem **GitHub çekirdek arşivindeki 95 bağlayıcı İBK + 800+ VDDK + Danıştay Kararlar Dergisi** emsalleri hem de **anlık canlı `mevzuat.adalet.gov.tr` / `emsal.uyap.gov.tr`** sorgusuyla tek komutta değerlendirebilirsiniz:

```bash
# Yerel İBK + VDDK + Kararlar Dergisi + canlı mevzuat.adalet.gov.tr Danıştay sorgusu
uv run idari-yargi degerlendir "sahte fatura nedeniyle KDV indiriminin reddi ve 3 kat vergi ziyaı" --out rapor.md

# Sadece yerel çekirdek hafızada sıfır gecikmeyle değerlendirme
uv run idari-yargi degerlendir "ödeme emri zamanaşımı 6183" --sadece-yerel

# Uyuşmazlık Mahkemesi / emsal.uyap.gov.tr canlı sorgusunu da ekle
uv run idari-yargi degerlendir "idari para cezası görev uyuşmazlığı" --canli-emsal
```

---

### 6. Yapay Zeka Asistanları İçin Hibrit MCP Sunucusu (`idari-yargi-mcp`)

Antigravity, Claude Desktop veya diğer MCP istemcilerine bu depoyu bağladığınızda, asistanınızdan *"şu olayı yargı kararlarına göre değerlendir"* dediğinizde otomatik olarak `hibrit_karar_degerlendir`, `yerel_arsiv_ara`, `canli_danistay_ara` ve `canli_emsal_uyap_ara` araçlarını çağırır.

**`mcp_config.json` / `claude_desktop_config.json` Örneği:**

```json
{
  "mcpServers": {
    "idari-yargi": {
      "command": "uv",
      "args": [
        "--directory",
        "C:/Users/yunus.genc/.gemini/antigravity/scratch/idari-yargi-kararlari",
        "run",
        "idari-yargi-mcp"
      ]
    }
  }
}
```

**Sunulan MCP Araçları:**
- `hibrit_karar_degerlendir`: Bağlayıcı İBK + VDDK/Dergi çekirdek arşivi + canlı `mevzuat.adalet.gov.tr` & `emsal.uyap.gov.tr` birleşik değerlendirme raporu.
- `yerel_arsiv_ara`: Yerel 1.400+ kararlık çekirdek arşivde anlık Türkçe BM25 araması.
- `canli_danistay_ara`: Doğrudan `mevzuat.adalet.gov.tr` (Bedesten, 429.826+ Danıştay kararı) canlı arama.
- `canli_emsal_uyap_ara`: Doğrudan `emsal.uyap.gov.tr` (Uyuşmazlık / BAM / Yerel Hukuk) canlı arama.
- `karar_detay_getir`: Bir kararın tam metni, bölümleri, mevzuat atıfları ve emsal vurguları.
- `arsiv_istatistikleri`: Katalog ve dağılım özeti.

---

### 7. Veri Setlerini Yeniden Derleme ve İstatistikler

```bash
uv run idari-yargi export --chunk-size 1200 --chunk-overlap 180
uv run idari-yargi stats
```

---

## Veri Analizi ve RAG Kullanım Örnekleri

### `pandas` ile CSV / JSONL Analizi

```python
import pandas as pd

df = pd.read_json("data/exports/kararlar.jsonl", lines=True)
print(df.groupby(["daire", "yil"]).size())

# Sadece yüksek/bağlayıcı emsal kararlar
emsaller = df[df["emsal"].apply(lambda e: e["emsal_seviyesi"] in {"baglayici", "yuksek"})]
print(emsaller[["daire", "esas_no", "karar_no", "ozet"]].head())
```

### RAG / Vektör Veritabanına Yükleme (`rag_chunks.jsonl`)

```python
import json

with open("data/exports/rag_chunks.jsonl", encoding="utf-8") as f:
    chunks = [json.loads(line) for line in f]

# Her chunk doğrudan embedding + metadata filtresi için hazırdır:
# chunk["metin"], chunk["daire_kodu"], chunk["yil"], chunk["konular"], chunk["emsal_mi"]
print(chunks[0]["chunk_id"], chunks[0]["konular"])
```

---

## GitHub'a Yükleme (Push)

1. GitHub'da `idari-yargi-kararlari` adında yeni (boş) bir repo oluşturun.
2. Proje klasöründe aşağıdaki komutları çalıştırın:

```bash
git remote add origin https://github.com/<KULLANICI_ADINIZ>/idari-yargi-kararlari.git
git branch -M main
git push -u origin main
```

---

## Hukuki ve Etik Uyarı

- **Aleniyet:** 5846 sayılı Fikir ve Sanat Eserleri Kanunu m. 31 ve T.C. Anayasası m. 141 uyarınca yargı kararları alenidir.
- **KVKK:** Resmî karar arama portalları kararları anonimleştirilmiş olarak yayınlasa da, özellikle yerel dosya içe aktarımlarında kişisel verilerin (ad-soyad, TCKN vb.) 6698 sayılı KVKK'ya uygun biçimde maskelendiğinden emin olun.
- **Sunuculara Saygı:** Resmî adalet portallarına aşırı yük bindirmemek için `--delay` parametresini düşürmemeniz ve hız sınırı/CAPTCHA uyarılarına uymanız önerilir.
