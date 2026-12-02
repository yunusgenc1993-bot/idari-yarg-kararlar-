# Veri Seti Şeması (Dataset Schema)

Bu belge `idari-yargi-kararlari` deposundaki tüm yapılandırılmış JSON, JSONL, CSV ve RAG çıktılarının alan tanımlarını açıklar.

---

## 1. Tekil Karar Dosyası (`data/kararlar/<mahkeme>/<daire>/<yil>/*.json`) ve `kararlar.jsonl`

| Alan | Tip | Açıklama |
|---|---|---|
| `karar_id` | `string` | Benzersiz kanonik karar kimliği (`<kaynak>-<mahkeme>-<belge_id>`) |
| `kaynak` | `string` | Veri kaynağı: `bedesten`, `danistay`, `uyusmazlik` veya `yerel` |
| `kaynak_belge_id` | `string` | Kaynak portaldaki orijinal belge kimliği |
| `kaynak_url` | `string \| null` | Kararın resmî kaynak bağlantısı |
| `mahkeme` | `string` | Mahkeme adı (`Danıştay`, `Uyuşmazlık Mahkemesi`, `Bölge İdare Mahkemesi`, vb.) |
| `mahkeme_slug` | `string` | Klasörleme için ASCII kısa ad (`danistay`, `uyusmazlik-mahkemesi`, vb.) |
| `daire` | `string` | Daire veya kurul adı (`İdare Dava Daireleri Kurulu`, `6. Daire`, vb.) |
| `daire_kodu` | `string` | Kısa daire kodu (`IDDK`, `VDDK`, `IBK`, `D6`, `D12`, vb.) |
| `daire_slug` | `string` | Klasörleme için daire kısa adı (`iddk`, `6-daire`, vb.) |
| `esas_no` | `string` | Esas numarası (örn. `2024/1120`) |
| `karar_no` | `string` | Karar numarası (örn. `2025/412`) |
| `karar_tarihi` | `string \| null` | ISO 8601 karar tarihi (`YYYY-MM-DD`) |
| `karar_tarihi_tr` | `string \| null` | Türkçe biçimli karar tarihi (`DD.MM.YYYY`) |
| `yil` | `int \| null` | Karar yılı |
| `karar_turu` | `string` | `Temyiz`, `Yürütmenin Durdurulması`, `İçtihatların Birleştirilmesi`, `Görev Uyuşmazlığı`, `Kanun Yararına Temyiz`, vb. |
| `sonuc` | `string` | `Onama`, `Bozma`, `İptal`, `Red`, `Kısmen Onama / Kısmen Bozma`, `İdari Yargının Görevli Olduğuna`, vb. |
| `konular` | `string[]` | Otomatik tespit edilen idari hukuk konu etiketleri |
| `anahtar_kelimeler` | `string[]` | Hukuki terimler ve yüksek frekanslı anahtar kelimeler |
| `mevzuat_atiflari` | `string[]` | Kararda atıf yapılan kanunlar ve Anayasa maddeleri |
| `ozet` | `string` | Karar bölümlerinden türetilen yapısal kısa özet |
| `emsal` | `object` | Emsal değerlendirme nesnesi (aşağıda detaylandırılmıştır) |
| `metin` | `string` | Temizlenmiş tam karar metni |
| `bolumler` | `object` | Ayrıştırılmış hukuki bölümler (`istemin_konusu`, `yargilama_sureci`, `hukuki_degerlendirme`, `karar_sonucu`, vb.) |
| `karakter_sayisi` | `int` | Tam metin karakter uzunluğu |
| `kelime_sayisi` | `int` | Tam metin kelime sayısı |
| `toplanma_tarihi` | `string` | UTC ISO 8601 derleme zaman damgası |
| `arama_sorgusu` | `string \| null` | Kararı getiren arama ifadesi |

### `emsal` Nesnesi

| Alan | Tip | Açıklama |
|---|---|---|
| `emsal_mi` | `bool` | Kararın öne çıkan emsal niteliği taşıyıp taşımadığı |
| `emsal_seviyesi` | `string` | `baglayici` (İBK), `yuksek` (İDDK/VDDK/Uyuşmazlık/KYT), `orta` (AYM/AİHM/yerleşik içtihat atıflı), `standart` |
| `emsal_skoru` | `int` | 0–100 arası emsal önem puanı |
| `emsal_vurgulari` | `string[]` | Karardan çıkarılan en fazla 3 kilit ilke/emsal cümlesi |
| `nedenler` | `string[]` | Emsal puanının gerekçeleri |

---

## 2. RAG Parçaları (`data/exports/rag_chunks.jsonl`)

Her satır bir vektör veritabanı belgesi (chunk) olarak tasarlanmıştır:

- `chunk_id`: `<karar_id>::chunk-000`
- `karar_id`, `chunk_index`, `total_chunks`, `bolum`
- `metin`: Başlık bağlamı (`[Mahkeme - Daire | E. ... K. ... | Tarih: ...]`) + bölüm metni
- Filtreleme alanları: `mahkeme`, `daire`, `daire_kodu`, `yil`, `karar_tarihi`, `esas_no`, `karar_no`, `sonuc`, `konular`, `anahtar_kelimeler`, `emsal_mi`, `emsal_seviyesi`, `kaynak_url`

---

## 3. Tablolu Veri Seti (`data/exports/kararlar.csv`)

UTF-8 BOM (`utf-8-sig`) kodlamasıyla üretilir; Excel, LibreOffice Calc, Google Sheets, DuckDB ve `pandas.read_csv()` ile Türkçe karakter sorunu olmadan doğrudan açılır.
