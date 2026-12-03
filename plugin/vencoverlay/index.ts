/*
 * Vencord, a Discord client mod
 * Copyright (c) 2026 akiloyutu (Akii-G) and VencOverlay contributors
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

import { Link } from "@components/Link";
import { Logger } from "@utils/Logger";
import definePlugin, { PluginNative, ReporterTestable } from "@utils/types";
import { ChannelRTCStore, ChannelStore, GuildMemberStore, GuildStore, React, SelectedChannelStore, UserStore, VoiceStateStore } from "@webpack/common";

import { ControlMessage, StateMessage, StreamState } from "./protocol";
import { createSettings, filterDisplayName, readSettings } from "./settings";
import { discoverStream, sameStream, StreamCapture, streamState } from "./stream";
import { VoiceTracker } from "./voice";

const Native = VencordNative.pluginHelpers.VencOverlay as PluginNative<typeof import("./native")>;
const logger = new Logger("VencOverlay");
const PLUGIN_VERSION = "__VENCOVERLAY_VERSION__";

const settings = createSettings({
    appearance: pushState,
    streamFrameRate: restartStreamLoop,
    port: changePort,
});

const voice = new VoiceTracker((id, guildId) => ({
    name: filterDisplayName(displayName(id, guildId), settings.store.nameRemovalPattern, settings.store.nameRemovalRegex),
    avatar: avatarUrl(id, guildId),
}));
let voiceGuildId: string | null = null;
let publishedSession: number | null = null;
let publishedRevision: number | null = null;
let publishedStream: StreamState | undefined;
let pushTimer: ReturnType<typeof setTimeout> | null = null;
let heartbeat: ReturnType<typeof setInterval> | null = null;
let running = false;
let lifecycle = 0;
let connectionEpoch: number | null = null;
let stateDirty = true;
let lastStateSent = 0;
let syncing = false;
let ipcFailureReported = false;
let streamLoop: ReturnType<typeof setInterval> | null = null;
const streamCapture = new StreamCapture();

function readOptional<T>(read: () => T): T | undefined {
    try {
        return read();
    } catch {
        return undefined;
    }
}

function displayName(userId: string | undefined, guildId: string | null | undefined): string {
    if (!userId) return "Unknown";
    const nick = guildId ? readOptional(() => GuildMemberStore?.getNick(guildId, userId)) : null;
    const user = readOptional(() => UserStore?.getUser(userId));
    const globalName = user && "globalName" in user && typeof user.globalName === "string" ? user.globalName : null;
    return nick || globalName || user?.username || "Unknown";
}

function avatarUrl(userId: string, guildId: string | null | undefined): string | null {
    const source = readOptional(() => UserStore?.getUser(userId)?.getAvatarURL(guildId ?? undefined, 128, false, "png"));
    if (!source) return null;
    const url = readOptional(() => new URL(source));
    if (!url || url.protocol !== "https:") return source;
    if (url.hostname !== "cdn.discordapp.com" && url.hostname !== "media.discordapp.net") return source;

    // Discord can ignore getAvatarURL's requested format and size. Use the
    // documented CDN representation explicitly, preserving guild avatar hashes.
    const avatar = /^\/(?:avatars\/\d+|guilds\/\d+\/users\/\d+\/avatars)\/[\w-]+\.(?:png|webp|jpe?g|gif|avif)$/i;
    const defaultAvatar = /^\/embed\/avatars\/\d+\.png$/;
    if (avatar.test(url.pathname)) {
        return `https://cdn.discordapp.com${url.pathname.replace(/\.[^.]+$/, ".png")}?size=128`;
    }
    if (defaultAvatar.test(url.pathname)) return `https://cdn.discordapp.com${url.pathname}`;
    return source;
}

function refreshVoice() {
    if (!running) return;
    const previous = voice.revision;
    try {
        const channelId = SelectedChannelStore?.getVoiceChannelId();
        const channel = channelId ? readOptional(() => ChannelStore?.getChannel(channelId)) : null;
        voiceGuildId = channel?.guild_id ?? null;
        const guildId = voiceGuildId;
        const guild = guildId ? readOptional(() => GuildStore?.getGuild(guildId)) : null;
        const me = UserStore?.getCurrentUser()?.id ?? null;
        const states: unknown = channelId ? VoiceStateStore?.getVoiceStatesForChannel(channelId) : null;
        const name = channel?.name || (readOptional(() => channel?.isDM?.()) ? displayName(channel?.recipients?.[0], null) : "Call");
        const toasts = voice.observe(channelId ? {
            id: channelId, name, guild: guild?.name ?? null, icon: readOptional(() => (guild as any)?.getIconURL?.(64, false)) ?? null,
        } : null, states, me, voiceGuildId);
        if (readSettings(settings.store).toasts) {
            for (const toast of toasts) sendControl(toast);
        }
    } catch {
        // Store discovery and channel changes can be temporarily incomplete.
        voiceGuildId = null;
        voice.observe(null, null, null, null);
    }
    if (voice.revision !== previous) {
        stateDirty = true;
    }
}

function buildState(): StateMessage {
    refreshVoice();
    const { preferences, showSelf } = readSettings(settings.store);
    const snapshot = voice.snapshot(preferences, voiceGuildId, showSelf);
    const stream = streamState(selectedStream());
    return stream ? { ...snapshot, stream } : snapshot;
}

function reportIpcFailure(error: unknown) {
    if (ipcFailureReported) return;
    ipcFailureReported = true;
    logger.error("Overlay IPC failed", error);
}

function changePort(port: number) {
    if (!running) return;
    connectionEpoch = null;
    publishedSession = null;
    stateDirty = true;
    // Invalidate an outstanding status/snapshot request for the old port.
    lifecycle++;
    Native.setPort(port).catch(reportIpcFailure);
}

async function synchroniseState() {
    if (!running || syncing) return;
    syncing = true;
    const generation = lifecycle;
    try {
        const epoch = await Native.connectionStatus();
        if (!running || generation !== lifecycle) return;
        if (epoch === null) {
            connectionEpoch = null;
            publishedSession = null;
            return;
        }
        if (epoch !== connectionEpoch || stateDirty || Date.now() - lastStateSent >= 2000) {
            // Do not publish incremental events to a connection still receiving its initial state.
            if (epoch !== connectionEpoch) {
                publishedSession = null;
            }
            const message = buildState();
            const { session, revision } = voice;
            stateDirty = false;
            const sent = await Native.send(message, epoch);
            if (!running || generation !== lifecycle) return;
            connectionEpoch = sent ? epoch : null;
            publishedSession = sent && session === voice.session ? session : null;
            publishedRevision = sent && revision === voice.revision ? revision : null;
            publishedStream = sent ? message.stream : undefined;
            if (sent) lastStateSent = Date.now();
            if (!sent || revision !== voice.revision) stateDirty = true;
        }
        ipcFailureReported = false;
    } catch (error) {
        if (running && generation === lifecycle) {
            connectionEpoch = null;
            publishedSession = null;
            stateDirty = true;
            reportIpcFailure(error);
        }
    } finally {
        syncing = false;
    }
}

function pushState() {
    if (!running) return;
    stateDirty = true;
    if (pushTimer) return;
    pushTimer = setTimeout(() => {
        pushTimer = null;
        void synchroniseState();
    }, 30);
}

function sendControl(message: ControlMessage) {
    const epoch = connectionEpoch;
    if (!running || epoch === null || publishedSession !== voice.session) return;
    const generation = lifecycle;
    Native.send(message, epoch).then(sent => {
        if (!sent && running && generation === lifecycle && connectionEpoch === epoch) {
            connectionEpoch = null;
            publishedSession = null;
            stateDirty = true;
        }
    }).catch(error => {
        if (running && generation === lifecycle && connectionEpoch === epoch) {
            connectionEpoch = null;
            publishedSession = null;
            stateDirty = true;
            reportIpcFailure(error);
        }
    });
}

function debugVideos() {
    const { channelId } = voice;
    const effective = readSettings(settings.store);
    const connection = {
        port: effective.port,
        epoch: connectionEpoch,
        snapshotReady: connectionEpoch !== null && !stateDirty && !syncing && publishedSession === voice.session
            && publishedRevision === voice.revision,
    };
    const stream = {
        selected: streamState(selectedStream()) ?? null,
        published: connectionEpoch === null ? null : publishedStream ?? null,
    };
    const report = { channelId, stream, connection, settings: effective };
    console.log("[VencOverlay]", report);
    return report;
}

function selectedStream() {
    const { channelId } = voice;
    if (channelId === null || !readSettings(settings.store).showStreams) return null;
    const self = readOptional(() => UserStore?.getCurrentUser()?.id);
    if (!self || readOptional(() => SelectedChannelStore?.getVoiceChannelId()) !== channelId) return null;
    return discoverStream(readOptional(() => ChannelRTCStore?.getParticipants(channelId)),
        Array.from(document.querySelectorAll("video")), channelId, self, id => voice.isSharing(id));
}

async function captureStream() {
    const epoch = connectionEpoch;
    const generation = lifecycle;
    const { channelId, session, revision } = voice;
    const current = () => running && epoch !== null && generation === lifecycle && connectionEpoch === epoch
        && channelId !== null && voice.session === session && voice.revision === revision
        && publishedSession === session && publishedRevision === revision
        && readOptional(() => SelectedChannelStore?.getVoiceChannelId()) === channelId;
    if (epoch === null || !current()) {
        streamCapture.clear();
        return;
    }
    try {
        const selection = selectedStream();
        const stream = streamState(selection);
        if (!sameStream(stream, publishedStream)) {
            streamCapture.clear();
            if (!syncing) pushState();
            return;
        }
        if (!selection || !stream) {
            streamCapture.clear();
            return;
        }
        await streamCapture.capture({
            selection,
            width: readSettings(settings.store).preferences.streamWidth,
            current: () => current() && sameStream(stream, publishedStream),
            select: selectedStream,
            canSend: () => Native.canSendVideoFrame(epoch),
            send: (bytes, w, h, format) => Native.sendVideoFrame(stream.id, bytes, w, h, epoch, format),
        });
    } catch (error) {
        reportIpcFailure(error);
    }
}

function restartStreamLoop(fps = readSettings(settings.store).streamFps) {
    if (!running) return;
    if (streamLoop) clearInterval(streamLoop);
    streamLoop = setInterval(captureStream, 1000 / fps);
}

const disconnectedStatus = { connected: false, connecting: false, protocol: null, version: null };

function VersionAbout() {
    const [status, setStatus] = React.useState<Awaited<ReturnType<typeof Native.versionStatus>>>(disconnectedStatus);
    React.useEffect(() => {
        let mounted = true;
        let pending = false;
        async function refresh() {
            if (pending) return;
            pending = true;
            try {
                const next = await Native.versionStatus();
                if (mounted) setStatus(next);
            } catch {
                if (mounted) setStatus(disconnectedStatus);
            } finally {
                pending = false;
            }
        }
        void refresh();
        const timer = setInterval(refresh, 1000);
        return () => {
            mounted = false;
            clearInterval(timer);
        };
    }, []);
    const executable = !status.connected ? "Not connected" : status.version ?? "Version unavailable";
    const mismatch = status.version !== null && status.version !== PLUGIN_VERSION;
    const secure = status.connected && status.protocol === "TLSv1.3";
    const connection = secure ? "Secure · TLS 1.3" : status.connected ? "Connected" : status.connecting ? "Connecting" : "Not connected";
    const color = secure ? "var(--text-positive, #43b581)" : status.connecting ? "var(--text-warning, #faa61a)" : status.connected ? "var(--text-normal)" : "var(--text-danger, #ed4245)";
    const lock = React.createElement("svg", {
        width: 12, height: 12, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor",
        strokeWidth: 2, strokeLinecap: "round", strokeLinejoin: "round", "aria-hidden": true,
    },
    React.createElement("rect", { x: 5, y: 11, width: 14, height: 10, rx: 2 }),
    React.createElement("path", { d: secure ? "M8 11V7a4 4 0 0 1 8 0v4" : "M8 11V7a4 4 0 0 1 8 0" }));
    const row = (label: string, value: string | ReturnType<typeof React.createElement>) => React.createElement("div", {
        style: { display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12 },
    }, React.createElement("span", null, label), React.createElement("span", { style: { textAlign: "right" } }, value));
    return React.createElement("div", { style: { display: "flex", flexDirection: "column", gap: 6, marginTop: 8 } },
        row("Plugin version", PLUGIN_VERSION),
        row("Application version", `${executable}${mismatch ? " (version mismatch)" : ""}`),
        row("Connection", React.createElement("span", { style: { display: "inline-flex", alignItems: "center", gap: 4, color } },
            status.connecting || (status.connected && !secure) ? null : lock, connection)),
        React.createElement(Link, { href: "https://github.com/caminashell/vencoverlay" }, "VencOverlay source and support")
    );
}

export default definePlugin({
    name: "VencOverlay",
    description: "Shows Discord voice calls and watched screen shares over games. Requires the VencOverlay application.",
    tags: ["Voice", "Utility"],
    authors: [
        { name: "caminashell", id: 0n },
        { name: "akiloyutu", id: 0n },
    ],
    settingsAboutComponent: VersionAbout,
    reporterTestable: ReporterTestable.None,
    settings,

    flux: {
        VOICE_STATE_UPDATES() {
            refreshVoice();
            pushState();
        },
        VOICE_CHANNEL_SELECT() {
            refreshVoice();
            pushState();
        },
        RTC_CONNECTION_STATE() {
            refreshVoice();
            pushState();
        },
        SPEAKING({ userId, speakingFlags, channelId }: { userId: string; speakingFlags: number; channelId?: string; }) {
            if (!running || typeof userId !== "string" || !Number.isFinite(speakingFlags)) return;
            // A channel transition may precede its corresponding Flux event.
            try {
                if ((SelectedChannelStore?.getVoiceChannelId() ?? null) !== voice.channelId || !voice.hasMember(userId)) refreshVoice();
            } catch {
                refreshVoice();
            }
            const message = voice.updateSpeaking(userId, speakingFlags !== 0, channelId);
            if (!message) return;
            if (publishedSession !== voice.session || publishedRevision !== voice.revision || syncing || connectionEpoch === null) pushState();
            else sendControl(message);
        },
        USER_UPDATE() {
            pushState();
        },
        GUILD_MEMBER_UPDATE() {
            pushState();
        },
    },

    start() {
        (window as any).VencOverlayDebug = debugVideos;
        running = true;
        lifecycle++;
        connectionEpoch = null;
        publishedSession = null;
        voice.reset();
        publishedRevision = null;
        publishedStream = undefined;
        streamCapture.clear();
        voiceGuildId = null;
        stateDirty = true;
        Native.start(readSettings(settings.store).port).catch(reportIpcFailure);
        refreshVoice();
        pushState();
        // Detect new connections promptly; retain the two-second state heartbeat.
        heartbeat = setInterval(synchroniseState, 250);
        restartStreamLoop();
    },

    stop() {
        running = false;
        lifecycle++;
        connectionEpoch = null;
        publishedSession = null;
        delete (window as any).VencOverlayDebug;
        if (heartbeat) clearInterval(heartbeat);
        if (streamLoop) clearInterval(streamLoop);
        streamLoop = null;
        if (pushTimer) clearTimeout(pushTimer);
        heartbeat = pushTimer = null;
        voice.reset();
        publishedRevision = null;
        publishedStream = undefined;
        streamCapture.clear();
        voiceGuildId = null;
        Native.disconnect().catch(reportIpcFailure);
    },
});
