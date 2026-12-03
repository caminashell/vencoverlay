# Screen-sharing performance validation

Recorded: 2 December 2026. Development branch: `feature/version-and-screen-sharing`.

## Outcome

The maintainer accepted the binary I420 capture, authenticated local transport and
GPU playback implementation for the current development milestone. Functional
acceptance and performance checks demonstrated usable playback on the tested
hardware, with substantially lower CPU consumption than the JPEG implementation.
Further optimisation is deferred; the results do not establish universal
performance, leak-free operation or a guaranteed 30 FPS delivery rate.

## Environment and method

- Fedora Workstation 43, x86-64, GNOME Wayland, Discord Flatpak with Vencord;
  native Nuitka onefile executable and production frontend.
- AMD Radeon RX 7800 XT desktop; the sustained process log reports 24 logical CPUs.
- A VM on the same host rendered browser video and streamed it through Discord.
  The host watched the remote stream; the VM shared GPU resources with the host.
- Source video: 1280 × 720 I420 for the native and sender diagnostics. Display
  width is independent of transported source resolution.
- Process CPU and RSS measured using `pidstat -u -r`; CPU percentages represent
  fractions of one logical CPU. Summed RSS may double-count shared pages.
- GPU utilisation, memory-controller activity and VRAM sampled through AMD DRM
  sysfs counters. These are device-wide, not per-process measurements.
- Short process runs used 12 five-second intervals; GPU runs used one-second
  samples over 60 or 120 seconds. Sustained playback used 180 ten-second samples.
- Temporary opt-in diagnostics aggregated 60-second sender and native receiver
  measurements without changing the wire protocol. The two endpoints were
  measured in separate intervals, not synchronised frame by frame.

The exact tested source commit and Discord/Vencord versions were not recorded
in the available benchmark evidence. Results describe the development candidate,
not a separately verified release artifact.

## Implementation and functional acceptance (F7.5)

The JPEG video path was replaced by direct I420 capture, binary transport over
existing mutually authenticated TLS, and GStreamer OpenGL playback using
`glsinkbin`/`gtkglsink`. PNG avatars remain supported. The offline demo uses
synthetic I420 frames. GStreamer 1.20 or newer is a system dependency; the native
build includes the required GI typelibs, not the system GStreamer shared libraries.

Automated validation and host functional acceptance were reported successful
following the production integration, JPEG removal, dependency and packaging
updates, and fullscreen widget positioning correction. Live checks covered:

- Voice participants and speaking indicators; stream enable/disable, switching,
  leaving/rejoining and playback recovery.
- Thumbnail size, position, aspect ratio, colour and opacity; owner-name fade
  after 15 seconds; voice/stream layout and speaker transitions.
- Fullscreen rendering, GNOME top bar visibility and click-through behaviour.
- Discord launch/shutdown integration and overlay lifecycle.

Temporary diagnostic tests were also reported successful. The benchmark
instrumentation was subsequently removed and normal validation passed.

## F7.6.1–F7.6.2: CPU, memory and scaling

Earlier JPEG baseline at 480 px / 30 FPS: native CPU 280.70%, Discord CPU
61.29%, combined CPU 341.99%, native RSS 106.80 MiB.

A standalone I420 feasibility probe achieved 29.58 FPS, zero sink drops,
12.86% native CPU, 192.25 MiB peak RSS, approximately 39 MiB/s TLS throughput,
0.26 ms sender copy and 7.04 ms IPC/TLS processing. The probe excluded some
production functionality and is not a production benchmark.

Production measurements:

| Display width / FPS | Native CPU | Discord CPU | Combined CPU | Native RSS (MiB) | Native minor faults/s |
|---|---:|---:|---:|---:|---:|
| 480 / 5 | 4.67% | 48.10% | 52.77% | 238.20 | 457.87 |
| 480 / 15 | 10.75% | 75.09% | 85.84% | 238.33 | 1268.10 |
| 480 / 30 | 19.22% | 116.60% | 135.82% | 238.37 | 2100.75 |
| 320 / 30 | 18.28% | 114.62% | 132.90% | 240.37 | 1043.37 |
| 640 / 30 | 19.25% | 115.97% | 135.22% | 241.90 | 2624.13 |
| Overlay video disabled, stream watched | 1.03% | 35.31% | 36.34% | 242.25 | 0.07 |

No native major faults were recorded. At 480 px / 30 FPS, native CPU fell
93.15% and combined CPU fell 60.29% relative to the JPEG baseline. Native RSS
increased by 131.57 MiB. Compared with disabled video, incremental combined
CPU was 99.48 percentage points, of which 81.29 points were Discord-side.
Frame rate had substantially more effect on CPU than display width in these
runs. The comparison is observational rather than a controlled CPU profile.

## F7.6.3: GPU utilisation

