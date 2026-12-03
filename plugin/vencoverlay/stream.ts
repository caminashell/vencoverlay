/*
 * Vencord, a Discord client mod
 * Copyright (c) 2026 VencOverlay contributors
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

import { RawVideoFormat, StreamState, videoLayout } from "./protocol";

function record(value: unknown): Record<string, unknown> | undefined {
    return value !== null && typeof value === "object" ? value as Record<string, unknown> : undefined;
}

interface StreamIdentity {
    key: string;
    rtcId: string;
}

export function streamIdentity(video: HTMLVideoElement): StreamIdentity | null {
    let element: HTMLElement | null = video;
    for (let depth = 0; element && depth < 15; depth++, element = element.parentElement) {
        const property = Object.getOwnPropertyNames(element).find(key => key.startsWith("__reactFiber$"));
        if (!property) continue;
        let fiber = record(record(element)?.[property]);
        let rtcId: string | null = null;
        for (let level = 0; fiber && level < 20; level++, fiber = record(fiber.return)) {
            const props = record(fiber.memoizedProps);
            if (rtcId === null && typeof props?.streamId === "string") rtcId = props.streamId;
            if (typeof props?.streamKey === "string" && typeof props.streamId === "string") {
                return rtcId === props.streamId ? { key: props.streamKey, rtcId } : null;
            }
        }
        break;
    }
    return null;
}

export interface StreamSelection extends StreamIdentity {
    owner: string;
    video: HTMLVideoElement;
}

export function discoverStream(
    participants: unknown, videos: Iterable<HTMLVideoElement>, channelId: string,
    self: string, isSharing: (id: string) => boolean,
): StreamSelection | null {
    if (!Array.isArray(participants)) return null;
    const streams = new Map<string, { owner: string; rtcId: string }>();
    for (const value of participants) {
        const participant = record(value);
        const stream = record(participant?.stream);
        const owner = stream?.ownerId;
        if (participant?.type !== 0 || typeof participant.id !== "string"
            || typeof participant.streamId !== "string" || !participant.streamId
            || typeof owner !== "string" || owner === self || !isSharing(owner)
            || stream?.channelId !== channelId) continue;
        streams.set(participant.id, { owner, rtcId: participant.streamId });
    }
    for (const video of videos) {
        if (!video.isConnected || video.paused || video.ended || video.readyState < 2
            || !video.srcObject || video.videoWidth < 1 || video.videoHeight < 1) continue;
        const identity = streamIdentity(video);
        if (!identity) continue;
        const stream = streams.get(identity.key);
        if (stream?.rtcId === identity.rtcId) return { ...identity, owner: stream.owner, video };
    }
    return null;
}

export function streamState(selection: StreamSelection | null): StreamState | undefined {
    return selection ? { id: `stream:${selection.key}:${selection.rtcId}`, owner: selection.owner } : undefined;
}

export function sameStream(left: StreamState | undefined, right: StreamState | undefined): boolean {
    return left?.id === right?.id && left?.owner === right?.owner;
}

interface CaptureRequest {
    selection: StreamSelection;
    width: number;
    current(): boolean;
    select(): StreamSelection | null;
    canSend(): Promise<boolean>;
    send(bytes: Uint8Array, width: number, height: number, format: RawVideoFormat): Promise<boolean>;
}

type TrackProcessorConstructor = new (options: {
    track: MediaStreamTrack;
    maxBufferSize: number;
}) => { readable: ReadableStream<VideoFrame>; };

interface CaptureSession {
    selection: StreamSelection;
    source: MediaStream;
    sourceTrack: MediaStreamTrack;
    track: MediaStreamTrack;
    reader: ReadableStreamDefaultReader<VideoFrame>;
    pixels: Uint8Array | null;
    canvas?: OffscreenCanvas;
}

function sameSelection(left: StreamSelection, right: StreamSelection): boolean {
    return left.key === right.key && left.rtcId === right.rtcId
        && left.owner === right.owner && left.video === right.video;
}

export class StreamCapture {
    private busy = false;
    private generation = 0;
    private session: CaptureSession | null = null;
    clear() {
        this.generation++;
        const { session } = this;
        this.session = null;
        if (!session) return;
        void session.reader.cancel().catch(() => {}).finally(() => session.reader.releaseLock());
        session.track.stop();
    }

    async capture(request: CaptureRequest): Promise<void> {
        const { selection } = request;
        const source = selection.video.srcObject;
        const sourceTrack = source instanceof MediaStream
            ? source.getVideoTracks().find(track => track.readyState === "live") : undefined;
        if (!request.current() || !(source instanceof MediaStream) || !sourceTrack) {
            this.clear();
            return;
        }
        if (this.session && (!sameSelection(this.session.selection, selection)
            || this.session.source !== source || this.session.sourceTrack !== sourceTrack)) this.clear();
        if (this.busy) return;
        this.busy = true;
        const { generation } = this;
        const current = () => {
            if (generation !== this.generation || !request.current()) return false;
            const next = request.select();
            return next !== null && sameSelection(next, selection) && next.video.srcObject === source
                && sourceTrack.readyState === "live" && source.getVideoTracks().includes(sourceTrack);
        };
        try {
            if (!await request.canSend() || !current()) return;
            if (!this.session) {
                const Processor = (globalThis as typeof globalThis & {
                    MediaStreamTrackProcessor?: TrackProcessorConstructor;
                }).MediaStreamTrackProcessor;
                if (typeof Processor !== "function") return;
                const track = sourceTrack.clone();
                try {
                    const reader = new Processor({ track, maxBufferSize: 1 }).readable.getReader();
                    this.session = { selection, source, sourceTrack, track, reader, pixels: null };
                } catch (error) {
                    track.stop();
                    throw error;
                }
            }
            const { session } = this;
            const { value: frame, done } = await session.reader.read();
            if (done) {
                if (this.session === session) this.clear();
                return;
            }
            try {
                if (!current() || !frame.visibleRect) return;
                const { width: w, height: h } = frame.visibleRect;
                const layout = videoLayout(frame.format, w, h);
                if (!layout) return;
                if (w > request.width) {
                    const { width } = request;
                    const height = Math.max(1, Math.round(h * width / w));
                    const canvas = session.canvas ??= new OffscreenCanvas(width, height);
                    if (canvas.width !== width) canvas.width = width;
                    if (canvas.height !== height) canvas.height = height;
                    const context = canvas.getContext("2d", { alpha: false });
                    if (!context) return;
                    context.drawImage(frame, 0, 0, width, height);
                    const { data } = context.getImageData(0, 0, width, height);
                    if (current()) {
                        await request.send(new Uint8Array(data.buffer, data.byteOffset, data.byteLength), width, height, "RGBA");
                    }
                    return;
                }
                if (session.pixels?.byteLength !== layout.size) session.pixels = new Uint8Array(layout.size);
                await frame.copyTo(session.pixels, { layout: layout.layout });
                if (current()) await request.send(session.pixels, w, h, layout.format);
            } finally {
                frame.close();
            }
        } catch (error) {
            if (generation === this.generation) this.clear();
            throw error;
        } finally {
            this.busy = false;
        }
    }
}
