---
name: definition-to-valueset
description: 把 diseases.json 中單一法定傳染病的病例定義原文（臨床條件、檢驗條件）轉成 FHIR ValueSet 草稿、logic.json 與 review.md，供人工審核。使用者要求「定義轉編碼」、為某疾病產生 ValueSet／SNOMED CT／LOINC 對應時使用。一次只做一個疾病。
---

# 定義轉編碼（definition-to-valueset）

把一個疾病的病例定義條文轉成可審核的編碼草稿。產出是**草稿**，目的是讓審核者省下查碼的時間，不是取代審核。

這個 skill 不屬於每日 workflow：不會被排程執行，也不寫入 `diseases.json`（只讀）。

## 開始前

1. repo 根目錄有 `AGENTS.md` 時先讀（公開 repo 沒有這個檔，略過即可）。
2. 設定兩個環境變數（都沒有預設值，未設定時腳本會直接報錯）：

   | 變數 | 用途 |
   |---|---|
   | `TX_SERVER_URL` | FHIR R4 術語伺服器的 base URL，需同時提供 SNOMED CT 與 LOINC |
   | `VALUESET_CANONICAL_BASE` | ValueSet `url` 的 canonical 前綴 |

3. 需要 `requests`（已在 `requirements.txt`）。所有指令都從 repo 根目錄執行。

## 硬性規則

違反任何一條，`build.py` 都會拒絕輸出。

- **代碼只能來自 `tx.py` 的查詢結果。** 不得憑記憶填寫代碼、顯示名稱或版本，就算很確定也一樣。`review.md` 裡列的候選代碼同樣要查得到。
- **每個選定代碼都要 `$validate-code` 通過**，且 lookup 顯示為有效（非 inactive／DEPRECATED）。
- **每次查詢都加 `--evidence valuesets/<疾病>/tx_evidence.jsonl`。** 這份紀錄是 `build.py` 判斷代碼出處的唯一依據，不要手動編輯。
- **ValueSet 記錄條文原句、來源 URL、pdf_hash。** `clause` 必須是該段條文的逐字摘錄（只容許空白與換行差異）。
- **臨床條件用 SNOMED CT，檢驗項目用 LOINC。** LOINC 只能用檢驗項目碼（`12345-6` 形式），不能用 Part（`LP…`）或 Answer（`LA…`）。
- **判讀不進值集。** 陽性、陽轉、效價上升、鑑定出的病原體，一律寫在 `logic.json`。
- **不確定就不編碼。** 流行病學條件、「醫師高度懷疑」之類的判斷、查不到的概念、無法取捨的對應，全部寫進 `review.md`，不要勉強塞一個相近的代碼。

## 流程

### a. 讀定義原文

從 `diseases.json` 取出該疾病的 `臨床條件`、`檢驗條件`、`流行病學條件`、`通報定義`、`疾病分類`，以及 `url`、`actual_pdf_url`、`pdf_hash`、`last_pdf_update`。

原文是 PDF 擷取的文字，會有斷行、表格錯位。條文讀不通時，在 `review.md` 註明，不要自行補字。

### b. 拆解成最小概念，寫 `logic.json`

把臨床條件與檢驗條件逐項拆到不能再拆：`頭痛/後眼窩痛/肌肉痛` 是三個概念；`腹部疼痛及壓痛` 是兩個概念加一個 AND。

值集的切法：**條文的每一項（一）（二）…各一個 ValueSet**。同一項裡以「/」「或」並列的概念放在同一個值集（值集成員本身就是 OR）；以「及」「伴隨」連接的拆成不同值集，用 `all` 組合。不同條文用到同一組檢驗項目時共用一個值集（例如急性期與成對血清都用 IgM 值集，差別在判讀）。

`logic.json` 的節點只有這幾種，每個節點恰好是其中一種：

```json
{"all": [ ... ]}
{"any": [ ... ]}
{"atLeast": 2, "of": [ ... ]}
{"valueset": "<id>", "interpretation": { ... }}
{"ref": "conditions.laboratory.items.4"}
{"manual": "R5", "text": "<條文原句>"}
```

- 任何節點都可以加 `label`（條文項目）與 `review`（`["R3"]`，指向 `review.md` 的章節）。
- 檢驗條件的 `valueset` 節點**必須**有 `interpretation`；其中若需要代碼（例如鑑定出的病原體），放在 `codings`，一樣要查詢並驗證過。
- `conditions.<名稱>` 要帶 `section` 與完整的 `source_text`；檢驗條件用 `items` 逐項列出並各自帶 `text`。
- `classification` 用 `ref` 組合出通報定義、可能／極可能／確定病例。
- `source.pdf_hash` 要等於 `diseases.json` 當下的值。日後定義改版時，`build.py` 會因為 hash 不符而擋下過期的草稿。

> 切法的決定（2026-12-16）：目前維持「條文每一項一個」。隨著完成的疾病變多，若同一個症狀概念（如頭痛、發燒）在多個疾病重複出現，再與使用者討論是否改成「每個概念一個」以便跨疾病共用。做新疾病時若發現與既有值集的概念重複，在回報中列出，不要自行改切法。

