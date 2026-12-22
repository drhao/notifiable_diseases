#!/usr/bin/env python3
"""把 FHIR Bundle（或單一資源、資源陣列）轉成一行一筆的文字摘要。

用法：
  python fhir_to_text.py case.json
  cat case.json | python fhir_to_text.py -

只取事實，不做判斷。代碼一律保留在括號內，方便回頭核對。
沒有 display 文字的代碼會標成「無文字說明」，不要自行猜測它的意思。
只使用 Python 標準函式庫。
"""
import json
import sys

SYSTEMS = {"http://snomed.info/sct": "SNOMED", "http://loinc.org": "LOINC",
           "http://hl7.org/fhir/sid/icd-10": "ICD-10", "http://hl7.org/fhir/sid/icd-10-cm": "ICD-10-CM"}


def concept(cc):
    """CodeableConcept → '文字 [系統 代碼]'。"""
    if not cc:
        return "未記錄"
    codings = cc.get("coding") or []
    text = cc.get("text") or next((c.get("display") for c in codings if c.get("display")), None)
    tags = [f"{SYSTEMS.get(c.get('system'), c.get('system') or '?')} {c['code']}" for c in codings if c.get("code")]
    label = text or "無文字說明"
    return f"{label} [{'; '.join(tags)}]" if tags else label


def when(r, *keys):
    for k in keys:
        v = r.get(k)
        if isinstance(v, dict):
            v = v.get("start") or v.get("end")
        if v:
            return str(v)[:10]
    return "日期未記錄"


def value(o):
    if "valueQuantity" in o:
        q = o["valueQuantity"]
        return f"{q.get('comparator', '')}{q.get('value')} {q.get('unit') or q.get('code') or ''}".strip()
    if "valueCodeableConcept" in o:
        return concept(o["valueCodeableConcept"])
    for k in ("valueString", "valueBoolean", "valueInteger", "valueDateTime"):
        if k in o:
            return str(o[k])
    if o.get("dataAbsentReason"):
        return f"無結果（{concept(o['dataAbsentReason'])}）"
    return "無結果值"


def describe(r):
    t = r.get("resourceType")
    if t == "Patient":
        dead = "；已死亡" if r.get("deceasedBoolean") or r.get("deceasedDateTime") else ""
        return f"病人：性別 {r.get('gender', '未記錄')}，出生 {r.get('birthDate', '未記錄')}{dead}"
    if t == "Encounter":
        cls = r.get("class") or {}
        cls = cls.get("display") or cls.get("code") or "未記錄"
        types = "、".join(concept(x) for x in r.get("type") or [])
        return f"就醫：{cls}" + (f"，{types}" if types else "") + f"，{when(r, 'period')}"
    if t == "Condition":
        st = (r.get("verificationStatus") or {}).get("coding", [{}])[0].get("code")
        flag = f"（{st}）" if st and st != "confirmed" else ""
        return f"診斷或症狀{flag}：{concept(r.get('code'))}，發生 {when(r, 'onsetDateTime', 'onsetPeriod', 'recordedDate')}"
    if t == "Observation":
        interp = "、".join(concept(x) for x in r.get("interpretation") or [])
        st = r.get("status")
        tail = f"，判讀 {interp}" if interp else ""
        tail += f"，狀態 {st}" if st and st != "final" else ""
        return f"檢驗或觀察：{concept(r.get('code'))}，結果 {value(r)}{tail}，{when(r, 'effectiveDateTime', 'effectivePeriod', 'issued')}"
    if t == "Procedure":
        return f"處置：{concept(r.get('code'))}，{when(r, 'performedDateTime', 'performedPeriod')}"
    if t in ("MedicationRequest", "MedicationAdministration", "MedicationStatement"):
        return f"用藥：{concept(r.get('medicationCodeableConcept'))}，{when(r, 'authoredOn', 'effectiveDateTime', 'effectivePeriod')}"
    if t == "Immunization":
        return f"疫苗：{concept(r.get('vaccineCode'))}，{when(r, 'occurrenceDateTime')}"
    if t == "Specimen":
        return f"檢體：{concept(r.get('type'))}，採檢 {when(r.get('collection') or {}, 'collectedDateTime', 'collectedPeriod')}"
    if t == "DiagnosticReport":
        return f"報告：{concept(r.get('code'))}，結論 {r.get('conclusion') or '未記錄'}，{when(r, 'effectiveDateTime', 'issued')}"
    return None


def resources(doc):
    if isinstance(doc, list):
        return doc
    if doc.get("resourceType") == "Bundle":
        return [e["resource"] for e in doc.get("entry") or [] if "resource" in e]
    return [doc]


def to_text(doc):
    lines, skipped = [], {}
    for r in resources(doc):
        line = describe(r)
        if line:
            lines.append(line)
        else:
            k = r.get("resourceType", "?")
            skipped[k] = skipped.get(k, 0) + 1
    if skipped:
        lines.append("（未轉換的資源：" + "、".join(f"{k}×{n}" for k, n in skipped.items()) + "）")
    return "\n".join(lines)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print(__doc__)
        return 2
    raw = sys.stdin.read() if argv[0] == "-" else open(argv[0], encoding="utf-8").read()
    print(to_text(json.loads(raw)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
