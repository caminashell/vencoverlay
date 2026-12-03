# VencOverlay technical specification

**Implementation baseline:** published `0.1.0.dev3` with version-display
and experimental watched-stream changes under development. Source-based
installation and native-only packaging were released in dev2; mutual TLS was
released in dev3. Fedora 43 GNOME
Wayland with Discord Flatpak remains the tested platform.

For ordinary use, see the [installation steps](../README.md#installation).
For current commands, see [development](development.md) and
[installation](release-installation.md).

## 1. Purpose and system boundaries

VencOverlay displays Discord voice-call information above desktop applications
and games without injecting drawing code into those applications. It is split
into a Vencord plugin inside Discord and a standalone native graphical process
on the host. The plugin is the source of call state; the desktop application is
responsible for rendering it. No Discord bot, remote overlay server, game API,
Discord credentials or audio capture is required. The application does not
modify the underlying game's process or render pipeline.

The maintained runtime is Linux GTK3/Cairo/Pango and GStreamer OpenGL using
Python 3.13+ source and PyGObject bindings. The plugin is TypeScript compiled as part of Vencord's
Electron renderer and native/main-process bundles. The shipping Linux host
executable uses Nuitka onefile. The installer builds Vencord locally with the
custom plugin source. Windows path handling exists, but the graphical backend
currently rejects non-Linux platforms.

## 2. Architecture and component relationships

```mermaid
flowchart TB
    subgraph Discord[Discord Flatpak / Electron]
        Stores[Discord stores and Flux events] --> Plugin[index.ts]
        Plugin <--> Voice[voice.ts: membership and speaking]
        Settings[settings.ts: effective preferences] --> Plugin
        Videos[Existing Discord video elements] --> Streams[stream.ts]
        Plugin --> Streams
        Streams --> IPC
        Plugin --> IPC[Vencord IPC]
        IPC --> Native[native.ts: socket ownership and validation]
    end
    Native -->|IPv4 TLS 1.3 127.0.0.1:6889 / NDJSON and binary raw video| Server
    subgraph Host[Standalone host application]
        Server[server.py / worker thread] --> Inbox[runtime.py / bounded inbox]
        Inbox --> Controller[GTK owner thread / RuntimeController]
        Controller --> State[overlay_state.py]
        Controller --> Frames[video.py / GpuVideo]
        Controller --> Window[window.py / mapping and stacking]
        State --> Renderer[renderer.py / Cairo and Pango]
        Frames -->|Dimensions| Renderer
        Frames -->|GPU playback| Surface
        Renderer --> Cache[AvatarCache / two workers]
        Cache --> Renderer
        Renderer --> Surface[GTK drawing surface]
        Window --> Surface
    end
    Cache <-->|HTTP or HTTPS| CDN[Avatar image hosts]
    Cache <--> Disk[Local avatar cache]
    Launcher[Managed desktop launcher] --> Discord
    Launcher --> Host
```

The native helper uses Vencord's renderer-to-main IPC interface; the network
connection is between the Electron native helper and Python server, not a web
server. The native helper validates outgoing messages before sending. The
Python server validates incoming messages independently. It does not send state
acknowledgements to the plugin. The GUI thread owns presentation state and
native window operations; transport callbacks only enqueue work. Avatar workers
fetch/decode images asynchronously and publish completed results on the owner
thread.

### Source ownership

| Source | Responsibility |
|---|---|
| `plugin/vencoverlay/index.ts` | Plugin lifecycle, Discord store access, Flux subscriptions, synchronisation, avatar URL normalisation and IPC coordination |
| `plugin/vencoverlay/voice.ts` | Authoritative membership snapshots, speaking, session/revision counters and membership notifications |
| `plugin/vencoverlay/settings.ts` | Settings definitions, migration, effective values and change callbacks |
| `plugin/vencoverlay/stream.ts` | Watched remote stream identification and bounded raw video capture |
| `plugin/vencoverlay/protocol.ts` | TypeScript wire types, bounds, normalisation and validation |
| `plugin/vencoverlay/native.ts` | Electron IPC, socket lifetime, connection epochs, retry, validation and backpressure |
| `src/vencoverlay/cli.py`, `application.py` | CLI, configuration, logging and runtime boundary |
| `src/vencoverlay/paths.py`, `config.py`, `logging_setup.py` | Platform paths, immutable TOML configuration and logging resources |
| `src/vencoverlay/backend.py`, `window.py` | Backend selection, native window lifecycle, geometry, mapping and input shape |
| `src/vencoverlay/protocol.py`, `server.py` | Typed messages, parsing, framing and loopback transport |
| `src/vencoverlay/runtime.py` | GTK main loop, inbox, dispatch, signals and resource ownership |
| `src/vencoverlay/overlay_state.py` | Current channel, participants, animations and toasts |
| `src/vencoverlay/renderer.py` | Visual layout, drawing, styles and image presentation |
| `src/vencoverlay/image_cache.py`, `image_decode.py` | Bounded avatar retrieval, PNG checks and GdkPixbuf decoding |
| `src/vencoverlay/video.py` | Bounded raw video playback, GPU widget positioning and lifecycle |
| `src/vencoverlay/demo.py` | Synthetic offline control messages and I420 frames |
| `scripts/flatpak_install.py`, `scripts/discord-with-overlay.sh` | Deployment, integrity checks, ownership and launcher supervision |
| `scripts/credentials.py` | Local CA and endpoint credential generation, validation and renewal |
| `build.sh`, `scripts/frontend.sh`, `scripts/source-build.mjs`, `scripts/artifacts.py` | Native and local frontend builds, artifact helpers |

## 3. Runtime lifecycle and connection recovery

### 3.1 Launch and shutdown

The managed per-user desktop entry wraps the exported Discord Flatpak command.
The launcher uses a shared `flock` lock in `$XDG_RUNTIME_DIR/vencoverlay-discord.lock`
to coordinate with installation and prevent overlapping managed launches. If
Discord was started independently, it forwards the launch without taking over
that process. Otherwise it validates or provisions TLS credentials under the
launch lock, starts the standalone executable and launches Discord
with preserved URI/file-forwarding arguments and launch-scoped credential access, waits for the foreground Flatpak
command to exit and terminates its own overlay child. It does not implement an
overlay crash-restart supervisor or automatic login startup.

The host reads configuration and initialises logging, selects its backend before
initialising GTK, pins drawing namespaces, and constructs the window (initially
unmapped), image services, state, renderer and runtime controller. Normal mode
starts the loopback listener; demo mode uses synthetic messages instead.
`SIGINT` and `SIGTERM` request GTK loop shutdown. `SIGUSR1` toggles visibility
without terminating the process. Cleanup removes timers/signal sources, joins
the server worker, destroys the surface and closes image resources. Runtime
callback failures are logged and cause nonzero exit rather than silent partial
operation. Closing Discord to the tray does not end the foreground process.

### 3.2 Plugin lifecycle and reconnect

Enabling the plugin initialises voice state and capture generation, exposes
`VencOverlayDebug()`, requests a native connection, and starts state and stream
timers. Disabling it cancels these timers, clears membership and capture state,
removes the debug function and disconnects the native helper. The host then clears its
state and hides the window; the launcher-owned process can remain alive until
Discord exits. Re-enabling does not require restarting the host.

```mermaid
sequenceDiagram
    participant L as Managed launcher
    participant H as Host TLS server
    participant R as Vencord renderer
    participant N as Native helper
    L->>L: Validate or renew credentials
    L->>H: Start executable
    L->>R: Launch Discord
    R->>N: start(port)
    N->>H: Mutually authenticated TLS handshake
    R->>N: connectionStatus()
    N-->>R: Connected, current epoch
    R->>N: Full state (epoch)
    N->>H: state JSON line
    R->>N: Speaking / toast / frame (epoch)
    N->>H: Incremental JSON lines
    Note over N,H: Connection loss
    H->>H: Disconnect barrier, clear and hide
    N->>H: Retry connection
    R->>N: Observe new epoch, fresh state
    N->>H: state JSON line
```

| Mechanism | Value / rule |
|---|---|
| Socket reconnect | Retry after 2,000 ms; TCP/TLS connection deadline 5,000 ms; connected only after secureConnect |
| Renderer status polling | 250 ms |
| Full state heartbeat | 2,000 ms, in addition to dirty state and new connections |
| State coalescing | 30 ms |
| Socket ownership | One active native connection; epoch invalidates stale sends and callbacks |
| Resynchronisation | Full state must be successfully queued before incremental messages are accepted for the epoch |
| Port change | Cancel old connection; reconnect to new configured port; host port must already match |

A successful native write means local acceptance/queueing, not confirmation that
the host processed or rendered the message. The connection epoch is an IPC-side
guard, not a wire field. A server disconnect inserts a barrier in the host
inbox, clearing state and latest frames. Stale work is discarded on channel,
membership or relevant settings transitions. The next full state recovers the
current call without reconstructing missed transient notifications.

## 4. Discord voice data and presentation preferences

The plugin reads the selected voice channel and corresponding Discord voice
state records, user/guild member metadata and local account identity. Flux
handlers respond to `VOICE_STATE_UPDATES`, `VOICE_CHANNEL_SELECT`,
`RTC_CONNECTION_STATE`, `SPEAKING`, `USER_UPDATE` and `GUILD_MEMBER_UPDATE`.
The selected channel alone is insufficient: the local user must also be present
in the observed voice membership. Incomplete or unavailable state is not treated
as evidence of another participant joining or leaving. `VoiceTracker` retains
one authoritative map; membership changes are compared only between complete
snapshots within the same channel. Initial entry and store recovery establish
baselines, not artificial join/leave events. Speaking is limited to current
members, cleared on removal/channel change, and rejects a mismatched channel
ID when the event supplies one. Channel-less speaking events cannot independently
prove their originating channel.

State snapshots carry the channel and the ordered visible participant list
(local user first, then alphabetical names), plus shared preferences. Mute
combines server/self mute and suppression; deafen combines server/self deafen;
`serverMuted` represents server mute or server deafen. `live` indicates screen sharing.
Metadata lookups fall back safely when optional stores are missing. Recognised
Discord CDN avatar URLs are normalised to static PNG at size 128; this avoids
WebP returned by Discord despite a requested PNG format.

### Plugin settings contract

| Saved key | Default | Allowed values / effect |
|---|---|---|
| `style` | `discord` | `discord`, `mac` |
| `showNames` | `always` | `always`, `speaking`, `never` |
| `avatarSize` | `large` | `large`, `small` |
| `position` | `top-left` | Four corners plus `middle-left`, `middle-right` |
| `scale` | 1 | 0.6–1.8 |
| `opacity` | 0.85 | 0.3–1 |
| `accentColor` | `#23a55a` | Six hex digits, optional `#`; wire name `accent` |
| `showOnlySpeaking` | false | Boolean; speaking participants and the existing speaking hold only; wire name `onlySpeaking` |
| `showSelf` | true | Include local participant |
| `showStreams` | false | Experimental, show one already-watched remote screen share |
| `streamPosition` | `top-right` | Independent position; same six anchors as voice overlay |
| `streamWidth` | 320 | 240, 320, 480 or 640 pixels before overlay scaling |
| `streamOpacity` | 1 | Video opacity, 0.3–1; sharer label remains readable |
| `streamListPosition` | `below` | Participant list above or below the thumbnail when anchors match |
| `streamFps` | 30 | 5, 10, 15, 20, 24 or 30 |
| `toasts` | true | Enable other-participant join/leave notifications |
| `nameRemovalPattern` | empty | Remove matching text from participant names, including stream labels and new toasts |
| `nameRemovalRegex` | false | Interpret the pattern as a case-sensitive JavaScript regular expression; invalid or empty-result filters retain the original name |
| `port` | 6889 | Integer 1–65535; decimal string accepted by normaliser |

Appearance and self-visibility changes publish new state; stream FPS changes replace the capture timer.
Port/FPS and local filters are not transmitted as shared appearance settings.
Invalid saved values use effective defaults without rewriting the stored profile.
Removed webcam preferences are ignored; other saved settings remain intact.
`migratePluginSettings("VencOverlay", "OverlayBridge")` preserves original
settings if the new entry is absent; the new entry takes precedence. This call
is tested, but live migration from the original profile is unverified.

## 5. Wire protocol

The transport is a mutually authenticated TLS 1.3 stream on IPv4 `127.0.0.1`, configurable port
(default 6889), one active accepted client at a time. Control messages are UTF-8
JSON objects followed by LF (`\n`); TCP chunk boundaries have no message meaning.
Maximum JSON payload is 8 MiB excluding the newline. TLS authentication
precedes message processing. After authentication, the executable sends one
JSON version greeting (`{"t":"version","version":"0.1.0.dev3"}` is an example),
using its installed Python distribution metadata. The plugin bounds the greeting
to 256 bytes before LF and accepts a version once per connection. Absent or
invalid greetings leave the version unavailable without blocking normal overlay
operation. The version is product reporting, not a server acknowledgement.
Keep both components from compatible builds. The native side uses strict type/field
validation; the Python parser independently checks required values, duplicate
participant IDs and bounds, and is not an identical exact-key validator.

### 5.1 Message types

| `t` | Fields besides `t` | Meaning |
|---|---|---|
| `state` | `channel`, `users`, `config`, optional `stream` | Full authoritative presentation snapshot; null channel means inactive |
| `speaking` | `id` (string), `on` (boolean) | Change speaking state for a known participant |
| `toast` | `kind` (`join`/`leave`), `text` (string), `avatar` (string/null) | Transient membership notification |

`channel` is null or `{id: string, name: string, guild: string|null, icon: string|null}`.
Each member of `users` has string `id`, string `name`, nullable string `avatar`,
and boolean `me`, `speaking`, `mute`, `deaf`, `serverMuted`, `live`.
IDs must be unique within a snapshot. `config` contains the shared appearance
preferences listed in section 4. Python supplies its own defaults for omitted preference keys;
the initial overlay state uses `#30d158`, while omitted wire preferences
and normal plugin state use `#23a55a` unless customised. Normal native messages
include all required fields. The optional `stream` object has string fields `id`
and `owner`; `id` is prefixed with `stream:` and includes the logical stream key
and RTC subscription identifier. `owner` must refer to a remote participant
whose `live` flag is true. Its absence clears the selection. Frame messages
use this separate ID so late frames from a replaced subscription cannot replace
current stream images. Full snapshots recover selection after resets.

Example inactive snapshot (one JSON line, followed by LF):

```json
{"t":"state","channel":null,"users":[],"config":{"position":"top-left","scale":1,"opacity":0.85,"accent":"#23a55a","style":"discord","showNames":"always","avatarSize":"large","onlySpeaking":false,"streamPosition":"top-right","streamWidth":320,"streamOpacity":1,"streamListPosition":"below"}}
```

Example incremental messages (each is independently terminated by LF):

```jsonl
{"t":"speaking","id":"1001","on":true}
{"t":"toast","kind":"join","text":"Participant joined","avatar":null}
```

An incremental event alone does not establish an active channel. Video uses
the binary raw video records described below.

### 5.2 Binary raw video transport (F7.5.1)

The new video record format shares the existing authenticated connection with
JSON messages. The first byte of a binary record identifies its pixel format:

| Field | Encoding |
|---|---|
| Marker | 0: I420, 1: BGRX, 2: BGRA, 3: RGBX, 4: RGBA, 5: NV12, 6: I420A |
| Stream ID byte length, width, height | Three unsigned 16-bit big-endian integers |
| Stream ID | UTF-8, 1–256 bytes, `stream:` prefix with nonempty suffix |
| Pixels | Tightly packed native-format planes without padding |

Each dimension is limited to 3840, with an I420-equivalent 4K UHD
resolution limit (`w*h + 2*ceil(w/2)*ceil(h/2) <= 12,441,600`). I420 and NV12
have that same payload size (Y/U/V and Y/interleaved UV, respectively); I420A
adds `w*h` alpha bytes after the V plane. Packed RGB formats
use `4*w*h` bytes (at most 33,177,600 bytes). Odd dimensions are representable.
No binary payload bytes are interpreted as LF delimiters.
Invalid binary records close the connection; partial records are discarded on
connection loss. The limits apply before a full payload is collected.

The server advertises `"video":"i420"` in its greeting only when a video consumer
is registered. The additional `"rawVideo":true` capability permits non-I420
records. I420 retains its original wire layout for compatibility. The sender
requires a synchronised current connection epoch and the appropriate capability.
It accepts a frame only with an empty pending write buffer; video under
backpressure is dropped. Pending video bytes do not consume the control budget.

The production runtime registers the GPU video consumer. Capture is gated by
the advertised capability. The host submits raw buffers with explicit plane
strides and offsets to GStreamer OpenGL playback, using BT.709 for YUV and sRGB
for RGB. A pixel-format change restarts the pipeline with the new caps, even
when the source dimensions are unchanged. The recorded I420 performance results
do not establish the throughput or resource consumption of other formats.

### 5.3 Flow control and failure semantics

Native writes enforce separate limits: video requires an empty write
buffer; outstanding controls may use up to 8 MiB plus LF, independently of
pending video bytes. A control overflow resets the
connection rather than silently dropping state transitions. Frames are checked
for capacity before capture and again at the final write. The Python server
requires a verified client certificate within a one-second handshake deadline.
Unauthenticated connections do not dispatch messages or disconnect events.
For authenticated connections, the server uses a 200 ms read timeout, reassembles
JSON lines and binary records, ignores malformed JSON messages and closes the
connection on an oversized line or invalid binary record. A subsequent client can connect. Neither side queues unlimited frames.

## 6. Host dispatch, state and rendering

`CommunicationServer` owns its listener and worker thread. `MessageInbox`
uses a lock to transfer events to the GTK thread, with a disconnect barrier,
32 pending controls, one latest frame for the selected stream and at most
32 events per GUI tick. On control overload pending state is discarded and
incremental messages are withheld until a new full snapshot. Channel or stream
changes discard queued frames. The runtime checks current selected stream
eligibility before accepting video frames.

`RuntimeController` applies control events to `OverlayState`, prunes or clears
frames as membership changes, advances animations, polls avatars, synchronises
window visibility and requests redraw only when visible and needed. GTK's
main loop is the sole presentation owner. A full state replaces membership and
preferences; same-channel retained members keep animation state. Disconnect and
null channel clear participants, stream selection and notifications. Participant order follows the
latest snapshot. Channel transitions clear
prior channel data before applying the new snapshot. A manual visibility toggle
is independent of current call state.

| Timing | Value |
|---|---|
| Animation/dispatch timer | 16 ms (nominal, not a guaranteed frame rate) |
| Maximum animation delta | 100 ms, monotonic time |
| Speaking-only visibility hold | 1.5 s |
| Glow easing | Activation speed 14; decay speed 5 |
| Participant alpha easing | Speed 8 |
| Toast lifetime/capacity | 4.5 s; newest 3 |
| Stacking maintenance | 500 ms; raise only while mapped |

Cairo clears the surface to transparency and draws participant blocks, avatars
or initials, speaking glows, mute/deafen and live indicators, stream decorations
and toasts. Pango/PangoCairo handle text layout. Geometry uses the actual GTK
allocation, configured margin and scale, and selected position. `GpuVideo` uses
`appsrc`, `glupload`, `glcolorconvert`, `glshader`, `glsinkbin` and `gtkglsink`
for independent playback. A GPU alpha mask matches the style-specific rounded
thumbnail border without changing the frame transport. Both the pending
frame and appsrc queue are bounded to one frame. Video preserves its aspect
ratio and disappears after four seconds without a current frame. Both visual
styles use shared state, avatar lookups and video dimensions. Mac-style names use normal font weight and interpolate
opacity from 50% when silent to 100% when speaking, multiplied by participant
fade. The renderer does not control membership, transport or the window lifecycle.

## 7. Graphical backends and window management

| Environment | Automatic selection |
|---|---|
| Linux X11 or unspecified session | X11 |
| GNOME Wayland | XWayland (`GDK_BACKEND=x11`) |
| Other Wayland with GTK Layer Shell typelib | Layer Shell (`GDK_BACKEND=wayland`); compositor support verified when creating the surface |
| Other Wayland without typelib | XWayland fallback |
| Non-Linux | Backend error (not implemented) |

`VENCOVERLAY_BACKEND=auto|x11|layershell` is optional. Explicit Layer Shell
requires non-GNOME Wayland and available typelib; incompatible requests fail
rather than silently changing behaviour. A composited RGBA visual is mandatory.

The X11 surface is a GTK popup, notification-type hint, undecorated, keep-above,
skipped by taskbar/pager and non-focusable. Its native window uses override
redirect and an empty input shape to pass clicks through. The Layer Shell surface
is a GTK toplevel in the overlay layer, anchored on four edges with exclusive
zone -1 and keyboard mode NONE. The app refits to its selected monitor on display
changes, clamps an out-of-range monitor index and falls back to primary monitor
if lookup fails. Click-through is reapplied on realise and allocation. Mapping
occurs only with active voice state and enabled manual visibility; otherwise the
window is hidden, not a full-monitor invisible input surface.

### GNOME fullscreen classification correction

Mutter can classify an override-redirect window matching a monitor's rectangle
as fullscreen even without `_NET_WM_STATE_FULLSCREEN`. GNOME then hides its top
bar. The GNOME Wayland selection (including explicit X11 override) sets
`avoid_monitor_sized_window`; `GtkWindowSurface.refit()` keeps the monitor
origin and reduces both dimensions by two logical pixels (minimum 1).
For a 2560 × 1440 monitor at 100% scaling this yields 2558 × 1438. Other backends
retain their existing sizing. Native properties and click-through are unchanged.
This correction restored the top bar on the second Fedora machine with an
active overlay. Fullscreen and scaling regression coverage remains limited;
this is not a claim that all compositor/window arrangements are validated.

## 8. Image acquisition and bounded resources

### 8.1 Avatars

The plugin sends URL metadata, not downloaded avatar bytes. The host requests
HTTP(S) avatar images asynchronously, with a 10-second request timeout and
512 KiB response cap. Only valid PNG images up to 256 × 256 are accepted;
GdkPixbuf decodes with maximum output dimension 128. Two workers handle at most
16 pending requests. The memory cache holds up to 128 entries (LRU ordering),
with 24-hour successful freshness and 30-second failure retry. Persistent cache
files use SHA-256 of the URL as filename (`<hex>.image`), contain original image
bytes, and are atomically replaced. Disk cleanup retains regular matching files
only, expires entries after 24 hours and evicts oldest entries to a 64 MiB
budget. Unrelated files are not managed and symbolic links are not accepted as
cache entries. A failure yields initials/placeholder, not a blocked UI.

### 8.2 Watched screen sharing (unreleased)

The opt-in plugin setting captures only an already-watched remote stream in the
current voice channel. `ChannelRTCStore` stream participants (type 0) must have
an RTC subscription ID and a matching live remote voice participant. A bounded
walk of the video element's React ancestors must expose the same logical stream
key and RTC ID; unmatched elements are skipped. This uses internal Discord and
React interfaces and must be revalidated after upstream changes. The first
eligible video is selected; no streams are automatically subscribed to.

Capture samples the selected rate (up to 30 FPS) using a cloned live video track
and `MediaStreamTrackProcessor` with a one-frame buffer. One capture cycle may
be in flight. Supported source formats and dimensions are validated against the
4K UHD budget. Frames wider than the configured thumbnail width are resized
with a reusable OffscreenCanvas and transmitted as raw RGBA, preserving aspect
ratio. Smaller frames retain their original format and dimensions and use a
reusable tightly packed buffer. No JPEG encoder or Base64 fallback is used.
Current membership, published selection, connection epoch and source identity
are checked around asynchronous reads and copies. Frame objects are
closed after use; cancellation releases the reader and stops only the cloned
track. A source or track replacement creates a fresh capture session. There is no
software video decoding or rendering fallback. Stream selection is included in
the full state snapshot, including reconnects; removal or replacement prunes
obsolete frames. The preview uses independent position, width and video opacity settings,
with the shared overlay scale and screen bounds. Matching anchors stack the
voice block above or below the stream according to `streamListPosition`.
The combined block follows the selected anchor and existing animated speaker
heights. With Only show speaking, an empty list reserves no space; the Mac
header collapses with its rows while a shared stream is visible. Toast visibility is preserved. Other anchors remain independent. If the shared stack
exceeds the monitor height, the voice block is clipped to the remaining space.
It retains source aspect ratio. The owner name starts with opaque text on a 40%-opaque
background and fades out over 15 seconds, independently of video opacity. A newly
visible or replaced stream restarts the fade. No audio, image
recording or new network connection is introduced.

The earlier JPEG prototype demonstrated frame extraction when
focused, unfocused, minimised and navigating channels. At one capture per second,
1184 × 776 input yielded 640 × 419 JPEGs around 32 KiB and approximately 4 ms
capture/encoding time. These are probe measurements, not sustained prototype
benchmarks. The I420 feasibility probe subsequently delivered 1,775 frames in
60 seconds to a GPU-rendered overlay over mTLS, with zero sink drops. Native
receiver/rendering CPU was 12.86% versus 280.70% for the earlier JPEG implementation
at a configured 30 FPS and 480 px width; the standalone prototype excludes some
production functionality. Local self-preview retention froze on focus loss and
is excluded.
Full-screen 1280 × 720 source metadata was observed. Production I420 playback
was accepted after short benchmarks and a 30-minute sustained run; see the
[performance validation report](performance-validation.md) for historical results
and qualifications. Subsequent format, resolution, transport, resizing and
rounded-corner changes were accepted in host use, without repeating the formal
benchmarks. Premium HD/60 FPS and longer background runs remain unverified. Host acceptance confirmed smoother 30 FPS target playback when
unfocused and gaming fullscreen, as well as recovery after restoring Discord. Discord may suspend received streams when
minimised; the overlay follows source availability without forcing playback. The prototype does not independently detect
a frozen but otherwise valid Discord media source.

## 9. Configuration, logging and diagnostics

### Local configuration

Local host options are independent of Vencord's saved presentation preferences.
`~/.config/vencoverlay/config.toml` (or `$XDG_CONFIG_HOME/vencoverlay/config.toml`)
is optional. Defaults:

```toml
port = 6889
monitor = 0
margin = 24
font = "Inter"
log_level = "INFO"
log_to_file = false
```

`port` is 1–65535 and must match the plugin; `monitor` and `margin` are nonnegative
integers (monitor is zero-based, margin in logical drawing pixels); `font` is a
nonempty string. Log level is DEBUG/INFO/WARNING/ERROR/CRITICAL and file logging
is boolean. Unknown keys, malformed TOML and invalid values fail explicitly.
Host options are read at process startup, so restart Discord via the managed
launcher after editing. The plugin's own appearance changes do not require a
restart. The config loader does not create a default file on startup.

| Linux path (default) | Purpose |
|---|---|
| `~/.config/vencoverlay/config.toml` | Local settings |
| `~/.cache/vencoverlay/avatars/` | Avatar cache |
| `~/.local/share/vencoverlay/source-based/` | Managed executable, launcher, Vencord checkout, provisioning helpers and TLS credentials |
| `~/.local/state/vencoverlay/vencoverlay.log` | Optional rotating log |

Absolute XDG config/cache/data/state overrides are honoured. Windows path
resolution separates roaming APPDATA configuration from LOCALAPPDATA cache,
data and state, but Windows rendering/installation is not implemented.
The application logger uses UTC timestamps with millisecond precision and a
console stream; optional file logs rotate at 5 MiB with three backups. The
log file is disabled by default and in demo mode. `--version` and `--demo` are
supported CLI options. The demo uses synthetic I420 frames through the same GPU playback path, a
temporary cache and no socket or avatar network access, cycling between
idle/active and both styles.

`VencOverlayDebug()` in Discord DevTools is present while the plugin is enabled.
It exposes effective preferences, configured port, renderer-observed epoch,
snapshot readiness and selected/published stream metadata, not image contents or an acknowledgement
from the host. For window diagnosis on GNOME/XWayland use `xwininfo -name VencOverlay`
and `xprop -name VencOverlay` if available. For deployment diagnosis use the
read-only installer preflight. Do not infer running status from archive version
alone; compare executable hashes if verifying an upgrade.

## 10. Installation, ownership and security boundaries

### Current development installer

The source-based installer manages a persistent upstream Vencord checkout under
`$XDG_DATA_HOME/vencoverlay/source-based/Vencord` (default `~/.local/share`).
Installation adds the plugin, installs frozen dependencies and verifies the
production compiler configuration before building. The official Vencord CLI
patches the selected Flatpak to load the checkout's distribution. Git and pnpm
run as the desktop user; only the upstream installer and required system
Flatpak override removal use sudo. The installer checks the patch reference
and runtime visibility rather than relying on the upstream command's exit code.
Before installation or update, the native probe checks GTK and constructs the
GStreamer raw-video/OpenGL pipeline in an unmapped window. The onefile build includes
Gst/GstVideo typelibs but uses system GStreamer libraries and plugins; a working
OpenGL driver and actual graphical acceptance are still required.

Repair reuses the existing distribution; external update validates and installs
the supplied executable and plugin source, fast-forwards the Vencord checkout
and rebuilds. Use the current package to avoid reinstalling an older version.
Vencord’s in-client updater continues to rebuild the installed plugin only. Removal restores standard Vencord before removing the managed checkout
and launcher. Existing foreign patches and launchers are refused. Manual updates
are the default and disable the in-client updater. Automatic updates require
explicit consent for a per-user Flatpak host-execution permission, which is
revoked on removal only if granted by VencOverlay. The standard runtime is
restored through the upstream installer. System Flatpak patching affects the
shared deployment and can reference user-owned files; it is intended for a
single-user desktop.

The old bundled-runtime installer is documented in the
[published v0.1.0.dev1 specification](https://github.com/caminashell/vencoverlay/blob/v0.1.0.dev1/docs/technical-specification.md).
It is not part of the current installation workflow.

### Trust and data handling

The transport requires TLS 1.3 with installation-specific mutual certificate
authentication. The server requires a client certificate signed by its local
CA; the plugin uses only its local CA and verifies the server IP identity.
There is no plaintext fallback. The published dev2 release uses plaintext TCP.

#### Credential lifecycle

The default root is `~/.local/share/vencoverlay/source-based/tls/` (honouring
absolute `XDG_DATA_HOME`). Both `server/` and `client/` contain `ca.pem`,
`cert.pem` and `key.pem`. OpenSSL generates a private local CA and distinct
P-256 endpoint keys. The server certificate has IP SAN `127.0.0.1` and server
authentication usage; the client certificate has client authentication usage.
The CA signing key is discarded after successful generation. All directories
are mode 0700 and credential files mode 0600. No system trust store is changed.

Installation, update, repair and managed startup validate credentials under the
existing shared lock. The complete set is rotated if invalid, missing or within
30 days of expiry (365-day validity). Valid credentials are retained. Unsafe
ownership, permissions, symlinks or unexpected entries prevent provisioning.
Replacement is staged, but not crash-atomic; a hard interruption can leave
abandoned private staging material. Both endpoints must be stopped before
provisioning. Uninstallation removes the managed root.

The Flatpak launcher exports `VENCOVERLAY_TLS_CLIENT` and mounts only the client
directory read-only, explicitly denying the server directory for that launch.
Live inspection confirmed direct access to client material in the main sandbox
and no direct credential access in the restricted Chromium sandbox. Automatic
updates grant host execution, so they can bypass these filesystem restrictions.
TLS does not isolate applications with the same user privileges or prevent
denial of service. Avatar URLs are not restricted to a specific CDN. Do not
expose or forward this port. Incoming schemas, frame/image limits and bounded
queues limit resource use. No remote VencOverlay telemetry/service is present
in this implementation. The normal Discord/Vencord services remain independent.
Installation downloads and builds upstream Vencord and invokes its installer.
Trust the source and artifact distribution channels; the release checksums
are not digital signatures.

## 11. Build and distribution specification

The plugin settings About area displays the plugin and running executable
versions. Plugin staging replaces a version marker in the copied source using
`pyproject.toml`; maintained source is unchanged. Vencord's own updater retains
the staged version. The executable version is obtained over the existing TLS
connection, cleared on disconnect and refreshed while the About area is open.
The connection indicator reports the negotiated TLS protocol, shows connecting
during a pending handshake and clears secure status on disconnect. A mismatch
is informational, not a compatibility decision.

`pyproject.toml` is the version and Python dependency authority; `uv.lock` locks
the development/build environment. `setup.sh` prepares Fedora prerequisites and
locked dev/build groups; `validate.sh` runs environment, version, syntax, Ruff,
Basedpyright strict and pytest checks, with optional coverage, frontend and native
graphical testing. Python development targets 3.13+; the installer itself needs
only host Python 3.11+. These are separate environments.

`build.sh` uses Nuitka onefile to produce a verified, dynamically linked Linux
executable at `dist/vencoverlay`. GTK3 drawing namespaces are pinned; an isolated
Nuitka 4.3.5 workaround avoids GTK4 typelib discovery and the compilation report
is checked. The build verifies CLI smoke checks before publication and records
`dist/vencoverlay-native.json`, including executable SHA-256, build host and libc
identification, and hashes of native source/build inputs checked before and after
compilation. Metadata is published last; interrupted pairs fail verification.
Native libraries still need to be compatible. Builds for other OS/architecture targets
are not established.

`scripts/frontend.sh` manages the development checkout of upstream `main` in
`build/vencord-dev/source`, copies the plugin and installs frozen dependencies.
TypeScript and Oxlint run against that checkout. `./build.sh --frontend` builds
locally without injecting Discord. `scripts/source-build.mjs` verifies upstream
production bundling, minification, external maps and linked legal notices. The
installer uses the same upstream build mechanism, enabling or disabling the
updater according to the installation preference.

### Local release package contract

`release.sh` assembles a native Fedora x86-64 installation archive containing
`dist/vencoverlay`, its metadata, installer scripts and helpers, plugin source,
project version metadata, installation README, GPL licence, project source ZIP,
release manifest and `SHA256SUMS`. Vencord and its npm dependencies are not
included. Schema 3 records the source-based integration, native build and
assembly environments, source Git revision, dirty flag and payload hashes.
Assembly validates the native ELF header, version and build input hashes.
Verification checks the member paths, permissions, inventories, checksums and
agreement between packaged plugin/installer files and corresponding project
source without executing the archive.

Native builds retain the raw Nuitka report locally and a native licence inventory.
`--audit-licences` binds candidate notices to the executable. `--collect-sources`
retrieves matching Fedora source RPMs and locked Python source distributions;
no Vencord or npm sources are collected. `--licences --sources` includes evidence,
supplementary notices and the verified companion source archive index. The
companion manifest binds sources and notices to the native evidence. Exact
component ownership, notices, corresponding source and LGPL replacement/relink
requirements still require review. Source RPM digest checks do not establish
signature trust. See [development](development.md#local-release-packaging) and
[licences](licences/third-party-source.md).

The tools produce local candidates only. A clean-source build, licence review
and extracted-package acceptance are required before publishing. Checksums do
not authenticate the publisher or establish target ABI compatibility.

## 12. Validation and known limitations

The source-based installer passed host static analysis and automated validation.
Fedora 43 VM testing confirmed normal startup/shutdown, voice overlay operation,
automatic updater discovery, external rebuilds in both update modes, repair
following Flatpak reinstallation and restoration of standard Vencord. A separate
proof of concept updated Vencord from `4dc10c5c` to `ff5810de` with the plugin
retained. The native-only candidate was built and its two release archives
verified on Fedora 43. The extracted package passed installation over an
existing deployment, removal, fresh installation and live overlay operation
with automatic updates in the Fedora VM. The clean tagged dev2 release was built, upgraded in the VM and published with
verified release checksums. Manual-mode builds remove the in-client updater;
manual-mode overlay operation after rebuilding was not separately recorded.

The dev3 secure-transport release passed host validation and a native build. Live
OpenSSL probes against the compiled executable negotiated TLS 1.3 with a valid
client certificate, rejected a missing certificate and rejected TLS 1.2.
Sandbox inspection confirmed direct credential isolation. Removing the client
certificate caused both endpoint certificates to be regenerated on launch.
Normal overlay operation was accepted qualitatively; no new controlled
performance benchmark was supplied.
Live update and repair preserved both endpoint certificates; uninstall removed
the credentials and restored standard Vencord. Reinstallation generated new
credentials. Dev3 passed 247 tests (95% application coverage) and all ten
packaged runtime acceptance checks in manual update mode. Renewal across actual
expiry remains covered by automated tests rather than elapsed-time live testing.
The tagged dev3 release was published after native evidence review and archive
verification.

The published bundled-runtime release's historical validation and acceptance
records are retained in the [v0.1.0.dev1 specification](https://github.com/caminashell/vencoverlay/blob/v0.1.0.dev1/docs/technical-specification.md)
and [engineering case study](case-study.md).

On 26 November 2026, modified PyGObject and Pycairo C extensions both emitted
observable diagnostic markers in the rebuilt onefile executable, and
`--check-runtime` passed. See the [rebuild procedure](development.md#rebuilding-with-modified-dependencies).
Individual Fedora RPM rebuilds have not been tested.

| Area | Remaining limitations |
|---|---|
| Window integration | Alternate scaling, monitor layouts and desktop sessions remain unverified. |
| Screen sharing | Host accepted regression behaviour and 30-minute playback; native RSS growth, variable 30 FPS delivery, controlled game impact and premium quality remain open (see [performance validation](performance-validation.md)). |
| Other targets | Native Discord, Vesktop, per-user Flatpak, other distributions and Windows remain unvalidated; Windows backend absent. |
| Recovery | Explicit repair is supported; no independent crash restart, automatic Flatpak repatch or installation crash journal. |
| Security and release | TLS 1.3 with mutual authentication; same-user access, host-execution permission, denial of service and interrupted credential rotation remain limitations. Release checksums are unsigned. Final build-specific notice/source review and tagged secure release acceptance remain required. |

The original A4 30-second samples of both Nuitka processes measured average CPU
1.53% idle, 13.70% with eight voice participants and 6.95% during fullscreen
voice use, with average PSS around 67 MiB. These are percentages of one logical
CPU, not controlled benchmarks; they exclude video capture, Discord and compositor
costs and do not establish long-term memory behaviour. These measurements predate TLS; they are historical context, not evidence of
secure-transport performance.

Maintain this specification alongside changes to the protocol, backend,
installer, settings and builds. Distinguish simulated tests, observed live
behaviour and planned capabilities; never describe an unimplemented or untested
feature as validated.
