"""
build.py - Assemble and check the FHIR ValueSet drafts for one disease.

Inputs, all under valuesets/<disease>/ :

    mapping.json        which codes were chosen for which clause (hand-written
                        by the skill run; codes + the source term only)
    tx_evidence.jsonl   audit log appended by `tx.py --evidence`
    logic.json          AND/OR structure + result interpretation (hand-written)
    review.md           everything a human must decide (hand-written)

plus the definition record in diseases.json (read-only: this script never
writes to diseases.json).

Outputs: one ValueSet-<id>.json per mapping entry.

The script is the mechanical guard for the skill's hard rules. It refuses to
write anything unless:

  * every code appears in a tx.py search/lookup result AND has a passing
    $validate-code record (so no code can be typed in from memory);
  * displays and code-system versions are taken from the server's validation
    answer, never from the mapping file;
  * every `clause` is a verbatim excerpt of the stated section of the
    definition text;
  * each ValueSet carries the clause, the source URLs and the pdf_hash;
  * logic.json only references ValueSets that exist, gives every lab leaf an
    interpretation, and points every non-codable node at a review.md section.

All check_*/build_* functions are pure (data in, data/problems out); only
main() touches the filesystem.
"""
import os
import re
import sys
import json
import logging
import argparse
from datetime import date

logger = logging.getLogger(__name__)

ENV_CANONICAL = "VALUESET_CANONICAL_BASE"

SYSTEMS = {"snomed": "http://snomed.info/sct", "loinc": "http://loinc.org"}
# Which code system each definition section must be coded in.
SECTION_SYSTEM = {"臨床條件": "snomed", "檢驗條件": "loinc"}

EXT_SOURCE_REFERENCE = "http://hl7.org/fhir/StructureDefinition/valueset-sourceReference"
_ID_RE = re.compile(r"^[A-Za-z0-9\-.]{1,64}$")
_NAME_RE = re.compile(r"^[A-Z][A-Za-z0-9_]{0,254}$")
_LOINC_TERM = re.compile(r"^\d{1,7}-\d$")

LOGIC_GROUP_KEYS = ("all", "any", "atLeast")


# --------------------------------------------------------------------------
# Pure helpers
# --------------------------------------------------------------------------

def squash(text):
    """Drop all whitespace: PDF text is hard-wrapped, so compare without it."""
    return re.sub(r"\s+", "", text or "")


def find_disease(diseases, name):
    for record in diseases or []:
        if record.get("name") == name:
            return record
    return None


def parse_evidence_lines(lines):
    """Parse tx_evidence.jsonl content into a list of records (bad lines skipped)."""
    records = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            logger.warning("Skipping unparseable evidence line: %.60s", line)
    return records


def index_evidence(records):
    """
    Reduce the audit log to what the checks need:

      seen       {(system, code)} returned by a search, or found by a lookup
      inactive   {(system, code)} a lookup reported as inactive/deprecated
      validated  {(system, code): {"display", "version"}} from the LATEST
                 $validate-code record per code (a later failure overrides an
                 earlier pass)
      failed     {(system, code): message} latest validation was a failure
      servers    set of server URLs used
    """
    seen, inactive, validated, failed, servers = set(), set(), {}, {}, set()
    for rec in records:
        op, result = rec.get("op"), rec.get("result") or {}
        params = rec.get("params") or {}
        if rec.get("server"):
            servers.add(rec["server"])
        if op == "search":
            for c in result.get("codes", []) or []:
                seen.add((c.get("system"), c.get("code")))
        elif op == "lookup" and result.get("found"):
            key = (result.get("system") or params.get("system"),
                   result.get("code") or params.get("code"))
            seen.add(key)
            if result.get("inactive"):
                inactive.add(key)
            else:
                inactive.discard(key)
        elif op == "validate":
            key = (params.get("url"), params.get("code"))
            if result.get("result") is True:
                validated[key] = {"display": result.get("display"),
                                  "version": result.get("version")}
                failed.pop(key, None)
            else:
                validated.pop(key, None)
                failed[key] = result.get("message") or "validation failed"
    return {"seen": seen, "inactive": inactive, "validated": validated,
            "failed": failed, "servers": servers}


def check_code(system_uri, code, evidence):
    """Problems (list of str) that stop `code` from being used."""
    key = (system_uri, code)
    problems = []
    if key not in evidence["seen"]:
        problems.append(f"{code}: not found in any tx.py search/lookup result")
    if key in evidence["inactive"]:
        problems.append(f"{code}: lookup reports it inactive/deprecated")
    if key in evidence["failed"]:
        problems.append(f"{code}: $validate-code failed ({evidence['failed'][key]})")
    elif key not in evidence["validated"]:
        problems.append(f"{code}: no passing $validate-code record")
    if system_uri == SYSTEMS["loinc"] and not _LOINC_TERM.match(code or ""):
        problems.append(f"{code}: not a LOINC term (parts/answers cannot be test codes)")
    return problems


