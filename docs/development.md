# Development and builds

On Fedora, install [uv](https://docs.astral.sh/uv/getting-started/installation/),
Python 3.13+, Git, OpenSSL, Node.js 22+ and compatible pnpm. Run project scripts as a
normal user with the virtual environment deactivated.

## Build from source

```sh
git clone https://github.com/caminashell/vencoverlay.git
cd vencoverlay
./setup.sh --frontend
./validate.sh --frontend --graphical --coverage
./build.sh
./build.sh --frontend
```

Close Discord and any running overlay before graphical tests. Setup offers
missing Fedora dependencies and synchronises the locked Python dependencies.
GStreamer uses the system `gstreamer1`, `gstreamer1-plugins-base` and
`gstreamer1-plugins-good-gtk` packages. Setup checks the GI namespaces and
loads the three required element factories without opening a window.
The onefile build includes the GStreamer GI typelibs but leaves GStreamer shared
libraries and plugins system-provided, using the same compatible Fedora stack.
The compilation report verifies this boundary. Bundled typelibs remain covered
by the existing native licence inventory and corresponding-source process.
The native executable is `dist/vencoverlay`; the frontend is built in
`build/vencord-dev/source/dist/`. These commands do not modify Discord.

Edit `plugin/vencoverlay/`, not the generated copy in Vencord's `src/userplugins/`.
Frontend setup tracks upstream `main` and installs frozen dependencies. Validation
does not fetch updates or install dependencies. The development build checks the
same upstream production configuration as the installer and retains Vencord's
updater. The build temporarily enables the upstream plugin modal controls for
VencOverlay and restores the upstream source afterwards. An incompatible modal
causes validation or the build to fail rather than silently applying an invalid change.
Move an old detached development checkout aside before setup.

Use the [installation guide](release-installation.md) for VM installation tests.

## Python development and validation

Use `./setup.sh` and `./validate.sh` for Python-only work. Add `--coverage` or
`--graphical` to validation when needed. Use `./setup.sh --check` or `--report`
for read-only environment diagnostics. After changing package metadata, rerun
setup if needed to refresh the editable installation.

## Secure transport development

Credential provisioning tests require the OpenSSL command-line utility. Run:

```sh
uv run pytest tests/foundation/test_credentials.py tests/unit/test_server.py \
    tests/frontend/test_protocol_compatibility.py tests/foundation/test_source_install.py
```

`scripts/credentials.py` generates a private CA and separate P-256 server and
client credentials in a caller-supplied directory. Credentials last 365 days;
the complete set is replaced when fewer than 30 days remain or certificate
material is missing or invalid. The CA signing key is discarded after issuance.
Unsafe ownership, permissions, symlinks and unexpected entries are refused.
Generation is staged before replacing existing credentials. The caller must
hold the installation/launcher lock and stop both endpoints before provisioning.
Replacement is not a crash-atomic transaction. An abrupt process or system
termination can leave a private staging directory (potentially containing
temporary signing material); inspect and remove abandoned staging material
only with both endpoints stopped. Do not copy credentials between installations.

The development transport now requires TLS 1.3 with mutual authentication.
The host loads `source-based/tls/server` under its data directory; the plugin
loads the absolute client credential directory from `VENCOVERLAY_TLS_CLIENT`.
The installer provisions credentials; the managed launcher renews them under
the existing launch lock before starting either endpoint. Client credentials
are exposed read-only via launch-scoped Flatpak arguments, not persistent
overrides. Uninstallation removes the managed credential directory. Fedora 43 system Flatpak testing confirmed the main sandbox can read only the
client credential directory directly, and the restricted Chromium sandbox can
read neither directory. Automatic updates grant host execution, so these mounts
are not an absolute isolation boundary. The compiled server accepted valid
TLS 1.3 credentials and rejected missing client certificates and TLS 1.2.
Missing client certificate recovery was also observed live.
Tests use temporary directories and do not modify the installed application.

## Offline demonstration

```sh
uv run --locked --no-sync --offline vencoverlay --demo
./dist/vencoverlay --check-runtime
./dist/vencoverlay --demo
```

The demo uses synthetic I420 video and voice data without Discord or network
downloads. `--check-runtime` constructs and releases the GPU pipeline without
mapping the window or opening the listener; it does not verify actual rendering.
Use the graphical tests and compiled demo to verify frame presentation. Ctrl+C
stops it; on Linux, `SIGUSR1` toggles visibility. The native executable requires
compatible system libraries. Do not run multiple normal instances on port 6889. Normal mode needs installed
server credentials; use the managed launcher for normal operation. Stop any
manually launched executable before installation, repair or renewal.

## Project layout

| Path | Purpose |
|---|---|
| `src/vencoverlay/` | Python overlay |
| `plugin/vencoverlay/` | Vencord plugin |
| `tests/` | Automated and graphical tests |
| `scripts/` | Build and installation helpers |
| `docs/` | Documentation |
| `build/`, `dist/` | Generated files; do not commit |

## Maintenance and releases

`pyproject.toml` is the version source. Use `version.sh`, `stats.sh` and
`snapshot.sh` for version management, statistics and source snapshots.

### Local release packaging

Build and package locally on Fedora x86-64:

```sh
./build.sh
./release.sh --audit-licences
./release.sh --collect-sources
./release.sh --licences --sources
```

The two archives are written to `dist/releases/`. Verify them with
`./release.sh --verify ARCHIVE` and `./release.sh --verify-sources ARCHIVE`.
The latter uses the matching local licence evidence. `./release.sh` alone
creates a local test package without the companion source evidence.
Vencord is not bundled; the installer builds it on the target system. The
OpenSSL command-line tool is a system prerequisite, not a separately bundled
application. Review the actual native inventory for TLS-related libraries and
CPython modules before publication; do not reuse evidence from an older build.

Keep historical assets separate from new candidates. Use a new project version
before publishing, and review the [licences and corresponding source](licences/third-party-source.md).

### Rebuilding with modified dependencies

The onefile executable contains PyGObject and Pycairo extensions. Recipients
may rebuild and debug changes to these libraries. The normal release lockfile
is deliberately strict; modify the lockfile in a separate development tree
rather than disabling the production dependency checks. Use a compatible Fedora
43 x86-64 development machine or VM and keep the normal installation unchanged.

1. Extract `source/vencoverlay-source.zip` into a separate directory. Use the
   exact project revision from the release manifest, or initialise a local Git
   repository if starting from the extracted source. Follow the normal Fedora
   development prerequisites above. Keep the project environment deactivated.
2. Extract the matching PyGObject and Pycairo source tarballs from the companion
   archive's `python/` directory into a separate source workspace. Preserve
   their licences and notices. Modify the library sources as desired.
3. In the disposable project's `pyproject.toml`, add the following table (or
   merge these entries into an existing `[tool.uv.sources]` table). Replace the
   example paths with the actual extracted source directories. Keep dependency
   names and compatible version metadata unchanged for the initial test.

   ```toml
   [tool.uv.sources]
   pygobject = { path = "/absolute/path/to/pygobject-3.58.1" }
   pycairo = { path = "/absolute/path/to/pycairo-1.29.2" }
   ```

