"""
tx.py - FHIR terminology-server client for the definition-to-valueset skill.

Three operations, all plain FHIR R4 terminology REST calls:

    search    ValueSet/$expand?filter=...   find candidate codes by text
    lookup    CodeSystem/$lookup            full details of one code
    validate  CodeSystem/$validate-code     confirm a code (+display) is valid

The server base URL comes ONLY from the TX_SERVER_URL environment variable
(e.g. a FHIR R4 terminology endpoint that serves SNOMED CT and LOINC). Nothing
is hard-coded, so the same skill can point at a public server, a national one,
or a local Ontoserver/Snowstorm.

Layout follows the repo rule "parsers stay pure + offline-testable":

  * build_*_params() and parse_*()  -- pure: dict in, dict out, no IO.
  * search() / lookup() / validate_code() -- the only functions that touch the
    network; each returns (raw_response, parsed_result).
  * main() -- CLI. Writes the parsed result as JSON on stdout, optionally saves
    the raw response (--save-raw, used to capture test fixtures) and appends an
    audit record (--evidence) that build.py later uses to prove every code in a
    ValueSet really came from a query made here.
"""
import os
import re
import sys
import json
import logging
import argparse
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

ENV_SERVER = "TX_SERVER_URL"
DEFAULT_TIMEOUT = 30
DEFAULT_COUNT = 20
USER_AGENT = "definition-to-valueset-tx/0.1"

SYSTEMS = {
    "snomed": "http://snomed.info/sct",
    "loinc": "http://loinc.org",
}
# Implicit "all codes" value sets used as the $expand target for text search.
ALL_CODES_VS = {
    "snomed": "http://snomed.info/sct?fhir_vs",
    "loinc": "http://loinc.org/vs",
}
# A LOINC *term* (orderable/observable) looks like 12345-6. Parts (LP...),
# answers (LA...) and lists (LL...) are returned by text search too but must
# never be used as a test code.
_LOINC_TERM = re.compile(r"^\d{1,7}-\d$")


class TxError(RuntimeError):
    """The terminology server could not be reached or returned an error."""


# --------------------------------------------------------------------------
# Pure helpers
# --------------------------------------------------------------------------

def resolve_system(system):
    """Accept the short alias ('snomed'/'loinc') or a full system URI."""
    return SYSTEMS.get(system, system)


def loinc_kind(code):
    """Classify a LOINC identifier: 'term', 'part', 'answer', 'list' or 'other'."""
    if _LOINC_TERM.match(code or ""):
        return "term"
    for prefix, kind in (("LP", "part"), ("LA", "answer"), ("LL", "list")):
        if (code or "").startswith(prefix):
            return kind
    return "other"


def build_search_params(system, text, count=DEFAULT_COUNT, ecl=None):
    """
    Query parameters for a text search (ValueSet/$expand with a filter).

    ecl (SNOMED only) narrows the search to an Expression Constraint, e.g.
    '<404684003' for "descendants of Clinical finding".
    """
    if system not in ALL_CODES_VS:
        raise ValueError(f"search supports {sorted(ALL_CODES_VS)}, got {system!r}")
    if ecl and system != "snomed":
        raise ValueError("ecl is only meaningful for SNOMED CT")
    url = ALL_CODES_VS[system]
    if ecl:
        url = f"{url}=ecl/{ecl}"
    return {"url": url, "filter": text, "count": str(count)}


def build_lookup_params(system, code):
    return {"system": resolve_system(system), "code": code}


def build_validate_params(system, code, display=None):
    params = {"url": resolve_system(system), "code": code}
    if display:
        params["display"] = display
    return params


def _value(part):
    """Return the value[x] of a Parameters.parameter / part entry, or None."""
    for key, val in part.items():
        if key.startswith("value"):
            return val
    return None


def parse_operation_outcome(resp):
    """Flatten an OperationOutcome into a list of human-readable messages."""
    messages = []
    for issue in (resp or {}).get("issue", []) or []:
        text = (issue.get("details") or {}).get("text") or issue.get("diagnostics")
        if text:
            messages.append(f"{issue.get('severity', 'error')}: {text}")
    return messages


