"""Build the deployment package: one zip with everything the server needs, the web screen pre-built.

    python deploy/package/make_package.py               # builds into release/
    python deploy/package/make_package.py --skip-build  # reuse frontend/dist

The zip's top folder is the install folder itself:
    START-HERE.txt   step-by-step installation (Windows or Linux server)
    API.txt          the server's API, for apps that use it
    VERSION.txt      version and source commit
    backend/         the Python service (no .env, data, models or .venv)
    frontend/dist/   the web screen (served by the server itself)
    deploy/          install scripts (windows/, install-linux.sh) and server configuration
    docs/            DEPLOYMENT.md (Linux details, sizing, troubleshooting), TESTING.md

Needs: git, Node 20.19+ with frontend/node_modules (npm ci), Python 3. Also writes the unpacked
folder next to the zip, so its contents can be looked at.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"
HERE = Path(__file__).resolve().parent

# Source files that go in, as git sees them (tracked, or new and not ignored).
INCLUDE = ["backend/", "deploy/", "docs/", "README.md"]
EXCLUDE_PARTS = {"__pycache__", ".pytest_cache", "node_modules", ".venv"}
# Never shipped: the developer's settings, data, models; the package's own sources.
EXCLUDE_PATHS = {"backend/.env"}
EXCLUDE_PREFIXES = ("backend/data/", "backend/models/", "deploy/package/")
# Files read or run on Linux get Unix line endings; scripts are executable.
LF_SUFFIXES = {".sh", ".service", ".conf", ".example", ".py", ".txt", ".md", ".json", ".ini", ".js", ".html", ".css"}
LF_NAMES = {"Caddyfile"}
EXECUTABLE = {".sh"}


def run(cmd: list[str], cwd: Path) -> str:
    exe = shutil.which(cmd[0]) or cmd[0]
    return subprocess.run([exe, *cmd[1:]], cwd=cwd, check=True, capture_output=True, text=True).stdout


def git_files() -> list[str]:
    out = run(["git", "ls-files", "-co", "--exclude-standard", "--", *INCLUDE], ROOT)
    keep = []
    for rel in out.splitlines():
        if (rel in EXCLUDE_PATHS or rel.startswith(EXCLUDE_PREFIXES) or set(rel.split("/")) & EXCLUDE_PARTS
                or not (ROOT / rel).is_file()):
            continue
        keep.append(rel)
    return sorted(keep)


def version() -> str:
    sha = run(["git", "rev-parse", "--short", "HEAD"], ROOT).strip()
    dirty = bool(run(["git", "status", "--porcelain", "--", *INCLUDE, "frontend/src", "frontend/public"], ROOT).strip())
    return f"{dt.date.today():%Y.%m.%d}-{sha}{'-modified' if dirty else ''}"


def check_frontend() -> None:
    index = FRONTEND / "dist" / "index.html"
    if not index.is_file():
        sys.exit(f"{index} is missing: run without --skip-build")
    if '"/assets/' not in index.read_text(encoding="utf-8"):
        sys.exit(f"{index} has the wrong base path (it must reference /assets/...)")
    if not (FRONTEND / "dist" / "worklets" / "pcm-recorder.js").is_file():
        sys.exit("frontend/dist/worklets/pcm-recorder.js is missing")


def content(src: Path) -> bytes:
    data = src.read_bytes()
    if src.suffix in LF_SUFFIXES or src.name in LF_NAMES:
        data = data.replace(b"\r\n", b"\n")
    return data


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=str(ROOT / "release"))
    ap.add_argument("--skip-build", action="store_true")
    args = ap.parse_args()

    if not args.skip_build:
        print("Building the web screen (frontend/dist) ...")
        run(["npm", "run", "build"], FRONTEND)
    check_frontend()

    files = git_files()
    for need in ("backend/app/main.py", "backend/requirements.txt", "deploy/windows/install.ps1",
                 "deploy/install-linux.sh", "deploy/env.production.example", "deploy/Caddyfile",
                 "backend/app/integration/api.py", "backend/app/integration/crm.py",
                 "backend/app/integration/crm_config.py", "backend/app/integration/crm_clients.py",
                 "deploy/integration/receiver_example.py",
                 "deploy/integration/pull_example.py"):
        if need not in files:
            sys.exit(f"{need} is missing from the package file list")

    ver = version()
    name = f"activity-assistant-{ver}"
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    entries: list[tuple[str, bytes, bool]] = [
        ("START-HERE.txt", content(HERE / "START-HERE.txt"), False),
        ("API.txt", content(HERE / "API.txt"), False),
        ("VERSION.txt", (f"{ver}\nBuilt: {stamp}\nCommit: {run(['git', 'rev-parse', 'HEAD'], ROOT).strip()}\n"
                         "'-modified' means it was built with changes that were not committed yet.\n").encode(), False),
    ]
    entries += [(rel, content(ROOT / rel), Path(rel).suffix in EXECUTABLE) for rel in files]
    entries += [(p.relative_to(ROOT).as_posix(), content(p), False)
                for p in sorted((FRONTEND / "dist").rglob("*")) if p.is_file()]

    folder = out / name
    if folder.exists():
        shutil.rmtree(folder)
    target = out / f"{name}.zip"
    now = dt.datetime.now().timetuple()[:6]
    with zipfile.ZipFile(target, "w") as zf:
        for rel, data, executable in entries:
            info = zipfile.ZipInfo(f"{name}/{rel}", date_time=now)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o755 if executable else 0o644) << 16
            zf.writestr(info, data)
            dest = folder / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)

    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    (out / f"{name}.zip.sha256").write_text(f"{digest}  {target.name}\n", encoding="utf-8")
    print(f"\n{target}  ({target.stat().st_size / 1e6:.1f} MB, {len(entries)} files)\n{folder}\nSHA-256 {digest}")


if __name__ == "__main__":
    main()