4. Pycairo 1.29.2 declares `[tool.uv]` with `package = false`. When using its
   extracted source as a local dependency, change that value to `true` in the
   extracted Pycairo `pyproject.toml`, not the VencOverlay configuration. Otherwise
   uv can resolve the dependency without installing the `cairo` extension. For
   the exact version above, the following command makes the tested correction:

   ```sh
   sed -i 's/^package = false$/package = true/' \
       /absolute/path/to/pycairo-1.29.2/pyproject.toml
   ```

   Substitute the actual extracted path and confirm the value is now `true`.
   Re-resolve and install the modified local sources. Build dependencies may
   need network access and additional development packages for the libraries.
   Stop Discord and VencOverlay before the graphical runtime check.

   ```sh
   uv lock
   ./setup.sh
   uv run --locked --no-sync --offline python -c 'import gi, cairo; print(gi.__file__, cairo.__file__)'
   ./build.sh
   ./dist/vencoverlay --version
   env -u PYTHONPATH -u PYTHONHOME -u VIRTUAL_ENV \
       ./dist/vencoverlay --check-runtime
   ```

5. Verify that an intentional observable modification in each library is
   present when the rebuilt binary runs (for example, a diagnostic marker in
   its initialisation code). Inspect the build report to confirm the modified
   extensions were bundled. Run the demo and graphical checks on that test
   host. A successful unmodified build alone is not a replacement/rebuild test.
   Do not publish this modified test artifact with the original source manifest.