def check_mapping(mapping, disease, evidence):
    """Validate mapping.json against the definition text and the evidence."""
    problems = []
    seen_ids = set()
    entries = mapping.get("valuesets") or []
    if not entries:
        problems.append("mapping: no valuesets defined")
    for entry in entries:
        vid = entry.get("id", "")
        where = f"valueset {vid or '?'}"
        if not _ID_RE.match(vid):
            problems.append(f"{where}: id must match [A-Za-z0-9-.]{{1,64}}")
        if vid in seen_ids:
            problems.append(f"{where}: duplicate id")
        seen_ids.add(vid)
        if not _NAME_RE.match(entry.get("name", "")):
            problems.append(f"{where}: name must be PascalCase ASCII")
        if not entry.get("title"):
            problems.append(f"{where}: missing title")

        section = entry.get("section")
        system = entry.get("system")
        if section not in SECTION_SYSTEM:
            problems.append(f"{where}: section must be one of {sorted(SECTION_SYSTEM)}")
        elif system != SECTION_SYSTEM[section]:
            problems.append(f"{where}: {section} must use {SECTION_SYSTEM[section]}, not {system}")

        clause = entry.get("clause", "")
        if not squash(clause):
            problems.append(f"{where}: missing clause (source sentence)")
        elif squash(clause) not in squash(disease.get(section, "")):
            problems.append(f"{where}: clause is not a verbatim excerpt of {section}")

        concepts = entry.get("concepts") or []
        if not concepts:
            problems.append(f"{where}: no concepts")
        codes = [c.get("code") for c in concepts]
        if len(codes) != len(set(codes)):
            problems.append(f"{where}: duplicate codes")
        for concept in concepts:
            if not concept.get("term"):
                problems.append(f"{where}: {concept.get('code')} missing source term")
            elif squash(concept["term"]) not in squash(disease.get(section, "")):
                problems.append(
                    f"{where}: term {concept['term']!r} does not occur in {section}")
            for p in check_code(SYSTEMS.get(system, system), concept.get("code"), evidence):
                problems.append(f"{where}: {p}")
    return problems


def build_valueset(entry, disease, evidence, canonical_base, build_date, tx_server=None):
    """
    Turn one (already checked) mapping entry into a FHIR R4 ValueSet draft.
    Displays and versions come from the $validate-code evidence.
    """
    base = canonical_base.rstrip("/")
    system_uri = SYSTEMS[entry["system"]]

    by_version = {}
    for concept in entry["concepts"]:
        proof = evidence["validated"][(system_uri, concept["code"])]
        item = {
            "code": concept["code"],
            "display": proof["display"],
            "extension": [{
                "url": f"{base}/StructureDefinition/source-term",
                "valueString": concept["term"],
            }],
        }
        by_version.setdefault(proof.get("version"), []).append(item)

    include = []
    for version, concepts in by_version.items():
        block = {"system": system_uri}
        if version:
            block["version"] = version
        block["concept"] = concepts
        include.append(block)

    source_parts = [
        {"url": "disease", "valueString": disease["name"]},
        {"url": "section", "valueString": entry["section"]},
        {"url": "clause", "valueString": entry["clause"]},
        {"url": "sourcePage", "valueUri": disease.get("url", "")},
        {"url": "sourcePdf", "valueUri": disease.get("actual_pdf_url", "")},
        {"url": "pdfHash", "valueString": "sha256:" + disease.get("pdf_hash", "")},
    ]
    if disease.get("last_pdf_update"):
        source_parts.append({"url": "pdfUpdated", "valueDate": disease["last_pdf_update"]})
    if tx_server:
        source_parts.append({"url": "terminologyServer", "valueUri": tx_server})

    description = (f"{disease['name']}病例定義「{entry['section']}」條文對應之代碼草稿，"
                   "由 definition-to-valueset skill 產生，尚待人工審核。")
    if entry.get("note"):
        description += " " + entry["note"]

    return {
        "resourceType": "ValueSet",
        "id": entry["id"],
        "extension": [
            {"url": EXT_SOURCE_REFERENCE, "valueUri": disease.get("actual_pdf_url", "")},
            {"url": f"{base}/StructureDefinition/definition-source", "extension": source_parts},
        ],
        "url": f"{base}/ValueSet/{entry['id']}",
        "version": "0.1.0",
        "name": entry["name"],
        "title": entry["title"],
        "status": "draft",
        "experimental": True,
        "date": build_date,
        "description": description,
        "compose": {"include": include},
    }


