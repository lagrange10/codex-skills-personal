"""Check or upgrade the pinned Persona Docker image in WSL."""

import argparse
from datetime import datetime
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tempfile
import time
from urllib.request import Request, urlopen


IMAGE = "ghcr.io/nwverse/persona"
RELEASE_API = "https://api.github.com/repos/nwverse/persona/releases/latest"
VERSION = re.compile(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)")
PIN = re.compile(rb"(?m)^PERSONA_IMAGE=ghcr\.io/nwverse/persona:([0-9.]+)\r?$")
SHA256 = re.compile(r"sha256:[0-9a-f]{64}")
SERVICES = ("edge", "hub-blue", "manager")


def version_tuple(version: str) -> tuple[int, int, int]:
    match = VERSION.fullmatch(version)
    if not match:
        raise ValueError(f"Expected a stable X.Y.Z version, got {version!r}")
    return tuple(map(int, match.groups()))


def release_version() -> str:
    request = Request(RELEASE_API, headers={"Accept": "application/vnd.github+json", "User-Agent": "persona-updater"})
    with urlopen(request, timeout=20) as response:
        release = json.load(response)
    if release["prerelease"] or release["draft"]:
        raise RuntimeError("GitHub did not return a published stable release")
    return release["tag_name"].removeprefix("v")


def compose(*args: str, capture: bool = False, timeout: int = 60, stdout=None):
    return subprocess.run(
        ["docker", "compose", *args], check=True, text=capture,
        stdout=subprocess.PIPE if capture else stdout, timeout=timeout,
    )


def verify_compose_images(image: str) -> None:
    services = json.loads(compose("config", "--format", "json", capture=True).stdout)["services"]
    for name in SERVICES:
        if services.get(name, {}).get("image") != image:
            raise RuntimeError(f"Compose service {name} does not use {image}. Check its image overrides.")


def prepare_image(image: str, pull_timeout: int, local_image_digest: str | None) -> None:
    if not local_image_digest:
        print(f"Pulling {image} (timeout {pull_timeout} seconds).", flush=True)
        subprocess.run(["docker", "pull", image], check=True, timeout=pull_timeout)
        return

    result = subprocess.check_output(["docker", "image", "inspect", image], timeout=30)
    metadata, = json.loads(result)
    manifest_ref = f"{IMAGE}@{local_image_digest}"
    if local_image_digest != metadata.get("Id") and manifest_ref not in (metadata.get("RepoDigests") or []):
        raise RuntimeError(f"The local image {image} does not match {local_image_digest}")
    print(f"Using verified local image {image}.", flush=True)


def hub_status() -> tuple[str, str]:
    status = compose("exec", "-T", "edge", "personad", "hub", "switch", "--status", capture=True, timeout=12).stdout
    edge = re.search(r"\bedge (\d+\.\d+\.\d+)\b", status)
    active = re.search(r"\bslot blue serving (\d+\.\d+\.\d+)\b", status)
    if not edge or not active or "held=false" not in status or "standby=none" not in status:
        raise RuntimeError("Expected an unheld blue slot without a standby")
    return edge[1], active[1]


def recreate(version: str) -> None:
    compose("up", "-d", "--no-deps", "--pull", "never", *SERVICES, timeout=180)
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        try:
            running = compose("ps", "--services", "--status", "running", capture=True, timeout=12)
            if set(SERVICES).issubset(running.stdout.splitlines()) and hub_status() == (version, version):
                return
        except (RuntimeError, subprocess.SubprocessError):
            pass
        time.sleep(2)
    raise RuntimeError(f"Persona services did not come online with Edge and Hub serving {version}")


def update_env(content: bytes) -> None:
    import stat

    path = Path(".env")
    mode = stat.S_IMODE(path.stat().st_mode)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".persona-env-", delete=False) as temp:
        temp.write(content)
        os.fchmod(temp.fileno(), mode)
    os.replace(temp.name, path)


def backup_deployment() -> Path:
    backup_root = Path("backups")
    backup_root.mkdir(mode=0o700, exist_ok=True)
    prefix = f"update-{datetime.now():%Y%m%d-%H%M%S}-"
    backup = Path(tempfile.mkdtemp(dir=backup_root, prefix=prefix))
    with (backup / "postgres.sql").open("wb") as output:
        compose("exec", "-T", "postgres", "sh", "-c", 'exec pg_dumpall -U "$POSTGRES_USER"',
                stdout=output, timeout=300)
    if not (backup / "postgres.sql").stat().st_size:
        raise RuntimeError(f"The database backup is empty: {backup}")
    files = [".env", "compose.yaml", "data"]
    if Path("extension-seccomp.json").is_file():
        files.append("extension-seccomp.json")
    subprocess.run(
        ["tar", "--exclude=data/run", "-czf", str(backup / "deployment.tar.gz"), *files],
        check=True, timeout=300,
    )
    return backup


