# Installation

Validated target: Fedora 43 x86-64, GNOME Wayland, stable Discord Flatpak.
Other Fedora versions and desktop sessions have not yet been validated.

## Requirements

- Discord Flatpak, launched at least once.
- Python 3.11+, Git, Node.js 22+, compatible pnpm, curl, OpenSSL and Flatpak.
- GTK3 runtime libraries; GTK Layer Shell for supported Wayland compositors,
  or XWayland for the fallback.
- System GStreamer 1.20+ with `appsrc`, `glupload`, `glcolorconvert`,
  `glshader`, `glsinkbin` and `gtkglsink`, and a working OpenGL driver.
  Use the matching Fedora runtime packages.

On Fedora, install missing dependencies with DNF, for example:

```sh
sudo dnf install git nodejs pnpm curl openssl gtk3 gtk-layer-shell \
    gstreamer1 gstreamer1-plugins-base gstreamer1-plugins-good-gtk
```

## Install

Extract the installation archive. It contains the native executable and plugin
source; no Python development environment or manual Vencord build is needed.
The installer checks the compiled graphics and GStreamer pipeline before installing
or updating. This checks availability, not actual GPU frame presentation.
If installing from a source checkout instead, build with `./build.sh` first
(see the development guide in the repository or included project source).

Remove any installation from `v0.1.0.dev1` using its original uninstaller first.
Close Discord completely, including its tray icon, and stop any running overlay.
Run as your normal user:

```sh
./install.sh
./install.sh --check
```

Confirm the target and review the upstream installer output. System Flatpak
patching requires sudo and affects the shared Discord deployment; use a user
Flatpak on multi-user systems (per-user deployment is not yet live-tested).
If both user and system Flatpaks exist, specify `--scope user` or `--scope system` consistently.

Launch Discord from the application menu, enable VencOverlay in Vencord's Plugins
settings and join a voice channel.

## Update, repair and remove

Close Discord and the overlay before updating, repairing or removing the
installation. The read-only check can run while Discord is open.

| Command | Purpose |
|---|---|
| `./install.sh --update` | Install the supplied VencOverlay executable and plugin, and update Vencord source. |
| `./install.sh --repair` | Restore the existing local Vencord build after a Discord update. |
| `./install.sh --check` | Inspect the installation without changing it. |
| `./uninstall.sh` | Restore standard Vencord and remove managed files. |

To upgrade VencOverlay, extract the new release archive and run its
`./install.sh --update`. From a source checkout, rebuild first. Use the current
release package for manual Vencord updates; an older package can reinstall its
older VencOverlay version. For dev3 and earlier packages, use `./install.sh`
to upgrade VencOverlay.
User settings are retained. VencOverlay generates local TLS
credentials automatically. Launch Discord through the managed desktop entry;
credentials are checked and renewed before launch. No system trust store changes
are needed. Missing or invalid certificates are replaced automatically; unsafe
permissions or symlinks are refused. If startup fails, close both applications
and run the installer or repair command. Do not copy or share private keys.
Older `v0.1.0.dev2` packages do not implement TLS. The managed Vencord checkout is stored under
`~/.local/share/vencoverlay/source-based/Vencord/` by default; do not move it.

During installation, choose manual or automatic Vencord updates. Manual updates
(default) use `./install.sh --update`; the in-client updater is disabled.
Automatic updates use Vencord's own updater and grant Discord permission to
execute host commands as your user, bypassing Flatpak isolation. Existing
permissions are retained. Repair and update preserve your choice; removal
revokes the permission only if VencOverlay granted it.

Automatic updates can fail if upstream dependencies or plugin APIs change.
They may also remove the VencOverlay favourite and repository header buttons,
which are enabled by the VencOverlay build.
Close Discord and run `./install.sh --update` to refresh dependencies and rebuild.

If a build fails, the previous compiled distribution and plugin source are
restored. A failed patch or other installation failure may require repair or
rerunning the installer. Do not delete the managed checkout while Discord
references it.

For published packages, download the matching third-party source archive from
the same GitHub release.
Verify its checksum against `licenses/source-asset.json`. The native component
summary and original licence texts are in `licenses/third-party-evidence.zip`.
The installation archive contains `source/vencoverlay-source.zip`, which
includes `docs/development.md` and the rebuild procedure. These paths are
relative to the extracted installation archive, not the Git checkout.
