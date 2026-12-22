#!/usr/bin/env python3
"""查詢臺灣法定傳染病病例定義與旅遊警示（資料來源：github.com/drhao/notifiable_diseases）。

用法：
  python lookup.py index                 列出所有疾病（名稱、英文名、類別）
  python lookup.py get 登革熱 退伍軍人病   取出指定疾病的條件原文
  python lookup.py get 登革熱 --sampling  連同採檢表（檢體、採檢時間）一起輸出
  python lookup.py get 登革熱 --full      連同完整原文（含採檢事項）一起輸出
  python lookup.py travel MERS --area 新疆 --date 2026-12-10
                                         旅遊地是否在疾管署旅遊警示名單上
  python lookup.py travel --area 印度     該地區所有疾病的警示
  python lookup.py travel MERS           該疾病目前有警示的地區

資料來源順序（病例定義 diseases.json、旅遊警示 travel_alerts.json 相同）：
  1. --data／--alerts 或環境變數 TCDC_DISEASES_JSON／TCDC_TRAVEL_ALERTS_JSON 指定的檔案
  2. skill 放在 notifiable_diseases repo 內時，repo 根目錄的檔案
  3. 線上最新版（下載後快取；內網或離線時自動略過）
  4. skill 內附的快照 data/
只使用 Python 標準函式庫。
"""
import argparse
import datetime
import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

REMOTE = "https://raw.githubusercontent.com/drhao/notifiable_diseases/main/"
HERE = Path(__file__).resolve().parent
SNAPSHOT_DIR = HERE.parent / "data"
REPO_ROOT = HERE.parents[2] if len(HERE.parents) > 2 else HERE  # skill/<name>/scripts → repo 根目錄
CACHE_DIR = Path(os.environ.get("TCDC_CACHE_DIR", Path.home() / ".cache" / "tcdc-notifiable"))
CACHE_MAX_AGE = 24 * 3600
FIELDS = ["臨床條件", "檢驗條件", "流行病學條件", "通報定義", "疾病分類"]


def _fresh(path):
    return path.exists() and time.time() - path.stat().st_mtime < CACHE_MAX_AGE


def _load(filename, explicit, offline, valid):
    """依來源順序讀 JSON，回傳 (資料, 來源說明)。"""
    if explicit:
        return json.loads(Path(explicit).read_text(encoding="utf-8")), f"指定檔案 {explicit}"
    if (REPO_ROOT / filename).exists() and (REPO_ROOT / "package_skill.py").exists():
        return json.loads((REPO_ROOT / filename).read_text(encoding="utf-8")), f"repo 內的 {filename}"
    cache = CACHE_DIR / filename
    if not offline and not _fresh(cache):
        try:
            with urllib.request.urlopen(REMOTE + filename, timeout=10) as resp:
                raw = resp.read()
            if valid(json.loads(raw.decode("utf-8"))):
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_bytes(raw)
        except Exception:
            pass  # 離線或被擋：改用快取或快照
    if cache.exists():
        stamp = time.strftime("%Y-%m-%d", time.localtime(cache.stat().st_mtime))
        return json.loads(cache.read_text(encoding="utf-8")), f"線上版快取（{stamp} 下載）"
    stamp_file = SNAPSHOT_DIR / "SNAPSHOT_DATE"
    stamp = stamp_file.read_text().strip() if stamp_file.exists() else "日期不明"
    return (json.loads((SNAPSHOT_DIR / filename).read_text(encoding="utf-8")),
            f"skill 內附快照（{stamp}），可能不是最新版")


def load(data_arg=None, offline=False):
    """病例定義：回傳 (records, 來源說明)。"""
    return _load("diseases.json", data_arg or os.environ.get("TCDC_DISEASES_JSON"), offline,
                 lambda d: isinstance(d, list) and len(d) >= 50)


def load_alerts(alerts_arg=None, offline=False):
    """旅遊警示：回傳 (資料, 來源說明)。"""
    return _load("travel_alerts.json", alerts_arg or os.environ.get("TCDC_TRAVEL_ALERTS_JSON"), offline,
                 lambda d: isinstance(d, dict) and bool(d.get("alerts")) and bool(d.get("places")))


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


# ---- 旅遊警示 ----

TAIPEI = datetime.timezone(datetime.timedelta(hours=8))
TAIWAN = {"台灣", "taiwan", "tw", "twn", "中華民國", "本土", "國內"}
LATE_DAYS = 90    # 旅遊結束後超過這個天數才發布的警示，不拿來回推當時的疫情
STALE_DAYS = 7


def norm_place(s):
    return re.sub(r"[\s,，、.．·'’\-]", "", (s or "").replace("臺", "台").replace("（", "(").replace("）", ")")).lower()


