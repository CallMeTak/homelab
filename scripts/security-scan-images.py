#!/usr/bin/env python3
"""Emit the container-image scan matrix as compact JSON.

Sources are the repo-managed compose files:
  apps/*/docker-compose.yml, gateway/docker-compose.yml, and the vendored
  infra/rakazo/docker-compose.images.yml

Variable defaults in image references are resolved (${VAR:-default}). For
compose files listed in ENV_FILES, values from the matching .env.example win
over the inline default (this is how infra/rakazo pins its app images).
Variables without a value are skipped because their values live in host/Komodo
env. Images built from this repo (pixieset-mcp, komodo-secret-mcp) are scanned
by .github/workflows/repo-security.yml instead.

Architecture follows the stack placement:
  - aiostreams, hermes, homepage, pixieset-mcp, gateway, and infra/rakazo run
    on the ARM64 VPS -> linux/arm64
  - other apps run on the x86_64 unRAID node -> linux/amd64
"""
import glob
import hashlib
import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)

ARM64_PREFIXES = (
    "gateway/",
    "infra/rakazo/",
    "apps/aiostreams/",
    "apps/hermes/",
    "apps/homepage/",
    "apps/pixieset-mcp/",
)

# compose file -> env example whose concrete values override inline defaults
ENV_FILES = {
    "infra/rakazo/docker-compose.images.yml": "infra/rakazo/.env.example",
}

VAR_RE = re.compile(r"\$\{([A-Za-z0-9_]+)(?:(:-|-|:\?|\?)([^}]*))?\}")


def arch_for(path: str) -> str:
    return "linux/arm64" if path.startswith(ARM64_PREFIXES) else "linux/amd64"


def load_env_example(path: str) -> dict:
    values = {}
    if not path or not os.path.exists(path):
        return values
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            value = value.strip().strip("\"'")
            if value and "<" not in value:
                values[key.strip()] = value
    return values


def resolve_image(raw: str, env: dict) -> str:
    # Resolve ${NAME:-default}; env-example values win; required vars stay unresolved.
    def repl(match: re.Match) -> str:
        name, op, default = match.group(1), match.group(2), match.group(3)
        if name in env:
            return env[name]
        if op in (":-", "-"):
            return default
        return match.group(0)

    return VAR_RE.sub(repl, raw)


def main() -> None:
    files = (
        sorted(glob.glob("apps/*/docker-compose.yml"))
        + ["gateway/docker-compose.yml"]
        + sorted(ENV_FILES)
    )
    seen = set()
    images = []
    for path in files:
        path = path.replace(os.sep, "/")
        if not os.path.exists(path):
            continue
        arch = arch_for(path)
        env = load_env_example(ENV_FILES.get(path, ""))
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                match = re.match(r"\s*image:\s*([^\s#]+)", line)
                if not match:
                    continue
                raw = match.group(1).strip("\"'")
                if "<" in raw:
                    continue
                image = resolve_image(raw, env)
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


if __name__ == "__main__":
    main()
