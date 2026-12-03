import json
import os
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

from scripts import credentials
from scripts import flatpak_install as installer
from scripts.plugin_modal import MODAL, REPOSITORY


@pytest.fixture
def installation(tmp_path: Path) -> tuple[installer.Paths, installer.Discord]:
    app = tmp_path / "flatpak/app/com.discordapp.Discord"
    deployment = app / "x86_64/stable/commit"
    discord = installer.Discord("user", deployment, app)
    discord.resources.mkdir(parents=True)
    (discord.resources / "app.asar").write_bytes(b"Discord application")
    discord.exported_desktop.parent.mkdir(parents=True)
    discord.exported_desktop.write_text(
        "[Desktop Entry]\nName=Discord\nDBusActivatable=true\n"
        "Exec=/usr/bin/flatpak run --branch=stable --arch=x86_64 "
        "--command=com.discordapp.Discord --file-forwarding com.discordapp.Discord @@u %U @@\n"
    )
    paths = installer.Paths(
        tmp_path / "share/vencoverlay/source-based",
        tmp_path / "share/applications/com.discordapp.Discord.desktop",
        tmp_path / "config",
        tmp_path / "lock",
    )
    return paths, discord


def patch(discord: installer.Discord, patcher: Path) -> None:
    original = discord.resources / "_app.asar"
    if not original.exists():
        (discord.resources / "app.asar").rename(original)
    (discord.resources / "app.asar").write_text(f"require({json.dumps(str(patcher))})")


def fake_build(source: Path, *, automatic: bool = True) -> None:
    dist = source / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    for name in installer.BUNDLES:
        (dist / name).write_text("VencOverlay")
    (dist / "patcher.js").write_text(
        "// Vencord abc1234\n// Standalone: false\n"
        f"// Platform: linux\n// Updater Disabled: {str(not automatic).lower()}\n"
    )


