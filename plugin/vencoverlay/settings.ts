/*
 * Vencord, a Discord client mod
 * Copyright (c) 2026 akiloyutu (Akii-G) and VencOverlay contributors
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

import { definePluginSettings, migratePluginSettings } from "@api/Settings";
import { makeRange, OptionType } from "@utils/types";

import { DEFAULT_PORT, DEFAULT_PREFERENCES, DEFAULT_STREAM_FRAME_RATE, FRAME_RATES, normaliseBoolean, normaliseFrameRate, normalisePort, normalisePreferences, PREFERENCE_LIMITS, Preferences } from "./protocol";

const LOCAL_DEFAULTS = {
    showSelf: true,
    showStreams: false,
    toasts: true,
} as const;

interface SettingsCallbacks {
    appearance(): void;
    streamFrameRate(fps: number): void;
    port(port: number): void;
}

interface EffectiveSettings {
    preferences: Preferences;
    showSelf: boolean;
    showStreams: boolean;
    toasts: boolean;
    streamFps: number;
    port: number;
}

/** Read safe effective values without modifying Vencord's saved settings. */
export function readSettings(value: unknown): EffectiveSettings {
    const s = typeof value === "object" && value !== null && !Array.isArray(value) ? value as Record<string, unknown> : {};
    return {
        preferences: normalisePreferences({
            position: s.position,
            scale: s.scale,
            opacity: s.opacity,
            accent: s.accentColor,
            style: s.style,
            showNames: s.showNames,
            avatarSize: s.avatarSize,
            onlySpeaking: s.showOnlySpeaking,
            streamPosition: s.streamPosition,
            streamWidth: s.streamWidth,
            streamOpacity: s.streamOpacity,
            streamListPosition: s.streamListPosition,
        }),
        showSelf: normaliseBoolean(s.showSelf, LOCAL_DEFAULTS.showSelf),
        showStreams: normaliseBoolean(s.showStreams, LOCAL_DEFAULTS.showStreams),
        toasts: normaliseBoolean(s.toasts, LOCAL_DEFAULTS.toasts),
        streamFps: normaliseFrameRate(s.streamFps),
        port: normalisePort(s.port),
    };
}

export function filterDisplayName(name: string, pattern: unknown, regex: unknown): string {
    if (typeof pattern !== "string" || !pattern) return name;
    try {
        const filtered = regex === true
            ? name.replace(new RegExp(pattern, "g"), "")
            : name.split(pattern).join("");
        return filtered === name ? name : filtered.trim().replace(/\s+/g, " ") || name;
    } catch {
        return name;
    }
}