def place_label(places, pid):
    p = places[pid]
    return f"{places[p['country']]['name']} {p['name']}" if p.get("country") else p["name"]


def find_places(places, query):
    """地名 → place id 清單。只接受完全相符，不猜；同名的全部回傳（例：喬治亞）。"""
    q = norm_place(query)
    if not q:
        return []
    index = {}
    for pid, p in places.items():
        for n in (pid, p["name"], *p["aliases"]):
            index.setdefault(norm_place(n), set()).add(pid)
    if q in index:
        return sorted(index[q])
    # 「中國新疆」「美國德州」：國名接行政區
    hits = set()
    for n, pids in index.items():
        if n and q.startswith(n):
            rest = index.get(q[len(n):], set())
            hits |= {r for r in rest if places[r].get("country") in pids}
    return sorted(hits)


def _days(a, b):
    return (datetime.date.fromisoformat(b) - datetime.date.fromisoformat(a)).days


def match_periods(periods, start, end, today):
    """從同一地點的警示期間挑出可採用的一筆，回傳 (狀態, 期間)。

    during：旅遊期間內有效；now：旅遊後才發布、現在有效；
    late：現在有效，但發布日離旅遊太久；past：旅遊前就已解除；none：沒有紀錄。
    沒有旅遊日期時只比對現在有效的（now）。
    """
    known = [p for p in periods if p["from"] <= today]
    current = [p for p in known if p["to"] is None or p["to"] > today]
    if start:
        during = [p for p in known if p["from"] <= end and (p["to"] is None or p["to"] > start)]
        if during:
            return "during", max(during, key=lambda p: (p["level"], p["from"]))
        after = [p for p in current if p["from"] > end]
        if after:
            p = min(after, key=lambda p: p["from"])
            return ("now" if _days(end, p["from"]) <= LATE_DAYS else "late"), p
    elif current:
        return "now", current[0]
    if known:
        return "past", max(known, key=lambda p: p["from"])
    return "none", None


def describe(data, p):
    until = "至今有效" if p["to"] is None else f"有效到 {p['to']}（當日調整或解除）"
    issued = f"，最近一次發布 {p['issued']}" if p.get("issued", p["from"]) != p["from"] else ""
    return f"{data['levels'][str(p['level'])]}，{p['from']} 起{issued}，{until}"


def verdict(data, disease, pid, start, end, today):
    """一個疾病 × 一個地點的判斷，回傳 (可否採用, 說明)。"""
    places = data["places"]
    country = places[pid].get("country")
    mine = [a for a in data["alerts"] if a["disease"] == disease]
    # 全國性警示涵蓋底下的行政區
    state, p = match_periods([a for a in mine if a["place"] in (pid, country)], start, end, today)
    if state == "during":
        return True, f"旅遊期間在警示名單上：{describe(data, p)}"
    if state == "now":
        when = "旅遊時還沒有警示，之後才發布" if start else "未提供旅遊日期，以現在有效的警示比對"
        return True, f"{when}：{describe(data, p)}"
    if not country:
        regions = []
        for r in sorted({a["place"] for a in mine if places[a["place"]].get("country") == pid}):
            s, rp = match_periods([a for a in mine if a["place"] == r], start, end, today)
            if s in ("during", "now"):
                regions.append(f"{places[r]['name']}（{describe(data, rp)}）")
        if regions:
            return None, ("警示只針對部分行政區，要先確認去了哪裡：" + "；".join(regions))
    if state == "late":
        return False, f"警示在旅遊結束 {LATE_DAYS} 天後才發布，不能代表當時的疫情：{describe(data, p)}"
    if state == "past":
        return False, f"旅遊時不在名單上。過去的紀錄：{describe(data, p)}"
    return False, "不在警示名單上"


