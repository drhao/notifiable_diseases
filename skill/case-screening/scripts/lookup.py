#!/usr/bin/env python3
"""查詢臺灣法定傳染病病例定義（資料來源：github.com/drhao/notifiable_diseases）。

用法：
  python lookup.py index                 列出所有疾病（名稱、英文名、類別）
  python lookup.py get 登革熱 退伍軍人病   取出指定疾病的條件原文
  python lookup.py get 登革熱 --sampling  連同採檢表（檢體、採檢時間）一起輸出
  python lookup.py get 登革熱 --full      連同完整原文（含採檢事項）一起輸出

資料來源順序：
  1. --data 或環境變數 TCDC_DISEASES_JSON 指定的檔案
  2. skill 放在 notifiable_diseases repo 內時，repo 根目錄的 diseases.json
  3. 線上最新版（下載後快取；內網或離線時自動略過）
  4. skill 內附的快照 data/diseases.json
只使用 Python 標準函式庫。
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

REMOTE = "https://raw.githubusercontent.com/drhao/notifiable_diseases/main/diseases.json"
HERE = Path(__file__).resolve().parent
SNAPSHOT = HERE.parent / "data" / "diseases.json"
SNAPSHOT_DATE = HERE.parent / "data" / "SNAPSHOT_DATE"
REPO_COPY = HERE.parents[2] / "diseases.json"  # skill/<name>/scripts → repo 根目錄
CACHE = Path(os.environ.get("TCDC_CACHE_DIR", Path.home() / ".cache" / "tcdc-notifiable")) / "diseases.json"
CACHE_MAX_AGE = 24 * 3600
FIELDS = ["臨床條件", "檢驗條件", "流行病學條件", "通報定義", "疾病分類"]


def _fresh(path):
    return path.exists() and time.time() - path.stat().st_mtime < CACHE_MAX_AGE


def load(data_arg=None, offline=False):
    """回傳 (records, 來源說明)。"""
    explicit = data_arg or os.environ.get("TCDC_DISEASES_JSON")
    if explicit:
        return json.loads(Path(explicit).read_text(encoding="utf-8")), f"指定檔案 {explicit}"
    if REPO_COPY.exists() and (REPO_COPY.parent / "package_skill.py").exists():
        return json.loads(REPO_COPY.read_text(encoding="utf-8")), "repo 內的 diseases.json"
    if not offline and not _fresh(CACHE):
        try:
            with urllib.request.urlopen(REMOTE, timeout=10) as resp:
                raw = resp.read()
            records = json.loads(raw.decode("utf-8"))
            if isinstance(records, list) and len(records) >= 50:
                CACHE.parent.mkdir(parents=True, exist_ok=True)
                CACHE.write_bytes(raw)
        except Exception:
            pass  # 離線或被擋：改用快取或快照
    if CACHE.exists():
        stamp = time.strftime("%Y-%m-%d", time.localtime(CACHE.stat().st_mtime))
        return json.loads(CACHE.read_text(encoding="utf-8")), f"線上版快取（{stamp} 下載）"
    stamp = SNAPSHOT_DATE.read_text().strip() if SNAPSHOT_DATE.exists() else "日期不明"
    return (json.loads(SNAPSHOT.read_text(encoding="utf-8")),
            f"skill 內附快照（{stamp}），可能不是最新版")


def squash_repeats(text):
    """修掉 PDF 擷取造成的整行重複字元（例：退退退退伍伍伍伍 → 退伍）。"""
    out = []
    for ln in text.split("\n"):
        m = re.findall(r"(.)\1{3}", ln)
        if m and len(m) * 4 >= len(ln.replace(" ", "")) * 0.8:
            ln = re.sub(r"(.)\1{3}", r"\1", ln)
        out.append(ln)
    return "\n".join(out)


def lab_submission_only(r):
    """只有「送驗條件」、沒有病例定義的文件（例：球黴菌症）。"""
    return not (r.get("通報定義") or "").strip() and "送驗條件" in (r.get("content") or "")[:300]


def sampling_text(r):
    """採檢表轉成一列一行的文字；沒有結構化表格時退回採檢事項原文。"""
    tables = r.get("sampling_tables") or []
    if not tables:
        return squash_repeats((r.get("檢體採檢送驗事項") or "").strip())
    out = []
    for t in tables:
        out.append("｜".join(t.get("columns") or []))
        out.extend("｜".join(" ".join((c or "—").split()) for c in row) for row in t.get("rows") or [])
        out.append("")
    return "\n".join(out).strip()


def norm(s):
    return re.sub(r"[\s()（）/／\-]", "", s or "").lower()


# 常用縮寫、俗稱 → 資料中的正式名稱。查名稱和英文名都對不上時才會用到。
ALIASES = {
    "MERS": ["中東呼吸症候群冠狀病毒感染症"], "MERS-CoV": ["中東呼吸症候群冠狀病毒感染症"],
    "SARS": ["嚴重急性呼吸道症候群"],
    "COVID-19": ["新冠併發重症"], "新冠肺炎": ["新冠併發重症"], "嚴重特殊傳染性肺炎": ["新冠併發重症"],
    "HIV": ["人類免疫缺乏病毒(愛滋病毒)感染"],
    "愛滋病": ["人類免疫缺乏病毒(愛滋病毒)感染", "後天免疫缺乏症候群"],
    "TB": ["結核病"], "肺結核": ["結核病"],
    "MDR-TB": ["多重抗藥性結核病"], "MDRTB": ["多重抗藥性結核病"],
    "CJD": ["庫賈氏病"], "vCJD": ["庫賈氏病"],
    "IPD": ["侵襲性肺炎鏈球菌感染症"], "Hib": ["侵襲性b型嗜血桿菌感染症"],
    "EHEC": ["腸道出血性大腸桿菌感染症"], "STEC": ["腸道出血性大腸桿菌感染症"],
    "O157": ["腸道出血性大腸桿菌感染症"],
    "AFP": ["小兒麻痺症/急性無力肢體麻痺"], "Polio": ["小兒麻痺症/急性無力肢體麻痺"],
    "HAV": ["急性病毒性A型肝炎"], "A肝": ["急性病毒性A型肝炎"],
    "HBV": ["急性病毒性B型肝炎"], "B肝": ["急性病毒性B型肝炎"],
    "HCV": ["急性病毒性C型肝炎"], "C肝": ["急性病毒性C型肝炎"],
    "HDV": ["急性病毒性D型肝炎"], "D肝": ["急性病毒性D型肝炎"],
    "HEV": ["急性病毒性E型肝炎"], "E肝": ["急性病毒性E型肝炎"],
    "JE": ["日本腦炎"], "CRS": ["先天性德國麻疹症候群"],
    "猴痘": ["M痘"], "Monkeypox": ["M痘"],
    "EV71": ["腸病毒感染併發重症"],
    "禽流感": ["新型A型流感"], "H5N1": ["新型A型流感"], "H7N9": ["新型A型流感"],
    "痲瘋": ["漢生病"], "麻瘋": ["漢生病"], "Leprosy": ["漢生病"],
    "腦膜炎雙球菌": ["流行性腦脊髓膜炎"],
}
_ALIASES = {norm(k): v for k, v in ALIASES.items()}


def find(records, query):
    q = norm(query)
    exact = [r for r in records if q in (norm(r["name"]), norm(r.get("english_name")))]
    if exact:
        return exact
    targets = _ALIASES.get(q)
    if targets:
        hits = [r for r in records if r["name"] in targets]
        if hits:
            return hits
    return [r for r in records if q and (q in norm(r["name"]) or q in norm(r.get("english_name")))]


def cmd_index(records, source):
    print(f"# 法定傳染病索引（{len(records)} 筆；資料：{source}）")
    cat = None
    for r in records:
        if r.get("source_category") != cat:
            cat = r.get("source_category")
            print(f"\n## {cat}")
        en = r.get("english_name")
        print(f"- {r['name']}" + (f"（{en}）" if en else ""))


def cmd_get(records, source, names, full, sampling=False):
    missing = []
    for name in names:
        hits = find(records, name)
        if not hits:
            missing.append(name)
            continue
        for r in hits:
            en = r.get("english_name")
            print(f"# {r['name']}" + (f"（{en}）" if en else ""))
            print(f"類別：{r.get('source_category')}")
            print(f"來源：{r.get('actual_pdf_url') or r.get('url')}")
            rev, d = r.get("revision_date"), r.get("last_pdf_update")
            if rev:
                print(f"文件修訂日期：{rev}")
            elif d:
                print(f"修訂日期：未記錄。repo 於 {d} 偵測到 PDF 異動（不等於文件修訂日期）")
            else:
                print("修訂日期：未記錄，引用時請以來源 PDF 為準")
            if lab_submission_only(r):
                print("\n[注意] 這份文件只有「送驗條件」，不是通報定義。"
                      "它只說明何時可以送驗，不能據以判斷是否符合通報定義。")
            empty = []
            for f in FIELDS:
                v = squash_repeats((r.get(f) or "").strip())
                if v:
                    print(f"\n## {f}\n{v}")
                else:
                    empty.append(f)
            if empty and not lab_submission_only(r):
                print(f"\n[注意] 下列欄位在資料中是空的：{'、'.join(empty)}。"
                      "可能是解析失敗或文件格式不同，請看完整原文。")
            if sampling and not full:
                print(f"\n## 採檢表\n{sampling_text(r) or '（文件沒有採檢事項）'}")
            if full or (len(empty) >= 3 and not lab_submission_only(r)):
                print(f"\n## 完整原文\n{squash_repeats(r.get('content') or '')}")
            print("\n" + "-" * 40)
    if missing:
        print(f"[查無資料] {'、'.join(missing)}。請用 index 確認疾病名稱。")
    print(f"（資料：{source}）")
    return 1 if missing else 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--data", help="diseases.json 的路徑")
    p.add_argument("--offline", action="store_true", help="不連線，只用快取或內附快照")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("index")
    g = sub.add_parser("get")
    g.add_argument("names", nargs="+")
    g.add_argument("--sampling", action="store_true", help="同時輸出採檢表（檢體、採檢時間）")
    g.add_argument("--full", action="store_true", help="同時輸出完整原文")
    a = p.parse_args(argv)
    records, source = load(a.data, a.offline)
    if a.cmd == "index":
        cmd_index(records, source)
        return 0
    return cmd_get(records, source, a.names, a.full, a.sampling)


if __name__ == "__main__":
    sys.exit(main())