@pytest.mark.parametrize("mode", ["manual", "automatic", "automatic-existing"])
def test_install_repair_update_remove(
    installation: tuple[installer.Paths, installer.Discord],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    paths, discord = installation
    binary = tmp_path / "binary"
    binary.write_text("overlay")
    binary.chmod(0o755)
    settings = paths.config / "Vencord/settings/settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text('{"plugins":{"VencOverlay":{"enabled":true}}}')
    original_settings = settings.read_bytes()
    operations: list[str] = []
    granted = mode == "automatic-existing"

    def respond(_prompt: str) -> str:
        return "n" if mode == "manual" else "y"

    monkeypatch.setattr("builtins.input", respond)

    def host_execution_allowed(_discord: installer.Discord) -> bool:
        return granted

    monkeypatch.setattr(installer, "host_execution_allowed", host_execution_allowed)

    def build(target: installer.Paths, plugin: Path) -> None:
        assert plugin == installer.ROOT / "plugin/vencoverlay"
        operations.append("build")
        fake_build(target.source, automatic=mode != "manual")

    def inject(target: installer.Discord, p: installer.Paths, *, standard: bool = False) -> None:
        operations.append("restore" if standard else "inject")
        patch(target, p.standard if standard else p.patcher)

    def run(*args: str, cwd: Path | None = None) -> None:
        nonlocal granted
        assert cwd is None
        assert args[:3] == ("flatpak", "override", "--user")
        assert args[-1] == installer.APP
        if args[3] == f"--talk-name={installer.HOST_BUS}":
            granted = True
            operations.append("grant-host")
        elif args[3] == f"--no-talk-name={installer.HOST_BUS}":
            granted = False
            operations.append("revoke-host")
        else:
            assert args[3] == f"--nofilesystem={paths.source / 'dist'}"
            operations.append("remove-permission")

    monkeypatch.setattr(installer, "stopped", lambda: None)
    monkeypatch.setattr(installer, "native_executable", lambda: binary)
    monkeypatch.setattr(installer, "build", build)
    monkeypatch.setattr(installer, "invoke_installer", inject)

    def verify(_discord: installer.Discord, _patcher: Path) -> None:
        pass

    monkeypatch.setattr(installer, "verify_patch", verify)
    monkeypatch.setattr(installer, "run", run)

    def which(name: str) -> str:
        return f"/bin/{name}"

    monkeypatch.setattr(shutil, "which", which)

    installer.operate(paths, discord, "install")
    expected = ["build", "inject"]
    if mode == "automatic":
        expected.append("grant-host")
    assert operations == expected
    assert installer.update_policy(paths) == (
        "automatic-owned" if mode == "automatic" else mode.removesuffix("-existing")
    )
    assert installer.points_to(discord, paths.patcher)
    credentials.validate(paths.tls)
    original_ca = (paths.tls / "client/ca.pem").read_bytes()
    assert (paths.host / "vencoverlay").read_bytes() == binary.read_bytes()
    assert "@@u %U @@" in paths.desktop.read_text()
    assert "DBusActivatable=false" in paths.desktop.read_text()
    installer.operate(paths, discord, "check")

    (discord.resources / "_app.asar").replace(discord.resources / "app.asar")
    with pytest.raises(ValueError, match="patch missing"):
        installer.operate(paths, discord, "check")
    installer.operate(paths, discord, "repair")
    assert operations[-1] == "inject"
    assert operations.count("build") == 1
    original_policy = paths.update_policy.read_bytes()
    original_credentials = {p: p.read_bytes() for p in paths.tls.rglob("*.pem")}
    binary.write_text("updated overlay")

    def invalid_binary() -> Path:
        raise ValueError("Native build inputs changed")

    with monkeypatch.context() as context:
        context.setattr(installer, "native_executable", invalid_binary)
        with pytest.raises(ValueError, match="Native build inputs changed"):
            installer.operate(paths, discord, "update")
    assert (paths.host / "vencoverlay").read_bytes() == b"overlay"
    assert operations.count("build") == 1

    installer.operate(paths, discord, "update")
    assert operations[-1] == "build"
    assert (paths.host / "vencoverlay").read_bytes() == b"updated overlay"
    assert paths.update_policy.read_bytes() == original_policy
    assert all(p.read_bytes() == data for p, data in original_credentials.items())
    assert settings.read_bytes() == original_settings
    assert operations.count("inject") == 2
    assert (paths.tls / "client/ca.pem").read_bytes() == original_ca
    (paths.tls / "client/key.pem").unlink()
    with pytest.raises(ValueError, match="Unsafe credential file"):
        installer.operate(paths, discord, "check")
    assert not (paths.tls / "client/key.pem").exists()
    installer.operate(paths, discord, "repair")
    credentials.validate(paths.tls)
    assert (paths.tls / "client/ca.pem").read_bytes() != original_ca
    installer.operate(paths, discord, "uninstall")
    expected = ["restore", "remove-permission"]
    if mode == "automatic":
        expected.append("revoke-host")
    assert operations[-len(expected) :] == expected
    assert granted == (mode == "automatic-existing")
    assert installer.points_to(discord, paths.standard)
    assert not paths.host.exists() and not paths.desktop.exists()
    assert settings.read_bytes() == original_settings


def test_refuses_foreign_launcher_and_patch(
    installation: tuple[installer.Paths, installer.Discord],
) -> None:
    paths, discord = installation
    paths.desktop.parent.mkdir(parents=True)
    paths.desktop.write_text("custom launcher")
    with pytest.raises(ValueError, match="not owned"):
        installer.check_paths(paths, discord)
    paths.desktop.unlink()
    patch(discord, Path("/foreign/patcher.js"))
    with pytest.raises(ValueError, match="Unknown Discord patch"):
        installer.check_target(discord, paths)


def test_failed_upstream_installer_is_detected(
    installation: tuple[installer.Paths, installer.Discord],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths, discord = installation
    fake_build(paths.source)
    monkeypatch.setattr(installer, "stopped", lambda: None)

    def detect(_scope: str | None) -> installer.Discord:
        return discord

    monkeypatch.setattr(installer, "detect", detect)

    def run(*args: str, cwd: Path | None = None) -> None:
        assert cwd is None
        if args[0] == "curl":
            Path(args[args.index("--output") + 1]).touch()
        else:
            assert args[0] == "env"
            assert f"VENCORD_USER_DATA_DIR={paths.source}" in args
            assert "VENCORD_DEV_INSTALL=1" in args
            assert args[-3:] == ("--install", "--location", str(discord.app_dir))

    monkeypatch.setattr(installer, "run", run)
    with pytest.raises(ValueError, match="did not restore"):
        installer.invoke_installer(discord, paths)


def test_build_failure_preserves_previous_runtime(
    installation: tuple[installer.Paths, installer.Discord],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    plugin_modal_source: str,
) -> None:
    paths, _ = installation
    fake_build(paths.source)
    paths.update_policy.write_text("automatic\n")
    target = paths.source / "src/userplugins/vencoverlay"
    target.mkdir(parents=True)
    (target / "index.ts").write_text("original plugin")
    plugin = tmp_path / "plugin"
    plugin.mkdir()
    (plugin / "index.ts").write_text("new plugin __VENCOVERLAY_VERSION__")
    original = paths.patcher.read_bytes()
    modal = paths.source / MODAL
    modal.parent.mkdir(parents=True)
    modal.write_text(plugin_modal_source)

    def check_checkout(_source: Path) -> None:
        pass

    def query(*_args: str) -> str:
        return "abc"

    monkeypatch.setattr(installer, "check_checkout", check_checkout)
    monkeypatch.setattr(installer, "query", query)

    def run(*args: str, cwd: Path | None = None) -> None:
        assert cwd == paths.source
        if args == ("pnpm", "build"):
            assert REPOSITORY in modal.read_text()
            paths.patcher.write_text("partial build")
            raise subprocess.CalledProcessError(1, args)

    monkeypatch.setattr(installer, "run", run)
    with pytest.raises(subprocess.CalledProcessError):
        installer.build(paths, plugin)
    assert paths.patcher.read_bytes() == original
    assert (target / "index.ts").read_text() == "original plugin"
    assert modal.read_text() == plugin_modal_source


def test_launcher_preserves_arguments_and_stops_overlay(
    installation: tuple[installer.Paths, installer.Discord],
    tmp_path: Path,
) -> None:
    paths, discord = installation
    paths.host.mkdir(parents=True)
    installer.publish_launcher(paths, discord, installer.desktop_contents(discord, paths))
    wrapper = paths.host / "discord-with-overlay"
    wrapper.write_bytes(installer.launcher(discord))
    wrapper.chmod(0o755)
    mock_bin = tmp_path / "bin"
    mock_bin.mkdir()
    flatpak = mock_bin / "flatpak"
    flatpak.write_text(
        "#!/bin/bash\nset -eu\n"
        'if [[ "$1" == ps ]]; then exit 0; fi\n'
        'printf "%s\\n" "$@" > "$TEST_ROOT/args"\n'
        "for ((i=0;i<100;i++)); do\n"
        '  [[ ! -f "$TEST_ROOT/overlay-start" ]] || break\n'
        "  sleep 0.01\ndone\n"
    )
    flatpak.chmod(0o755)
    overlay = paths.host / "vencoverlay"
    overlay.write_text(
        "#!/bin/bash\ntrap 'touch \"$TEST_ROOT/overlay-stop\"; exit 0' TERM\n"
        'touch "$TEST_ROOT/overlay-start"\nwhile true; do sleep 0.05; done\n'
    )
    overlay.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{mock_bin}:{os.environ['PATH']}",
        "TEST_ROOT": str(tmp_path),
        "XDG_RUNTIME_DIR": str(tmp_path),
    }
    result = subprocess.run(
        [str(wrapper), "@@u", "https://example.invalid/a b", "@@"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    credentials.validate(paths.tls)
    arguments = (tmp_path / "args").read_text().splitlines()
    assert f"--filesystem={paths.tls / 'client'}:ro" in arguments
    assert f"--nofilesystem={paths.tls / 'server'}" in arguments
    assert f"--env=VENCOVERLAY_TLS_CLIENT={paths.tls / 'client'}" in arguments
    assert (tmp_path / "overlay-start").exists() and (tmp_path / "overlay-stop").exists()
    assert (tmp_path / "args").read_text().splitlines()[-3:] == [
        "@@u",
        "https://example.invalid/a b",
        "@@",
    ]
    (paths.tls / "client/key.pem").chmod(0o644)
    for name in ("overlay-start", "overlay-stop", "args"):
        (tmp_path / name).unlink()
    result = subprocess.run(
        [str(wrapper)], env=env, capture_output=True, text=True, check=False, timeout=10
    )
    assert result.returncode != 0
    assert "Unsafe credential file permissions" in result.stderr
    assert not (tmp_path / "overlay-start").exists()
    assert not (tmp_path / "args").exists()


@pytest.mark.parametrize("automatic", [True, False])
def test_managed_clone_updates_with_replacement_plugin(
    installation: tuple[installer.Paths, installer.Discord],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    automatic: bool,
    plugin_modal_source: str,
) -> None:
    paths, _ = installation
    upstream = tmp_path / "upstream"
    upstream.mkdir()

    def git(*args: str) -> str:
        return subprocess.check_output(["git", "-C", str(upstream), *args], text=True).strip()

    git("init", "-qb", "main")
    git("config", "user.email", "test@example.invalid")
    git("config", "user.name", "Test")
    (upstream / ".gitignore").write_text("dist/\nsrc/userplugins/\n")
    (upstream / "package.json").write_text("{}")
    modal = upstream / MODAL
    modal.parent.mkdir(parents=True)
    modal.write_text(plugin_modal_source)
    git("add", ".")
    git("commit", "-qm", "initial")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", f"url.{upstream}.insteadOf")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", installer.UPSTREAM)
    plugin = tmp_path / "plugin"
    plugin.mkdir()
    (plugin / "index.ts").write_text("plugin __VENCOVERLAY_VERSION__")
    paths.host.mkdir(parents=True)
    paths.update_policy.write_text("automatic\n" if automatic else "manual\n")
    real_run = installer.run

    def run(*args: str, cwd: Path | None = None) -> None:
        if args[0] == "git":
            real_run(*args, cwd=cwd)
        elif args[:2] == ("pnpm", "build"):
            assert cwd == paths.source
            assert args[2:] == (() if automatic else ("--disable-updater",))
            assert REPOSITORY in (paths.source / MODAL).read_text()
            fake_build(paths.source, automatic=automatic)

    monkeypatch.setattr(installer, "run", run)
    installer.build(paths, plugin)
    (upstream / "package.json").write_text('{"version":"2"}')
    git("commit", "-qam", "update")
    (plugin / "index.ts").write_text("updated plugin __VENCOVERLAY_VERSION__")
    installer.build(paths, plugin)
    assert installer.query("git", "-C", str(paths.source), "rev-parse", "HEAD") == git(
        "rev-parse", "HEAD"
    )
    with (installer.ROOT / "pyproject.toml").open("rb") as stream:
        project = installer.object_dict(tomllib.load(stream)["project"])
    expected = installer.string(project["version"])
    installed = paths.source / "src/userplugins/vencoverlay/index.ts"
    assert installed.read_text() == f"updated plugin {expected}"
    assert (plugin / "index.ts").read_text() == "updated plugin __VENCOVERLAY_VERSION__"
    assert (paths.source / MODAL).read_text() == plugin_modal_source


@pytest.mark.parametrize(
    ("metadata", "allowed"),
    [
        ("[Context]\nfilesystems=home;\n", False),
        ("[Session Bus Policy]\norg.freedesktop.Flatpak=talk\n", True),
        ("[Session Bus Policy]\norg.freedesktop.Flatpak=none\n", False),
        ("[Session Bus Policy]\norg.freedesktop.*=talk\n", True),
        ("[Context]\nsockets=session-bus;\n", True),
    ],
)
def test_effective_host_permission(
    installation: tuple[installer.Paths, installer.Discord],
    monkeypatch: pytest.MonkeyPatch,
    metadata: str,
    allowed: bool,
) -> None:
    _, discord = installation

    def query(*args: str) -> str:
        assert args == ("flatpak", "info", "--user", "--show-permissions", installer.APP, "stable")
        return metadata

    monkeypatch.setattr(installer, "query", query)
    assert installer.host_execution_allowed(discord) == allowed
