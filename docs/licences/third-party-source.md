# Third-party notices and corresponding source

The installation archive contains the standalone native executable, VencOverlay
plugin source and GPL licence. Vencord and its frontend dependencies are obtained
and compiled on the target system; their compiled distributions are not shipped.
The original bundled Vencord release and its notices remain available at
[v0.1.0.dev1](https://github.com/caminashell/vencoverlay/releases/tag/v0.1.0.dev1).

For a published source-based release (`v0.1.0.dev2` or later), download the matching installation and
`vencoverlay-<version>-third-party-source.tar.gz` archives from
[GitHub Releases](https://github.com/caminashell/vencoverlay/releases).

The paths below are generated release archive members, not files in the
repository.

- `source/vencoverlay-source.zip`: project source, build scripts and lockfile.
- `licenses/third-party-evidence.zip`: `THIRD-PARTY-NOTICES.md`, build-specific
  native component inventory and original collected licence texts.
- `licenses/source-notices.zip`: notices from the collected source distributions.
- `licenses/source-asset.json`: matching companion archive name and checksum.
- Companion archive `rpm/` and `python/`: exact Fedora source RPMs and locked
  Python source distributions, with checksums and download origins in
  `source-manifest.json`.

Verify both release downloads against the published `SHA256SUMS`; the
companion archive checksum must also match `licenses/source-asset.json`.

These notices apply to their respective components. The historical attribution
of Akii-G and the original OverlayBridge author is preserved in the README and
plugin source.

## Native rebuilding and modification

PyGObject and Pycairo are bundled Python extensions, not merely system
requirements. See the project source archive's `docs/development.md`, section
"Rebuilding with modified dependencies", for a procedure to replace the locked
Python sources in an independent development tree, rebuild, and run a modified
executable. On 26 November 2026, the `0.1.0.dev1` candidate was successfully
rebuilt on Fedora 43 x86-64 with modified PyGObject 3.58.1 and Pycairo 1.29.2 C
extensions using CPython 3.14.10 and Nuitka 4.3.5. Both diagnostic markers
appeared in the rebuilt executable's successful native runtime check. The
Pycairo local-source packaging correction is documented in that procedure.
The exact source RPMs permit corresponding Fedora libraries and introspection
data to be rebuilt with modifications on a compatible system; individual RPM
rebuilds have not been exercised by this test.
The isolated Nuitka GI discovery change is expressed in `build.sh` and applied
at build time to the locked Nuitka source; the original licence and runtime
exception accompany the distribution. There is no requirement for permission
from VencOverlay to rebuild, modify or debug library modifications.

## Secure transport dependencies

The TLS implementation uses CPython `ssl` and Electron/Node.js `tls`; no new
Python or npm runtime dependency is declared. The OpenSSL command-line utility
is required on the target system for provisioning and is not shipped as a
separate executable. OpenSSL was already in the dev2 native source inventory.
Inspect the new Nuitka report and native inventory for `_ssl`, linked TLS
libraries and their exact source identities before publishing a secure release.
Do not assume the previous evidence covers a new executable.

## GPU playback dependencies

The GStreamer shared libraries and plugins are system-provided. Gst and GstVideo
introspection data included in the onefile payload must appear in the native
licence inventory with their exact Fedora source RPMs. Regenerate the evidence
and corresponding-source archive for the new executable; the earlier inventory
is not sufficient.

## Review scope

This document supplements the original notices; it is not legal certification.
The release maintainer must verify the matching source archive, preferred
source for modification, any additional upstream NOTICE files, compiler/runtime
embedded code, and the applicability of the verified Python extension rebuild
procedure to the final artifacts before publishing. The current tooling records
the candidate as pending human review; the successful modification test does
not constitute comprehensive licence clearance.
