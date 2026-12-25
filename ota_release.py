#!/usr/bin/env python3
"""Stage a signed build or promote its immutable assets to the public mirrors."""

import hashlib
import json
from pathlib import Path
import subprocess
import urllib.error
import urllib.parse
import urllib.request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request(base, token, path="", data=None, method="GET", output=None):
    url = base + path
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ValueError("OTA administration requires HTTPS")
    headers = {"X-Workbench-API-Token": token}
    if output is not None or isinstance(data, Path):
        args = ["curl", "--silent", "--show-error", "--fail", "--retry", "3",
                "--connect-timeout", "15", "--max-time", "900", "--request", method]
        # The token is supplied through stdin instead of appearing in argv or job logs.
        args += ["--config", "-"]
        config = f"header = {json.dumps('X-Workbench-API-Token: ' + token)}\n"
        if isinstance(data, Path):
            args += ["--header", "Content-Type: application/octet-stream", "--upload-file", str(data)]
        if output is not None:
            args += ["--output", str(output), "--write-out", "%{http_code}"]
        result = subprocess.run(args + [url], input=config, text=True, check=True, capture_output=True)
        if output is not None:
            if result.stdout != "200":
                raise ValueError(f"OTA download returned HTTP {result.stdout}")
            return None
        payload = json.loads(result.stdout)
    else:
        if data is not None:
            data = json.dumps(data).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        opener = urllib.request.build_opener(NoRedirect())
        with opener.open(req, timeout=60) as response:
            payload = json.load(response)
    if payload.get("code") != 200:
        raise ValueError(payload.get("msg") or "OTA administration request failed")
    return payload.get("data")


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def assets(version):
    return {
        "windows-x86_64": f"Workbench_{version}_x64-setup.exe",
        "darwin-aarch64": "Workbench_aarch64.app.tar.gz",
        "darwin-x86_64": "Workbench_x64.app.tar.gz",
        "macos-arm64-dmg": f"Workbench_{version}_aarch64.dmg",
        "macos-x64-dmg": f"Workbench_{version}_x64.dmg",
        "windows-portable": f"Workbench-{version}-windows-x64-portable.zip",
        "linux-deb": f"Workbench_{version}_amd64.deb",
        "linux-portable": f"Workbench-{version}-linux-x64-portable.tar.gz",
        "linux-flatpak": f"Workbench-{version}-x86_64.flatpak",
    }


def find_one(root, name):
    matches = list(root.rglob(name))
    if len(matches) != 1 or not matches[0].is_file():
        raise ValueError(f"Expected exactly one artifact named {name}, found {len(matches)}")
    return matches[0]


def stage(base, token, options):
    records = []
    paths = {}
    for kind, name in assets(options.version).items():
        # The macOS build emits Workbench.app.tar.gz inside an arch-specific artifact.
        if kind.startswith("darwin-"):
            arch = "arm64" if kind == "darwin-aarch64" else "x64"
            file = find_one(options.artifacts / f"ota-bundle-macos-{arch}", "Workbench.app.tar.gz")
        else:
            file = find_one(options.artifacts, name)
        signature = None
        if kind.startswith("darwin-") or kind == "windows-x86_64":
            signature = find_one(options.signatures, name + ".sig").read_text().strip()
        paths[kind] = file
        records.append({"kind": kind, "name": name, "size": file.stat().st_size,
                        "sha256": sha256(file), "signature": signature})
    manifest = {"version": options.version, "sourceSha": options.source, "runId": options.run_id,
                "notes": f"Workbench {options.version}", "assets": records}
    request(base, token, data=manifest, method="POST")
    for kind, file in paths.items():
        request(base, token, f"/{options.version}/assets/{kind}", data=file, method="PUT")
        print(f"Staged {kind}")