| Configuration | Mean GPU | Peak GPU | Mean memory busy | Mean VRAM (MiB) |
|---|---:|---:|---:|---:|
| Disabled (initial) | 11.78% | 47% | 1.63% | 2559.31 |
| 480 / 5 | 10.82% | 41% | 1.84% | 2524.02 |
| 480 / 15 | 13.32% | 43% | 2.32% | 2519.75 |
| 480 / 30 | 17.12% | 39% | 2.20% | 2532.03 |
| Disabled (repeat) | 10.21% | 38% | 1.96% | 2534.50 |

Relative to the mean of the two disabled runs (11.00%), average device GPU
utilisation increased approximately 2.33 points at 15 FPS and 6.13 points at
30 FPS. The 5 FPS result was within observed baseline variation. No sustained
saturation or material VRAM increase was demonstrated.

## F7.6.4: Frame delivery and component latency

Native playback, 480 px display width:

| Target FPS | Seconds | Received | Submitted | Rendered | Rendered FPS | MiB/s | Mean latency (ms) | Max latency (ms) | Sink drops |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 5 | 60.009 | 300 | 300 | 300 | 4.999 | 6.591 | 8.517 | 28.526 | 0 |
| 15 | 60.133 | 911 | 910 | 910 | 15.133 | 19.973 | 8.476 | 30.838 | 0 |
| 30 | 60.196 | 1756 | 1747 | 1748 | 29.038 | 38.458 | 9.286 | 44.120 | 0 |

All valid intervals met the proposed 95% frame-rate threshold. Apparent
received-to-rendered count gaps were 0%, 0.11% and 0.46%. These are not exact
loss counts: frames can cross measurement boundaries, and bounded playback can
coalesce frames. Latency is native receipt-to-submit, not display latency.
An I420 frame at this source resolution is 1,382,400 bytes (1.318 MiB).

Sender capture and delivery, separate 60-second runs:

| Target / run | Attempts | Busy skips | Denied | Sent | Sent FPS | MiB/s |
|---|---:|---:|---:|---:|---:|---:|
| 5 | 300 | 1 | 0 | 299 | 4.983 | 6.570 |
| 15 | 909 | 4 | 0 | 905 | 15.083 | 19.885 |
| 30 initial | 1817 | 159 | 0 | 1658 | 27.633 | 36.431 |
| 30 repeat | 1801 | 71 | 1 | 1729 | 28.816 | 37.990 |
| 30 final | 1810 | 50 | 1 | 1759 | 29.317 | 38.650 |

Sender latency, mean / maximum in milliseconds:

| Target / run | Readiness | Frame read | I420 copy | IPC round trip | TLS submission | TLS completion |
|---|---:|---:|---:|---:|---:|---:|
| 5 | 0.631 / 41.5 | 0.198 / 26.2 | 0.245 / 1.0 | 6.800 / 32.2 | 1.603 / 6.080 | 2.056 / 6.848 |
| 15 | 0.563 / 28.2 | 0.541 / 64.1 | 0.273 / 0.9 | 6.967 / 35.1 | 1.570 / 4.353 | 2.010 / 8.298 |
| 30 initial | 0.483 / 48.4 | 7.340 / 173.8 | 0.303 / 2.3 | 7.459 / 52.3 | 1.639 / 5.080 | 2.090 / 6.645 |
| 30 repeat | 0.458 / 10.1 | 4.092 / 92.6 | 0.294 / 1.5 | 7.476 / 47.0 | 1.663 / 7.407 | 2.114 / 7.913 |
| 30 final | 0.440 / 24.9 | 4.892 / 70.0 | 0.310 / 2.9 | 7.394 / 31.3 | 1.657 / 4.611 | 2.100 / 5.018 |

All runs had valid capture and connection intervals, unchanged configured FPS,
zero rejected frames, zero TLS errors and zero pending writes at completion.
Every TLS write signalled backpressure (299, 905, 1659, 1729 and 1759 writes,
respectively). A frame can exceed a writable high-water mark; stable completion
latency and empty end-of-run pending counts do not indicate sustained congestion.
The initial 30 FPS run had one extra transport write at the measurement boundary.
IPC and TLS timings overlap and must not be summed as independent delays.

The three 30 FPS sender runs averaged 28.589 FPS (95.30% of target), with one
run below 95%. Busy skips ranged from 2.76% to 8.75%. Frame acquisition was
variable at 30 FPS, while copy and transport timings remained stable. The repeat
run included a Discord Gateway reconnect without invalidating local capture or
transport continuity. Source availability, scheduling and shared host/VM load
were not isolated. No capture concurrency or scheduling changes were justified
by this evidence alone.

## F7.6.5: Sustained playback

On 2 December 2026, 30 minutes of playback at 480 px / 30 FPS were monitored
from 16:02:24 to 16:32:24 UTC. EVE Online was closed. Both temporary diagnostic
implementations remained installed. Raw process and GPU logs supplied by the
maintainer contain 180 samples each. The process log covers the same nine PIDs
throughout (two native and seven Discord processes).

