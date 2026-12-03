import os
import shutil
import subprocess
from pathlib import Path

import pytest

from scripts.plugin_modal import MODAL, REPOSITORY

ROOT = Path(__file__).resolve().parents[2]
UPSTREAM = "https://github.com/Vendicated/Vencord.git"


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def executable(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\nset -eu\n{content}\n", encoding="utf-8")
    path.chmod(0o755)


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, plugin_modal_source: str) -> Path:
    upstream = tmp_path / "upstream"
    upstream.mkdir()
    git(upstream, "init", "-qb", "main")
    git(upstream, "config", "user.name", "Test")
    git(upstream, "config", "user.email", "test@example.invalid")
    for name in ("package.json", "pnpm-lock.yaml", "pnpm-workspace.yaml"):
        (upstream / name).write_text("{}\n", encoding="utf-8")
    (upstream / ".gitignore").write_text(
        "node_modules/\ndist/\nsrc/userplugins/\n"
        "production-build-checked\nreject-production-build\n",
        encoding="utf-8",
    )
    modal = upstream / MODAL
    modal.parent.mkdir(parents=True)
    modal.write_text(plugin_modal_source)
    git(upstream, "add", ".")
    git(upstream, "commit", "--no-gpg-sign", "-qm", "initial")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", f"url.{upstream}.insteadOf")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", UPSTREAM)
    root = tmp_path / "project"
    scripts = root / "scripts"
    scripts.mkdir(parents=True)
    for name in (
        "frontend.sh",
        "prerequisites.sh",
        "source-build.mjs",
        "artifacts.py",
        "plugin_modal.py",
    ):
        shutil.copy2(ROOT / "scripts" / name, scripts / name)
    (root / "pyproject.toml").write_text('[project]\nversion = "1.2.3"\n')
    plugin = root / "plugin/vencoverlay"
    plugin.mkdir(parents=True)
    for name in ("index.ts", "native.ts"):
        (plugin / name).write_text("export {};\n", encoding="utf-8")
    (plugin / "index.ts").write_text("// __VENCOVERLAY_VERSION__\n", encoding="utf-8")
    executable(
        root / "bin/node",
        """case "$1" in
--version) echo v22.16.0;;
-e) exit 0;;
*/source-build.mjs)
    test -f "$1"
    test ! -f reject-production-build
    touch production-build-checked;;
*) exit 9;;
esac""",
    )
    executable(
        root / "bin/pnpm",
        """case "$*" in
--version) echo 12.15.0;;
"install --frozen-lockfile")
    mkdir -p node_modules/.bin
    printf '#!/bin/sh\\nexit 0\\n' > node_modules/.bin/tsc
    cp node_modules/.bin/tsc node_modules/.bin/oxlint
    chmod +x node_modules/.bin/*;;
build)
    test -f production-build-checked
    test -f src/userplugins/vencoverlay/index.ts
    modal=src/components/settings/tabs/plugins/PluginModal.tsx
    grep -Fq 'plugin.name === "VencOverlay"' "$modal"
    grep -Fq 'https://github.com/caminashell/vencoverlay#readme' "$modal"
    mkdir -p dist
    printf 'built\\n' > dist/patcher.js;;
*) exit 9;;
esac""",
    )
    monkeypatch.setenv("PATH", f"{root / 'bin'}:{os.environ['PATH']}")
    return root


def run_frontend(root: Path, mode: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", "scripts/frontend.sh", mode],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


def setup(root: Path) -> Path:
    if os.geteuid() == 0:
        pytest.skip("frontend setup requires a normal user")
    result = run_frontend(root, "--setup")
    assert result.returncode == 0, result.stderr
    return root / "build/vencord-dev/source"


def test_check_does_not_create_checkout(project: Path) -> None:
    assert run_frontend(project, "--check").returncode != 0
    assert not (project / "build").exists()


def test_setup_updates_upstream_and_preserves_plugin(project: Path) -> None:
    checkout = setup(project)
    upstream = project.parent / "upstream"
    (upstream / "pnpm-lock.yaml").write_text("updated\n", encoding="utf-8")
    git(upstream, "commit", "-qam", "dependency update", "--no-gpg-sign")
    setup(project)
    assert git(checkout, "rev-parse", "HEAD") == git(upstream, "rev-parse", "HEAD")
    assert (checkout / "src/userplugins/vencoverlay/native.ts").is_file()
    assert run_frontend(project, "--check").returncode == 0


def test_build_refreshes_plugin_and_uses_standard_upstream_build(project: Path) -> None:
    checkout = setup(project)
    target = checkout / "src/userplugins/vencoverlay"
    (target / "obsolete.ts").touch()
    (project / "plugin/vencoverlay/index.ts").write_text(
        "// changed __VENCOVERLAY_VERSION__\n", encoding="utf-8"
    )
    result = run_frontend(project, "--build")
    assert result.returncode == 0, result.stderr
    assert not (target / "obsolete.ts").exists()
    assert (target / "index.ts").read_text(encoding="utf-8") == "// changed 1.2.3\n"
    assert (checkout / "dist/patcher.js").is_file()
    assert not (project / "dist").exists()
    assert git(checkout, "status", "--porcelain") == ""
    assert REPOSITORY not in (checkout / MODAL).read_text()


def test_unrelated_plugin_is_preserved(project: Path) -> None:
    checkout = setup(project)
    unrelated = checkout / "src/userplugins/another-plugin"
    unrelated.mkdir()
    assert run_frontend(project, "--build").returncode != 0
    assert unrelated.is_dir()


def test_local_changes_are_not_overwritten(project: Path) -> None:
    checkout = setup(project)
    lock = checkout / "pnpm-lock.yaml"
    lock.write_text("local change\n", encoding="utf-8")
    assert run_frontend(project, "--setup").returncode != 0
    assert lock.read_text(encoding="utf-8") == "local change\n"


def test_typecheck_failure_prevents_build(project: Path) -> None:
    checkout = setup(project)
    executable(checkout / "node_modules/.bin/tsc", "exit 7")
    assert run_frontend(project, "--build").returncode == 7
    assert git(checkout, "status", "--porcelain") == ""
    assert not (checkout / "dist").exists()


def test_invalid_production_configuration_prevents_build(project: Path) -> None:
    checkout = setup(project)
    (checkout / "reject-production-build").touch()
    assert run_frontend(project, "--build").returncode != 0
    assert not (checkout / "dist").exists()
