#!/usr/bin/env python3
"""Emit the container-image scan matrix as compact JSON.

Sources are the repo-managed compose files:
  apps/*/docker-compose.yml and gateway/docker-compose.yml

Variable defaults in image references are resolved (${VAR:-default}); variables
without a default are skipped because their values live in host/Komodo env.
Architecture follows the stack placement:
  - aiostreams, hermes, homepage, pixieset-mcp, and gateway run on the ARM64 VPS -> linux/arm64
  - other apps run on the x86_64 unRAID node -> linux/amd64
"""
import glob
import hashlib
import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)


def arch_for(path: str) -> str:
    if path.startswith("gateway/"):
        return "linux/arm64"
    if (
        path.startswith("apps/aiostreams/")
        or path.startswith("apps/hermes/")
        or path.startswith("apps/homepage/")
        or path.startswith("apps/pixieset-mcp/")
    ):
        return "linux/arm64"
    return "linux/amd64"


def resolve_image(raw: str) -> str:
    # Resolve ${NAME:-default} only; leave required variables unresolved.
    def repl(match: re.Match) -> str:
        return match.group(3) if match.group(2) else ""

    return re.sub(r"\$\{([A-Za-z0-9_]+)(?:(:-|-)([^}]*))?\}", repl, raw)


files = sorted(glob.glob("apps/*/docker-compose.yml")) + ["gateway/docker-compose.yml"]
seen = set()
images = []
for path in files:
    arch = arch_for(path)
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            match = re.match(r"\s*image:\s*([^\s#]+)", line)
            if not match:
                continue
            raw = match.group(1).strip("\"'")
            if "<" in raw:
                continue
            image = resolve_image(raw)
            if not image or "${" in image:
                continue
            key = (image, arch)
            if key in seen:
                continue
            seen.add(key)
            slug = re.sub(r"[^a-z0-9]+", "-", f"{image} {arch}".lower()).strip("-")[:70]
            digest = hashlib.sha1(f"{image}|{arch}".encode()).hexdigest()[:8]
            images.append(
                {
                    "id": f"{slug}-{digest}",
                    "image": image,
                    "arch": arch,
                    "source": path,
                }
            )

print(json.dumps(images, separators=(",", ":")))
