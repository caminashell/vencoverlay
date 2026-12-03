/*
 * Vencord, a Discord client mod
 * Copyright (c) 2026 akiloyutu (Akii-G) and VencOverlay contributors
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

import { IpcMainInvokeEvent } from "electron";
import { readFileSync } from "fs";
import { isAbsolute, join } from "path";
import { connect, TLSSocket } from "tls";

import { ControlMessage, DEFAULT_PORT, isPort, MAX_MESSAGE_BYTES, RawVideoFormat, serialiseControl, serialiseVideoHeader } from "./protocol";

const RETRY_MS = 2000;
const CONNECT_TIMEOUT_MS = 5000;
const MAX_CONTROL_BUFFER = MAX_MESSAGE_BYTES + 1;

let socket: TLSSocket | null = null;
let pendingControlBytes = 0;
let active = false;
let connected = false;
let synchronised = false;
let applicationVersion: string | null = null;
let binaryVideo = false;
let rawVideo = false;
let epoch = 0;
let port = DEFAULT_PORT;
let retry: ReturnType<typeof setTimeout> | null = null;
let reportedFailure = false;

function cancelConnection() {
    if (retry !== null) clearTimeout(retry);
    retry = null;
    const previous = socket;
    socket = null;
    pendingControlBytes = 0;
    connected = synchronised = false;
    applicationVersion = null;
    binaryVideo = rawVideo = false;
    previous?.destroy();
}

function scheduleRetry() {
    if (!active || retry !== null || socket !== null) return;
    retry = setTimeout(() => {
        retry = null;
        openConnection();
    }, RETRY_MS);
}

function reportFailure() {
    if (reportedFailure) return;
    reportedFailure = true;
    console.warn("[VencOverlay] Overlay connection unavailable; retrying.");
}

function openConnection() {
    if (!active || socket !== null) return;
    let current: TLSSocket;
    try {
        const directory = process.env.VENCOVERLAY_TLS_CLIENT;
        if (!directory || !isAbsolute(directory)) throw new Error("Missing TLS credentials path");
        current = connect({
            host: "127.0.0.1", port, minVersion: "TLSv1.3", rejectUnauthorized: true,
            ca: readFileSync(join(directory, "ca.pem")),
            cert: readFileSync(join(directory, "cert.pem")),
            key: readFileSync(join(directory, "key.pem")),
        });
    } catch {
        reportFailure();
        scheduleRetry();
        return;
    }
    // Own the socket from the start, not only after the connect event.
    socket = current;
    current.setNoDelay(true);
    const deadline = setTimeout(() => current.destroy(), CONNECT_TIMEOUT_MS);
    current.on("secureConnect", () => {
        clearTimeout(deadline);
        if (socket !== current || !active) return;
        connected = true;
        synchronised = false;
        epoch++;
        reportedFailure = false;
        console.info("[VencOverlay] Overlay connected.");
    });
    current.on("error", () => current.destroy());
    current.on("close", () => {
        clearTimeout(deadline);
        if (socket !== current) return;
        socket = null;
        pendingControlBytes = 0;
        connected = synchronised = false;
        applicationVersion = null;
        binaryVideo = rawVideo = false;
        if (active) {
            reportFailure();
            scheduleRetry();
        }
    });
    let greeting = "";
    let greetingComplete = false;
    current.on("data", (chunk: Buffer) => {
        if (socket !== current || !connected || greetingComplete) return;
        const end = chunk.indexOf(10);
        const length = end === -1 ? chunk.length : end;
        if (greeting.length + length > 256) {
            greetingComplete = true;
            greeting = "";
            return;
        }
        greeting += chunk.subarray(0, length).toString("latin1");
        if (end === -1) return;
        greetingComplete = true;
        try {
            const message: unknown = JSON.parse(greeting);
            if (message && typeof message === "object" && "t" in message && message.t === "version" &&
                "version" in message && typeof message.version === "string" && /^[0-9][0-9A-Za-z.+!-]{0,63}$/.test(message.version)) {
                applicationVersion = message.version;
                binaryVideo = "video" in message && message.video === "i420";
                rawVideo = binaryVideo && "rawVideo" in message && message.rawVideo === true;
            }
        } catch {
            // Older or malformed greetings do not prevent overlay operation.
        }
        greeting = "";
    });
}

export function start(_: IpcMainInvokeEvent, newPort: number) {
    if (!isPort(newPort)) return false;
    if (active && port === newPort) return true;
    cancelConnection();
    port = newPort;
    active = true;
    reportedFailure = false;
    openConnection();
    return true;
}

export function setPort(_: IpcMainInvokeEvent, newPort: number) {
    if (!isPort(newPort) || !active) return false;
    return start(_, newPort);
}

export function connectionStatus() {
    return connected && socket && !socket.destroyed ? epoch : null;
}

export function versionStatus() {
    const isConnected = connectionStatus() !== null;
    return {
        connected: isConnected,
        connecting: !isConnected && socket !== null && !socket.destroyed,
        protocol: isConnected ? socket?.getProtocol() ?? null : null,
        version: isConnected ? applicationVersion : null,
    };
}

function currentSocket(expectedEpoch: number): TLSSocket | null {
    return active && connected && Number.isSafeInteger(expectedEpoch) && expectedEpoch === connectionStatus() && socket?.writable ? socket : null;
}

function writeControl(current: TLSSocket, line: string) {
    const size = Buffer.byteLength(line, "utf8") + 1;
    if (pendingControlBytes + size > MAX_CONTROL_BUFFER) {
        current.destroy();
        return false;
    }
    pendingControlBytes += size;
    try {
        current.write(line + "\n", () => {
            if (socket === current) pendingControlBytes -= size;
        });
        return true;
    } catch {
        current.destroy();
        return false;
    }
}

export function send(_: IpcMainInvokeEvent, message: ControlMessage, expectedEpoch: number) {
    const current = currentSocket(expectedEpoch);
    if (!current) return false;
    const line = serialiseControl(message);
    if (line === null || (!synchronised && message.t !== "state")) return false;
    if (!writeControl(current, line)) return false;
    if (message.t === "state") synchronised = true;
    return true;
}

export function canSendVideoFrame(_: IpcMainInvokeEvent, expectedEpoch: number) {
    const current = currentSocket(expectedEpoch);
    return !!current && synchronised && binaryVideo && current.writableLength === 0;
}

export function sendVideoFrame(_: IpcMainInvokeEvent, id: string, pixels: Uint8Array, w: number, h: number, expectedEpoch: number, format: RawVideoFormat = "I420") {
    const current = currentSocket(expectedEpoch);
    if (!current || !synchronised || !binaryVideo || current.writableLength !== 0) return false;
    if (format !== "I420" && !rawVideo) return false;
    const header = serialiseVideoHeader(id, pixels, w, h, format);
    if (header === null) return false;
    try {
        current.write(Buffer.concat([header, pixels]));
        return true;
    } catch {
        current.destroy();
        return false;
    }
}

export function disconnect() {
    active = false;
    cancelConnection();
}