def parse_expansion(resp):
    """
    Parse a ValueSet/$expand response.

    Returns {"version": {system: version}, "total": int|None, "codes": [...]}.
    Each code is {system, code, display}; LOINC entries also carry "kind" so the
    caller can drop parts/answers. Nested `contains` are flattened.
    """
    if (resp or {}).get("resourceType") != "ValueSet":
        raise ValueError("not a ValueSet response: "
                         + ("; ".join(parse_operation_outcome(resp)) or "unknown shape"))
    expansion = resp.get("expansion") or {}

    versions = {}
    for p in expansion.get("parameter", []) or []:
        if p.get("name") in ("used-codesystem", "version"):
            uri = p.get("valueUri") or ""
            if "|" in uri:
                system, version = uri.split("|", 1)
                versions[system] = version

    codes = []

    def walk(entries):
        for entry in entries or []:
            if entry.get("code") and not entry.get("abstract"):
                item = {
                    "system": entry.get("system"),
                    "code": entry["code"],
                    "display": entry.get("display", ""),
                }
                if entry.get("inactive"):
                    item["inactive"] = True
                if item["system"] == SYSTEMS["loinc"]:
                    item["kind"] = loinc_kind(item["code"])
                codes.append(item)
            walk(entry.get("contains"))

    walk(expansion.get("contains"))
    return {"version": versions, "total": expansion.get("total"), "codes": codes}


def parse_lookup(resp):
    """
    Parse a CodeSystem/$lookup Parameters response into
    {found, code, system, version, display, name, inactive, properties,
     designations}. properties is {code: [values]} (a property can repeat).
    """
    if (resp or {}).get("resourceType") != "Parameters":
        return {"found": False, "messages": parse_operation_outcome(resp)}

    out = {"found": True, "properties": {}, "designations": [], "inactive": False}
    for p in resp.get("parameter", []) or []:
        name = p.get("name")
        if name in ("code", "system", "version", "display", "name"):
            out[name] = _value(p)
        elif name == "property":
            parts = {x.get("name"): _value(x) for x in p.get("part", []) or []}
            prop_code = parts.get("code")
            if prop_code is None:
                continue
            out["properties"].setdefault(prop_code, []).append(parts.get("value"))
            if prop_code == "inactive" and parts.get("value") is True:
                out["inactive"] = True
        elif name == "designation":
            parts = {x.get("name"): _value(x) for x in p.get("part", []) or []}
            use = parts.get("use") or {}
            out["designations"].append({
                "language": parts.get("language"),
                "use": use.get("display") if isinstance(use, dict) else use,
                "value": parts.get("value"),
            })
    # LOINC reports retirement through STATUS rather than `inactive`.
    status = [str(s).upper() for s in out["properties"].get("STATUS", [])]
    if any(s in ("DEPRECATED", "DISCOURAGED") for s in status):
        out["inactive"] = True
    return out


def parse_validate(resp):
    """
    Parse a CodeSystem/$validate-code Parameters response into
    {result: bool, system, code, version, display, message}.

    Anything that is not an explicit `result: true` counts as a failure, so an
    error payload can never be mistaken for a pass.
    """
    if (resp or {}).get("resourceType") != "Parameters":
        return {"result": False,
                "message": "; ".join(parse_operation_outcome(resp)) or "unexpected response"}
    out = {"result": False}
    for p in resp.get("parameter", []) or []:
        name = p.get("name")
        if name == "result":
            out["result"] = _value(p) is True
        elif name in ("system", "code", "version", "display", "message"):
            out[name] = _value(p)
    return out


def evidence_record(op, server, params, parsed, now=None):
    """One audit line: what was asked, of which server, and what came back."""
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"at": stamp, "op": op, "server": server, "params": params, "result": parsed}


# --------------------------------------------------------------------------
# Network
# --------------------------------------------------------------------------