| Metric | Minimum | Mean | Maximum |
|---|---:|---:|---:|
| Native CPU | 13.10% | 22.87% | 40.70% |
| Discord CPU | 76.30% | 101.78% | 126.40% |
| Native RSS (MiB) | 251.12 | 283.08 | 307.76 |
| Discord RSS (MiB) | 1469.05 | 1560.98 | 1724.89 |
| GPU busy | 5% | 14.75% | 68% |
| GPU memory busy | 0% | 2.62% | 36% |
| VRAM (MiB) | 1692.45 | 1729.92 | 1930.92 |

Combined mean CPU was 124.65% (124.64% from rounded `pidstat` summary values).
Native minor faults averaged 1212.33/s; no native major faults occurred.
Only one GPU sample exceeded 60% utilisation.

Five-minute sample-group averages:

| Elapsed minutes | Native RSS (MiB) | Discord RSS (MiB) | Native CPU | Discord CPU | VRAM (MiB) |
|---|---:|---:|---:|---:|---:|
| 0–5 | 260.69 | 1652.98 | 24.13% | 115.48% | 1743.64 |
| 5–10 | 271.37 | 1516.63 | 21.97% | 104.89% | 1719.06 |
| 10–15 | 279.80 | 1530.14 | 19.36% | 100.41% | 1716.08 |
| 15–20 | 287.05 | 1550.93 | 22.14% | 95.27% | 1747.94 |
| 20–25 | 296.00 | 1558.36 | 25.56% | 95.27% | 1721.11 |
| 25–30 | 303.55 | 1556.81 | 24.05% | 99.33% | 1731.68 |

Native RSS rose from 251.12 to 305.98 MiB (+54.85 MiB, approximately 21.84%,
using unrounded values). The launcher remained at 11.875 MiB; growth occurred
in the native child. RSS did not plateau. Discord RSS fell from 1631.81 to
1602.96 MiB overall. CPU and device VRAM did not show persistent growth.
Native memory growth is a deferred investigation, not proof of a leak or
confirmation of bounded memory. Allocator retention, fragmentation, native
buffer ownership and instrumentation effects remain unisolated.

Two new native diagnostic records were available; the third supplied record
was identical to the earlier 30 FPS F7.6.4 measurement and is not counted as
an independent sustained-test checkpoint. Exact checkpoint times were absent.

| Record | Seconds | Received | Submitted | Rendered | Rendered FPS | MiB/s | Mean / max latency (ms) | Sink drops |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| New 1 | 60.050 | 1754 | 1743 | 1743 | 29.026 | 38.508 | 8.498 / 31.462 | 0 |
| New 2 | 60.077 | 1759 | 1723 | 1724 | 28.697 | 38.600 | 8.591 / 33.633 | 0 |

Both intervals exceeded 95% of configured FPS. The apparent count gap in the
second was 1.99%, above the proposed 1% native gap target, without reported
sink drops or observed freezes. No progressive latency increase was demonstrated.

The maintainer confirmed all seven live checks: no crashes or unexpected
restarts; no visible playback freezes; no progressive playback delay; no
unexpected stream disconnections; responsive voice participants and speaking
indicators; correct thumbnail positioning; and functional playback at completion.

## Acceptance and deferred work

| Milestone | Disposition |
|---|---|
| F7.5 implementation and functional regression | Accepted |
| F7.6.1 CPU and memory measurements | Completed |
| F7.6.2 Frame-rate and size scaling | Completed |
| F7.6.3 GPU utilisation | Completed |
| F7.6.4 Throughput and component latency | Accepted with qualifications |
| F7.6.5 Sustained playback | Functional pass; memory growth accepted as deferred investigation |
| F7.6.6 Controlled fullscreen EVE performance impact | Deferred, not measured |
| F7.6.7 Final performance assessment | Recorded here; maintainer accepted current functionality |

On 2 December 2026 the maintainer decided the evidence was sufficient to
commit the current functional implementation and defer further optimisation.
This does not convert incomplete or failed quantitative criteria into passes.
Fullscreen compatibility was tested functionally; controlled game frame-time
impact was not measured. True end-to-end display latency, longer-term memory
stability, premium HD/60 FPS and other hardware/platform combinations remain
unverified. Future work should be driven by observed user impact or reproducible
regressions, rather than speculative optimisation.

## Subsequent functional acceptance

After these measurements, external BGRX streams exposed resolution limits and
connection instability. The development implementation now accepts supported
raw formats up to a 4K UHD resolution budget, accounts for pending control and
video bytes separately, resizes wider frames to the configured thumbnail width
before transmission, and restores rounded thumbnail corners with a GPU mask.
The maintainer reported successful playback after the changes. No new formal
performance measurements were requested; the figures above describe the earlier
full-resolution I420 implementation, not the resized RGBA path. Canvas hardware
acceleration and final release-artifact performance have not been established.

Temporary benchmark instrumentation has been removed. This report is a
historical record, not an ongoing runtime diagnostic requirement.
