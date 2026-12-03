"""Shared test selection policy."""

import ssl
from pathlib import Path

import pytest

from scripts.credentials import provision


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--frontend",
        action="store_true",
        default=False,
        help="Allow cross-language tests using the local frontend toolchain.",
    )
    parser.addoption(
        "--graphical",
        action="store_true",
        default=False,
        help="Allow tests requiring a graphical desktop.",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if config.getoption("--graphical"):
        return
    skip = pytest.mark.skip(reason="requires explicit --graphical opt-in")
    for item in items:
        if item.get_closest_marker("graphical") is not None:
            item.add_marker(skip)


@pytest.fixture(scope="session")
def tls_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("bridge-tls") / "tls"
    provision(root)
    return root


@pytest.fixture
def tls_client(tls_root: Path) -> ssl.SSLContext:
    directory = tls_root / "client"
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.load_verify_locations(cafile=str(directory / "ca.pem"))
    context.load_cert_chain(directory / "cert.pem", directory / "key.pem")
    return context


@pytest.fixture
def plugin_modal_source() -> str:
    return """
    {!pluginMeta.userPlugin && (
        <div className="vc-settings-modal-links">
            <FavoriteButton
                isFavorite={pluginSettings.isFavorite ?? false}
                onClick={() => pluginSettings.isFavorite = !pluginSettings.isFavorite}
            />
            <WebsiteButton
                text="View more info"
                href={`https://vencord.dev/plugins/${plugin.name}`}
            />
            <GithubButton
                text="View source code"
            href={`https://github.com/${gitRemote}/tree/main/src/plugins/${pluginMeta.folderName}`}
            />
        </div>
    )}
"""
