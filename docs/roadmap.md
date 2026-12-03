# Roadmap

## Current priority

Source-based Vencord integration and native-only packaging were released in
`0.1.0.dev2`; mutually authenticated TLS 1.3 was released in `0.1.0.dev3`.
Before native Discord support and platform expansion:

- Version display, TLS status and installer upgrade behaviour accepted in development.
- Received screen/window-sharing capture feasibility demonstrated in host/VM probes.
- Screen-sharing playback and display controls accepted on the host.
- Screen-sharing regression and performance validation accepted with qualifications;
  see [performance validation](performance-validation.md). Further optimisation is deferred.
- Temporary benchmark diagnostics removed; raw-format/4K compatibility, transport
  stability, thumbnail resizing and rounded corners accepted in host use.
- Complete final validation and release packaging.

## Planned compatibility

The published preview supports Fedora 43 x86-64, GNOME Wayland and Discord
Flatpak. Other targets below are planned, not supported yet.

| Platform | Discord installation targets | Vesktop installation targets |
|---|---|---|
| Fedora (43 baseline and newer supported releases) | Flatpak, RPM Fusion Nonfree, official RPM | Flatpak, RPM |
| Debian stable | Flatpak, official DEB | Flatpak, DEB |
| Ubuntu LTS | Flatpak, official DEB, Snap (investigate confinement) | Flatpak, DEB |
| Arch Linux | Flatpak, Extra, official `.pkg.tar.zst` | Flatpak, AUR `vesktop-bin` |
| CachyOS | Flatpak, repository/official Arch package | Flatpak, AUR `vesktop-bin` |
| Manjaro Stable | Flatpak, Extra via Pacman/Pamac, official Arch package where compatible | Flatpak, AUR `vesktop-bin` |
| Windows 11 x86-64 | Microsoft Store, official DiscordSetup.exe | Official installer EXE |
| macOS (lower priority) | Official Discord with Vencord | Official DMG |

Investigate official Discord Linux TAR.GZ and Vesktop AppImage support. Native
Discord uses a user-local runtime managed by its bootstrapper; discover the
active runtime rather than relying on the system package version. Test Manjaro
independently using its own repositories; do not mix Arch repositories into it.
For macOS, assess Intel and Apple Silicon separately, including fullscreen
Spaces, native window behaviour, Gatekeeper, signing and notarisation.

Linux desktop targets: GNOME and KDE Plasma on Wayland and X11 where available,
and a representative wlroots compositor (Sway or Hyprland). Later candidates:
Linux Mint, Pop!_OS, Nobara, EndeavourOS, openSUSE, NixOS, Fedora Atomic,
Bazzite and SteamOS (desktop and Game Mode assessed separately).

Windows Vesktop portable x64 and ARM64 editions, Linux Vesktop portable tarballs,
other architectures, mobile and development/test client channels are deferred.

## Development order

1. Complete secure transport review and release acceptance.
2. Support Fedora native Discord (RPM Fusion first, then official RPM) and
   test coexistence with Flatpak.
3. Extend Linux setup, validation, build and installation support to the other
   primary distributions and Discord package formats.
4. Add Linux Vesktop and wider desktop/session support.
5. Add Windows 11 support, then investigate macOS.

Use one shared codebase, platform-specific tooling only where necessary and
compatible native build environments. Do not assume binaries are portable
across Linux distributions. Build releases from reviewed, clean `main` commits.

## Stream thumbnails

The first experimental implementation renders one already-watched remote screen
share at up to 640 pixels wide and a configurable 5–30 FPS using binary raw video over
the existing authenticated TLS connection and GPU playback. Sources up to 4K UHD
are accepted and reduced to the configured thumbnail width before transmission
when wider than the thumbnail.
Matching voice/stream anchors stack according to the list position preference
and adapt to speaker transitions; stream opacity is independently adjustable.
It is opt-in; webcam overlay functionality has been removed. Screen-sharing
regression acceptance and performance measurements are recorded in the
[performance validation report](performance-validation.md). Multiple streams and unwatched previews are outside the
prototype; do not automatically subscribe to streams or capture unrelated video.

## Acceptance criteria

- Setup, static analysis, meaningful tests and native/minified frontend builds pass.
- Installation, update, repair and removal preserve settings and unrelated installations;
  unsafe or ambiguous targets are refused.
- Discord/Vesktop launch starts the overlay, shutdown stops it and releases its
  localhost listener; no duplicate instances or login autostart.
- Authenticated TLS 1.3, credential provisioning, renewal, repair and removal
  work on each target; no plaintext fallback or unnecessary credential access.
- Voice and image behaviour, click-through, desktop panels, fullscreen, monitor
  geometry and scaling pass live tests. Existing supported targets do not regress.
- Record OS, architecture, desktop, client version, Vencord revision and package
  format. Validate live behaviour in clean VMs or on physical hardware as needed.
- Published artifacts include verified checksums, matching source and notices
  for redistributed components.

There are no fixed release dates. Only validated targets will be advertised as supported.
