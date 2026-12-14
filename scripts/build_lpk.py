#!/usr/bin/env python3
"""Build the splitscope LPK (tar format, remote image reference).

Members mirror the proven 0.2.4 baseline: deploy_params.yml, icon.png,
manifest.yml, package.yml. The manifest/package templates carry
__VERSION__ / __IMAGE__ placeholders; deploy_params.yml is copied verbatim
(4 params: clash_api/clash_secret/mixed_proxy/discovery, all with defaults).

Version format: <base_version>-lzc.<N>  (base from app_config, upstream has
no releases; the upstream commit sha is recorded in state/BUILD_INFO).
"""
import argparse
import io
import json
import os
import tarfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PKG = os.path.join(ROOT, "packaging")


def build(version, image, out_dir):
    man = open(os.path.join(PKG, "manifest.yml"), encoding="utf-8").read()
    pkg = open(os.path.join(PKG, "package.yml"), encoding="utf-8").read()
    man = man.replace("__IMAGE__", image)
    pkg = pkg.replace("__VERSION__", version)
    if "__IMAGE__" in man or "__VERSION__" in pkg:
        raise SystemExit("unsubstituted placeholder")
    if "{{ .U." in man:
        import re
        used = set(re.findall(r"\{\{\s*\.U\.(\w+)", man))
        defined = set(re.findall(r"^\s*- id:\s*(\w+)",
                      open(os.path.join(PKG, "deploy_params.yml"), encoding="utf-8").read(), re.M))
        missing = used - defined
        if missing:
            raise SystemExit(f"undefined deploy params referenced: {missing}")
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, f"cloud.lazycat.app.splitscope-v{version}.lpk")
    files = {
        "deploy_params.yml": open(os.path.join(PKG, "deploy_params.yml"), "rb").read(),
        "icon.png": open(os.path.join(PKG, "icon.png"), "rb").read(),
        "manifest.yml": man.encode(),
        "package.yml": pkg.encode(),
    }
    with tarfile.open(out, "w") as t:
        for name, data in files.items():
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            ti.mtime = 0
            ti.mode = 0o644
            t.addfile(ti, io.BytesIO(data))
    print(out, os.path.getsize(out), "bytes")
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", required=True)
    ap.add_argument("--image", required=True)
    ap.add_argument("--out", default=os.path.join(ROOT, "dist"))
    a = ap.parse_args()
    build(a.version, a.image, a.out)