def cmd_travel(records, source, data, alert_source, name=None, areas=(), dates=(), today=None):
    today = today or datetime.datetime.now(TAIPEI).date().isoformat()
    places, code = data["places"], 0
    start, end = (min(dates), max(dates)) if dates else (None, None)
    foot = [f"來源：{data['source']} {data['page']}",
            f"（警示資料：{alert_source}，{data['checked']} 向疾管署確認）"]
    if _days(data["checked"], today) > STALE_DAYS:
        foot.append(f"[注意] 警示資料已 {_days(data['checked'], today)} 天沒有更新，引用時要註明。")

    diseases = []
    if name:
        diseases = find(records, name)
        if not diseases:
            print(f"[查無資料] {name}。請用 index 確認疾病名稱。")
            return 1
    if start:
        print(f"旅遊日期：{start}" + (f" 至 {end}" if end != start else "") + "\n")

    if not areas:
        for r in diseases:
            now = [a for a in data["alerts"] if a["disease"] == r["name"]
                   and match_periods([a], None, None, today)[0] == "now"]
            now.sort(key=lambda a: (-a["level"], place_label(places, a["place"])))
            print(f"# {r['name']}：目前 {len(now)} 個地區有警示")
            for a in now:
                print(f"- {place_label(places, a['place'])}：{describe(data, a)}")
            if not now:
                print("沒有警示不代表沒有流行地區，「流行地區」條件標資訊不足。")
            print()
        print("\n".join(foot))
        return 0

    shown = set()   # 同一疾病的條文只印一次
    for area in areas:
        if norm_place(area) in TAIWAN:
            print(f"# {area}\n旅遊警示只列國外地區，不能用來判斷臺灣本土有沒有流行。\n")
            continue
        pids = find_places(places, area)
        if not pids:
            print(f"# {area}\n[無法辨識的地名] 請改用國名或一級行政區（省、州）；城市要先換成所在的國家或省。"
                  "這不代表當地不在名單上。\n")
            code = 1
            continue
        if len(pids) > 1:
            print(f"[同名地區] {area} 可能是：{'、'.join(place_label(places, p) for p in pids)}。請確認是哪一個。\n")
        for pid in pids:
            label = place_label(places, pid)
            if diseases:
                for r in diseases:
                    ok, why = verdict(data, r["name"], pid, start, end, today)
                    print(f"# {r['name']} × {label}\n{why}")
                    epi = squash_repeats((r.get("流行病學條件") or "").strip())
                    if not re.search("地區|疫區|國家", epi):
                        print("「流行地區」：定義沒有這項條件，警示只供參考。")
                    elif "WHO" in epi:
                        print("「流行地區」：資訊不足。條文指定以 WHO 的公布為準，旅遊警示不能代替，要另外查 WHO。")
                    else:
                        print("「流行地區」：" + ("符合（依疾管署旅遊警示）" if ok else "資訊不足（不可標為不符合）"))
                    if epi and r["name"] not in shown:
                        shown.add(r["name"])
                        print(f"\n流行病學條件原文（期限、接觸史等其他要求仍要逐項對照）：\n{epi}")
                    print()
            else:
                print(f"# {label}：各疾病的旅遊警示")
                lines = []
                for d in sorted({a["disease"] for a in data["alerts"]}):
                    ok, why = verdict(data, d, pid, start, end, today)
                    if ok is not False:
                        lines.append(f"- {d}：{why}")
                print("\n".join(lines) if lines else "沒有任何疾病的警示。這不代表當地沒有流行。")
                print()
    print("\n".join(foot))
    if diseases:
        print(f"（病例定義：{source}）")
    return code


def iso_date(s):
    try:
        return datetime.date.fromisoformat(s).isoformat()
    except ValueError:
        raise argparse.ArgumentTypeError(f"日期要寫成 YYYY-MM-DD：{s}")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--data", help="diseases.json 的路徑")
    p.add_argument("--alerts", help="travel_alerts.json 的路徑")
    p.add_argument("--offline", action="store_true", help="不連線，只用快取或內附快照")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("index")
    g = sub.add_parser("get")
    g.add_argument("names", nargs="+")
    g.add_argument("--sampling", action="store_true", help="同時輸出採檢表（檢體、採檢時間）")
    g.add_argument("--full", action="store_true", help="同時輸出完整原文")
    t = sub.add_parser("travel", help="旅遊地是否在疾管署旅遊警示名單上")
    t.add_argument("name", nargs="?", help="疾病；省略時列出該地區所有疾病的警示")
    t.add_argument("--area", nargs="+", default=[], help="國家或一級行政區，可多個")
    t.add_argument("--date", nargs="+", default=[], type=iso_date, metavar="YYYY-MM-DD",
                   help="旅遊日期；給兩個就是起訖")
    a = p.parse_args(argv)
    if a.cmd == "travel":
        if not a.name and not a.area:
            t.error("至少要給疾病或 --area")
        if len(a.date) > 2:
            t.error("--date 最多兩個（起、訖）")
        try:
            data, alert_source = load_alerts(a.alerts, a.offline)
        except FileNotFoundError:
            print("[沒有旅遊警示資料] 離線而且沒有快照，「流行地區」條件標資訊不足。")
            return 1
    records, source = load(a.data, a.offline)
    if a.cmd == "travel":
        return cmd_travel(records, source, data, alert_source, a.name, a.area, a.date)
    if a.cmd == "index":
        cmd_index(records, source)
        return 0
    return cmd_get(records, source, a.names, a.full, a.sampling)


if __name__ == "__main__":
    sys.exit(main())