完整範例見 `valuesets/登革熱/logic.json`。

### c. 用 `tx.py` 查候選代碼

```bash
python skill/definition-to-valueset/scripts/tx.py --evidence valuesets/<疾病>/tx_evidence.jsonl search snomed "retro-orbital pain" --ecl="<404684003"
```

```bash
python skill/definition-to-valueset/scripts/tx.py --evidence valuesets/<疾病>/tx_evidence.jsonl search loinc "dengue virus NS1 Ag"
```

```bash
python skill/definition-to-valueset/scripts/tx.py --evidence valuesets/<疾病>/tx_evidence.jsonl lookup loinc 91064-6
```

查詢要點：

- 條文是中文，搜尋用英文醫學詞彙。一個概念多試幾個同義詞（myalgia／muscle pain）。
- SNOMED 臨床概念加 `--ecl="<404684003"`（Clinical finding 的子孫）可濾掉大量雜訊；病原體用 `<410607006`。
- 文字搜尋通常要所有字詞都命中，查不到時把詞縮短再試；多試幾種仍查不到，就是「查不到」，寫進 `review.md`。
- LOINC 預設只回傳檢驗項目碼。選定前一律 `lookup`，看 `STATUS`、`SYSTEM`（檢體）、`SCALE_TYP`、`METHOD_TYP` 是否符合條文。
- 排除：狀態為 TRIAL／DEPRECATED 的項目、多病原合併項目、套組（panel）、捐血篩檢項目、檢體別與條文不符的項目。排除了什麼、為什麼，寫進 `review.md`。

### d. 驗證每個選定代碼

```bash
python skill/definition-to-valueset/scripts/tx.py --evidence valuesets/<疾病>/tx_evidence.jsonl validate snomed 386661006 --display "Fever"
```

`--display` 用 lookup 回傳的顯示名稱。回傳 `result: false`（exit code 1）的代碼不能用。

### e. 寫 `mapping.json`

`valuesets/<疾病>/mapping.json` 只記錄「哪個條文選了哪些代碼」。不寫顯示名稱與版本，`build.py` 會從驗證紀錄帶入。

```json
{
  "disease": "登革熱",
  "valuesets": [
    {
      "id": "dengue-clinical-pain",
      "name": "DengueClinicalPain",
      "title": "登革熱臨床條件（一）：頭痛／後眼窩痛／肌肉痛／關節痛／骨頭痛",
      "section": "臨床條件",
      "clause": "（一） 頭痛/後眼窩痛/肌肉痛/關節痛/骨頭痛",
      "system": "snomed",
      "concepts": [{"code": "25064002", "term": "頭痛"}],
      "note": "（選填）給審核者的一句話"
    }
  ]
}
```

`term` 是這個代碼對應的條文用語，必須出現在該段條文中。

### f. 寫 `review.md`

每個需要人決定的事項一節，標題用 `### R<n> <主題>`，`logic.json` 以 `manual` 或 `review` 指過來。每節寫清楚：條文原句、做了什麼或為什麼沒做、試過哪些搜尋詞、有哪些候選代碼未收。

一定要進 `review.md` 的：

- 流行病學條件（全部）
- 「醫師高度懷疑」等臨床判斷
- 查不到對應概念的條文
- 有多個候選而無法取捨的對應
- 條文裡的數值門檻、時間條件、趨勢變化（值集表達不了的部分）
- 行政性但書（限流行區、限認可實驗室）
- 被排除的代碼與理由

### g. 組出 ValueSet 並檢查

```bash
python skill/definition-to-valueset/scripts/build.py <疾病>
```

通過才會寫出 `valuesets/<疾病>/ValueSet-<id>.json`。有任何問題會逐條列出且不寫檔；修正 `mapping.json`／`logic.json`／`review.md` 或補查詢後重跑。只想檢查不寫檔時加 `--check-only`。

### h. 停下來回報

一次只做一個疾病。完成後回報三件事，等使用者確認再做下一個：

1. 查到並選用的代碼（依值集列出）
2. `review.md` 的內容
3. 遇到的問題（查不到的概念、伺服器限制、條文本身的疑義）

## 產出

```
valuesets/<疾病>/
  ValueSet-<id>.json   每個條文項目一個（build.py 產生，勿手改）
  logic.json           AND／OR 結構與判讀
  review.md            人工審核清單
  mapping.json         條文 → 代碼的選擇（build.py 的輸入）
  tx_evidence.jsonl    術語伺服器查詢紀錄（tx.py 產生，勿手改）
```

## 測試

```bash
python -m pytest skill/definition-to-valueset/tests -q
```

全部離線執行。`tx.py` 的解析函式是純函式，測試用 `tests/fixtures/` 裡存檔的伺服器回應。要更新 fixture 時用 `tx.py --save-raw <路徑>` 重新擷取。
