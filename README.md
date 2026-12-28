# 台灣法定傳染病定義儀表板 (Taiwan Notifiable Diseases Dashboard)

每日自動整理臺灣衛生福利部疾病管制署（Taiwan CDC）公布的「法定傳染病病例定義」與「防治工作手冊」，結構化成資料檔，並發布成網站、RSS 與開放資料 API。

**最後更新日期:** 2026-12-28 11:24

* 🌐 **網站**：<https://drhao.github.io/notifiable_diseases/>（病例定義）、<https://drhao.github.io/notifiable_diseases/manuals.html>（防治工作手冊）、<https://drhao.github.io/notifiable_diseases/updates.html>（更新紀錄）
* 📰 **RSS**：<https://drhao.github.io/notifiable_diseases/feed.xml>

## 內容

* **病例定義儀表板**：各法定傳染病的臨床條件、檢驗條件、流行病學條件、通報定義與疾病分類，附採檢表與原始 PDF 連結。30 天內有異動的疾病會標示「✨ 剛更新」，並標出刪除與新增的段落。
* **防治工作手冊儀表板**：各疾病防治工作手冊的整理。
* **更新紀錄**：疾管署每次修改病例定義，逐條列出原本和現在的條文（2026 年 3 月起）。日期是本站偵測到更新的日子，不是公告日。
* **Claude skill**：把一筆病例交給 Claude，對照通報定義列出可能符合的法定傳染病（見〈[Claude skill：病例通報定義篩檢](#claude-skill病例通報定義篩檢)〉）。

資料每天由排程自動更新；本 repo 只放整理後的成果，擷取與清理資料的程式不公開。

## 資料檔

| 檔案 | 內容 |
|---|---|
| `diseases.json` | 完整病例定義，每種疾病一筆：各條件欄位、採檢表（`sampling_tables`）、原文（`content`）、來源 PDF 網址與更新日期 |
| `disease_manuals.json` | 防治工作手冊 |
| `travel_alerts.json` | 疾病管制署「國際旅遊疫情建議等級」，整理成各疾病、各地區的等級與起訖日期。`to` 是 `null` 表示仍有效 |
| `metadata.json` / `status_report.md` | 最近一次更新的時間與各疾病的擷取狀態 |
| `valuesets/` | 病例定義轉 FHIR ValueSet 的草稿（目前有登革熱），**尚待人工審核** |

資料是自動擷取的，可能有漏字或格式錯誤；引用時請以疾病管制署公告的原始文件為準。

## Claude skill：病例通報定義篩檢

`skill/case-screening/` 是以本專案資料延伸的 Claude skill。把一筆病例資料交給 Claude，它會對照通報定義，列出可能符合的法定傳染病，逐條標示「符合／不符合／資訊不足」，並附上定義原文與來源。

> ⚠️ **結果是依條文字面的篩檢提示，不是診斷，也不是通報判定。** 是否通報由醫師或防疫人員判定，並以疾病管制署最新公告為準。
>
> 🔒 **只使用合成資料或已去識別化的資料。** 病例內容會送到你使用的 Claude 服務，使用真實資料前請先確認所屬機構的規範。

### 安裝

先 clone 本 repo，在 repo 目錄打包（只需 Python 3，不用安裝任何套件）：

```bash
python package_skill.py case-screening
```

會產出 `dist/case-screening.skill`，內附打包當下的定義資料與旅遊警示快照。

* **Claude（網頁版、桌面版）**：在設定的 Skills 頁面上傳 `dist/case-screening.skill`。
* **Claude Code**：解壓縮到個人的 skills 目錄：

    ```bash
    unzip -o dist/case-screening.skill -d ~/.claude/skills/
    ```

    在這個 repo 裡使用 Claude Code 時，skill 會直接讀 repo 的 `diseases.json` 和 `travel_alerts.json`。

### 怎麼問

貼上病歷摘要、口述內容或 FHIR Bundle（JSON），然後：

| 問法 | 例子 | Claude 會做什麼 |
|---|---|---|
| 開放式 | 「這個病例符合哪些法定傳染病的通報定義？」 | 先廣泛挑出候選疾病，再逐條對照原文 |
| 指定疾病 | 「這個病例要通報登革熱，符不符合？」 | 先完整回答登革熱，再列出其他可能符合的疾病 |

可以拿 [`skill/case-screening/examples/synthetic_case_01.json`](skill/case-screening/examples/synthetic_case_01.json)（合成的流感併發重症病例）試用。

### 輸出內容

1. 一句總結。
2. Claude 讀到的病例事實，一行一件，附日期，方便你核對有沒有讀錯。
3. 每個候選疾病一段，依「已符合 → 只差檢驗或資訊 → 可排除」排列：臨床、檢驗、流行病學條件各自的狀態與引用條文、通報定義的結論、還缺哪些檢驗或病史（含要採的檢體與採檢時間）、定義來源與修訂日期。
4. 無法判讀的資料項目，以及上述提醒。

Claude 不會輸出機率或排名。資料裡沒寫的事（旅遊史、檢驗結果等）一律標「資訊不足」，不會自行推測。

### 「流行地區」怎麼判斷

很多定義只寫「流行地區」而沒有指名。這時 skill 會查疾病管制署的[國際旅遊疫情建議等級](https://www.cdc.gov.tw/InternationalEpidemicLevel/Index/NlUwZUNvckRWQ09CbDJkRVFjaExjUT09)：

* 旅遊期間有警示，或旅遊後 90 天內發布且現在仍有效（第一級到第三級都算），「流行地區」這一項標「符合」，並附等級與日期。
* 不在名單上標「資訊不足」，不標「不符合」，因為沒有警示不代表當地沒有流行。
* 警示只針對部分省份、病例卻只寫國家時，會提示要問去了哪一省。
* 條文自己指定依據的（例如 SARS 要經 WHO 宣布），照條文，不用旅遊警示代替。

### 資料從哪裡來

skill 依序使用：環境變數 `TCDC_DISEASES_JSON`、`TCDC_TRAVEL_ALERTS_JSON` 指定的檔案 → 所在 repo 的 `diseases.json`、`travel_alerts.json` → 本 repo 線上最新版（快取一天）→ 打包時內附的快照。用到快照時，Claude 會提醒資料可能不是最新版。

### 不經 Claude，直接用腳本

```bash
python skill/case-screening/scripts/lookup.py index                      # 列出全部疾病
python skill/case-screening/scripts/lookup.py get 登革熱 MERS              # 取出條件原文（可用縮寫）
python skill/case-screening/scripts/lookup.py get 登革熱 --sampling        # 連同採檢表
python skill/case-screening/scripts/lookup.py travel MERS --area 新疆 --date 2026-12-10   # 旅遊地有沒有警示
python skill/case-screening/scripts/lookup.py travel --area 印度          # 該地區所有疾病的警示
python skill/case-screening/scripts/fhir_to_text.py skill/case-screening/examples/synthetic_case_01.json
```

## 開放資料 API

每次更新會把結構化資料以**靜態 JSON** 發布到 <https://drhao.github.io/notifiable_diseases/api/v1/>（純靜態檔、由 CDN 服務，可程式化取用）：

| 端點 | 內容 |
|---|---|
| `api/v1/summary.json` | 精簡清單（名稱／英文名／分類／更新日期）— **建議優先使用** |
| `api/v1/diseases.json` | 完整病例定義 |
| `api/v1/manuals.json` | 完整防治工作手冊 |
| `api/v1/meta.json` | 筆數、產生時間、授權與資料來源 |

請善用 HTTP 快取（CDN 已提供 `ETag`，重複抓取以 `If-None-Match` 取得 `304` 可大幅節省流量）。

## 授權

本 repo 的程式碼（`skill/`、`package_skill.py`）以 [MIT License](LICENSE) 釋出。原始疾病資料來自衛生福利部疾病管制署（Taiwan CDC）公開資訊，其著作權與使用條款依該署規定。
