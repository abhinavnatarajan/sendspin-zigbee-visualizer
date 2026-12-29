#!/usr/bin/env python3
"""Install the source companion from the running image and reload MA on change."""

import argparse
import fcntl
import hashlib
import io
import json
import subprocess
import tarfile
import tempfile
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener

DOMAIN = "sendspin_zigbee_visualizer"
SERVICE = "sendspin-zigbee-visualizer"
REQUIRED = {"__init__.py", "manifest.json"}


def provider_file(path):
    return path.name in {"manifest.json", "strings.json", "icon.svg"} or (
        path.suffix == ".py" and path.stem.isidentifier()
    )


def sources(archive):
    """Read only expected regular files, never extract archive paths as root."""
    files = {}
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        for member in tar:
            if member.isdir():
                continue
            path = Path(member.name)
            if (
                path.parent not in (Path("."), Path(DOMAIN))
                or not provider_file(path)
                or not member.isfile()
                or member.size > 1024 * 1024
                or path.name in files
            ):
                raise ValueError(f"Unexpected companion archive member {path}")
            files[path.name] = tar.extractfile(member).read()
    if not REQUIRED.issubset(files) or json.loads(files["manifest.json"])["domain"] != DOMAIN:
        raise ValueError("Incomplete companion or wrong provider domain")
    return files


def fingerprint(files):
    digest = hashlib.sha256()
    for name in sorted(files):
        digest.update(name.encode() + b"\0" + hashlib.sha256(files[name]).digest())
    return digest.hexdigest()


def install(parent, files, reload_provider, *, force=False):
    """Replace the mounted directory as a unit. Restore it if the restart fails."""
    target = parent / SERVICE
    if target.is_symlink():
        raise ValueError("Expected a directory, not a link")
    # Preserve existing v0.5.0 bind mounts. New installs use one flat directory.
    if (target / DOMAIN).exists():
        if (target / "manifest.json").exists():
            raise ValueError("Both flat and nested companion directories exist")
        target = target / DOMAIN
    if target.is_symlink():
        raise ValueError("Expected a directory, not a link")
    if target.exists():
        existing = {p.name for p in target.iterdir() if p.name != "__pycache__"}
        if any(
            p.is_symlink()
            or (p.name != "__pycache__" and (not p.is_file() or not provider_file(p)))
            for p in target.iterdir()
        ):
            raise ValueError("Unexpected files in the installed provider directory")
        if existing == set(files) and all((target / n).read_bytes() == b for n, b in files.items()):
            return False
    failed = parent / f".{SERVICE}.failed-companion"
    revision = fingerprint(files)
    if not force and failed.exists() and failed.read_text() == revision:
        raise RuntimeError("Restart previously failed for this revision. Repair and use --retry.")
    with tempfile.TemporaryDirectory(dir=target.parent) as directory:
        temp = Path(directory)
        stage, old = temp / "stage", temp / "old"
        stage.mkdir(mode=0o755)
        stage.chmod(0o755)
        for name, content in files.items():
            (stage / name).write_bytes(content)
            (stage / name).chmod(0o644)
        if target.exists():
            target.rename(old)
        try:
            stage.rename(target)
            reload_provider()
        except BaseException:
            if target.exists():
                target.rename(temp / "rejected")
            if old.exists():
                old.rename(target)
            failed.write_text(revision)
            if target.exists():
                reload_provider()
            raise
    failed.unlink(missing_ok=True)
    return True


def restart(args):
    if args.engine == "podman":
        subprocess.run(["systemctl", "restart", args.ma_unit], check=True)
    else:
        subprocess.run(["docker", "restart", args.ma_container], check=True)
    token = args.token_file.read_text().strip()
    request = Request("http://127.0.0.1:8966/health", headers={"Authorization": f"Bearer {token}"})
    opener = build_opener(ProxyHandler({}))
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        try:
            with opener.open(request, timeout=3) as response:
                if isinstance(json.load(response).get("ha_connected"), bool):
                    return
        except (URLError, OSError, ValueError):
            pass
        time.sleep(2)
    raise RuntimeError("Companion did not return after Music Assistant restart")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", choices=("podman", "docker"), default="podman")
    parser.add_argument("--ma-unit", default="ha-music-assistant.service")
    parser.add_argument("--ma-container", default="music-assistant")
    parser.add_argument(
        "--token-file", type=Path, default=Path("/srv/appdata") / SERVICE / "settings-token"
    )
    parser.add_argument(
        "--install-only", action="store_true", help="Initial copy before setting up mounts"
    )
    parser.add_argument(
        "--retry", action="store_true", help="Retry a revision that failed its health check"
    )
    args = parser.parse_args()
    parent = Path("/opt")
    parent.mkdir(mode=0o755, exist_ok=True)
    with (parent / f".{SERVICE}.sync.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        running = subprocess.check_output(
            [args.engine, "inspect", "--format", "{{.State.Running}}", SERVICE], text=True
        )
        if running.strip() != "true":
            raise RuntimeError("Visualizer is not running")
        archive = subprocess.check_output(
            [args.engine, "cp", f"{SERVICE}:/opt/companion/{DOMAIN}/.", "-"]
        )
        files = sources(archive)
        if not args.install_only and not args.token_file.is_file():
            raise RuntimeError("Missing shared credential")
        changed = install(
            parent, files, lambda: None if args.install_only else restart(args), force=args.retry
        )
        print("Companion updated" if changed else "Companion already current")


if __name__ == "__main__":
    main()