def update_in_wsl(target: str, apply: bool, pull_timeout: int, local_image_digest: str | None) -> None:
    if apply:
        import fcntl

        with Path(".persona-update.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise RuntimeError("A Persona update is already running") from error
            update_deployment(target, apply, pull_timeout, local_image_digest)
    else:
        update_deployment(target, apply, pull_timeout, local_image_digest)


def update_deployment(target: str, apply: bool, pull_timeout: int, local_image_digest: str | None) -> None:
    content = Path(".env").read_bytes()
    pins = list(PIN.finditer(content))
    if len(pins) != 1:
        raise ValueError("Expected one PERSONA_IMAGE=ghcr.io/nwverse/persona:X.Y.Z line in .env")
    pin = pins[0]
    current = pin[1].decode("ascii")
    print(f"Persona image: {current} -> {target}", flush=True)
    if version_tuple(target) < version_tuple(current):
        print("The target is older than the pinned image. No downgrade was made.")
        return
    if target == current:
        if apply and hub_status() != (current, current):
            raise RuntimeError("The image is already pinned, but the running versions disagree. Check the previous update.")
        print("The target matches the pinned image. No restart needed.")
        return
    if not apply:
        print("A newer stable version is available. Use --apply to upgrade.")
        return

    old_image = f"{IMAGE}:{current}"
    new_image = f"{IMAGE}:{target}"
    verify_compose_images(old_image)
    if hub_status() != (current, current):
        raise RuntimeError("The running Edge and Hub must match the pinned version before updating")
    prepare_image(new_image, pull_timeout, local_image_digest)
    backup = backup_deployment()
    print(f"Backup saved to {backup.resolve()}", flush=True)
    update_env(content[:pin.start(1)] + target.encode("ascii") + content[pin.end(1):])
    try:
        verify_compose_images(new_image)
        recreate(target)
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as update_error:
        print(f"Update failed: {update_error}. Trying the previous image.", file=sys.stderr, flush=True)
        try:
            update_env(content)
            recreate(current)
        except (OSError, RuntimeError, subprocess.SubprocessError) as rollback_error:
            raise RuntimeError(f"Previous image did not recover: {rollback_error}. Backup: {backup.resolve()}") from update_error
        raise RuntimeError(f"Previous image {current} is serving again. Backup: {backup.resolve()}") from update_error
    print(f"Update complete: Edge and Hub are serving {target}.", flush=True)


def run_from_windows(args: argparse.Namespace, target: str) -> int:
    script = Path(__file__).resolve()
    default_config = script.with_name("persona.local.json")
    config_path = args.config or default_config
    config = {}
    if args.config or config_path.is_file():
        config = json.loads(config_path.read_text(encoding="utf-8-sig"))
        if not isinstance(config, dict):
            raise ValueError("Expected a JSON object as the local configuration")
    distro = config.get("wsl_distro", "PersonaHub")
    hub_dir = config.get("wsl_hub_dir", "/opt/persona-hub")
    if not isinstance(distro, str) or not distro.strip() or not isinstance(hub_dir, str) or not PurePosixPath(hub_dir).is_absolute():
        raise ValueError("Configure wsl_distro and an absolute Linux wsl_hub_dir")
    command = ["wsl.exe", "-d", distro, "-u", "root", "--cd", hub_dir, "--exec", "python3", "-",
               "--version", target, "--pull-timeout", str(args.pull_timeout)]
    if args.apply:
        command.append("--apply")
    if args.local_image_digest:
        command += ["--local-image-digest", args.local_image_digest]
    return subprocess.run(command, input=script.read_bytes()).returncode


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", help="Stable target version. Defaults to the latest GitHub release.")
    parser.add_argument("--apply", action="store_true", help="Back up, replace Docker containers, and verify the new version.")
    parser.add_argument("--pull-timeout", type=int, default=1800, help="Maximum image pull duration in seconds.")
    parser.add_argument("--local-image-digest", help="Use an already loaded image with this verified sha256 digest.")
    parser.add_argument("--config", type=Path, default=os.environ.get("PERSONA_CONFIG") or None,
                        help="Windows launcher configuration (also set by PERSONA_CONFIG)")
    args = parser.parse_args()
    if args.pull_timeout <= 0:
        parser.error("--pull-timeout must be positive")
    if args.local_image_digest and not SHA256.fullmatch(args.local_image_digest):
        parser.error("--local-image-digest must be sha256: followed by 64 lowercase hexadecimal digits")
    try:
        target = args.version or release_version()
        version_tuple(target)
        if os.name == "nt":
            return run_from_windows(args, target)
        update_in_wsl(target, args.apply, args.pull_timeout, args.local_image_digest)
        return 0
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"Persona update failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
