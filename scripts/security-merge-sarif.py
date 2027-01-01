#!/usr/bin/env python3
"""Merge per-image Trivy SARIF files into one SARIF run.

GitHub code scanning closes alerts that are missing from the latest analysis of
a category. One merged run under one category means that alerts for an image
close when the image is fixed or removed from the compose files.

Each result gets the image reference prepended to its artifact URI so that the
same CVE in two images stays two separate alerts.

Usage: security-merge-sarif.py <images.json> <reports_dir> <out.sarif>
"""
import json
import sys
from pathlib import Path


def main() -> int:
    images_json, reports_dir, out_path = sys.argv[1:4]
    with open(images_json, encoding="utf-8") as fh:
        images = json.load(fh)

    merged_run = None
    rules = {}
    results = []
    for image in images:
        sarif_path = Path(reports_dir) / f"{image['id']}.sarif"
        if not sarif_path.exists():
            continue
        with open(sarif_path, encoding="utf-8") as fh:
            sarif = json.load(fh)
        for run in sarif.get("runs") or []:
            if merged_run is None:
                merged_run = {k: v for k, v in run.items() if k not in ("results", "tool", "originalUriBaseIds")}
                merged_run["tool"] = {"driver": {k: v for k, v in run["tool"]["driver"].items() if k != "rules"}}
            for rule in run["tool"]["driver"].get("rules") or []:
                rules.setdefault(rule["id"], rule)
            prefix = image["image"].split("@")[0]
            for result in run.get("results") or []:
                for loc in result.get("locations") or []:
                    art = loc.get("physicalLocation", {}).get("artifactLocation", {})
                    art.pop("uriBaseId", None)
                    art["uri"] = f"{prefix}/{art.get('uri', '')}".rstrip("/")
                results.append(result)

    if merged_run is None:
        merged_run = {"tool": {"driver": {"name": "Trivy", "informationUri": "https://github.com/aquasecurity/trivy"}}}
    merged_run["tool"]["driver"]["rules"] = sorted(rules.values(), key=lambda r: r["id"])
    merged_run["results"] = results
    # Keep rule indexes valid after the merge.
    index = {rule["id"]: i for i, rule in enumerate(merged_run["tool"]["driver"]["rules"])}
    for result in results:
        if result.get("ruleId") in index:
            result["ruleIndex"] = index[result["ruleId"]]

    out = {
        "version": "2.1.0",
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "runs": [merged_run],
    }
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(out, fh)
    print(f"merged {len(results)} results, {len(rules)} rules")
    return 0


if __name__ == "__main__":
    sys.exit(main())