export function createSettings(callbacks: SettingsCallbacks) {
    // Preserve saved preferences and the enabled state when upgrading the plugin.
    migratePluginSettings("VencOverlay", "OverlayBridge");
    return definePluginSettings({
        style: {
            type: OptionType.SELECT,
            description: "Overlay visual style",
            options: [
                { label: "Discord-style overlay", value: DEFAULT_PREFERENCES.style, default: true },
                { label: "Mac-style cards", value: "mac" },
            ],
            onChange: callbacks.appearance,
        },
        showNames: {
            type: OptionType.SELECT,
            description: "Show names",
            options: [
                { label: "Always", value: DEFAULT_PREFERENCES.showNames, default: true },
                { label: "Only while speaking", value: "speaking" },
                { label: "Never", value: "never" },
            ],
            onChange: callbacks.appearance,
        },
        nameRemovalPattern: {
            type: OptionType.STRING,
            description: "Text to remove from displayed participant names (empty disables filtering)",
            default: "",
            onChange: callbacks.appearance,
        },
        nameRemovalRegex: {
            type: OptionType.BOOLEAN,
            description: "Treat the name removal pattern as a regular expression (invalid patterns are ignored)",
            default: false,
            onChange: callbacks.appearance,
        },
        avatarSize: {
            type: OptionType.SELECT,
            description: "Avatar size",
            options: [
                { label: "Large", value: DEFAULT_PREFERENCES.avatarSize, default: true },
                { label: "Small", value: "small" },
            ],
            onChange: callbacks.appearance,
        },
        position: {
            type: OptionType.SELECT,
            description: "Overlay position on the selected monitor",
            options: [
                { label: "Top left", value: DEFAULT_PREFERENCES.position, default: true },
                { label: "Top right", value: "top-right" },
                { label: "Bottom left", value: "bottom-left" },
                { label: "Bottom right", value: "bottom-right" },
                { label: "Left middle", value: "middle-left" },
                { label: "Right middle", value: "middle-right" },
            ],
            onChange: callbacks.appearance,
        },
        scale: {
            type: OptionType.SLIDER,
            description: "Overlay scale",
            default: DEFAULT_PREFERENCES.scale,
            markers: makeRange(...PREFERENCE_LIMITS.scale, 0.2),
            onChange: callbacks.appearance,
        },
        opacity: {
            type: OptionType.SLIDER,
            description: "Card opacity (lower values are more transparent)",
            default: DEFAULT_PREFERENCES.opacity,
            markers: makeRange(...PREFERENCE_LIMITS.opacity, 0.1),
            onChange: callbacks.appearance,
        },
        accentColor: {
            type: OptionType.STRING,
            description: "Speaking glow colour (six hexadecimal digits, with or without #)",
            default: DEFAULT_PREFERENCES.accent,
            onChange: callbacks.appearance,
        },
        showOnlySpeaking: {
            type: OptionType.BOOLEAN,
            description: "Only show speaking participants",
            default: DEFAULT_PREFERENCES.onlySpeaking,
            onChange: callbacks.appearance,
        },
        showSelf: {
            type: OptionType.BOOLEAN,
            description: "Show yourself in the overlay",
            default: LOCAL_DEFAULTS.showSelf,
            onChange: callbacks.appearance,
        },
        showStreams: {
            type: OptionType.BOOLEAN,
            description: "Show one watched remote screen share (experimental)",
            default: LOCAL_DEFAULTS.showStreams,
        },
        streamPosition: {
            type: OptionType.SELECT,
            description: "Screen share position on the selected monitor",
            options: [
                { label: "Top left", value: "top-left" },
                { label: "Top right", value: DEFAULT_PREFERENCES.streamPosition, default: true },
                { label: "Bottom left", value: "bottom-left" },
                { label: "Bottom right", value: "bottom-right" },
                { label: "Left middle", value: "middle-left" },
                { label: "Right middle", value: "middle-right" },
            ],
            onChange: callbacks.appearance,
        },
        streamListPosition: {
            type: OptionType.SELECT,
            description: "Preferred participant list position when sharing the thumbnail position",
            options: [
                { label: "Above thumbnail", value: "above" },
                { label: "Below thumbnail", value: DEFAULT_PREFERENCES.streamListPosition, default: true },
            ],
            onChange: callbacks.appearance,
        },
        streamWidth: {
            type: OptionType.SLIDER,
            description: "Screen share width in pixels before overlay scaling",
            default: DEFAULT_PREFERENCES.streamWidth,
            markers: [PREFERENCE_LIMITS.streamWidth[0], DEFAULT_PREFERENCES.streamWidth, 480, PREFERENCE_LIMITS.streamWidth[1]],
            stickToMarkers: true,
            onChange: callbacks.appearance,
        },
        streamOpacity: {
            type: OptionType.SLIDER,
            description: "Screen share video opacity (lower values are more transparent)",
            default: DEFAULT_PREFERENCES.streamOpacity,
            markers: makeRange(...PREFERENCE_LIMITS.streamOpacity, 0.1),
            onChange: callbacks.appearance,
        },
        streamFps: {
            type: OptionType.SLIDER,
            description: "Maximum screen share frames per second",
            default: DEFAULT_STREAM_FRAME_RATE,
            markers: [...FRAME_RATES],
            stickToMarkers: true,
            onChange: v => callbacks.streamFrameRate(normaliseFrameRate(v)),
        },
        toasts: {
            type: OptionType.BOOLEAN,
            description: "Show a notification when another participant joins or leaves your call",
            default: LOCAL_DEFAULTS.toasts,
        },
        port: {
            type: OptionType.NUMBER,
            description: "Local overlay connection port (1–65535; must match the application configuration)",
            default: DEFAULT_PORT,
            onChange: v => callbacks.port(normalisePort(v)),
        },
    });
}
