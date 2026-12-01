"""Install VencOverlay using a persistent upstream Vencord checkout."""

import argparse
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from configparser import ConfigParser
from configparser import Error as ConfigError
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from time import monotonic, sleep

from scripts import credentials, native_artifacts
from scripts.artifacts import object_dict, require, string

ROOT = Path(__file__).resolve().parents[1]
APP = "com.discordapp.Discord"
UPSTREAM = "https://github.com/Vendicated/Vencord.git"
INSTALLER = (
    "https://github.com/Vencord/Installer/releases/latest/download/VencordInstallerCli-linux"
)
HOST_BUS = "org.freedesktop.Flatpak"
BUNDLES = ("patcher.js", "preload.js", "renderer.js", "renderer.css")


def run(*args: str, cwd: Path | None = None) -> None:
    subprocess.run(args, cwd=cwd, check=True)


def query(*args: str) -> str:
    return subprocess.check_output(args, text=True, timeout=30).strip()


def xdg(key: str, default: Path) -> Path:
    path = Path(os.environ.get(key, ""))
    return path if path.is_absolute() else default


def safe_path(path: Path) -> None:
    require(path.is_absolute(), f"Expected absolute path: {path}")
    require(not any(p.is_symlink() for p in (path, *path.parents)), f"Symlink: {path}")


@dataclass(frozen=True)
class Paths:
    host: Path
    desktop: Path
    config: Path
    lock: Path

    @property
    def tls(self) -> Path:
        return self.host / "tls"

    @property
    def source(self) -> Path:
        return self.host / "Vencord"

    @property
    def patcher(self) -> Path:
        return self.source / "dist/patcher.js"

    @property
    def standard(self) -> Path:
        return self.config / "Vencord/dist/patcher.js"

    @property
    def marker(self) -> Path:
        return self.host / "scope"

    @property
    def update_policy(self) -> Path:
        return self.host / "update-policy"

    @property
    def desktop_backup(self) -> Path:
        return self.host / "managed.desktop"

    @classmethod
    def current(cls) -> "Paths":
        home = Path.home()
        data = xdg("XDG_DATA_HOME", home / ".local/share")
        runtime = Path(os.environ.get("XDG_RUNTIME_DIR", ""))
        require(runtime.is_absolute() and runtime.is_dir(), "XDG_RUNTIME_DIR is required")
        require(runtime.stat().st_uid == os.getuid(), "Invalid runtime directory owner")
        return cls(
            data / "vencoverlay/source-based",
            data / "applications" / f"{APP}.desktop",
            xdg("XDG_CONFIG_HOME", home / ".config"),
            runtime / "vencoverlay-discord.lock",
        )


@dataclass(frozen=True)
class Discord:
    scope: str
    deployment: Path
    app_dir: Path

    @property
    def resources(self) -> Path:
        return self.deployment / "files/discord/resources"

    @property
    def exported_desktop(self) -> Path:
        return self.deployment / "export/share/applications" / f"{APP}.desktop"


def detect(scope: str | None) -> Discord:
    found: list[Discord] = []
    for candidate in ("user", "system"):
        if scope is not None and candidate != scope:
            continue
        try:
            location = subprocess.check_output(
                ("flatpak", "info", f"--{candidate}", "--show-location", APP, "stable"),
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=30,
            ).strip()
        except subprocess.CalledProcessError:
            continue
        deployment = Path(location).resolve(strict=True)
        app_dir = deployment.parents[2]
        ref = query("flatpak", "info", f"--{candidate}", "--show-ref", APP, "stable")
        require(ref == f"app/{APP}/x86_64/stable", "Unsupported Discord Flatpak ref")
        require(
            app_dir.name == APP and (app_dir / "current/active").resolve(strict=True) == deployment,
            "Unsupported Flatpak deployment layout",
        )
        discord = Discord(candidate, deployment, app_dir)
        require(discord.resources.is_dir(), "Unsupported Discord resources layout")
        found.append(discord)
    require(len(found) == 1, "Install Discord Flatpak or select one installation with --scope")
    return found[0]


def stopped() -> None:
    deadline = monotonic() + 5
    while APP in query("flatpak", "ps", "--columns=application").splitlines():
        require(monotonic() < deadline, "Completely close Discord, including its tray icon")
        sleep(0.25)


