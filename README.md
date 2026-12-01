# VencOverlay

A transparent, click-through Discord voice overlay showing participants, speaking
activity, notifications and optional webcam thumbnails. Based on
[Akii-G's Vesktop Overlay](https://github.com/Akii-G/vesktop-overlay).

![Illustrative VencOverlay preview](preview.png)

## Project purpose and disclaimer

VencOverlay is an open-source educational project for learning Python, software
engineering, project management, testing, deployment and release practices.

This project is not affiliated with Discord, Vencord or Vesktop. Discord
prohibits unauthorised client modifications; using Vencord or VencOverlay may
result in account restrictions or termination. Educational use does not exempt
users from Discord's [terms](https://discord.com/terms) or
[platform policies](https://discord.com/safety/platform-manipulation-policy-explainer).
See [Vencord's FAQ](https://vencord.dev/support/).

## Installation

The source-based installer targets Fedora 43 x86-64, GNOME Wayland and stable
Discord Flatpak. Extract a source-based installation archive from
[GitHub Releases](https://github.com/caminashell/vencoverlay/releases)
(source-based releases begin with `v0.1.0.dev2`), or build the native
executable using the [development guide](docs/development.md). The original
`v0.1.0.dev1` release uses a different installation procedure.

Close Discord completely and run:

```sh
./install.sh
```

The installer builds Vencord locally with the VencOverlay plugin. See the
[installation guide](docs/release-installation.md) for dependencies, update
options, repair and removal.

## Using VencOverlay

Launch Discord normally, enable VencOverlay in Vencord's Plugins settings and
join a voice channel. The overlay starts with Discord and hides outside calls.

Plugin settings control appearance, position, opacity, participant visibility
and notifications. Optional webcam tiles require visible camera video in the
call view; live webcam capture remains unverified. Screen shares are not
captured, but streaming status is shown.

VencOverlay runs separately from Discord and receives call state over a local
connection (127.0.0.1:6889 by default). Communication between the Vencord
plugin and the native executable is encrypted and authenticated using mutual
TLS 1.3. Versions 0.1.0.dev2 and earlier used plaintext TCP.

TLS credentials are managed automatically by the installer and launcher. TLS
does not protect against all software running under your user account.

VencOverlay does not transmit voice audio or require a remote VencOverlay
service. See the [technical specification](docs/technical-specification.md) for
configuration, image handling and the local trust boundary.

Report problems through [GitHub Issues](https://github.com/caminashell/vencoverlay/issues).

## Development

- [Development and builds](docs/development.md)
- [Technical specification](docs/technical-specification.md)
- [Roadmap](docs/roadmap.md)
- [Engineering case study](docs/case-study.md)

Native Discord, Vesktop, other Linux environments, Windows and macOS are
planned, not currently supported installation targets.

## Licence and attribution

VencOverlay retains the original [GNU GPL v3 licence](LICENSE) and is provided
without warranty. Credit goes to Akii-G for the original overlay and to
`akiloyutu`, credited in the original OverlayBridge plugin. See
[third-party notices and source](docs/licences/third-party-source.md).
