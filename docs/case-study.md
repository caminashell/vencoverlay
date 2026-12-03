# Engineering case study: VencOverlay

**Milestones:** [v0.1.0.dev1](https://github.com/caminashell/vencoverlay/releases/tag/v0.1.0.dev1) (26 November 2026), [v0.1.0.dev2](https://github.com/caminashell/vencoverlay/releases/tag/v0.1.0.dev2) (1 December 2026), [v0.1.0.dev3](https://github.com/caminashell/vencoverlay/releases/tag/v0.1.0.dev3) (1 December 2026)
**Role:** Project maintainer and learner

## Objective

Refactor [Akii-G's Vesktop Overlay](https://github.com/Akii-G/vesktop-overlay)
into a maintainable, testable and distributable application while learning
Python, software engineering, project management and release practices. The
first release targeted Fedora 43 x86-64, GNOME Wayland and Discord Flatpak with
Vencord. Broader platform support was deliberately deferred.

The design separates a TypeScript Vencord plugin from a Python GTK3/Cairo
application communicating over local TCP, subsequently secured with mutual TLS. The native overlay starts with
Discord, maintains voice state and hides when no voice channel is active.
Work was organised into focused milestones with automated validation and live
acceptance before merging to `main` and publishing.

## Engineering challenges

### GNOME top bar

Mutter classified the monitor-sized override-redirect overlay as fullscreen,
hiding the desktop panel. Reducing both dimensions by two logical pixels on
GNOME restored the panel while retaining click-through and fullscreen overlay
behaviour. The correction was verified live; other scaling and monitor layouts
remain to be tested.

### Installation and recovery

The first installer verified the client layout, retained the original Vencord
runtime, and managed launcher restoration and explicit repair. A timestamp
refresh resolved an observed GNOME desktop icon restoration problem. Live tests
confirmed installation, upgrade, repair, removal and release of the listener
on `127.0.0.1:6889` after Discord exited.

The implementation became complex as safeguards accumulated. A subsequent
source-based Vencord experiment demonstrated that upstream tooling can handle
much of the patching and update work. The replacement was published as dev2 after Fedora Flatpak installation,
update, repair, removal and extracted-package acceptance. The installer builds
upstream Vencord locally with the plugin, removing bundled frontend binaries
and npm source collection. Manual updates disable the upstream updater; optional
automatic updates require explicit consent to Flatpak host execution. Removal
restores standard Vencord and revokes only the permission the installer granted.

### Secure transport

Before platform expansion, the maintainer requested encryption and authentication
between the plugin and executable. HTTPS was unnecessary because the existing
protocol is newline-delimited JSON over TCP. Python `ssl` and Node.js `tls`
provide mutual TLS 1.3 without another networking framework or runtime library.
A temporary Python/Node proof of concept passed eight checks on Fedora, including
rejection of invalid peers and stalled handshakes.

The implementation retains the loopback port, protocol and reconnection logic.
A private per-installation CA issues distinct server/client certificates; its
signing key is discarded after generation. The managed launcher checks and
renews credentials before startup. Launch-specific Flatpak mounts expose client
credentials read-only and deny server credentials. Automated tests cover
provisioning, transport rejection and lifecycle integration.

The Nuitka executable built successfully. Live VM probes negotiated TLS 1.3
with AES-256-GCM and X25519MLKEM768 using the local OpenSSL client, rejected a
missing client certificate and rejected TLS 1.2. Main and restricted sandbox
inspection confirmed direct filesystem isolation. Removing a client certificate
triggered regeneration of both certificates; normal overlay use was accepted.
These results do not establish the cipher or group used by Discord itself,
protection against same-user software, crash-atomic renewal or quantified TLS
performance. Update and repair preserved credentials; removal deleted them and
reinstallation generated new credentials. The tagged dev3 build passed 247 tests
with 95% application coverage and ten packaged runtime checks in manual update
mode. Dev3 was published after archive verification and native redistribution
evidence review; this review is not a formal legal certification.

### Native compilation

A Nuitka GI discovery adjustment selected GTK3 namespaces. Build checks verified
bundled typelibs and accelerators; a runtime probe checked native compatibility.
An isolated rebuild of modified PyGObject 3.58.1 and Pycairo 1.29.2 emitted both
diagnostic markers and passed the native runtime check. This established that
the modified extensions were actually loaded, not merely that compilation
succeeded. Individual Fedora RPM rebuilds were not tested.

### Dependency provenance (historical dev1)

The published `@vap/core` 0.0.12 npm package pointed to a Git revision declaring
0.0.11 and lacking its worker-options implementation. The successor commit
[`264a6b4`](https://github.com/Vap0r1ze/vapcord/commit/264a6b4f8f88f3bfaa892de4a8b6c2745976039e)
contained the matching code. All six implementation files transpiled to
byte-identical published JavaScript, using a newer compiler that emitted output
despite a diagnostic. The source collector retained the corrected revision and
original npm metadata. `fflate` 0.8.3 was pinned to its upstream tag commit, but
its npm build was not independently reproduced.

## Results — dev1

| Release measure | Result |
|---|---|
| Python tests | 271 passed |
| Application / renderer statement coverage | 95% / 100% |
| Selected validation gates | 7/7 |
| Candidate runtime acceptance | 12/12 |
| Final distribution smoke checks | 6/6 |
| Third-party source archives / supplemental notices | 26 / 19 |

Validation used `./validate.sh --frontend --graphical --coverage`. Live testing
covered startup, voice state, settings, desktop/fullscreen integration,
shutdown, relaunch and duplicate-instance prevention. Results are historical,
maintainer-reported and not independent certification.

## Release evidence — dev1

The release was built from commit
[`41c6b6c`](https://github.com/caminashell/vencoverlay/commit/41c6b6c626c801e4cc1fe2f8d456b99845778038)
and tagged `v0.1.0.dev1`. The package manifest records a clean source tree,
Fedora 43 x86-64 and Vencord 1.15.19 at revision
`d086992fb674299a2fa05ac6432edc3a777389f3`.

The installation archive contains the compiled host, production frontend,
installer, project source and build-specific licence evidence. A companion
archive provides the collected third-party sources and supplemental notices.
The final three release assets are:

- `vencoverlay-0.1.0.dev1-fedora-x86_64.tar.gz`
- `vencoverlay-0.1.0.dev1-third-party-source.tar.gz`
- `SHA256SUMS`

After publication, all three were downloaded from GitHub into an isolated
temporary directory. Both archive hashes matched the reviewed baseline:

```text
8c6a9503c5327525c4b9141cf07cddb0fb27e96f769dbce93e35a23e2ad40cea  vencoverlay-0.1.0.dev1-fedora-x86_64.tar.gz
bca7d72db304e747ce4d6a97e2985e9ba20d0f5bc213e7a4953227baf31e485f  vencoverlay-0.1.0.dev1-third-party-source.tar.gz
```

The tag and assets were unsigned. Verified checksums establish artifact
integrity, not publisher authenticity or independent reproducibility.

## Source-based release — dev2

The source-based integration was merged into `main` and released from commit
[`81f1d9f`](https://github.com/caminashell/vencoverlay/commit/81f1d9f5ad9e227ff359e4d49c6cfe872b03471c).
The change comprised 42 files, 2,206 additions and 7,276 deletions: a net
reduction of 5,070 lines. Host validation of the packaging revision passed 226
tests with 95% application coverage; subsequent cleanup and final validation
also passed. The native executable, plugin source, installer and matching
native dependency sources were distributed as two archives plus `SHA256SUMS`.
The installation archive was approximately 11 MiB; the companion source archive
was approximately 139 MiB. Nineteen unique native source packages were collected.

The maintainer verified the extracted package, upgrade, shutdown and published
asset checksums. Build-specific licence evidence was reviewed, with individual
Fedora RPM rebuilds and comprehensive legal certification outside the verified
scope. Final archive SHA-256 values:

```text
8e9b9dbdcf02ea36ca608deae054c85f66f6d78139e917584ee79ff28631c9c1  vencoverlay-0.1.0.dev2-fedora-x86_64.tar.gz
218e424cd81d151fbf702e08bf570b86c26a72433987b32e99ea3a109be35753  vencoverlay-0.1.0.dev2-third-party-source.tar.gz
```

## Lessons and attribution

Prefer small, evidence-based changes, meaningful tests and narrow support
claims. Reuse existing upstream mechanisms where possible rather than maintain
equivalent tooling. Verify dependency contents rather than relying solely on
registry metadata. Live desktop tests remain necessary alongside automation.

This is a maintained fork, not a claim of sole authorship. Credit belongs to
Akii-G, the original OverlayBridge author (`akiloyutu`), Vencord contributors
and other upstream projects. ChatGPT assisted with planning, code, tests,
review, troubleshooting and documentation. The maintainer defined requirements,
reviewed decisions, ran builds and tests, confirmed live acceptance, approved
redistribution and published the release.

See the tagged source for [dev1](https://github.com/caminashell/vencoverlay/tree/v0.1.0.dev1)
and [dev2](https://github.com/caminashell/vencoverlay/tree/v0.1.0.dev2),
[third-party source evidence](licences/third-party-source.md),
[technical specification](technical-specification.md) and [roadmap](roadmap.md).
