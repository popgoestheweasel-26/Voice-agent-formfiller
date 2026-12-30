"""Build the deployment package: one zip with everything the server needs, the web screen pre-built.

    python deploy/package/make_package.py               # builds into release/
    python deploy/package/make_package.py --skip-build  # reuse the last web screen build (release/_site)

The zip's top folder is the install folder itself:
    START-HERE.txt   step-by-step installation (Windows or Linux server)
    API.txt          the server's API, for apps that use it
    VERSION.txt      version and source commit
    backend/         the Python service (no .env, data, models or .venv)
    frontend/site/   the web screen (ASP.NET Core, built with dotnet publish; runs on Windows and
                     Linux with the ASP.NET Core Runtime 8 or newer)
    deploy/          install scripts (windows/, install-linux.sh) and server configuration
    docs/            DEPLOYMENT.md (Linux details, sizing, troubleshooting), TESTING.md

Needs: git, the .NET SDK 8 or newer, Python 3. Also writes the unpacked folder next to the zip,
so its contents can be looked at.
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
WEB_PROJECT = FRONTEND / "ActivityAssistant.Web" / "ActivityAssistant.Web.csproj"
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
    dirty = bool(run(["git", "status", "--porcelain", "--", *INCLUDE, "frontend/ActivityAssistant.Web"], ROOT).strip())
    return f"{dt.date.today():%Y.%m.%d}-{sha}{'-modified' if dirty else ''}"


def build_site(site: Path) -> None:
    """dotnet publish: framework-dependent and portable (no runtime identifier), so the same
    files run on Windows and Linux."""
    if site.exists():
        shutil.rmtree(site)
    run(["dotnet", "publish", str(WEB_PROJECT), "-c", "Release", "-o", str(site), "--nologo",
         "-p:DebugType=None", "-p:GenerateDocumentationFile=false", "-p:UseAppHost=false"], ROOT)


def check_site(site: Path) -> None:
    for need in ("ActivityAssistant.Web.dll", "ActivityAssistant.Web.runtimeconfig.json", "appsettings.json",
                 "Yarp.ReverseProxy.dll", "wwwroot/js/app.js", "wwwroot/worklets/pcm-recorder.js",
                 "wwwroot/lib/select2/select2.min.js", "wwwroot/lib/THIRD-PARTY-NOTICES.txt"):
        if not (site / need).is_file():
            sys.exit(f"{site / need} is missing: run without --skip-build")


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

    site = Path(args.out) / "_site"
    if not args.skip_build:
        print("Building the web screen (dotnet publish) ...")
        build_site(site)
    check_site(site)

    files = git_files()
    for need in ("backend/app/main.py", "backend/requirements.txt", "deploy/windows/install.ps1",
                 "deploy/install-linux.sh", "deploy/env.production.example", "deploy/Caddyfile",
                 "deploy/activity-assistant-web.service", "deploy/windows/check.ps1",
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
    entries += [("frontend/site/" + p.relative_to(site).as_posix(), content(p), False)
                for p in sorted(site.rglob("*")) if p.is_file() and p.suffix != ".pdb"]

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
