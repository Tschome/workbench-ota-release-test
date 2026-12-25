#!/usr/bin/env python3
"""Run only against the private Workbench OTA rehearsal repository and local tunnel."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
from urllib.parse import quote

import ota_release

REPO = "Tschome/workbench-ota-release-test"
VERSION = "1.1.1"
BASE = "https://localhost:17998/prod-api/workbench/admin/ota"

def github(*args):
    result = subprocess.run(["gh", *args, "--repo", REPO], check=True, text=True, stdout=subprocess.PIPE)
    return result.stdout

def run():
    if os.environ["GITHUB_REPOSITORY"] != REPO or os.environ["GITHUB_REF"] != "refs/heads/main":
        raise SystemExit("Use the dedicated private rehearsal repository")
    if os.environ["VERSION"] != VERSION:
        raise SystemExit("Unexpected rehearsal version")
    runtime = Path(os.environ["WB_OTA_LAB_RUNTIME"])
    os.environ["SSL_CERT_FILE"] = str(runtime / "tls.pem")
    os.environ["CURL_CA_BUNDLE"] = str(runtime / "tls.pem")
    os.environ["NO_PROXY"] = "localhost,127.0.0.1"
    os.environ["no_proxy"] = "localhost,127.0.0.1"
    tokens = json.loads((runtime / "tokens.json").read_text())
    if os.environ["PHASE"] == "stage":
        fixture = Path((runtime / "artifacts-path").read_text().strip())
        ota_release.stage(BASE, tokens["upload"], SimpleNamespace(
            version=VERSION, source="8ce7c5836a11d280d8f121d47cbbabbbe899fa83", run_id="51219401854",
            artifacts=fixture / "artifacts", signatures=fixture / "signatures"))
        print("7997 registered the existing signed test assets and accepted all nine uploads.")
    elif os.environ["PHASE"] == "promote":
        promote(tokens["promote"])
    else:
        raise SystemExit("Unexpected rehearsal phase")

def promote(token):
    tag = f"v{VERSION}"
    quote_tag = quote(tag, safe="")
    record = ota_release.request(BASE, token, f"/{VERSION}/publication", method="POST")
    assert record["version"] == VERSION
    assert {item["kind"]: item["name"] for item in record["assets"]} == ota_release.assets(VERSION)
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        digests = {}
        platforms = {}
        for asset in record["assets"]:
            path = root / asset["name"]
            ota_release.request(BASE, token, f"/{VERSION}/accepted/{asset['kind']}", output=path)
            expected = asset["sha256"]
            assert path.stat().st_size == asset["size"] and ota_release.sha256(path) == expected
            digests[path.name] = expected
            signature = asset.get("signature")
            if signature:
                sig_path = root / f"{path.name}.sig"
                sig_path.write_text(signature, encoding="ascii")
                digests[sig_path.name] = ota_release.sha256(sig_path)
                platforms[asset["kind"]] = {
                    "signature": signature,
                    "url": f"https://github.com/{REPO}/releases/download/{quote_tag}/{path.name}",
                }
        manifest = root / "latest.json"
        manifest.write_text(json.dumps({"version": VERSION, "notes": "Private rehearsal only", "platforms": platforms}))
        digests[manifest.name] = ota_release.sha256(manifest)
        view = subprocess.run(["gh", "release", "view", tag, "--repo", REPO, "--json", "assets"], text=True, capture_output=True)
        if view.returncode != 0:
            github("release", "create", tag, "--target", "main", "--title", f"Workbench {VERSION} OTA rehearsal",
                   "--notes", "Private OTA rehearsal from existing 7997 accepted artifacts. Do not distribute.",
                   "--prerelease", "--latest=false")
            view_assets = []
        else:
            view_assets = json.loads(view.stdout)["assets"]
        existing = {asset["name"] for asset in view_assets}
        for name in digests.keys() - existing:
            github("release", "upload", tag, str(root / name))
        downloaded = root / "downloaded"
        downloaded.mkdir()
        github("release", "download", tag, "--pattern", "*", "--dir", str(downloaded))
        for name, expected in digests.items():
            assert ota_release.sha256(downloaded / name) == expected, name
        print(f"Private GitHub Release verified {len(digests)} artifacts and manifests.")
        ota_release.request(BASE, token, f"/{VERSION}/published/{record['runId']}", method="PUT")
        print("7997 recorded the completed test publication.")

if __name__ == "__main__":
    run()