def points_to(discord: Discord, patcher: Path) -> bool:
    app = discord.resources / "app.asar"
    original = discord.resources / "_app.asar"
    if not app.is_file() or not original.is_file() or app.stat().st_size > 65536:
        return False
    entry = ("require(" + json.dumps(str(patcher), ensure_ascii=False) + ")").encode()
    return entry in app.read_bytes()


def check_target(discord: Discord, paths: Paths) -> None:
    require((discord.resources / "app.asar").is_file(), "Missing Discord application archive")
    if (discord.resources / "_app.asar").exists():
        require(
            points_to(discord, paths.standard) or points_to(discord, paths.patcher),
            "Unknown Discord patch. Restore standard Vencord before continuing.",
        )


def verify_patch(discord: Discord, patcher: Path) -> None:
    require(points_to(discord, patcher), "Vencord installer did not restore the expected patch")
    require(patcher.is_file(), "Vencord patcher missing")
    sandbox = query(
        "flatpak",
        "run",
        f"--{discord.scope}",
        "--branch=stable",
        "--arch=x86_64",
        "--command=sha256sum",
        APP,
        str(patcher),
    )
    require(
        bool(sandbox.split()) and sandbox.split()[0] == sha256(patcher.read_bytes()).hexdigest(),
        "Discord cannot read the expected Vencord runtime",
    )


def invoke_installer(discord: Discord, paths: Paths, *, standard: bool = False) -> None:
    stopped()
    require(detect(discord.scope) == discord, "Discord deployment changed; retry the operation")
    check_target(discord, paths)
    with tempfile.TemporaryDirectory(prefix="vencoverlay-installer-") as tmp:
        binary = Path(tmp) / "VencordInstallerCli-linux"
        run(
            "curl",
            "--fail",
            "--location",
            "--silent",
            "--show-error",
            "--output",
            str(binary),
            INSTALLER,
        )
        binary.chmod(0o700)
        args = [
            "env",
            "-u",
            "VENCORD_USER_DATA_DIR",
            "-u",
            "VENCORD_DEV_INSTALL",
            "-u",
            "DISCORD_USER_DATA_DIR",
            f"XDG_CONFIG_HOME={paths.config}",
        ]
        if not standard:
            args += [f"VENCORD_USER_DATA_DIR={paths.source}", "VENCORD_DEV_INSTALL=1"]
        args += [
            str(binary),
            "--repair" if standard else "--install",
            "--location",
            str(discord.app_dir),
        ]
        if discord.scope == "system":
            args.insert(0, "sudo")
        run(*args)
    require(detect(discord.scope) == discord, "Discord deployment changed; retry the operation")
    verify_patch(discord, paths.standard if standard else paths.patcher)


def desktop_contents(discord: Discord, paths: Paths) -> bytes:
    source = discord.exported_desktop.read_text()
    wrapper = str(paths.host / "discord-with-overlay")
    require(not any(c in wrapper for c in '\\"\n\r$`%'), "Unsupported launcher path")
    lines: list[str] = []
    count = 0
    for line in source.splitlines():
        if line.startswith("Exec="):
            match = re.fullmatch(
                r"Exec=(?:/usr/bin/)?flatpak run ((?:--[^ ]+ )*)" + re.escape(APP) + r"( .*)?",
                line,
            )
            if match is None:
                raise ValueError(f"Unsupported Discord launch command: {line}")
            require(
                set(match.group(1).split())
                <= {
                    "--branch=stable",
                    "--arch=x86_64",
                    f"--command={APP}",
                    "--file-forwarding",
                },
                "Unsupported Discord launch options",
            )
            line = f'Exec="{wrapper}"{match.group(2) or ""}'
            count += 1
        elif line == "DBusActivatable=true":
            line = "DBusActivatable=false"
        lines.append(line)
    require(count > 0, "Discord launcher has no Exec entry")
    return ("\n".join(lines) + "\n").encode()


def launcher(discord: Discord) -> bytes:
    return (
        (ROOT / "scripts/discord-with-overlay.sh")
        .read_text()
        .replace("@SCOPE@", discord.scope)
        .replace("@ARCH@", "x86_64")
        .encode()
    )


