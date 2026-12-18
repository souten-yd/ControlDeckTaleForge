"""Build the signed-release input for TaleForge: a single PyInstaller executable plus the two manifests the
ControlDeck release-bundle lifecycle reads (control-deck-feature.json, control-deck-addon.json).

Same shape as ControlDeckSonicForge/scripts/build_release_bundle.py. TaleForge carries no model, so the
archive is small (tens of MB); the size floor below only rejects a build that did not finish.
Usage: <venv python with PyInstaller and TaleForge's requirements> scripts/build_release_bundle.py \\
         --version 0.1.0 --output-dir /abs/dir
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+(?:[-+][0-9A-Za-z.-]+)?$")
FEATURE_ID = "tale-forge"
MIN_EXECUTABLE_BYTES = 8 * 1024 * 1024   # a build killed half way (OOM) can still exit 0 and be signed otherwise
MIN_ARTIFACT_BYTES = 8 * 1024 * 1024
FRONTEND_FILES = ("index.html", "app.js", "app.css", "vendor/forge-kit.js", "vendor/forge-kit.css", "vendor/forge-kit.json")


def _feature_manifest(version: str) -> dict:
    return {"schema_version": 1, "feature_id": FEATURE_ID, "version": version, "platform": "linux",
            "architecture": "x86_64", "entrypoint": "bin/taleforge-core", "addon_manifest": "control-deck-addon.json",
            "provision_args": ["provision"], "smoke_args": ["doctor"], "service_args": ["serve"],
            "health_url": "http://127.0.0.1:9150/health"}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def _check_executable(path: Path) -> None:
    size = path.stat().st_size
    if size < MIN_EXECUTABLE_BYTES:
        raise SystemExit(f"built executable is only {size} bytes; the build did not finish")
    # Starting it is the surest check: a build from the wrong environment has the size but not the modules.
    done = subprocess.run([str(path), *_feature_manifest("0.0.0")["smoke_args"]], capture_output=True, timeout=300)
    if done.returncode != 0:
        raise SystemExit("built executable failed its smoke run:\n" + done.stdout.decode("utf-8", "replace")[-1500:]
                         + done.stderr.decode("utf-8", "replace")[-1500:])


def _check_artifact(path: Path, name: str) -> None:
    size = path.stat().st_size
    if size < MIN_ARTIFACT_BYTES:
        raise SystemExit(f"archive is only {size} bytes; the build did not finish")
    with tarfile.open(path, "r:gz") as archive:
        members = set(archive.getnames())
    missing = sorted({f"{name}/bin/taleforge-core", f"{name}/control-deck-addon.json",
                      f"{name}/control-deck-feature.json"} - members)
    if missing:
        raise SystemExit(f"archive is missing: {', '.join(missing)}")


def _stage_frontend(work: Path) -> Path:
    staged = work / "frontend"
    for name in FRONTEND_FILES:
        source = ROOT / "frontend" / name
        if not source.is_file():
            raise SystemExit(f"built frontend file is missing: frontend/{name} (run: ./tf.sh ui-build)")
        (staged / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, staged / name)
    return staged


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    if platform.system() != "Linux" or platform.machine().lower() not in {"x86_64", "amd64"}:
        raise SystemExit("only linux-x86_64 release bundles are supported")
    if VERSION_RE.fullmatch(args.version) is None or not args.output_dir.is_absolute():
        raise SystemExit("invalid --version or --output-dir (absolute path required)")
    if importlib.util.find_spec("PyInstaller") is None:
        raise SystemExit("PyInstaller is missing in the active environment")
    addon = json.loads((ROOT / "addon.json").read_text(encoding="utf-8"))
    found = re.search(r'^VERSION = "([^"]+)"', (ROOT / "backend/app.py").read_text(encoding="utf-8"), re.M)
    if found is None or not (args.version == addon.get("version") == found.group(1)):
        raise SystemExit("version mismatch between --version, addon.json and backend/app.py VERSION")
    if addon.get("id") != FEATURE_ID:
        raise SystemExit("addon.json id is not tale-forge")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    name = f"control-deck-tale-forge-{args.version}-linux-x86_64"
    with tempfile.TemporaryDirectory(prefix="taleforge-bundle-") as temporary:
        work = Path(temporary)
        dist = work / "dist"
        command = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--name", "taleforge-core",
                   "--paths", str(ROOT), "--collect-submodules", "backend", "--distpath", str(dist),
                   "--workpath", str(work / "build"), "--specpath", str(work),
                   "--add-data", f"{_stage_frontend(work)}:frontend", str(ROOT / "scripts/bundle_entrypoint.py")]
        subprocess.run(command, check=True, cwd=ROOT)
        bundle = work / name
        (bundle / "bin").mkdir(parents=True)
        shutil.copyfile(dist / "taleforge-core", bundle / "bin/taleforge-core")
        (bundle / "bin/taleforge-core").chmod(0o755)
        _check_executable(bundle / "bin/taleforge-core")
        (bundle / "control-deck-addon.json").write_text(json.dumps(addon, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (bundle / "control-deck-feature.json").write_text(
            json.dumps(_feature_manifest(args.version), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        artifact = args.output_dir / f"{name}.tar.gz"
        with tarfile.open(artifact, "w:gz", compresslevel=9) as archive:
            archive.add(bundle, arcname=name, recursive=True)
        _check_artifact(artifact, name)
        digest = _sha256(artifact)
        artifact.with_name(artifact.name + ".sha256").write_text(f"{digest}  {artifact.name}\n", encoding="ascii")
        print(json.dumps({"artifact": str(artifact), "sha256": digest, "bytes": artifact.stat().st_size}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