def server_url():
    url = os.environ.get(ENV_SERVER, "").strip().rstrip("/")
    if not url:
        raise TxError(
            f"{ENV_SERVER} is not set. Export the base URL of a FHIR R4 "
            "terminology server that serves SNOMED CT and LOINC."
        )
    return url


def _get(path, params, timeout=DEFAULT_TIMEOUT):
    import requests  # local import keeps the pure parsers importable without it

    url = f"{server_url()}/{path}"
    try:
        res = requests.get(
            url, params=params, timeout=timeout,
            headers={"Accept": "application/fhir+json", "User-Agent": USER_AGENT},
        )
    except requests.RequestException as e:
        raise TxError(f"request to {url} failed: {e}") from e
    try:
        body = res.json()
    except ValueError as e:
        raise TxError(f"{url} returned non-JSON (HTTP {res.status_code})") from e
    logger.debug("GET %s %s -> HTTP %s", path, params, res.status_code)
    return res.status_code, body


def search(system, text, count=DEFAULT_COUNT, ecl=None):
    params = build_search_params(system, text, count, ecl)
    status, body = _get("ValueSet/$expand", params)
    if body.get("resourceType") != "ValueSet":
        raise TxError(f"search failed (HTTP {status}): "
                      + ("; ".join(parse_operation_outcome(body)) or "unexpected response"))
    return body, parse_expansion(body)


def lookup(system, code):
    params = build_lookup_params(system, code)
    _, body = _get("CodeSystem/$lookup", params)
    return body, parse_lookup(body)


def validate_code(system, code, display=None):
    params = build_validate_params(system, code, display)
    _, body = _get("CodeSystem/$validate-code", params)
    return body, parse_validate(body)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def _write_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")


def _append_evidence(path, record):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--save-raw", metavar="PATH",
                        help="also save the raw server response (for test fixtures)")
    parser.add_argument("--evidence", metavar="PATH",
                        help="append an audit record to this JSONL file")
    sub = parser.add_subparsers(dest="op", required=True)

    p = sub.add_parser("search", help="text search for candidate codes")
    p.add_argument("system", choices=sorted(ALL_CODES_VS))
    p.add_argument("text")
    p.add_argument("--count", type=int, default=DEFAULT_COUNT)
    p.add_argument("--ecl", help="SNOMED ECL constraint, e.g. '<404684003'")
    p.add_argument("--all-kinds", action="store_true",
                   help="LOINC: keep parts/answers too (default: terms only)")

    p = sub.add_parser("lookup", help="details for one code")
    p.add_argument("system")
    p.add_argument("code")

    p = sub.add_parser("validate", help="$validate-code for one code")
    p.add_argument("system")
    p.add_argument("code")
    p.add_argument("--display")

    args = parser.parse_args(argv)
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s", datefmt="%H:%M:%S",
    )

    try:
        if args.op == "search":
            params = build_search_params(args.system, args.text, args.count, args.ecl)
            raw, parsed = search(args.system, args.text, args.count, args.ecl)
            if args.system == "loinc" and not args.all_kinds:
                parsed["codes"] = [c for c in parsed["codes"] if c.get("kind") == "term"]
        elif args.op == "lookup":
            params = build_lookup_params(args.system, args.code)
            raw, parsed = lookup(args.system, args.code)
        else:
            params = build_validate_params(args.system, args.code, args.display)
            raw, parsed = validate_code(args.system, args.code, args.display)
    except (TxError, ValueError) as e:
        logger.error("%s", e)
        return 2

    if args.save_raw:
        _write_json(args.save_raw, raw)
    if args.evidence:
        _append_evidence(args.evidence, evidence_record(args.op, server_url(), params, parsed))

    # The parsed result on stdout IS this command's output (not a log line).
    sys.stdout.write(json.dumps(parsed, ensure_ascii=False, indent=2) + "\n")
    if args.op == "validate" and not parsed.get("result"):
        return 1
    if args.op == "lookup" and not parsed.get("found"):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