def check_paths(paths: Paths, discord: Discord) -> None:
    for path in (
        paths.host,
        paths.source,
        paths.marker,
        paths.update_policy,
        paths.desktop,
        paths.desktop_backup,
        paths.host / "vencoverlay",
        paths.host / "discord-with-overlay",
        paths.tls,
        paths.host / "scripts",
        paths.host / "scripts/credentials.py",
        paths.host / "scripts/artifacts.py",
    ):
        safe_path(path)
    require(
        not (paths.host.parent / "flatpak").exists(),
        "Remove the old VencOverlay installation using its original uninstaller first",
    )
    if paths.host.exists():
        require(
            paths.marker.is_file() and paths.marker.read_text().strip() == discord.scope,
            "Unmanaged installation directory or different Flatpak scope",
        )
    if paths.desktop.exists():
        require(
            paths.desktop_backup.is_file()
            and paths.desktop.read_bytes() == paths.desktop_backup.read_bytes(),
            "Existing user Discord launcher is not owned by VencOverlay",
        )


def check_checkout(source: Path) -> None:
    safe_path(source)
    require((source / ".git").is_dir(), "Managed Vencord checkout missing")
    require(
        query("git", "-C", str(source), "config", "--get", "remote.origin.url") == UPSTREAM,
        "Unexpected Vencord origin",
    )
    require(
        query("git", "-C", str(source), "branch", "--show-current") == "main",
        "Expected Vencord main branch",
    )
    require(
        not query("git", "-C", str(source), "status", "--porcelain", "--untracked-files=all"),
        "Vencord checkout contains local changes",
    )
    plugins = source / "src/userplugins"
    safe_path(plugins / "vencoverlay")
    require(
        not plugins.exists() or all(p.name == "vencoverlay" for p in plugins.iterdir()),
        "Unexpected custom plugins in managed checkout",
    )


def update_policy(paths: Paths) -> str:
    require(paths.update_policy.is_file(), "Update policy missing; run ./install.sh")
    policy = paths.update_policy.read_text().strip()
    require(policy in {"manual", "automatic", "automatic-owned"}, "Invalid update policy")
    return policy


def select_updates(paths: Paths) -> None:
    if paths.update_policy.exists():
        update_policy(paths)
        return
    print("Automatic Vencord updates require Discord and its plugins to execute host commands.")
    print("This bypasses Flatpak isolation with your user privileges.")
    print("Otherwise, update using ./install.sh --update with Discord closed.")
    automatic = input("Enable Vencord automatic updates? [y/N] ").strip().lower() == "y"
    paths.update_policy.write_text("automatic\n" if automatic else "manual\n")


class FlatpakConfigParser(ConfigParser):
    def optionxform(self, optionstr: str) -> str:
        return optionstr


def host_execution_allowed(discord: Discord) -> bool:
    metadata = FlatpakConfigParser(interpolation=None)
    metadata.read_string(
        query("flatpak", "info", f"--{discord.scope}", "--show-permissions", APP, "stable")
    )
    if "session-bus" in metadata.get("Context", "sockets", fallback="").split(";"):
        return True
    for name in (HOST_BUS, "org.freedesktop.*", "org.*"):
        value = metadata.get("Session Bus Policy", name, fallback="")
        if value:
            return value in {"talk", "own"}
    return False


def ensure_update_permission(paths: Paths, discord: Discord) -> None:
    if update_policy(paths) == "manual" or host_execution_allowed(discord):
        return
    run("flatpak", "override", "--user", f"--talk-name={HOST_BUS}", APP)
    paths.update_policy.write_text("automatic-owned\n")
    require(host_execution_allowed(discord), "Could not enable Vencord updater permission")


def check_build(source: Path, *, automatic: bool) -> None:
    for name in BUNDLES:
        require((source / "dist" / name).is_file(), f"Missing Vencord build: {name}")
    with (source / "dist/patcher.js").open() as file:
        header = [file.readline().strip() for _ in range(4)]
    require(
        header[1:]
        == [
            "// Standalone: false",
            "// Platform: linux",
            f"// Updater Disabled: {str(not automatic).lower()}",
        ],
        "Unexpected Vencord build configuration",
    )
    require(
        b"VencOverlay" in (source / "dist/renderer.js").read_bytes(),
        "VencOverlay plugin missing from build",
    )


