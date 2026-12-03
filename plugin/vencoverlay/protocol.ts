/*
 * Vencord, a Discord client mod
 * Copyright (c) 2026 akiloyutu (Akii-G) and VencOverlay contributors
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

// Keep these limits aligned with src/vencoverlay/protocol.py.
export const MAX_MESSAGE_BYTES = 8 * 1024 * 1024;
export const MAX_VIDEO_DIMENSION = 3840;
export const MAX_VIDEO_BYTES = 3840 * 2160 * 3 / 2; // I420-equivalent resolution limit
export const MAX_VIDEO_ID_BYTES = 256;
export const DEFAULT_PORT = 6889;

const POSITIONS = ["top-left", "top-right", "bottom-left", "bottom-right", "middle-left", "middle-right"] as const;
const STREAM_LIST_POSITIONS = ["above", "below"] as const;
const STYLES = ["discord", "mac"] as const;
const NAME_MODES = ["always", "speaking", "never"] as const;
const AVATAR_SIZES = ["large", "small"] as const;
const TOAST_KINDS = ["join", "leave"] as const;
export const FRAME_RATES = [5, 10, 15, 20, 24, 30] as const;
export const PREFERENCE_LIMITS = {
    scale: [0.6, 1.8],
    opacity: [0.3, 1],
    streamWidth: [240, 640],
    streamOpacity: [0.3, 1],
} as const;

export interface Preferences {
    position: typeof POSITIONS[number];
    scale: number;
    opacity: number;
    accent: string;
    style: typeof STYLES[number];
    showNames: typeof NAME_MODES[number];
    avatarSize: typeof AVATAR_SIZES[number];
    onlySpeaking: boolean;
    streamPosition: typeof POSITIONS[number];
    streamWidth: number;
    streamOpacity: number;
    streamListPosition: typeof STREAM_LIST_POSITIONS[number];
}

// Shared by the settings UI and the wire-format normaliser.
export const DEFAULT_PREFERENCES = {
    position: "top-left",
    scale: 1,
    opacity: 0.85,
    accent: "#23a55a",
    style: "discord",
    showNames: "always",
    avatarSize: "large",
    onlySpeaking: false,
    streamPosition: "top-right",
    streamWidth: 320,
    streamOpacity: 1,
    streamListPosition: "below",
} as const satisfies Preferences;

export interface Channel {
    id: string;
    name: string;
    guild: string | null;
    icon: string | null;
}

export interface Participant {
    id: string;
    name: string;
    avatar: string | null;
    me: boolean;
    speaking: boolean;
    mute: boolean;
    deaf: boolean;
    serverMuted: boolean;
    live: boolean;
}

export interface StreamState {
    id: string;
    owner: string;
}

export interface StateMessage {
    t: "state";
    channel: Channel | null;
    users: Participant[];
    config: Preferences;
    stream?: StreamState;
}

export interface SpeakingMessage {
    t: "speaking";
    id: string;
    on: boolean;
}

export interface ToastMessage {
    t: "toast";
    kind: typeof TOAST_KINDS[number];
    text: string;
    avatar: string | null;
}

export type ControlMessage = StateMessage | SpeakingMessage | ToastMessage;

type Fields = Record<string, unknown>;

function isRecord(value: unknown): value is Fields {
    return typeof value === "object" && value !== null && !Array.isArray(value);
}

function hasFields(value: Fields, fields: readonly string[]): boolean {
    return Object.keys(value).length === fields.length && fields.every(field => Object.hasOwn(value, field));
}

function isChoice<T extends string | number>(value: unknown, choices: readonly T[]): value is T {
    return choices.some(choice => choice === value);
}

function isNumber(value: unknown, low: number, high: number): value is number {
    return typeof value === "number" && Number.isFinite(value) && value >= low && value <= high;
}

function isInteger(value: unknown, low: number, high: number): value is number {
    return isNumber(value, low, high) && Number.isInteger(value);
}

function isNullableString(value: unknown): value is string | null {
    return value === null || typeof value === "string";
}

function isAccent(value: unknown): value is string {
    if (typeof value !== "string") return false;
    const hex = value.startsWith("#") ? value.slice(1) : value;
    return hex.length === 6 && !/[^0-9a-fA-F]/.test(hex);
}

export function normaliseBoolean(value: unknown, fallback: boolean): boolean {
    return typeof value === "boolean" ? value : fallback;
}

export function isPort(value: unknown): value is number {
    return isInteger(value, 1, 65535);
}

export function normalisePort(value: unknown): number {
    // The number input may supply a string when edited in the settings UI.
    const port = typeof value === "string" && /^[0-9]+$/.test(value) ? Number(value) : value;
    return isPort(port) ? port : DEFAULT_PORT;
}

export const DEFAULT_STREAM_FRAME_RATE = 30;

export function normaliseFrameRate(value: unknown): number {
    return isChoice(value, FRAME_RATES) ? value : DEFAULT_STREAM_FRAME_RATE;
}

export function normalisePreferences(value: unknown): Preferences {
    const s = isRecord(value) ? value : {};
    return {
        position: isChoice(s.position, POSITIONS) ? s.position : DEFAULT_PREFERENCES.position,
        scale: isNumber(s.scale, ...PREFERENCE_LIMITS.scale) ? s.scale : DEFAULT_PREFERENCES.scale,
        opacity: isNumber(s.opacity, ...PREFERENCE_LIMITS.opacity) ? s.opacity : DEFAULT_PREFERENCES.opacity,
        accent: isAccent(s.accent) ? s.accent : DEFAULT_PREFERENCES.accent,
        style: isChoice(s.style, STYLES) ? s.style : DEFAULT_PREFERENCES.style,
        showNames: isChoice(s.showNames, NAME_MODES) ? s.showNames : DEFAULT_PREFERENCES.showNames,
        avatarSize: isChoice(s.avatarSize, AVATAR_SIZES) ? s.avatarSize : DEFAULT_PREFERENCES.avatarSize,
        onlySpeaking: normaliseBoolean(s.onlySpeaking, DEFAULT_PREFERENCES.onlySpeaking),
        streamPosition: isChoice(s.streamPosition, POSITIONS) ? s.streamPosition : DEFAULT_PREFERENCES.streamPosition,
        streamWidth: isInteger(s.streamWidth, ...PREFERENCE_LIMITS.streamWidth) ? s.streamWidth : DEFAULT_PREFERENCES.streamWidth,
        streamOpacity: isNumber(s.streamOpacity, ...PREFERENCE_LIMITS.streamOpacity) ? s.streamOpacity : DEFAULT_PREFERENCES.streamOpacity,
        streamListPosition: isChoice(s.streamListPosition, STREAM_LIST_POSITIONS) ? s.streamListPosition : DEFAULT_PREFERENCES.streamListPosition,
    };
}

function isPreferences(value: unknown): value is Preferences {
    return isRecord(value)
        && hasFields(value, ["position", "scale", "opacity", "accent", "style", "showNames", "avatarSize", "onlySpeaking", "streamPosition", "streamWidth", "streamOpacity", "streamListPosition"])
        && isChoice(value.position, POSITIONS)
        && isNumber(value.scale, ...PREFERENCE_LIMITS.scale)
        && isNumber(value.opacity, ...PREFERENCE_LIMITS.opacity)
        && isAccent(value.accent)
        && isChoice(value.style, STYLES)
        && isChoice(value.showNames, NAME_MODES)
        && isChoice(value.avatarSize, AVATAR_SIZES)
        && typeof value.onlySpeaking === "boolean"
        && isChoice(value.streamPosition, POSITIONS)
        && isInteger(value.streamWidth, ...PREFERENCE_LIMITS.streamWidth)
        && isNumber(value.streamOpacity, ...PREFERENCE_LIMITS.streamOpacity)
        && isChoice(value.streamListPosition, STREAM_LIST_POSITIONS);
}

function isChannel(value: unknown): value is Channel {
    return isRecord(value)
        && hasFields(value, ["id", "name", "guild", "icon"])
        && typeof value.id === "string"
        && typeof value.name === "string"
        && isNullableString(value.guild)
        && isNullableString(value.icon);
}

function isParticipant(value: unknown): value is Participant {
    return isRecord(value)
        && hasFields(value, ["id", "name", "avatar", "me", "speaking", "mute", "deaf", "serverMuted", "live"])
        && typeof value.id === "string"
        && typeof value.name === "string"
        && isNullableString(value.avatar)
        && [value.me, value.speaking, value.mute, value.deaf, value.serverMuted, value.live].every(flag => typeof flag === "boolean");
}

function isParticipants(value: unknown): value is Participant[] {
    if (!Array.isArray(value)) return false;
    const ids = new Set<string>();
    for (const user of value) {
        if (!isParticipant(user) || ids.has(user.id)) return false;
        ids.add(user.id);
    }
    return true;
}

function isStreamState(value: unknown): value is StreamState {
    return isRecord(value) && hasFields(value, ["id", "owner"])
        && typeof value.id === "string" && value.id.startsWith("stream:") && value.id.length > 7
        && typeof value.owner === "string" && value.owner.length > 0;
}

export function isControlMessage(value: unknown): value is ControlMessage {
    if (!isRecord(value)) return false;
    switch (value.t) {
        case "state":
            return hasFields(value, Object.hasOwn(value, "stream")
                ? ["t", "channel", "users", "config", "stream"]
                : ["t", "channel", "users", "config"])
                && (value.channel === null || isChannel(value.channel))
                && isParticipants(value.users)
                && isPreferences(value.config)
                && (!Object.hasOwn(value, "stream") || isStreamState(value.stream));
        case "speaking":
            return hasFields(value, ["t", "id", "on"])
                && typeof value.id === "string" && typeof value.on === "boolean";
        case "toast":
            return hasFields(value, ["t", "kind", "text", "avatar"])
                && isChoice(value.kind, TOAST_KINDS)
                && typeof value.text === "string" && isNullableString(value.avatar);
        default:
            return false;
    }
}

function serialise(message: ControlMessage): string | null {
    const line = JSON.stringify(message);
    // The Python limit excludes the newline separator and counts UTF-8 bytes.
    if (line.length > MAX_MESSAGE_BYTES || new TextEncoder().encode(line).length > MAX_MESSAGE_BYTES) return null;
    return line;
}

export function serialiseControl(value: unknown): string | null {
    return isControlMessage(value) ? serialise(value) : null;
}

export const VIDEO_FORMATS = ["I420", "BGRX", "BGRA", "RGBX", "RGBA", "NV12", "I420A"] as const;
export type RawVideoFormat = typeof VIDEO_FORMATS[number];

export function videoLayout(format: unknown, w: number, h: number) {
    if (!isInteger(w, 1, MAX_VIDEO_DIMENSION) || !isInteger(h, 1, MAX_VIDEO_DIMENSION)) return null;
    const cw = Math.ceil(w / 2), ch = Math.ceil(h / 2);
    if (w * h + 2 * cw * ch > MAX_VIDEO_BYTES) return null;
    if (!isChoice(format, VIDEO_FORMATS)) return null;
    const marker = VIDEO_FORMATS.indexOf(format);
    const planes = format === "I420" ? [[w, h], [cw, ch], [cw, ch]]
        : format === "I420A" ? [[w, h], [cw, ch], [cw, ch], [w, h]]
            : format === "NV12" ? [[w, h], [2 * cw, ch]] : [[4 * w, h]];
    let size = 0;
    const layout = planes.map(([stride, rows]) => {
        const offset = size;
        size += stride * rows;
        return { offset, stride };
    });
    return { format, marker, size, layout };
}

export function serialiseVideoHeader(id: unknown, pixels: unknown, w: unknown, h: unknown, format: unknown = "I420"): Uint8Array | null {
    if (typeof id !== "string" || !id.startsWith("stream:") || id.length <= 7 || id.length > MAX_VIDEO_ID_BYTES
        || !(pixels instanceof Uint8Array) || !isInteger(w, 1, MAX_VIDEO_DIMENSION) || !isInteger(h, 1, MAX_VIDEO_DIMENSION)) return null;
    const frame = videoLayout(format, w, h);
    if (!frame || pixels.byteLength !== frame.size) return null;
    const key = new TextEncoder().encode(id);
    if (key.length > MAX_VIDEO_ID_BYTES) return null;
    const header = new Uint8Array(7 + key.length);
    const view = new DataView(header.buffer);
    view.setUint8(0, frame.marker);
    view.setUint16(1, key.length);
    view.setUint16(3, w);
    view.setUint16(5, h);
    header.set(key, 7);
    return header;
}
