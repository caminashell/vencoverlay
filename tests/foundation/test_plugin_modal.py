from pathlib import Path

import pytest

from scripts.plugin_modal import MODAL, REPOSITORY, plugin_modal


def test_plugin_modal_preserves_existing_controls(tmp_path: Path, plugin_modal_source: str) -> None:
    modal = tmp_path / MODAL
    modal.parent.mkdir(parents=True)
    modal.write_text(plugin_modal_source)
    with plugin_modal(tmp_path):
        updated = modal.read_text()
        assert '(!pluginMeta.userPlugin || plugin.name === "VencOverlay")' in updated
        assert "isFavorite={pluginSettings.isFavorite ?? false}" in updated
        assert "onClick={() => pluginSettings.isFavorite = !pluginSettings.isFavorite}" in updated
        assert f'"{REPOSITORY}#readme"' in updated
        assert f'"{REPOSITORY}"' in updated
        assert "https://vencord.dev/plugins/${plugin.name}" in updated
        assert (
            "https://github.com/${gitRemote}/tree/main/src/plugins/${pluginMeta.folderName}"
            in updated
        )
    assert modal.read_text() == plugin_modal_source


@pytest.mark.parametrize("missing", ["<FavoriteButton", "{!pluginMeta.userPlugin && ("])
def test_incompatible_plugin_modal_is_not_modified(
    tmp_path: Path, plugin_modal_source: str, missing: str
) -> None:
    modal = tmp_path / MODAL
    modal.parent.mkdir(parents=True)
    original = plugin_modal_source.replace(missing, "changed upstream source")
    modal.write_text(original)
    with (
        pytest.raises(ValueError, match="Unsupported Vencord plugin modal"),
        plugin_modal(tmp_path),
    ):
        pytest.fail("Incompatible source should prevent the build")
    assert modal.read_text() == original