def build(paths: Paths, plugin: Path | None) -> None:
    source = paths.source
    automatic = update_policy(paths) != "manual"
    flags = () if automatic else ("--disable-updater",)
    if not source.exists():
        require(plugin is not None, "Install VencOverlay first")
        run("git", "clone", "--branch", "main", UPSTREAM, str(source))
    check_checkout(source)
    target = source / "src/userplugins/vencoverlay"
    if plugin is None:
        require((target / "index.ts").is_file(), "Installed plugin source missing; run install.sh")
    run("git", "pull", "--ff-only", "origin", "main", cwd=source)
    check_checkout(source)
    require(
        query("git", "-C", str(source), "rev-parse", "HEAD")
        == query("git", "-C", str(source), "rev-parse", "origin/main"),
        "Vencord is ahead of upstream",
    )
    dist = source / "dist"
    safe_path(dist)
    with tempfile.TemporaryDirectory(dir=paths.host) as tmp:
        backup = Path(tmp) / "dist"
        plugin_backup = Path(tmp) / "plugin"
        if dist.exists():
            shutil.copytree(dist, backup)
        if target.exists():
            shutil.copytree(target, plugin_backup)
        try:
            if plugin is not None:
                require((plugin / "index.ts").is_file(), "VencOverlay plugin source missing")
                if target.exists():
                    shutil.rmtree(target)
                shutil.copytree(plugin, target)
            run("pnpm", "install", "--frozen-lockfile", cwd=source)
            run("node", str(ROOT / "scripts/source-build.mjs"), *flags, cwd=source)
            run("pnpm", "build", *flags, cwd=source)
            check_build(source, automatic=automatic)
        except (OSError, ValueError, subprocess.SubprocessError, KeyboardInterrupt):
            if dist.exists():
                shutil.rmtree(dist)
            if backup.exists():
                backup.rename(dist)
            if target.exists():
                shutil.rmtree(target)
            if plugin_backup.exists():
                plugin_backup.rename(target)
            raise


def native_executable() -> Path:
    binary = ROOT / native_artifacts.NATIVE
    require(binary.is_file(), "Native executable missing; run ./build.sh")
    with (ROOT / "pyproject.toml").open("rb") as stream:
        version = string(object_dict(tomllib.load(stream)["project"])["version"])
    record = native_artifacts.check_metadata(
        (ROOT / native_artifacts.METADATA).read_bytes(),
        binary.read_bytes(),
        version,
    )
    if (ROOT / "src/vencoverlay").is_dir():
        require(
            record["inputs"] == native_artifacts.source_hashes(ROOT),
            "Native build inputs changed; run ./build.sh",
        )
    native_artifacts.probe(binary, version)
    return binary


def publish_launcher(paths: Paths, discord: Discord, contents: bytes) -> None:
    wrapper = paths.host / "discord-with-overlay"
    safe_path(wrapper)
    helpers = paths.host / "scripts"
    helpers.mkdir(exist_ok=True)
    for name in ("credentials.py", "artifacts.py"):
        shutil.copy2(ROOT / "scripts" / name, helpers / name)
    wrapper.write_bytes(launcher(discord))
    wrapper.chmod(0o755)
    paths.desktop.parent.mkdir(parents=True, exist_ok=True)
    paths.desktop_backup.write_bytes(contents)
    paths.desktop.write_bytes(contents)


def refresh_export(discord: Discord) -> None:
    export = discord.app_dir.parent.parent / "exports/share/applications" / f"{APP}.desktop"
    try:
        if export.is_symlink() and export.resolve(strict=True) == discord.exported_desktop:
            os.utime(export, follow_symlinks=False)
    except OSError as error:
        print(f"Could not refresh Discord menu entry: {error}", file=sys.stderr)