def check_valueset(vs):
    """Structural check of a generated ValueSet (the subset of FHIR R4 we emit)."""
    problems = []
    where = f"ValueSet {vs.get('id', '?')}"
    if vs.get("resourceType") != "ValueSet":
        problems.append(f"{where}: resourceType must be ValueSet")
    if not _ID_RE.match(vs.get("id", "")):
        problems.append(f"{where}: invalid id")
    if not str(vs.get("url", "")).startswith(("http://", "https://", "urn:")):
        problems.append(f"{where}: url must be an absolute URI")
    if vs.get("status") not in ("draft", "active", "retired", "unknown"):
        problems.append(f"{where}: invalid status")
    if vs.get("status") != "draft":
        problems.append(f"{where}: generated drafts must have status 'draft'")
    for field in ("name", "title", "date"):
        if not vs.get(field):
            problems.append(f"{where}: missing {field}")

    include = (vs.get("compose") or {}).get("include") or []
    if not include:
        problems.append(f"{where}: compose.include is empty")
    seen = set()
    for block in include:
        if block.get("system") not in SYSTEMS.values():
            problems.append(f"{where}: unexpected system {block.get('system')!r}")
        if not block.get("concept"):
            problems.append(f"{where}: include block without concepts")
        for concept in block.get("concept") or []:
            if not concept.get("code") or not concept.get("display"):
                problems.append(f"{where}: concept needs code and display")
            key = (block.get("system"), concept.get("code"))
            if key in seen:
                problems.append(f"{where}: duplicate code {concept.get('code')}")
            seen.add(key)

    source = {}
    for ext in vs.get("extension") or []:
        if str(ext.get("url", "")).endswith("/StructureDefinition/definition-source"):
            for part in ext.get("extension") or []:
                value = next((v for k, v in part.items() if k.startswith("value")), None)
                source[part.get("url")] = value
    for required in ("clause", "sourcePage", "sourcePdf"):
        if not source.get(required):
            problems.append(f"{where}: provenance missing {required}")
    if not re.match(r"^sha256:[0-9a-f]{64}$", str(source.get("pdfHash", ""))):
        problems.append(f"{where}: provenance pdfHash missing or malformed")
    return problems


def review_ids(review_text):
    """Section ids declared in review.md as headings like '## R3 ...'."""
    return set(re.findall(r"^#{2,3}\s+(R\d+)\b", review_text or "", flags=re.M))


