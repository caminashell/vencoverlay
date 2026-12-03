"""Expose Vencord's standard plugin controls for VencOverlay during builds."""

import subprocess
import sys
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

MODAL = Path("src/components/settings/tabs/plugins/PluginModal.tsx")
REPOSITORY = "https://github.com/caminashell/vencoverlay"


@contextmanager
def plugin_modal(source: Path) -> Generator[None]:
    path = source / MODAL
    original = path.read_bytes()
    updated = original.decode("utf-8")
    error = "Unsupported Vencord plugin modal; review compatibility before building"
    if updated.count("<FavoriteButton") != 1:
        raise ValueError(error)
    replacements = (
        (
            "{!pluginMeta.userPlugin && (",
            '{(!pluginMeta.userPlugin || plugin.name === "VencOverlay") && (',
        ),
        (
            "href={`https://vencord.dev/plugins/${plugin.name}`}",
            'href={plugin.name === "VencOverlay" ? '
            + f'"{REPOSITORY}#readme" : '
            + "`https://vencord.dev/plugins/${plugin.name}`}",
        ),
        (
            "href={`https://github.com/${gitRemote}/tree/main/src/plugins/"
            + "${pluginMeta.folderName}`}",
            'href={plugin.name === "VencOverlay" ? '
            + f'"{REPOSITORY}" : '
            + "`https://github.com/${gitRemote}/tree/main/src/plugins/${pluginMeta.folderName}`}",
        ),
    )
    for old, new in replacements:
        if updated.count(old) != 1:
            raise ValueError(error)
        updated = updated.replace(old, new)
    try:
        path.write_bytes(updated.encode("utf-8"))
        yield
    finally:
        path.write_bytes(original)


if __name__ == "__main__":
    try:
        with plugin_modal(Path.cwd()):
            result = subprocess.run(sys.argv[1:], check=False)
    except (OSError, ValueError) as error:
        sys.exit(str(error))
    sys.exit(result.returncode)