For bundled Fedora libraries and typelibs, use the matching source RPMs from
`rpm/`, including their spec files and patches. Build modified packages using
Fedora's RPM build tools in a compatible isolated environment, install the
appropriate rebuilt runtime and development packages there, and repeat the
native build. Libraries outside the bundled payload remain system dependencies.
The exact RPM rebuild workflow depends on the package; follow the Fedora package's spec
and build dependencies. Preserve the matching modified sources if redistributing.

Nuitka 4.3.5's source is in the companion `python/` directory. The isolated GI
compiler modification is fully expressed in `build.sh`: it copies the compiler
package and changes the unversioned `Repository.require` query to use the pinned
GTK3 namespace versions. To rebuild with that source, use an additional local
`nuitka = { path = "/absolute/path/to/nuitka-4.3.5" }` source entry and repeat the
lock and setup steps. The script reapplies the documented modification and
rejects incompatible compiler versions or changes to the expected patch site.

#### Verified modified-extension rebuild

On 26 November 2026, the development candidate `0.1.0.dev1` was rebuilt in an
isolated Fedora 43 x86-64 workspace using CPython 3.14.10, GCC 15.3.1,
Nuitka 4.3.5, PyGObject 3.58.1 and Pycairo 1.29.2. Both library source archives
came from the candidate companion archive. The two native initialisation
functions (`PyInit__gi` in `gi/gimodule.c` and `PyInit__cairo` in
`cairo/cairomodule.c`) were modified to emit distinct diagnostic markers with
`PySys_WriteStderr`. The Pycairo packaging correction above was necessary.
After the local source substitution, `uv lock`, `./setup.sh` and `./build.sh`
succeeded. The isolated executable reported `VencOverlay 0.1.0.dev1` and the
runtime probe, with the Python environment variables unset as above, emitted:

```text
VENCOVERLAY_TEST_MODIFIED_PYGOBJECT
VENCOVERLAY_TEST_MODIFIED_PYCAIRO
VencOverlay runtime check passed
```

This confirms the modified C extensions were loaded by the rebuilt onefile
executable and the graphical startup probe passed. The main repository,
installation and production artifacts were not modified by this test. The
modified test binary is not a release asset. This verifies the two Python
extension rebuild routes on the stated environment; it does not verify every
Fedora source RPM rebuild, other platforms, bit-for-bit reproducibility, or
complete redistribution compliance. Normal installation requires no compiler.
Never publish the installation package without its matching required source.

### Publication checklist

Assign a new version with `./version.sh set VERSION`, refresh the editable
installation with `./setup.sh`, and complete validation. Merge the reviewed
changes into `main` before tagging. Build from the exact clean, tagged `main`
commit and complete extracted-package acceptance. Review the build-specific component inventory and original notices,
including embedded runtime code and any unresolved or missing entries. Confirm
that the modified-dependency rebuild procedure applies to the release toolchain.
Verify both archives and publish the installation archive, matching corresponding
source archive and `SHA256SUMS` together. Keep the licence review status pending
until the maintainer has completed the review.