def check_logic(logic, valueset_ids, disease, evidence, review_text):
    """
    Check logic.json. Node grammar:

      {"all": [...]} / {"any": [...]} / {"atLeast": n, "of": [...]}   groups
      {"valueset": "<id>", "interpretation": {...}?}                   coded leaf
      {"ref": "<path>"}                                                reuse another node
      {"manual": "R<n>", "text": "..."}                                human decision
    """
    problems = []
    known = set(valueset_ids)
    used = set()
    declared_reviews = review_ids(review_text)

    if logic.get("disease") != disease.get("name"):
        problems.append("logic: disease name does not match")
    source = logic.get("source") or {}
    if source.get("pdf_hash") != disease.get("pdf_hash"):
        problems.append("logic: source.pdf_hash does not match diseases.json "
                        "(definition changed since this draft was made?)")

    def check_annotations(obj, path):
        """Review pointers and embedded codings on a node or its interpretation."""
        if not isinstance(obj, dict):
            return
        for review_id in obj.get("review") or []:
            if review_id not in declared_reviews:
                problems.append(f"logic {path}: review.md has no section {review_id}")
        for coding in obj.get("codings") or []:
            for p in check_code(coding.get("system"), coding.get("code"), evidence):
                problems.append(f"logic {path}: {p}")
            proof = evidence["validated"].get((coding.get("system"), coding.get("code")))
            if proof and proof.get("display") != coding.get("display"):
                problems.append(f"logic {path}: display of {coding.get('code')} "
                                f"must be {proof.get('display')!r}")
        for alt in obj.get("any") or []:
            if "type" in alt:  # interpretation alternatives, not logic nodes
                check_annotations(alt, path)

    def walk(node, path, in_lab):
        if not isinstance(node, dict):
            problems.append(f"logic {path}: node must be an object")
            return
        if "manual" in node:
            if node["manual"] not in declared_reviews:
                problems.append(f"logic {path}: review.md has no section {node['manual']}")
            if not node.get("text"):
                problems.append(f"logic {path}: manual node needs the source text")
        check_annotations(node, path)
        if "valueset" in node:
            vid = node["valueset"]
            used.add(vid)
            if vid not in known:
                problems.append(f"logic {path}: unknown valueset {vid!r}")
            if in_lab and not node.get("interpretation"):
                problems.append(f"logic {path}: lab leaf needs an interpretation")
            check_annotations(node.get("interpretation"), path + ".interpretation")
        if "atLeast" in node and not (isinstance(node["atLeast"], int) and node.get("of")):
            problems.append(f"logic {path}: atLeast needs an integer and a non-empty 'of'")
        kinds = [k for k in ("valueset", "manual", "ref", "all", "any", "atLeast") if k in node]
        if len(kinds) != 1:
            problems.append(f"logic {path}: node must be exactly one of "
                            f"valueset/manual/ref/all/any/atLeast (got {kinds})")
        for key in ("all", "any", "of"):
            for i, child in enumerate(node.get(key) or []):
                walk(child, f"{path}.{key}[{i}]", in_lab)

    for name, block in (logic.get("conditions") or {}).items():
        in_lab = block.get("section") == "檢驗條件"
        text = block.get("source_text", "")
        section = block.get("section")
        if section and squash(text) != squash(disease.get(section, "")):
            problems.append(f"logic conditions.{name}: source_text differs from {section}")
        if "expr" in block:
            walk(block["expr"], f"conditions.{name}.expr", in_lab)
        for item_id, item in (block.get("items") or {}).items():
            if squash(item.get("text", "")) not in squash(disease.get(section, "")):
                problems.append(f"logic conditions.{name}.items.{item_id}: "
                                f"text is not a verbatim excerpt of {section}")
            walk(item.get("expr", {}), f"conditions.{name}.items.{item_id}.expr", in_lab)
    for name, block in (logic.get("classification") or {}).items():
        walk(block.get("expr", {}), f"classification.{name}.expr", False)

    for unused in sorted(known - used):
        problems.append(f"logic: valueset {unused!r} is never referenced")
    return problems


# --------------------------------------------------------------------------
# IO
# --------------------------------------------------------------------------

def _load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("disease", help="disease name exactly as in diseases.json")
    parser.add_argument("--data", default="diseases.json")
    parser.add_argument("--out", default="valuesets", help="root output directory")
    parser.add_argument("--check-only", action="store_true",
                        help="run every check but write nothing")
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s", datefmt="%H:%M:%S",
    )

    canonical = os.environ.get(ENV_CANONICAL, "").strip()
    if not canonical:
        logger.error("%s is not set (canonical base URL for the ValueSets).", ENV_CANONICAL)
        return 2

    disease = find_disease(_load_json(args.data), args.disease)
    if not disease:
        logger.error("Disease %r not found in %s", args.disease, args.data)
        return 2

    folder = os.path.join(args.out, args.disease)
    try:
        mapping = _load_json(os.path.join(folder, "mapping.json"))
        logic = _load_json(os.path.join(folder, "logic.json"))
        with open(os.path.join(folder, "review.md"), encoding="utf-8") as f:
            review_text = f.read()
        with open(os.path.join(folder, "tx_evidence.jsonl"), encoding="utf-8") as f:
            evidence = index_evidence(parse_evidence_lines(f))
    except FileNotFoundError as e:
        logger.error("Missing input: %s", e.filename)
        return 2

    problems = check_mapping(mapping, disease, evidence)
    valuesets = []
    if not problems:
        tx_server = sorted(evidence["servers"])[0] if evidence["servers"] else None
        today = date.today().isoformat()
        for entry in mapping["valuesets"]:
            vs = build_valueset(entry, disease, evidence, canonical, today, tx_server)
            problems += check_valueset(vs)
            valuesets.append(vs)
    problems += check_logic(logic, [e.get("id") for e in mapping.get("valuesets") or []],
                            disease, evidence, review_text)

    if problems:
        for p in problems:
            logger.error(p)
        logger.error("%d problem(s); nothing written.", len(problems))
        return 1

    if not args.check_only:
        for vs in valuesets:
            path = os.path.join(folder, f"ValueSet-{vs['id']}.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(vs, f, ensure_ascii=False, indent=2)
                f.write("\n")
        logger.info("Wrote %d ValueSet drafts to %s/", len(valuesets), folder)
    codes = sum(len(b["concept"]) for vs in valuesets for b in vs["compose"]["include"])
    logger.info("All checks passed: %d ValueSets, %d codes.", len(valuesets), codes)
    return 0


if __name__ == "__main__":
    sys.exit(main())
