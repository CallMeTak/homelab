#!/usr/bin/env python3
"""Summarize Trivy vulnerability JSON scans into Markdown + JSON."""
import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path


def load_images(path: str):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def load_scan(path: Path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def collect_findings(report):
    findings = []
    for result in report.get("Results") or []:
        for vuln in result.get("Vulnerabilities") or []:
            findings.append(
                {
                    "id": vuln.get("VulnerabilityID", ""),
                    "severity": vuln.get("Severity", ""),
                    "package": vuln.get("PkgName", ""),
                    "installed": vuln.get("InstalledVersion", ""),
                    "fixed": vuln.get("FixedVersion", ""),
                    "title": vuln.get("Title", ""),
                    "url": vuln.get("PrimaryURL", ""),
                    "target": result.get("Target", ""),
                }
            )
    findings.sort(
        key=lambda f: (
            0 if f["severity"] == "CRITICAL" else 1,
            f["id"],
            f["package"],
            f["target"],
        )
    )
    return findings


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("images_json", help="JSON list from security-scan-images.py")
    ap.add_argument("reports_dir", help="directory with *.vuln.json files")
    ap.add_argument("--markdown", required=True)
    ap.add_argument("--json", dest="json_out", required=True)
    args = ap.parse_args()

    images = load_images(args.images_json)
    reports = Path(args.reports_dir)
    generated = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    commit = os.environ.get("REPORT_COMMIT", "")

    entries = []
    missing = []
    for image in images:
        scan_path = reports / f"{image['id']}.vuln.json"
        if not scan_path.exists():
            missing.append(image["image"])
            entries.append({**image, "scanned": False, "critical": 0, "high": 0, "findings": []})
            continue
        findings = collect_findings(load_scan(scan_path))
        entries.append(
            {
                **image,
                "scanned": True,
                "critical": sum(1 for f in findings if f["severity"] == "CRITICAL"),
                "high": sum(1 for f in findings if f["severity"] == "HIGH"),
                "findings": findings,
            }
        )

    for e in entries:
        e["image_ref"] = e["image"].split("@")[0]
    entries.sort(
        key=lambda e: (
            not e["scanned"],
            -e["critical"],
            -e["high"],
            e["image"],
        )
    )
    total_critical = sum(e["critical"] for e in entries)
    total_high = sum(e["high"] for e in entries)
    affected = sum(1 for e in entries if e["scanned"] and (e["critical"] + e["high"]))
    scanned = sum(1 for e in entries if e["scanned"])
    clean = scanned - affected

    summary = {
        "generated_at": generated,
        "commit": commit,
        "images": len(entries),
        "scanned": scanned,
        "missing": missing,
        "affected_images": affected,
        "clean_images": clean,
        "critical": total_critical,
        "high": total_high,
        "results": entries,
    }
    Path(args.json_out).parent.mkdir(parents=True, exist_ok=True)
    with open(args.json_out, "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2)
        fh.write("\n")

    lines = []
    lines.append("# Container image security report")
    lines.append("")
    lines.append(f"- Generated: {generated}")
    if commit:
        lines.append(f"- Commit: `{commit}`")
    lines.append(
        "- Scope: fixable HIGH/CRITICAL vulnerabilities only (`--ignore-unfixed`), "
        "scanned remotely with Trivy v0.77.0 for each deployment platform."
    )
    lines.append(
        f"- Images: {len(entries)} total, {scanned} scanned, {len(missing)} missing; "
        f"**{total_critical} critical / {total_high} high** across "
        f"**{affected} affected image(s)**; {clean} clean."
    )
    lines.append("- Digests are omitted from this Markdown table for readability; the JSON report has full image refs.")
    lines.append("")
    lines.append("## Summary")
    lines.append("")
    lines.append("| Image | Platform | Source | Critical | High |")
    lines.append("|---|---|---|---:|---:|")
    for e in entries:
        status = "" if e["scanned"] else "MISSING SCAN — "
        lines.append(
            f"| {status}`{e['image_ref']}` | {e['arch']} | `{e['source']}` | "
            f"{e['critical']} | {e['high']} |"
        )

    if missing:
        lines.append("")
        lines.append("## Missing scans")
        lines.append("")
        for image in missing:
            lines.append(f"- `{image}`")

    lines.append("")
    lines.append("## Findings")
    lines.append("")
    any_findings = False
    for e in entries:
        if not e["findings"]:
            continue
        any_findings = True
        lines.append(f"### `{e['image_ref']}` ({e['critical']} critical, {e['high']} high)")
        lines.append("")
        lines.append(f"Source: `{e['source']}` · platform: `{e['arch']}`")
        lines.append("")
        for f in e["findings"]:
            link = f"[{f['id']}]({f['url']})" if f["url"] else f["id"]
            title = f["title"] or "(no title)"
            fixed = f["fixed"] or "—"
            lines.append(
                f"- **{f['severity']}** {link} — `{f['package']}` "
                f"`{f['installed']}` → `{fixed}` — {title}"
            )
        lines.append("")
    if not any_findings:
        lines.append("No fixable HIGH or CRITICAL vulnerabilities were found in the scanned images.")
        lines.append("")

    Path(args.markdown).parent.mkdir(parents=True, exist_ok=True)
    with open(args.markdown, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines).rstrip() + "\n")

    print(
        f"wrote {args.markdown} and {args.json_out}: "
        f"{total_critical} critical, {total_high} high, {affected} affected, {len(missing)} missing"
    )


if __name__ == "__main__":
    sys.exit(main())