def operate(paths: Paths, discord: Discord, action: str) -> None:
    check_paths(paths, discord)
    check_target(discord, paths)
    if action == "check":
        if not paths.marker.exists():
            print("Installation state: Not installed")
            return
        require(
            (paths.host / "scripts/credentials.py").is_file(),
            "Secure transport not installed; run ./install.sh",
        )
        credentials.validate(paths.tls, minimum_days=0)
        policy = update_policy(paths)
        check_build(paths.source, automatic=policy != "manual")
        require(
            points_to(discord, paths.patcher), "Discord patch missing; run ./install.sh --repair"
        )
        require(
            paths.desktop.is_file() and os.access(paths.host / "discord-with-overlay", os.X_OK),
            "Launcher missing; run ./install.sh --repair",
        )
        require(
            os.access(paths.host / "vencoverlay", os.X_OK), "Executable missing; run ./install.sh"
        )
        if policy != "manual":
            require(host_execution_allowed(discord), "Updater permission missing; run --repair")
        print("Installation state: Installed")
        print(f"Vencord updates: {'manual' if policy == 'manual' else 'automatic'}")
        return
    stopped()
    if action == "uninstall":
        require(paths.marker.is_file(), "VencOverlay is not installed")
        if (paths.source / ".git").is_dir():
            check_checkout(paths.source)
        invoke_installer(discord, paths, standard=True)
        stopped()
        if paths.desktop.exists():
            paths.desktop.unlink()
            refresh_export(discord)
        override = [
            "flatpak",
            "override",
            f"--{discord.scope}",
            f"--nofilesystem={paths.source / 'dist'}",
            APP,
        ]
        if discord.scope == "system":
            override.insert(0, "sudo")
        run(*override)
        if paths.update_policy.exists() and update_policy(paths) == "automatic-owned":
            run("flatpak", "override", "--user", f"--no-talk-name={HOST_BUS}", APP)
        shutil.rmtree(paths.host)
        print("VencOverlay removed; standard Vencord restored")
        return
    contents = desktop_contents(discord, paths)
    require(shutil.which("openssl") is not None, "Missing openssl; see the installation guide")
    if action != "install":
        require(
            (paths.host / "scripts/credentials.py").is_file(),
            "Secure transport not installed; run ./install.sh",
        )
    if action in {"install", "update"}:
        for tool in ("git", "node", "pnpm"):
            require(shutil.which(tool) is not None, f"Missing {tool}; see the installation guide")
    if action == "install":
        binary = native_executable()
        paths.host.mkdir(parents=True, exist_ok=True)
        paths.marker.write_text(discord.scope + "\n")
        select_updates(paths)
        credentials.provision(paths.tls)
        build(paths, ROOT / "plugin/vencoverlay")
        invoke_installer(discord, paths)
        shutil.copy2(binary, paths.host / "vencoverlay")
    else:
        require(paths.marker.is_file(), "Install VencOverlay first")
        require(
            os.access(paths.host / "vencoverlay", os.X_OK), "Executable missing; run ./install.sh"
        )
        credentials.provision(paths.tls)
        policy = update_policy(paths)
        if action == "update":
            build(paths, None)
        check_build(paths.source, automatic=policy != "manual")
        if action == "repair" or not points_to(discord, paths.patcher):
            invoke_installer(discord, paths)
        else:
            verify_patch(discord, paths.patcher)
    ensure_update_permission(paths, discord)
    publish_launcher(paths, discord, contents)
    print("VencOverlay installed. Launch Discord and enable VencOverlay in Vencord Plugins.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("install", "check", "repair", "update", "uninstall"))
    parser.add_argument("--scope", choices=("user", "system"))
    args = parser.parse_args()
    try:
        require(os.getuid() != 0, "Run this script as your normal user, not with sudo")
        paths = Paths.current()
        discord = detect(args.scope)
        if args.action == "check":
            operate(paths, discord, args.action)
            return
        print(f"Target: Discord {discord.scope} Flatpak at {discord.app_dir}")
        if discord.scope == "system":
            print("The system Discord patch affects all users of this Flatpak deployment.")
        require(input(f"Continue with {args.action}? [y/N] ").lower() == "y", "Cancelled")
        safe_path(paths.lock)
        with paths.lock.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            operate(paths, discord, args.action)
    except (
        OSError,
        ValueError,
        KeyError,
        ConfigError,
        subprocess.SubprocessError,
        KeyboardInterrupt,
    ) as error:
        print(f"VencOverlay: {error}", file=sys.stderr)
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()
