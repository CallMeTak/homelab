#!/usr/bin/env python3
"""Extract normalized Pixieset API specs from extension captures or Chrome HAR files.

Usage:
    uv run python scripts/learn_api.py capture.json [more.har ...] \
        --md-out discovered-api.md --json-out discovered-api.json
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent
TOOLS_PATH = ROOT / "pixieset_mcp" / "tools.py"

PREFIX_PARAM_MAP: tuple[tuple[str, str], ...] = (
    ("cl_", "{client_id}"),
    ("in_", "{invoice_id}"),
    ("ip_", "{payment_id}"),
    ("cou_", "{coupon_id}"),
    ("set_", "{session_type_id}"),
    ("ses_", "{session_id}"),
    ("sch_", "{schedule_id}"),
    ("sa_", "{interval_id}"),
    ("co_", "{contract_id}"),
    ("ct_", "{contract_template_id}"),
    ("qu_", "{questionnaire_id}"),
    ("qt_", "{questionnaire_template_id}"),
    ("et_", "{email_template_id}"),
    ("itp_", "{invoice_template_id}"),
    ("qp_", "{quote_template_id}"),
    ("qo_", "{quote_id}"),
    ("gc_", "{gift_card_id}"),
    ("conv_", "{conversation_id}"),
    ("msg_", "{message_id}"),
    ("att_", "{attachment_id}"),
)

NUMERIC_CONTEXT_MAP: dict[str, str] = {
    "collections": "{collection_id}",
    "galleries": "{gallery_id}",
    "sets": "{set_id}",
    "photos": "{photo_id}",
    "videos": "{video_id}",
    "clients": "{client_id}",
    "watermarks": "{watermark_id}",
    "orders": "{order_id}",
}

REDACT_KEYS = frozenset({"password", "token", "_token", "secret", "csrf", "cookie"})
PIXIESET_HOSTS = {
    "studio.pixieset.com": "studio",
    "galleries.pixieset.com": "gallery",
}


def sanitize_value(value: Any, depth: int = 0) -> Any:
    if depth > 6:
        return "<max_depth>"
    if isinstance(value, list):
        return [sanitize_value(item, depth + 1) for item in value[:10]]
    if isinstance(value, dict):
        return {
            str(k): ("<redacted>" if str(k).lower() in REDACT_KEYS else sanitize_value(v, depth + 1))
            for k, v in value.items()
        }
    if isinstance(value, str) and len(value) > 200:
        return value[:200] + "...<truncated>"
    return value


def infer_schema(value: Any, depth: int = 0) -> Any:
    """Infer a compact JSON-like type schema from a sample value."""
    if depth > 5:
        return "any"
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        if not value:
            return ["any"]
        return [infer_schema(value[0], depth + 1)]
    if isinstance(value, dict):
        return {str(k): infer_schema(v, depth + 1) for k, v in value.items()}
    return type(value).__name__


def merge_schemas(left: Any, right: Any) -> Any:
    if left is None:
        return right
    if right is None:
        return left
    if isinstance(left, dict) and isinstance(right, dict):
        merged = dict(left)
        for k, v in right.items():
            merged[k] = merge_schemas(merged.get(k), v) if k in merged else v
        return merged
    if isinstance(left, list) and isinstance(right, list):
        if not left:
            return right
        if not right:
            return left
        return [merge_schemas(left[0], right[0])]
    if left == right:
        return left
    if left == "null":
        return f"{right}|null" if isinstance(right, str) else right
    if right == "null":
        return f"{left}|null" if isinstance(left, str) else left
    return left


def normalize_api_path(raw_path: str) -> str:
    """Convert concrete Pixieset API paths into normalized templates."""
    path = raw_path.strip()
    if path.startswith("/api/v1/"):
        path = path[len("/api/v1") :]
    elif path == "/api/v1":
        path = "/"

    trailing_slash = path.endswith("/") and len(path) > 1
    segments = [s for s in path.split("/") if s]
    out: list[str] = []
    prev = ""
    for seg in segments:
        replaced = None
        for prefix, placeholder in PREFIX_PARAM_MAP:
            if seg.startswith(prefix):
                suffix = seg[len(prefix) :]
                # Avoid matching snake_case action names such as "set_cover_photo".
                if (
                    len(suffix) >= 10
                    and "_" not in suffix
                    and any(ch.isdigit() or ch.isupper() for ch in suffix)
                ):
                    replaced = placeholder
                    break
        if replaced is None and seg.isdigit():
            replaced = NUMERIC_CONTEXT_MAP.get(prev.lower(), "{id}")
        elif replaced is None and re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F-]{27}", seg):
            replaced = "{uuid}"
        out.append(replaced if replaced is not None else seg)
        prev = seg
    normalized = "/" + "/".join(out)
    if trailing_slash:
        normalized += "/"
    return normalized


def _normalize_for_match(path: str) -> str:
    """Collapse placeholder names and trailing slashes for matching against tools.py."""
    stripped = path.strip()
    if stripped.startswith("/api/v1/"):
        stripped = stripped[len("/api/v1") :]
    stripped = stripped.rstrip("/") or "/"
    return re.sub(r"\{[^}]+\}", "{}", stripped)


def discover_implemented_endpoints(tools_file: Path = TOOLS_PATH) -> set[tuple[str, str, str]]:
    """Scan pixieset_mcp/tools.py for already-implemented (surface, method, path) tuples."""
    if not tools_file.exists():
        return set()
    text = tools_file.read_text(encoding="utf-8")
    pattern = re.compile(
        r'client\.request\(\s*"(studio|gallery)"\s*,\s*"(GET|POST|PUT|PATCH|DELETE)"\s*,\s*f?"([^"]+)"',
        re.MULTILINE,
    )
    implemented: set[tuple[str, str, str]] = set()
    for surface, method, path in pattern.findall(text):
        implemented.add((surface, method, _normalize_for_match(path)))
    return implemented


@dataclass
class EndpointRecord:
    surface: str
    method: str
    path_template: str
    raw_examples: list[str] = field(default_factory=list)
    query_keys: set[str] = field(default_factory=set)
    statuses: set[int] = field(default_factory=set)
    request_schema: Any = None
    response_schema: Any = None
    sample_request: Any = None
    sample_response: Any = None
    count: int = 0
    implemented: bool = False


def load_calls_from_file(path: Path) -> list[dict[str, Any]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, dict) and raw.get("format") == "pixieset-mcp-capture-v1":
        return list(raw.get("calls") or [])
    if isinstance(raw, dict) and "log" in raw and isinstance(raw["log"], dict):
        # Chrome DevTools HAR format
        calls: list[dict[str, Any]] = []
        for entry in raw["log"].get("entries") or []:
            req = entry.get("request") or {}
            res = entry.get("response") or {}
            url = req.get("url", "")
            parsed = urlparse(url)
            surface = PIXIESET_HOSTS.get((parsed.hostname or "").lower())
            if not surface or not parsed.path.startswith("/api/"):
                continue
            query = {k: v[0] if len(v) == 1 else v for k, v in parse_qs(parsed.query).items()}
            req_body: Any = None
            post_data = req.get("postData") or {}
            if isinstance(post_data.get("text"), str) and post_data["text"].strip():
                try:
                    req_body = sanitize_value(json.loads(post_data["text"]))
                except ValueError:
                    req_body = sanitize_value(post_data["text"])
            res_body: Any = None
            content = res.get("content") or {}
            if isinstance(content.get("text"), str) and content["text"].strip():
                try:
                    res_body = sanitize_value(json.loads(content["text"]))
                except ValueError:
                    res_body = None
            calls.append(
                {
                    "surface": surface,
                    "method": str(req.get("method", "GET")).upper(),
                    "path": parsed.path,
                    "query": query or None,
                    "request_body": req_body,
                    "status": int(res.get("status") or 0),
                    "response_body": res_body,
                }
            )
        return calls
    raise ValueError(f"Unsupported capture format in {path}")


def aggregate_endpoints(
    calls: list[dict[str, Any]],
    *,
    implemented: set[tuple[str, str, str]] | None = None,
) -> list[EndpointRecord]:
    known = implemented if implemented is not None else discover_implemented_endpoints()
    by_key: dict[tuple[str, str, str], EndpointRecord] = {}

    for call in calls:
        surface = str(call.get("surface") or "").lower()
        if surface not in ("studio", "gallery"):
            continue
        method = str(call.get("method") or "GET").upper()
        raw_path = str(call.get("path") or "")
        if not raw_path:
            continue
        template = normalize_api_path(raw_path)
        key = (surface, method, template)
        rec = by_key.get(key)
        if rec is None:
            rec = EndpointRecord(
                surface=surface,
                method=method,
                path_template=template,
                implemented=(surface, method, _normalize_for_match(template)) in known,
            )
            by_key[key] = rec

        rec.count += 1
        if raw_path not in rec.raw_examples and len(rec.raw_examples) < 3:
            rec.raw_examples.append(raw_path)
        query = call.get("query")
        if isinstance(query, dict):
            rec.query_keys.update(str(k) for k in query.keys())
        status = call.get("status")
        if isinstance(status, int) and status > 0:
            rec.statuses.add(status)
        req_body = call.get("request_body")
        if req_body is not None:
            sanitized_req = sanitize_value(req_body)
            rec.request_schema = merge_schemas(rec.request_schema, infer_schema(sanitized_req))
            if rec.sample_request is None:
                rec.sample_request = sanitized_req
        res_body = call.get("response_body")
        if res_body is not None:
            sanitized_res = sanitize_value(res_body)
            rec.response_schema = merge_schemas(rec.response_schema, infer_schema(sanitized_res))
            if rec.sample_response is None:
                rec.sample_response = sanitized_res

    return sorted(by_key.values(), key=lambda r: (r.implemented, r.surface, r.path_template, r.method))


def render_markdown(records: list[EndpointRecord]) -> str:
    new_records = [r for r in records if not r.implemented]
    existing_records = [r for r in records if r.implemented]

    lines = [
        "# Discovered Pixieset API Endpoints",
        "",
        f"- Total unique endpoints captured: **{len(records)}**",
        f"- New (not yet in `tools.py`): **{len(new_records)}**",
        f"- Already implemented in `tools.py`: **{len(existing_records)}**",
        "",
    ]

    def _emit_section(title: str, items: list[EndpointRecord]) -> None:
        lines.append(f"## {title}")
        lines.append("")
        if not items:
            lines.append("None.")
            lines.append("")
            return
        for rec in items:
            lines.append(f"### `{rec.surface}` — `{rec.method} {rec.path_template}`")
            lines.append("")
            lines.append(f"- Calls observed: {rec.count}")
            if rec.statuses:
                lines.append(f"- HTTP statuses: {', '.join(str(s) for s in sorted(rec.statuses))}")
            if rec.query_keys:
                lines.append(f"- Query params: {', '.join(f'`{k}`' for k in sorted(rec.query_keys))}")
            if rec.raw_examples:
                lines.append(f"- Example path: `{rec.raw_examples[0]}`")
            if rec.request_schema is not None:
                lines.append("- Request schema:")
                lines.append("```json")
                lines.append(json.dumps(rec.request_schema, indent=2))
                lines.append("```")
            if rec.sample_request is not None:
                lines.append("- Sample request body:")
                lines.append("```json")
                lines.append(json.dumps(rec.sample_request, indent=2))
                lines.append("```")
            if rec.response_schema is not None:
                lines.append("- Response schema:")
                lines.append("```json")
                lines.append(json.dumps(rec.response_schema, indent=2))
                lines.append("```")
            custom_call: dict[str, Any] = {
                "surface": rec.surface,
                "method": rec.method,
                "path": rec.raw_examples[0] if rec.raw_examples else rec.path_template,
            }
            if rec.sample_request is not None:
                custom_call["json_body"] = rec.sample_request
            lines.append("- Quick test via `pixieset_custom_request`:")
            lines.append("```json")
            lines.append(json.dumps(custom_call, indent=2))
            lines.append("```")
            lines.append("")

    _emit_section("New / Unimplemented Endpoints", new_records)
    _emit_section("Already Implemented Endpoints", existing_records)
    return "\n".join(lines)


def records_to_json(records: list[EndpointRecord]) -> dict[str, Any]:
    return {
        "total": len(records),
        "new_count": sum(1 for r in records if not r.implemented),
        "endpoints": [
            {
                "surface": r.surface,
                "method": r.method,
                "path_template": r.path_template,
                "implemented": r.implemented,
                "count": r.count,
                "statuses": sorted(r.statuses),
                "query_keys": sorted(r.query_keys),
                "raw_examples": r.raw_examples,
                "request_schema": r.request_schema,
                "sample_request": r.sample_request,
                "response_schema": r.response_schema,
            }
            for r in records
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="+", type=Path, help="Extension capture JSON or HAR file(s)")
    parser.add_argument("--md-out", type=Path, help="Optional path to write Markdown report")
    parser.add_argument("--json-out", type=Path, help="Optional path to write structured JSON spec")
    args = parser.parse_args()

    all_calls: list[dict[str, Any]] = []
    for input_path in args.inputs:
        all_calls.extend(load_calls_from_file(input_path))

    records = aggregate_endpoints(all_calls)
    md = render_markdown(records)
    if args.md_out:
        args.md_out.write_text(md, encoding="utf-8")
    else:
        print(md)
    if args.json_out:
        args.json_out.write_text(json.dumps(records_to_json(records), indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
