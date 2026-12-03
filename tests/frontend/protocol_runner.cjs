/* Test the real compiled protocol module, without loading Discord or Electron. */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const tls = require("node:tls");
const path = require("node:path");
const p = require(process.argv[2]);
const voiceModule = require(path.join(path.dirname(process.argv[2]), "voice.js"));
const streamModule = require(path.join(path.dirname(process.argv[2]), "stream.js"));
const preferences = p.normalisePreferences({});
const user = {
    id: "2", name: "Zoë 🎮", avatar: null, me: true, speaking: true,
    mute: false, deaf: true, serverMuted: false, live: true,
};
const state = {
    t: "state", channel: { id: "1", name: "Call", guild: "Guild", icon: null },
    users: [user], config: p.normalisePreferences({
        position: "middle-right", scale: 1.8, opacity: 0.3, accent: "ABCDEF",
        style: "mac", showNames: "speaking", avatarSize: "small", onlySpeaking: true,
        streamPosition: "bottom-left", streamWidth: 640, streamOpacity: 0.5, streamListPosition: "above",
    }),
};
const idle = { t: "state", channel: null, users: [], config: preferences };
const speaking = { t: "speaking", id: "2", on: false };
const toast = { t: "toast", kind: "join", text: "Zoë 🎮 joined\nvoice", avatar: null };

function wire() {
    for (const message of [state, idle, speaking, toast, { ...toast, kind: "leave" }]) {
        const line = p.serialiseControl(message);
        assert.equal(typeof line, "string");
        assert.equal(line.includes("\n"), false);
        console.log(line);
    }
}

function boundaries() {
    assert.deepEqual(p.normalisePreferences(null), preferences);
    assert.deepEqual(p.normalisePreferences({
        position: "centre", scale: Infinity, opacity: NaN, accent: "abcdef\n",
        style: "unknown", showNames: 1, avatarSize: false, onlySpeaking: "true",
        streamPosition: "centre", streamWidth: 641, streamOpacity: 0.2, streamListPosition: "sideways",
    }), preferences);
    assert.deepEqual(preferences, {
        position: "top-left", scale: 1, opacity: 0.85, accent: "#23a55a",
        style: "discord", showNames: "always", avatarSize: "large", onlySpeaking: false,
        streamPosition: "top-right", streamWidth: 320, streamOpacity: 1, streamListPosition: "below",
    });
    assert.equal(p.normalisePort("6889"), 6889);
    assert.equal(p.normalisePort("65535"), 65535);
    for (const value of [0, 65536, 2.5, true, NaN, "invalid", null]) {
        assert.equal(p.normalisePort(value), 6889);
        assert.equal(p.isPort(value), false);
    }
    for (const rate of [5, 10, 15, 20, 24, 30]) assert.equal(p.normaliseFrameRate(rate), rate);
    assert.equal(p.normaliseFrameRate(29), 30);
    for (const message of [null, [], {}, { t: "unknown" }, { ...state, users: [user, user] },
        { ...state, users: [{ ...user, mute: 1 }] }, { ...state, users: [{ ...user, avatar: 1 }] },
        { ...state, channel: { ...state.channel, id: 1 } },
        { ...state, config: { ...preferences, accent: "abcdef\n" } },
        { ...state, config: { ...preferences, scale: 2 } },
        { ...state, config: { ...preferences, streamWidth: 280.5 } },
        { ...state, config: { ...preferences, streamPosition: "centre" } },
        { ...state, config: { ...preferences, streamWidth: 641 } },
        { ...state, config: { ...preferences, streamOpacity: 1.1 } },
        { ...state, config: { ...preferences, streamListPosition: "sideways" } },
        { ...state, config: { ...preferences, onlySpeaking: 1 } },
        { ...speaking, on: 1 }, { ...speaking, id: 2 }, { ...toast, kind: "other" },
        { ...toast, extra: true }, { t: "frame", id: "2", w: 1, h: 1, data: "AQ==" }]) {
        assert.equal(p.serialiseControl(message), null);
    }
    // Include the exact UTF-8 boundary, not just JavaScript character counts.
    const overhead = Buffer.byteLength(p.serialiseControl({ ...toast, text: "" }));
    const count = p.MAX_MESSAGE_BYTES - overhead;
    const exact = { ...toast, text: "é".repeat(Math.floor(count / 2)) + "a".repeat(count % 2) };
    assert.equal(Buffer.byteLength(p.serialiseControl(exact)), p.MAX_MESSAGE_BYTES);
    assert.equal(p.serialiseControl({ ...exact, text: exact.text + "a" }), null);
    console.log(JSON.stringify([p.MAX_MESSAGE_BYTES, p.MAX_VIDEO_BYTES, p.MAX_VIDEO_DIMENSION, p.MAX_VIDEO_ID_BYTES]));
}

function serverOptions() {
    const directory = path.join(path.dirname(process.env.VENCOVERLAY_TLS_CLIENT), "server");
    return {
        ca: fs.readFileSync(path.join(directory, "ca.pem")),
        cert: fs.readFileSync(path.join(directory, "cert.pem")),
        key: fs.readFileSync(path.join(directory, "key.pem")),
        requestCert: true, rejectUnauthorized: true, minVersion: "TLSv1.3",
    };
}

function loadNative() {
    // Transpile the native entry point with the same compiler used for protocol.ts.
    // Full native type checking is provided separately by Vencord's own tsc gate.
    const ts = require(process.argv[4]);
    const source = fs.readFileSync(process.argv[5], "utf8");
    const result = ts.transpileModule(source, {
        compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, esModuleInterop: true },
        reportDiagnostics: true,
    });
    assert.equal(result.diagnostics.length, 0);
    const nativePath = path.join(path.dirname(process.argv[2]), "native.cjs");
    fs.writeFileSync(nativePath, result.outputText);
    return require(nativePath);
}

async function native() {
    console.info = (...args) => console.error(...args);
    const helper = loadNative();
    let client;
    let received = "";
    const server = tls.createServer(serverOptions(), socket => {
        client = socket;
        socket.setEncoding("utf8");
        socket.on("data", chunk => { received += chunk; });
        socket.write('{"t":"version",');
        setTimeout(() => socket.write('"version":"1.2.3"}\n'), 30);
    });
    const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
    const until = async predicate => {
        for (let i = 0; i < 200; i++) {
            if (predicate()) return;
            await delay(10);
        }
        assert.fail("Timed out waiting for native IPC test condition");
    };
    try {
        await new Promise((resolve, reject) => server.once("error", reject).listen(0, "127.0.0.1", resolve));
        assert.equal(helper.send(null, state, null), false);
        assert.equal(helper.setPort(null, server.address().port), false);
        assert.equal(helper.start(null, 65536), false);
        await delay(30);
        assert.equal(client, undefined);
        assert.equal(helper.start(null, server.address().port), true);
        assert.equal(helper.setPort(null, 65536), false);
        await until(() => helper.connectionStatus() !== null);
        const epoch = helper.connectionStatus();
        await until(() => helper.versionStatus().version === "1.2.3");
        assert.deepEqual(helper.versionStatus(), { connected: true, connecting: false, protocol: "TLSv1.3", version: "1.2.3" });
        assert.equal(helper.send(null, speaking, epoch), false);
        assert.equal(helper.send(null, state, epoch), true);
        assert.equal(helper.canSendVideoFrame(null, epoch), false);
        assert.equal(helper.sendVideoFrame(null, "stream:test", new Uint8Array(6), 2, 2, epoch), false);
        assert.equal(helper.send(null, { ...speaking, on: 1 }, epoch), false);
        assert.equal(helper.send(null, { ...state, users: [user, user] }, epoch), false);
        const stream = { id: "stream:example:43", owner: "3" };
        const streamState = { ...state, users: [user, { ...user, id: "3", me: false }], stream };
        assert.equal(helper.send(null, { ...streamState, stream: { ...stream, owner: 3 } }, epoch), false);
        assert.equal(helper.send(null, streamState, epoch), true);
        await until(() => received.split("\n").length >= 3);
        assert.equal(received, p.serialiseControl(state) + "\n" + p.serialiseControl(streamState) + "\n");
        process.stdout.write(received);
    } finally {
        helper.disconnect();
        assert.deepEqual(helper.versionStatus(), { connected: false, connecting: false, protocol: null, version: null });
        client?.destroy();
        await new Promise(resolve => server.close(resolve));
    }
}

async function binaryNative() {
    const helper = loadNative();
    const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
    const until = async predicate => {
        for (let i = 0; i < 500; i++) {
            if (predicate()) return;
            await delay(10);
        }
        assert.fail("Timed out waiting for binary transport");
    };
    const id = "stream:example:é";
    const pixels = new Uint8Array(1280 * 720 * 3 / 2).fill(10);
    pixels[0] = 0;
    pixels[pixels.length - 1] = 255;
    try {
        assert.equal(helper.start(null, Number(process.env.VENCOVERLAY_TEST_PORT)), true);
        await until(() => helper.versionStatus().version !== null);
        const epoch = helper.connectionStatus();
        assert.equal(helper.canSendVideoFrame(null, epoch), false);
        assert.equal(helper.sendVideoFrame(null, id, pixels, 1280, 720, epoch), false);
        assert.equal(helper.send(null, { ...state, stream: { id, owner: user.id } }, epoch), true);
        await until(() => helper.canSendVideoFrame(null, epoch));
        for (const [key, bytes, w, h] of [
            ["invalid", pixels, 1280, 720], ["stream:", pixels, 1280, 720],
            ["stream:" + "é".repeat(125), pixels, 1280, 720],
            [id, pixels, 3841, 720], [id, pixels, 3840, 3840],
            [id, pixels, 1280, 0], [id, pixels, 1280.5, 720],
            [id, pixels.subarray(1), 1280, 720], [id, [1, 2, 3], 1, 1],
        ]) assert.equal(helper.sendVideoFrame(null, key, bytes, w, h, epoch), false);
        assert.equal(helper.sendVideoFrame(null, id, pixels, 1280, 720, epoch - 1), false);
        assert.equal(helper.sendVideoFrame(null, id, pixels, 1280, 720, epoch), true);
        await until(() => helper.canSendVideoFrame(null, epoch));
        assert.equal(helper.sendVideoFrame(null, id, Uint8Array.from({length: 17}, (_, i) => i), 3, 3, epoch), true);
        for (const [format, size] of [["BGRX", 36], ["BGRA", 36], ["RGBX", 36], ["RGBA", 36], ["NV12", 17], ["I420A", 26]]) {
            await until(() => helper.canSendVideoFrame(null, epoch));
            assert.equal(helper.sendVideoFrame(null, id, new Uint8Array(size - 1), 3, 3, epoch, format), false);
            assert.equal(helper.sendVideoFrame(null, id, Uint8Array.from({length: size}, (_, i) => i), 3, 3, epoch, format), true);
        }
        await until(() => helper.canSendVideoFrame(null, epoch));
        assert.equal(helper.sendVideoFrame(null, id, new Uint8Array(2560 * 1392 * 4), 2560, 1392, epoch, "BGRX"), true);
        assert.equal(helper.send(null, speaking, epoch), true);
        // The Python test closes the server after checking the ordered records.
        await until(() => helper.connectionStatus() === null);
    } finally {
        helper.disconnect();
    }
}

async function reconnect() {
    const helper = loadNative();
    const clients = new Set();
    let received = "";
    const server = tls.createServer(serverOptions(), socket => {
        clients.add(socket);
        socket.setEncoding("utf8");
        socket.on("data", chunk => { received += chunk; });
        socket.on("close", () => clients.delete(socket));
    });
    const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
    const until = async predicate => {
        for (let i = 0; i < 600; i++) {
            if (predicate()) return;
            await delay(10);
        }
        assert.fail("Timed out waiting for reconnect test condition");
    };
    const listen = port => new Promise((resolve, reject) => {
        server.once("error", reject);
        server.listen(port, "127.0.0.1", resolve);
    });
    const stop = async () => {
        for (const client of clients) client.destroy();
        if (server.listening) await new Promise(resolve => server.close(resolve));
    };
    try {
        await listen(0);
        const { port } = server.address();
        helper.start(null, port);
        await until(() => helper.connectionStatus() !== null);
        const first = helper.connectionStatus();
        assert.equal(helper.send(null, state, first), true);
        await until(() => received.endsWith("\n"));
        assert.equal(received, p.serialiseControl(state) + "\n");
        await stop();
        await until(() => helper.connectionStatus() === null);
        // Restart the overlay listener on the same port; no renderer send or
        // status query is needed to initiate a retry.
        received = "";
        await listen(port);
        await until(() => clients.size === 1);
        await until(() => helper.connectionStatus() !== null);
        const second = helper.connectionStatus();
        assert.notEqual(second, first);
        assert.equal(helper.send(null, state, first), false);
        assert.equal(helper.send(null, speaking, second), false);
        assert.equal(helper.send(null, idle, second), true);
        assert.equal(helper.send(null, speaking, second), true);
        await until(() => received.split("\n").length === 3);
        assert.equal(received, p.serialiseControl(idle) + "\n" + p.serialiseControl(speaking) + "\n");
        helper.disconnect();
        await until(() => clients.size === 0);
        assert.equal(helper.connectionStatus(), null);
    } finally {
        helper.disconnect();
        await stop();
    }
}

// Deterministic transport tests: control the socket and clock without relying
// on OS buffering or timing races. The real TLS path is tested separately.
function lifecycle() {
    const { EventEmitter } = require("node:events");
    const originalConnect = tls.connect;
    const originalSetTimeout = global.setTimeout;
    const originalClearTimeout = global.clearTimeout;
    const sockets = [];
    const timers = new Set();
    class FakeSocket extends EventEmitter {
        writable = true;
        destroyed = false;
        writableLength = 0;
        lines = [];
        callbacks = [];
        flush() {
            this.writableLength = 0;
            for (const callback of this.callbacks.splice(0)) callback();
        }
        setNoDelay() {}
        getProtocol() { return "TLSv1.3"; }
        destroy() { this.destroyed = true; this.writable = false; }
        write(line, callback) {
            this.lines.push(line);
            this.writableLength += Buffer.byteLength(line);
            if (callback) this.callbacks.push(callback);
            return false;
        }
    }
    tls.connect = options => {
        const socket = new FakeSocket();
        socket.port = options.port;
        assert.equal(options.host, "127.0.0.1");
        assert.equal(options.minVersion, "TLSv1.3");
        assert.equal(options.rejectUnauthorized, true);
        sockets.push(socket);
        return socket;
    };
    global.setTimeout = (fn, ms) => {
        assert.ok(ms === 2000 || ms === 5000);
        const timer = { fn, ms };
        timers.add(timer);
        return timer;
    };
    global.clearTimeout = timer => timers.delete(timer);
    const fireRetry = () => {
        assert.equal(timers.size, 1);
        const [timer] = timers;
        timers.delete(timer);
        assert.equal(timer.ms, 2000);
        timer.fn();
    };
    let helper;
    try {
        helper = loadNative();
        assert.equal(helper.start(null, 12345), true);
        assert.equal(helper.start(null, 12345), true);
        assert.equal(sockets.length, 1);
        assert.equal(helper.connectionStatus(), null);
        assert.equal(helper.send(null, state, null), false);
        assert.deepEqual(helper.versionStatus(), { connected: false, connecting: true, protocol: null, version: null });
        const [first] = sockets;
        assert.equal([...timers][0].ms, 5000);
        assert.equal(helper.setPort(null, 12346), true);
        assert.equal(first.destroyed, true);
        const second = sockets[1];
        assert.equal(second.port, 12346);
        first.emit("secureConnect");
        first.emit("error", new Error("obsolete"));
        first.emit("close");
        assert.equal(helper.connectionStatus(), null);
        assert.equal(timers.size, 1);
        second.emit("connect");
        assert.equal(helper.connectionStatus(), null);
        assert.equal(helper.versionStatus().connecting, true);
        second.emit("secureConnect");
        const epoch = helper.connectionStatus();
        assert.equal(typeof epoch, "number");
        assert.equal(timers.size, 0);
        assert.deepEqual(helper.versionStatus(), { connected: true, connecting: false, protocol: "TLSv1.3", version: null });
        first.emit("data", Buffer.from('{"t":"version","version":"9.9.9"}\n'));
        assert.equal(helper.versionStatus().version, null);
        second.emit("data", Buffer.from('{"t":"version","version":"1.2.3","video":"i420"}\n'));
        assert.equal(helper.versionStatus().version, "1.2.3");
        assert.equal(helper.send(null, speaking, epoch), false);
        assert.equal(helper.send(null, state, epoch), true);
        assert.equal(helper.send(null, speaking, epoch), true);
        assert.equal(second.lines.length, 2);
        second.flush();
        assert.equal(helper.canSendVideoFrame(null, epoch), true);
        assert.equal(helper.sendVideoFrame(null, "stream:test", new Uint8Array(16), 2, 2, epoch, "BGRX"), false);
        assert.equal(helper.sendVideoFrame(null, "stream:test", new Uint8Array(6), 2, 2, epoch), true);
        assert.ok(Buffer.isBuffer(second.lines[2]));
        assert.equal(helper.canSendVideoFrame(null, epoch), false);
        assert.equal(helper.sendVideoFrame(null, "stream:test", new Uint8Array(6), 2, 2, epoch), false);
        assert.equal(second.destroyed, false);
        second.flush();
        // A large pending video record must not consume the control budget.
        second.writableLength = 2560 * 1392 * 4;
        assert.equal(helper.send(null, speaking, epoch), true);
        assert.equal(second.destroyed, false);
        assert.equal(helper.canSendVideoFrame(null, epoch), false);
        second.flush();
        const overhead = Buffer.byteLength(p.serialiseControl({ ...toast, text: "" }));
        const full = { ...toast, text: "a".repeat(p.MAX_MESSAGE_BYTES - overhead) };
        assert.equal(helper.send(null, full, epoch), true);
        assert.equal(helper.send(null, speaking, epoch), false);
        assert.equal(second.destroyed, true);
        second.emit("close");
        assert.deepEqual(helper.versionStatus(), { connected: false, connecting: false, protocol: null, version: null });
        fireRetry();
        assert.equal(helper.versionStatus().connecting, true);
        const third = sockets[2];
        third.emit("secureConnect");
        assert.deepEqual(helper.versionStatus(), { connected: true, connecting: false, protocol: "TLSv1.3", version: null });
        third.emit("data", Buffer.alloc(257, 65));
        third.emit("data", Buffer.from('{"t":"version","version":"9.9.9"}\n'));
        assert.equal(helper.versionStatus().version, null);
        const nextEpoch = helper.connectionStatus();
        assert.notEqual(nextEpoch, epoch);
        assert.equal(helper.send(null, state, epoch), false);
        assert.equal(helper.send(null, speaking, nextEpoch), false);
        assert.equal(helper.send(null, state, nextEpoch), true);
        second.flush();
        third.flush();
        assert.equal(helper.canSendVideoFrame(null, nextEpoch), false);
        assert.equal(helper.sendVideoFrame(null, "stream:test", new Uint8Array(6), 2, 2, nextEpoch), false);
        assert.equal(helper.send(null, full, nextEpoch), true);
        assert.equal(helper.send(null, speaking, nextEpoch), false);
        third.emit("error", new Error("lost"));
        third.emit("close");
        assert.equal(timers.size, 1);
        helper.disconnect();
        assert.equal(timers.size, 0);
        assert.equal(helper.connectionStatus(), null);
        assert.equal(helper.setPort(null, 12347), false);
        assert.equal(helper.start(null, 12347), true);
        const fourth = sockets[3];
        const [deadline] = timers;
        assert.equal(deadline.ms, 5000);
        timers.delete(deadline);
        deadline.fn();
        assert.equal(fourth.destroyed, true);
        fourth.emit("close");
        fireRetry();
        const fifth = sockets[4];
        helper.disconnect();
        assert.equal(fifth.destroyed, true);
        fifth.emit("secureConnect");
        fifth.emit("close");
        assert.equal(helper.connectionStatus(), null);
        assert.equal(timers.size, 0);
        assert.equal(sockets.length, 5);
    } finally {
        helper?.disconnect();
        tls.connect = originalConnect;
        global.setTimeout = originalSetTimeout;
        global.clearTimeout = originalClearTimeout;
    }
}

// Test renderer-side scheduling and epoch handling with Discord API stubs.
// The actual Vencord API compatibility is checked by the upstream tsc gate.
async function renderer(voiceTests = false, settingsTests = false, streamTests = false) {
    const ts = require(process.argv[4]);
    const source = fs.readFileSync(process.argv[6], "utf8").replace("__VENCOVERLAY_VERSION__", "1.2.3");
    const compiled = ts.transpileModule(source, {
        compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, esModuleInterop: true },
        reportDiagnostics: true,
    });
    assert.equal(compiled.diagnostics.length, 0);
    const calls = [];
    const messages = [];
    const frameCalls = [];
    const timers = new Map();
    let timerId = 0;
    let epoch = null;
    let deferredStatus = null;
    let deferredSend = null;
    let deferredCopy = null;
    let definitions;
    let store;
    let aboutState;
    let aboutEffect;
    let versionStatus = { connected: true, connecting: false, protocol: "TLSv1.3", version: "1.2.3" };
    const settingsCalls = [];
    const debugWindow = {};
    const avatars = {
        self: "https://cdn.discordapp.com/embed/avatars/0.png",
        "2": "https://cdn.discordapp.com/avatars/123/abcdef.webp?size=240",
        "3": "https://media.discordapp.net/guilds/456/users/789/avatars/a_abcdef.gif?size=240&format=webp",
    };
    let channelId = "1";
    let rtcParticipants = [];
    let members = { self: { userId: "self" }, "2": { userId: "2", selfVideo: true } };
    const native = {
        start: async port => { calls.push(["start", port]); return true; },
        setPort: async port => { calls.push(["port", port]); return true; },
        connectionStatus: async () => deferredStatus ?? epoch,
        versionStatus: async () => versionStatus,
        send: async (message, generation) => {
            calls.push(["send", message.t, generation]);
            messages.push(message);
            return deferredSend ?? true;
        },
        canSendVideoFrame: async () => true,
        sendVideoFrame: async (id, bytes, width, height, generation, format) => {
            assert.equal(bytes.length, p.videoLayout(format, width, height).size);
            frameCalls.push([id, width, height, generation]);
            return true;
        },
        disconnect: async () => { calls.push(["disconnect"]); },
    };
    const repositoryLink = () => {};
    const modules = {
        "@components/Link": { Link: repositoryLink },
        "@api/Settings": {
            migratePluginSettings(...args) { settingsCalls.push(["migrate", ...args]); },
            definePluginSettings(options) {
                settingsCalls.push(["define"]);
                definitions = options;
                store = Object.fromEntries(Object.entries(options).map(([key, option]) => [
                    key, option.default ?? option.options?.find(choice => choice.default)?.value,
                ]));
                return { store };
            },
        },
        "@utils/Logger": { Logger: class { error(error) { assert.fail(String(error)); } debug(...args) { assert.fail(String(args)); } } },
        // Match Vencord's ES module exports when transpiling to CommonJS.
        "@utils/types": {
            __esModule: true,
            default: plugin => plugin,
            makeRange: () => [],
            OptionType: {},
            ReporterTestable: {},
        },
        "@webpack/common": {
            React: {
                createElement: (type, props, ...children) => ({ type, props, children }),
                useState: value => [aboutState ?? value, next => { aboutState = next; }],
                useEffect: effect => { aboutEffect = effect; },
            },
            SelectedChannelStore: { getVoiceChannelId: () => channelId },
            UserStore: {
                getCurrentUser: () => ({ id: "self" }),
                getUser: id => id === "missing" ? undefined : ({ username: id, globalName: id === "2" ? "Zoë" : null, getAvatarURL: () => avatars[id] ?? null }),
            },
            ChannelStore: { getChannel: id => ({ name: `Room ${id}`, guild_id: "guild" }) },
            GuildStore: { getGuild: () => ({ name: "Guild", getIconURL: () => null }) },
            GuildMemberStore: { getNick: (_guild, id) => id === "3" ? "Nickname" : null },
            VoiceStateStore: { getVoiceStatesForChannel: () => members },
            ChannelRTCStore: { getParticipants: () => rtcParticipants },
        },
        "./protocol": p,
        "./voice": voiceModule,
        "./stream": streamModule,
    };
    const schedule = (fn, ms) => { const id = ++timerId; timers.set(id, { fn, ms }); return id; };
    const clear = id => timers.delete(id);
    const exports = {};
    const video = cameraVideo("3");
    let videos = [video];
    const settingsSource = fs.readFileSync(path.join(path.dirname(process.argv[6]), "settings.ts"), "utf8");
    const settingsCompiled = ts.transpileModule(settingsSource, {
        compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, esModuleInterop: true },
        reportDiagnostics: true,
    });
    assert.equal(settingsCompiled.diagnostics.length, 0);
    const settingsModule = {};
    const load = name => {
        assert.ok(Object.hasOwn(modules, name), name);
        return modules[name];
    };
    new Function("require", "exports", settingsCompiled.outputText)(load, settingsModule);
    modules["./settings"] = settingsModule;
    const execute = new Function("require", "exports", "VencordNative", "window", "setTimeout", "clearTimeout", "setInterval", "clearInterval", "document", compiled.outputText);
    execute(load, exports, { pluginHelpers: { VencOverlay: native } }, debugWindow, schedule, clear, schedule, clear, { querySelectorAll: () => videos });
    const plugin = exports.default;
    const tick = () => {
        const timer = [...timers.values()].find(timer => timer.ms === 250);
        assert.ok(timer);
        return timer.fn();
    };
    assert.deepEqual(settingsCalls, [["migrate", "VencOverlay", "OverlayBridge"], ["define"]]);
    plugin.start();
    assert.deepEqual(calls, [["start", 6889]]);
    await tick();
    assert.equal(calls.length, 1);
    epoch = 1;
    await tick();
    assert.deepEqual(calls.at(-1), ["send", "state", 1]);
    if (streamTests) {
        const streamKey = "guild:g:1:2";
        members["2"].selfStream = true;
        rtcParticipants = [{ type: 0, id: streamKey, streamId: "43", stream: { ownerId: "2", channelId: "1" } }];
        const screen = {
            ...cameraVideo("2", 1280, 720),
            parentElement: { "__reactFiber$test": { memoizedProps: { streamKey, streamId: "43" } } },
        };
        videos = [screen];
        plugin.flux.VOICE_STATE_UPDATES();
        await tick();
        const capture = () => [...timers.values()].find(timer => timer.ms === 1000 / 30 && timer.fn.name === "captureStream").fn();
        await capture();
        assert.equal(frameCalls.length, 0); // Experimental feature defaults off.
        store.showStreams = true;
        await capture();
        assert.equal(frameCalls.length, 0); // Wait for authoritative state.
        await tick();
        const stream = { id: `stream:${streamKey}:43`, owner: "2" };
        assert.deepEqual(messages.at(-1).stream, stream);
        await capture();
        assert.deepEqual(frameCalls.at(-1), [stream.id, 320, 180, 1]);
        store.streamWidth = 480;
        videos = [{ ...screen, closest: () => null, srcObject: new TestMediaStream(1280, 720) }];
        await capture();
        assert.deepEqual(frameCalls.at(-1), [stream.id, 480, 270, 1]);
        assert.equal(frameCalls.length, 2); // Replacement element in a text channel.
        rtcParticipants[0].streamId = undefined;
        await capture();
        await tick();
        assert.equal(messages.at(-1).stream, undefined);
        assert.equal(frameCalls.length, 2);
        rtcParticipants[0].streamId = "43";
        await capture();
        await tick();
        await capture();
        assert.equal(frameCalls.length, 3);
        store.showStreams = false;
        await capture();
        await tick();
        assert.equal(messages.at(-1).stream, undefined);
        assert.equal(frameCalls.length, 3);
        plugin.stop();
        assert.equal(timers.size, 0);
        return;
    }
    if (settingsTests) {
        assert.deepEqual(plugin.authors, [
            { name: "caminashell", id: 0n },
            { name: "akiloyutu", id: 0n },
        ]);
        const about = plugin.settingsAboutComponent();
        const rowValue = (index) => plugin.settingsAboutComponent().children[index].children[1].children[0];
        const connectionValue = () => rowValue(2);
        assert.equal(about.children[0].children[0].children[0], "Plugin version");
        assert.equal(rowValue(0), "1.2.3");
        assert.equal(rowValue(1), "Not connected");
        assert.equal(connectionValue().children[1], "Not connected");
        assert.deepEqual(about.children[3], {
            type: repositoryLink,
            props: { href: "https://github.com/caminashell/vencoverlay" },
            children: ["VencOverlay source and support"],
        });
        const closeAbout = aboutEffect();
        await Promise.resolve();
        assert.equal(rowValue(1), "1.2.3");
        assert.equal(connectionValue().children[1], "Secure · TLS 1.3");
        assert.equal(connectionValue().children[0].type, "svg");
        assert.match(connectionValue().props.style.color, /text-positive/);
        const refresh = [...timers.values()].find(timer => timer.ms === 1000);
        assert.ok(refresh);
        versionStatus = { connected: true, connecting: false, protocol: "TLSv1.3", version: "2.0.0" };
        await refresh.fn();
        assert.equal(rowValue(1), "2.0.0 (version mismatch)");
        versionStatus = { connected: true, connecting: false, protocol: "TLSv1.3", version: null };
        await refresh.fn();
        assert.equal(rowValue(1), "Version unavailable");
        versionStatus = { connected: false, connecting: false, protocol: null, version: null };
        await refresh.fn();
        assert.equal(rowValue(1), "Not connected");
        assert.equal(connectionValue().children[1], "Not connected");
        assert.match(connectionValue().props.style.color, /text-danger/);
        versionStatus = { connected: false, connecting: true, protocol: null, version: null };
        await refresh.fn();
        assert.equal(connectionValue().children[1], "Connecting");
        assert.equal(connectionValue().children[0], null);
        assert.match(connectionValue().props.style.color, /text-warning/);
        versionStatus = { connected: true, connecting: false, protocol: null, version: null };
        await refresh.fn();
        assert.equal(connectionValue().children[1], "Connected");
        assert.equal(connectionValue().children[0], null);
        closeAbout();
        assert.ok(![...timers.values()].includes(refresh));
        const defaults = {
            style: "discord", showNames: "always", avatarSize: "large", position: "top-left",
            nameRemovalPattern: "", nameRemovalRegex: false,
            scale: 1, opacity: 0.85, accentColor: "#23a55a", showOnlySpeaking: false,
            showSelf: true, showStreams: false, streamFps: 30,
            streamPosition: "top-right", streamWidth: 320, streamOpacity: 1, streamListPosition: "below", toasts: true, port: 6889,
        };
        assert.deepEqual(store, defaults);
        assert.equal([...timers.values()].filter(timer => timer.fn.name.startsWith("capture")).length, 1);
        const filter = settingsModule.filterDisplayName;
        assert.equal(filter("[KYBER] Example [KYBER] Player", "[KYBER]", false), "Example Player");
        assert.equal(filter("[KYBER] Example [OTHER]", "\\[[^\\]]+\\]", true), "Example");
        assert.equal(filter("[KYBER] Example", "[", true), "[KYBER] Example");
        assert.equal(filter("[KYBER]", "[KYBER]", false), "[KYBER]");
        assert.equal(filter("Example  Player", "", false), "Example  Player");
        assert.equal(filter("Example  Player", "[KYBER]", false), "Example  Player");
        const effectiveDefaults = {
            preferences, showSelf: true, showStreams: false, toasts: true, streamFps: 30, port: 6889,
        };
        assert.deepEqual(settingsModule.readSettings(store), effectiveDefaults);
        assert.deepEqual(settingsModule.readSettings(null), effectiveDefaults);
        const saved = Object.freeze({
            style: "mac", showNames: "never", avatarSize: "small", position: "bottom-right",
            scale: 1.8, opacity: 0.3, accentColor: "ABCDEF", showOnlySpeaking: true,
            showSelf: false, streamFps: 20,
            streamPosition: "bottom-left", streamWidth: 640, streamOpacity: 0.5, streamListPosition: "above", toasts: false, port: "12345",
        });
        const effectiveSaved = settingsModule.readSettings(saved);
        assert.deepEqual(settingsModule.readSettings({ ...saved, showWebcams: true, showOwnWebcam: true, webcamWidth: 480, webcamFps: 24 }), effectiveSaved);
        for (const key of ["showWebcams", "showOwnWebcam", "webcamWidth", "webcamFps"]) assert.equal(definitions[key], undefined);
        assert.deepEqual(effectiveSaved, {
            preferences: {
                style: "mac", showNames: "never", avatarSize: "small", position: "bottom-right",
                scale: 1.8, opacity: 0.3, accent: "ABCDEF", onlySpeaking: true,
                streamPosition: "bottom-left", streamWidth: 640, streamOpacity: 0.5, streamListPosition: "above",
            },
            showSelf: false, showStreams: false, toasts: false, streamFps: 20, port: 12345,
        });
        const invalid = Object.freeze({
            style: null, showNames: "other", avatarSize: 1, position: "centre",
            scale: Infinity, opacity: 2, accentColor: "bad", showOnlySpeaking: 1,
            showSelf: "false", streamFps: 29,
            streamPosition: "centre", streamWidth: 641, streamOpacity: 0.2, streamListPosition: "sideways", toasts: "false", port: "0",
        });
        assert.deepEqual(settingsModule.readSettings(invalid), effectiveDefaults);
        assert.equal(invalid.port, "0");
        for (const [key, choices] of Object.entries({
            style: ["discord", "mac"], showNames: ["always", "speaking", "never"],
            avatarSize: ["large", "small"], position: ["top-left", "top-right", "bottom-left", "bottom-right", "middle-left", "middle-right"],
        })) assert.deepEqual(definitions[key].options.map(choice => choice.value), choices);
        assert.deepEqual(definitions.streamFps.markers, [5, 10, 15, 20, 24, 30]);
        assert.deepEqual(definitions.streamListPosition.options.map(choice => choice.value), ["above", "below"]);
        assert.deepEqual(definitions.streamWidth.markers, [240, 320, 480, 640]);
        assert.deepEqual(definitions.streamPosition.options.map(choice => choice.value), definitions.position.options.map(choice => choice.value));
        const update = (key, value) => {
            store[key] = value;
            definitions[key].onChange?.(value);
        };
        update("nameRemovalPattern", "Zo");
        await tick();
        assert.equal(messages.at(-1).users.find(user => user.id === "2").name, "ë");
        update("nameRemovalPattern", "");
        await tick();
        assert.equal(messages.at(-1).users.find(user => user.id === "2").name, "Zoë");
        const before = messages.length;
        for (const key of ["style", "showNames", "avatarSize", "position", "scale", "opacity", "accentColor", "showOnlySpeaking", "streamPosition", "streamWidth", "streamOpacity", "streamListPosition"]) {
            update(key, saved[key]);
        }
        await tick();
        assert.equal(messages.length, before + 1);
        assert.deepEqual(messages.at(-1).config, effectiveSaved.preferences);
        assert.equal(calls.filter(call => call[0] === "start" || call[0] === "port").length, 1);
        // Self visibility publishes a new state; FPS is a local scheduling preference.
        update("showSelf", false);
        await tick();
        assert.deepEqual(messages.at(-1).config, effectiveSaved.preferences);
        assert.deepEqual(messages.at(-1).users.map(user => user.id), ["2"]);
        const streamTimer = [...timers.values()].find(timer => timer.fn.name === "captureStream");
        assert.equal(streamTimer.ms, 1000 / 30);
        update("streamFps", 20);
        assert.ok(![...timers.values()].includes(streamTimer));
        assert.equal([...timers.values()].find(timer => timer.fn.name === "captureStream").ms, 50);
        update("streamFps", 29);
        assert.equal([...timers.values()].find(timer => timer.fn.name === "captureStream").ms, 1000 / 30);
        update("toasts", false);
        members["3"] = { userId: "3" };
        plugin.flux.VOICE_STATE_UPDATES();
        await tick();
        assert.ok(!messages.some(message => message.t === "toast"));
        update("toasts", true);
        update("nameRemovalPattern", "^Nick");
        update("nameRemovalRegex", true);
        await tick();
        assert.equal(messages.at(-1).users.find(user => user.id === "3").name, "name");
        delete members["3"];
        plugin.flux.VOICE_STATE_UPDATES();
        assert.equal(messages.at(-1).t, "toast");
        assert.equal(messages.at(-1).text, "name left");
        // Invalid saved appearance values use effective defaults, not rewritten settings.
        update("accentColor", "bad");
        await tick();
        assert.equal(messages.at(-1).config.accent, "#23a55a");
        assert.equal(store.accentColor, "bad");
        update("port", "12345");
        assert.deepEqual(calls.at(-1), ["port", 12345]);
        epoch = 2;
        await tick();
        // Diagnostics expose effective settings and snapshot readiness, not images.
        const originalLog = console.log;
        let report;
        try {
            console.log = () => {};
            report = debugWindow.VencOverlayDebug();
        } finally {
            console.log = originalLog;
        }
        assert.deepEqual(report.connection, { port: 12345, epoch: 2, snapshotReady: true });
        assert.deepEqual(report.settings, settingsModule.readSettings(store));
        update("port", "0");
        assert.deepEqual(calls.at(-1), ["port", 6889]);
        assert.equal(store.port, "0");
        plugin.stop();
        const stopped = calls.length;
        update("port", 12345);
        update("streamFps", 5);
        update("style", "discord");
        assert.equal(calls.length, stopped);
        assert.equal(timers.size, 0);
        assert.equal(debugWindow.VencOverlayDebug, undefined);
        plugin.start();
        assert.deepEqual(calls.at(-1), ["start", 12345]);
        assert.ok([...timers.values()].some(timer => timer.ms === 1000 / 5));
        plugin.stop();
        return;
    }
    if (voiceTests) {
        const states = () => messages.filter(message => message.t === "state");
        const toasts = () => messages.filter(message => message.t === "toast");
        const last = () => states().at(-1);
        assert.deepEqual(last().users.map(user => user.id), ["self", "2"]);
        assert.equal(last().users[1].name, "Zoë");
        assert.equal(last().users[0].avatar, "https://cdn.discordapp.com/embed/avatars/0.png");
        assert.equal(last().users[1].avatar, "https://cdn.discordapp.com/avatars/123/abcdef.png?size=128");
        assert.equal(toasts().length, 0);
        // Unknown users and explicit events from another channel are ignored.
        const before = calls.length;
        plugin.flux.SPEAKING({ userId: "unknown", speakingFlags: 1 });
        plugin.flux.SPEAKING({ userId: "2", speakingFlags: 1, channelId: "other" });
        assert.equal(calls.length, before);
        plugin.flux.SPEAKING({ userId: "2", speakingFlags: 1 });
        assert.deepEqual(messages.at(-1), { t: "speaking", id: "2", on: true });
        members["3"] = { userId: "3", selfMute: true, selfDeaf: true, selfVideo: true, selfStream: true };
        plugin.flux.VOICE_STATE_UPDATES();
        plugin.flux.VOICE_STATE_UPDATES();
        assert.equal(toasts().length, 1);
        assert.equal(toasts()[0].text, "Nickname joined");
        assert.equal(toasts()[0].avatar, "https://cdn.discordapp.com/guilds/456/users/789/avatars/a_abcdef.png?size=128");
        // New members' speaking activity belongs in the next snapshot.
        plugin.flux.SPEAKING({ userId: "3", speakingFlags: 1 });
        await tick();
        assert.ok(last().users.find(user => user.id === "3").speaking);
        assert.equal(last().users.find(user => user.id === "3").avatar, toasts()[0].avatar);
        delete members["2"];
        plugin.flux.VOICE_STATE_UPDATES();
        assert.equal(toasts().at(-1).text, "Zoë left");
        members["2"] = { userId: "2" };
        plugin.flux.VOICE_STATE_UPDATES();
        await tick();
        assert.equal(last().users.find(user => user.id === "2").speaking, false);
        const capture = () => [...timers.values()].find(timer => timer.fn.name === "captureStream").fn();
        await capture();
        assert.equal(frameCalls.length, 0); // Webcam activity does not produce frames.
        store.showStreams = true;
        store.streamWidth = 640;
        const selectStream = (channel, rtcId) => {
            const streamKey = `guild:g:${channel}:3`;
            rtcParticipants = [{ type: 0, id: streamKey, streamId: rtcId, stream: { ownerId: "3", channelId: channel } }];
            videos = [{ ...cameraVideo("3"), parentElement: { "__reactFiber$test": { memoizedProps: { streamKey, streamId: rtcId } } } }];
        };
        selectStream("1", "43");
        await capture();
        await tick();
        await capture();
        assert.deepEqual(frameCalls, [["stream:guild:g:1:3:43", 640, 360, 1]]);
        let resolveCopy;
        deferredCopy = new Promise(resolve => { resolveCopy = resolve; });
        videos[0].srcObject.copy = () => deferredCopy;
        const pendingFrame = capture();
        await new Promise(resolve => setImmediate(resolve));
        // Switching channels clears speaking even for a shared participant and
        // prevents an already copying frame from crossing into the new call.
        let resolveSend;
        deferredSend = new Promise(resolve => { resolveSend = resolve; });
        plugin.flux.USER_UPDATE();
        const pendingSnapshot = tick();
        await Promise.resolve();
        assert.equal(last().channel.id, "1");
        const toastCount = toasts().length;
        channelId = "4";
        members = { self: { userId: "self" }, "3": { userId: "3", selfStream: true } };
        selectStream("4", "44");
        plugin.flux.VOICE_CHANNEL_SELECT();
        plugin.flux.SPEAKING({ userId: "3", speakingFlags: 1, channelId: "1" });
        assert.equal(toasts().length, toastCount);
        resolveSend(true);
        await pendingSnapshot;
        deferredSend = null;
        await tick();
        assert.equal(last().channel.id, "4");
        assert.equal(last().users.find(user => user.id === "3").speaking, false);
        resolveCopy();
        await pendingFrame;
        deferredCopy = null;
        assert.equal(frameCalls.length, 1);
        await capture();
        assert.deepEqual(frameCalls.at(-1), ["stream:guild:g:4:3:44", 640, 360, 1]);
        assert.equal(frameCalls.length, 2);
        // Missing voice store must not produce spurious leave/join events.
        members = undefined;
        plugin.flux.RTC_CONNECTION_STATE();
        await tick();
        assert.equal(last().channel, null);
        members = { self: { userId: "self" }, missing: { userId: "missing" } };
        plugin.flux.VOICE_STATE_UPDATES();
        await tick();
        assert.equal(last().users[1].name, "Unknown");
        assert.equal(last().users[1].avatar, null);
        assert.equal(toasts().length, toastCount);
        store.showSelf = false;
        definitions.showSelf.onChange();
        await tick();
        assert.deepEqual(last().users.map(user => user.id), ["missing"]);
        // Selection can lag behind the local user's departure.
        delete members.self;
        plugin.flux.VOICE_STATE_UPDATES();
        await tick();
        assert.equal(last().channel, null);
        assert.equal(toasts().length, toastCount);
        plugin.stop();
        members.self = { userId: "self" };
        plugin.start();
        epoch = 2;
        await tick();
        assert.equal(last().channel.id, "4");
        assert.equal(toasts().length, toastCount);
        plugin.stop();
        assert.equal(timers.size, 0);
        return;
    }
    plugin.flux.SPEAKING({ userId: "2", speakingFlags: 1 });
    assert.deepEqual(calls.at(-1), ["send", "speaking", 1]);
    await tick();
    assert.deepEqual(calls.at(-1), ["send", "speaking", 1]);
    epoch = null;
    await tick();
    plugin.flux.SPEAKING({ userId: "2", speakingFlags: 0 });
    assert.deepEqual(calls.at(-1), ["send", "speaking", 1]);
    epoch = 2;
    await tick();
    assert.deepEqual(calls.at(-1), ["send", "state", 2]);
    let resolveStatus;
    deferredStatus = new Promise(resolve => { resolveStatus = resolve; });
    const pending = tick();
    definitions.port.onChange(12345);
    assert.deepEqual(calls.at(-1), ["port", 12345]);
    resolveStatus(2);
    await pending;
    assert.deepEqual(calls.at(-1), ["port", 12345]);
    deferredStatus = null;
    epoch = 3;
    await tick();
    assert.deepEqual(calls.at(-1), ["send", "state", 3]);
    deferredStatus = new Promise(resolve => { resolveStatus = resolve; });
    const pendingStop = tick();
    plugin.stop();
    assert.equal(timers.size, 0);
    resolveStatus(4);
    await pendingStop;
    assert.deepEqual(calls.at(-1), ["disconnect"]);
    definitions.port.onChange(6889);
    plugin.flux.SPEAKING({ userId: "2", speakingFlags: 1 });
    assert.deepEqual(calls.at(-1), ["disconnect"]);
}

function voice() {
    const tracker = new voiceModule.VoiceTracker(id => ({ name: id === "2" ? "Zoë" : id, avatar: null }));
    const channel = { id: "1", name: "Call", guild: "Guild", icon: null };
    const self = { userId: "self", selfVideo: true };
    const other = { userId: "2", mute: true, selfDeaf: true, selfVideo: true, selfStream: true };
    const snapshot = (showSelf = true) => tracker.snapshot(preferences, "guild", showSelf);
    assert.deepEqual(tracker.observe(channel, { self, other }, "self", "guild"), []);
    assert.deepEqual(snapshot().users.map(user => user.id), ["self", "2"]);
    assert.equal(snapshot().users[1].serverMuted, true);
    assert.equal(snapshot().users[1].deaf, true);
    assert.equal(snapshot().users[1].live, true);
    const beforeCamera = snapshot();
    const beforeRevision = tracker.revision;
    tracker.observe(channel, { self, other: { ...other, selfVideo: false } }, "self", "guild");
    assert.deepEqual(snapshot(), beforeCamera);
    assert.equal(tracker.revision, beforeRevision);
    assert.equal(tracker.updateSpeaking("unknown", true), null);
    assert.equal(tracker.updateSpeaking("2", true, "other"), null);
    assert.deepEqual(tracker.updateSpeaking("2", true), { t: "speaking", id: "2", on: true });
    assert.equal(tracker.updateSpeaking("2", true), null);
    const session = tracker.session;
    const revision = tracker.revision;
    assert.deepEqual(tracker.observe(channel, { self }, "self", "guild"), [{ t: "toast", kind: "leave", text: "Zoë left", avatar: null }]);
    assert.equal(tracker.session, session);
    assert.ok(tracker.revision > revision);
    assert.deepEqual(tracker.observe(channel, { self, other }, "self", "guild"), [{ t: "toast", kind: "join", text: "Zoë joined", avatar: null }]);
    assert.equal(snapshot().users[1].speaking, false);
    // Duplicate/incomplete snapshots cannot generate membership notifications.
    assert.deepEqual(tracker.observe(channel, { self, malformed: null }, "self", "guild"), []);
    assert.deepEqual(tracker.observe(channel, { self, other, duplicate: other }, "self", "guild"), []);
    assert.deepEqual(tracker.observe(channel, { self, other }, "self", "guild"), []);
    tracker.updateSpeaking("2", true);
    assert.deepEqual(tracker.observe({ ...channel, id: "2" }, { self, other }, "self", "guild"), []);
    assert.ok(tracker.session > session);
    assert.equal(snapshot().users[1].speaking, false);
    assert.deepEqual(tracker.observe(channel, undefined, "self", "guild"), []);
    assert.equal(snapshot().channel, null);
    assert.deepEqual(snapshot().users, []);
    assert.deepEqual(tracker.observe(channel, { other }, "self", "guild"), []);
    assert.equal(snapshot().channel, null);
    assert.deepEqual(tracker.observe(channel, { self, other }, "self", "guild"), []);
    tracker.reset();
    assert.deepEqual(snapshot().users, []);
    assert.equal(tracker.updateSpeaking("2", true), null);
}

class TestMediaStream {
    constructor(width, height) {
        this.width = width;
        this.height = height;
        this.format = "I420";
        this.clones = [];
        this.readers = [];
        this.frames = [];
        this.copy = async () => {};
        this.nextFrame = async () => {
            const frame = {
                format: this.format,
                visibleRect: { width: this.width, height: this.height },
                closed: false,
                copyTo: async (pixels, options) => {
                    frame.pixels = pixels;
                    frame.layout = options.layout;
                    await this.copy();
                },
                close: () => { frame.closed = true; },
            };
            this.frames.push(frame);
            return { value: frame, done: false };
        };
        this.track = {
            readyState: "live",
            clone: () => {
                const clone = { source: this, stopped: false, stop: () => { clone.stopped = true; } };
                this.clones.push(clone);
                return clone;
            },
        };
    }
    getVideoTracks() { return [this.track]; }
}

global.OffscreenCanvas = class {
    constructor(width, height) {
        this.width = width;
        this.height = height;
    }
    getContext(type, options) {
        assert.equal(type, "2d");
        assert.equal(options.alpha, false);
        return {
            drawImage: (frame, x, y, width, height) => {
                assert.deepEqual([x, y, width, height], [0, 0, this.width, this.height]);
                assert.equal(frame.closed, false);
                frame.resized = [width, height];
            },
            getImageData: (x, y, width, height) => {
                assert.deepEqual([x, y, width, height], [0, 0, this.width, this.height]);
                return { data: new Uint8ClampedArray(width * height * 4) };
            },
        };
    }
};

global.MediaStream = TestMediaStream;
global.MediaStreamTrackProcessor = class {
    constructor({ track, maxBufferSize }) {
        assert.equal(maxBufferSize, 1);
        const { source } = track;
        let cancelRead;
        const reader = {
            cancelled: false,
            released: false,
            read: () => Promise.race([
                source.nextFrame(),
                new Promise(resolve => { cancelRead = resolve; }),
            ]),
            cancel: async () => {
                reader.cancelled = true;
                cancelRead?.({ done: true });
            },
            releaseLock: () => { reader.released = true; },
        };
        source.readers.push(reader);
        this.readable = { getReader: () => reader };
    }
};

function cameraVideo(tile, width = 640, height = 360) {
    return {
        tile, videoWidth: width, videoHeight: height, readyState: 2,
        isConnected: true, paused: false, ended: false, srcObject: new TestMediaStream(width, height), currentSrc: "",
        closest() { return this.tile === null ? null : { getAttribute: () => this.tile }; },
    };
}

switch (process.argv[3]) {
    case "stream-renderer": renderer(false, false, true).catch(error => { console.error(error); process.exitCode = 1; }); break;
    case "stream": streamCapture().catch(error => { console.error(error); process.exitCode = 1; }); break;
    case "settings-renderer": renderer(false, true).catch(error => { console.error(error); process.exitCode = 1; }); break;
    case "wire": wire(); break;
    case "boundaries": boundaries(); break;
    case "voice": voice(); break;
    case "voice-renderer": renderer(true).catch(error => { console.error(error); process.exitCode = 1; }); break;
    case "renderer": renderer().catch(error => { console.error(error); process.exitCode = 1; }); break;
    case "reconnect": reconnect().catch(error => { console.error(error); process.exitCode = 1; }); break;
    case "lifecycle": lifecycle(); break;
    case "binary-native": binaryNative().catch(error => { console.error(error); process.exitCode = 1; }); break;
    case "native": native().catch(error => { console.error(error); process.exitCode = 1; }); break;
    default: throw new Error("Unknown test mode");
}

async function streamCapture() {
    const { discoverStream, StreamCapture } = streamModule;
    const owner = "42";
    const key = "guild:g:c:42";
    const rtcId = "43";
    const participant = { type: 0, id: key, streamId: rtcId, stream: { ownerId: owner, channelId: "c" } };
    const video = {
        isConnected: true, paused: false, ended: false, readyState: 4,
        videoWidth: 592, videoHeight: 388, srcObject: new TestMediaStream(592, 388),
        closest: () => ({ getAttribute: () => owner }),
        parentElement: {
            "__reactFiber$test": { memoizedProps: {}, return: {
                memoizedProps: { streamId: rtcId }, return: {
                    memoizedProps: { streamId: rtcId, streamKey: key }, return: null,
                },
            } },
        },
    };
    const camera = { ...video, parentElement: null };
    const find = (participants = [participant], videos = [camera, video], channel = "c", self = "self", member = () => true) =>
        discoverStream(participants, videos, channel, self, member);
    assert.equal(find().video, video);
    assert.equal(find().owner, owner);
    assert.equal(find([{ ...participant, streamId: undefined }]), null);
    assert.equal(find([{ ...participant, streamId: "44" }]), null);
    assert.equal(find([participant], [camera]), null);
    assert.equal(find([participant], [video], "other"), null);
    assert.equal(find([participant], [video], "c", owner), null);
    assert.equal(find([participant], [video], "c", "self", () => false), null);
    const calls = [];
    let selected = find();
    let allowed = true;
    let current = true;
    const capture = new StreamCapture();
    const source = video.srcObject;
    const request = {
        selection: selected, width: 640, current: () => current, select: () => selected,
        canSend: async () => allowed,
        send: async (bytes, w, h) => { calls.push([bytes.length, w, h]); return true; },
    };
    allowed = false;
    await capture.capture(request);
    assert.equal(source.clones.length, 0);
    allowed = true;
    await capture.capture(request);
    assert.deepEqual(calls, [[344544, 592, 388]]);
    assert.deepEqual(source.frames[0].layout, [
        { offset: 0, stride: 592 },
        { offset: 229696, stride: 296 },
        { offset: 287120, stride: 296 },
    ]);
    assert.equal(source.frames[0].closed, true);
    await capture.capture(request);
    assert.equal(source.clones.length, 1);
    assert.equal(source.frames[0].pixels, source.frames[1].pixels);
    allowed = false;
    await capture.capture(request);
    assert.equal(source.frames.length, 2);
    allowed = true;
    // Resolution changes resize the buffer without restarting the track.
    source.width = 639;
    source.height = 361;
    await capture.capture(request);
    assert.deepEqual(calls.at(-1), [639 * 361 + 2 * 320 * 181, 639, 361]);
    assert.deepEqual(source.frames.at(-1).layout, [
        { offset: 0, stride: 639 },
        { offset: 639 * 361, stride: 320 },
        { offset: 639 * 361 + 320 * 181, stride: 320 },
    ]);
    assert.equal(source.clones.length, 1);
    source.format = "I444";
    await capture.capture(request);
    assert.equal(calls.length, 3);
    assert.equal(source.frames.at(-1).closed, true);
    source.format = "I420";
    source.width = 3840;
    source.height = 3840;
    await capture.capture(request);
    assert.equal(calls.length, 3);
    assert.equal(source.frames.at(-1).closed, true);
    source.width = 3841;
    source.height = 1;
    await capture.capture(request);
    assert.equal(calls.length, 3);
    source.width = 592;
    source.height = 388;
    let finish;
    source.copy = () => new Promise(resolve => { finish = resolve; });
    const pending = capture.capture(request);
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(typeof finish, "function");
    await capture.capture(request);
    selected = null;
    capture.clear();
    finish();
    await pending;
    assert.equal(calls.length, 3);
    assert.equal(source.frames.at(-1).closed, true);
    assert.equal(source.clones[0].stopped, true);
    assert.equal(source.readers[0].cancelled, true);
    assert.equal(source.readers[0].released, true);
    assert.equal(source.track.readyState, "live");
    source.copy = async () => {};
    selected = find();
    await capture.capture(request);
    assert.equal(calls.length, 4);
    // A stalled read must be cancelled when the source changes.
    source.nextFrame = () => new Promise(() => {});
    const stalled = capture.capture(request);
    await new Promise(resolve => setImmediate(resolve));
    const replacement = new TestMediaStream(360, 640);
    video.srcObject = replacement;
    await capture.capture(request);
    await stalled;
    assert.equal(source.clones.at(-1).stopped, true);
    await capture.capture(request);
    assert.deepEqual(calls.at(-1), [345600, 360, 640]);
    // Failed copies close the frame and release the cloned track.
    replacement.copy = async () => { throw new Error("copy failed"); };
    await assert.rejects(capture.capture(request), /copy failed/);
    assert.equal(replacement.frames.at(-1).closed, true);
    assert.equal(replacement.clones.at(-1).stopped, true);
    replacement.copy = async () => {};
    await capture.capture(request);
    assert.equal(calls.length, 6);
    current = false;
    await capture.capture(request);
    assert.equal(calls.length, 6);
    assert.equal(replacement.clones.at(-1).stopped, true);
    current = true;
    // A missing experimental browser API cannot break voice state handling.
    const processor = global.MediaStreamTrackProcessor;
    delete global.MediaStreamTrackProcessor;
    await capture.capture(request);
    global.MediaStreamTrackProcessor = processor;
    assert.equal(calls.length, 6);
    const stream = streamModule.streamState(selected);
    assert.deepEqual(stream, { id: `stream:${key}:${rtcId}`, owner });
    assert.ok(streamModule.sameStream(stream, { ...stream }));
    assert.ok(!streamModule.sameStream(stream, { ...stream, id: "stream:other" }));
    assert.ok(p.serialiseControl({ ...state, stream }));
    assert.equal(p.serialiseControl({ ...state, stream: { id: "wrong", owner } }), null);
    assert.equal(p.serialiseControl({ ...state, stream: { id: "stream:test", owner: 42 } }), null);
    const formats = new StreamCapture();
    const delivered = [];
    const formatRequest = { ...request, selection: selected,
        send: async (bytes, w, h, format) => { delivered.push([bytes.length, w, h, format]); return true; },
    };
    replacement.width = 3;
    replacement.height = 3;
    for (const [format, size, expectedLayout] of [
        ["I420", 17, [{offset: 0, stride: 3}, {offset: 9, stride: 2}, {offset: 13, stride: 2}]],
        ...["BGRX", "BGRA", "RGBX", "RGBA"].map(format => [format, 36, [{offset: 0, stride: 12}]]),
        ["NV12", 17, [{offset: 0, stride: 3}, {offset: 9, stride: 4}]],
        ["I420A", 26, [{offset: 0, stride: 3}, {offset: 9, stride: 2}, {offset: 13, stride: 2}, {offset: 17, stride: 3}]],
    ]) {
        replacement.format = format;
        await formats.capture(formatRequest);
        assert.deepEqual(delivered.at(-1), [size, 3, 3, format]);
        assert.deepEqual(replacement.frames.at(-1).layout, expectedLayout);
        assert.equal(replacement.frames.at(-1).closed, true);
    }
    replacement.format = "BGRX";
    replacement.width = 2560;
    replacement.height = 1392;
    await formats.capture(formatRequest);
    assert.deepEqual(delivered.at(-1), [890880, 640, 348, "RGBA"]);
    assert.deepEqual(replacement.frames.at(-1).resized, [640, 348]);
    assert.equal(replacement.frames.at(-1).pixels, undefined);
    formatRequest.width = 320;
    await formats.capture(formatRequest);
    assert.deepEqual(delivered.at(-1), [222720, 320, 174, "RGBA"]);
    replacement.width = 3840;
    replacement.height = 2160;
    await formats.capture(formatRequest);
    assert.deepEqual(delivered.at(-1), [230400, 320, 180, "RGBA"]);
    replacement.width = 2160;
    replacement.height = 3840;
    await formats.capture(formatRequest);
    assert.deepEqual(delivered.at(-1), [728320, 320, 569, "RGBA"]);
    replacement.width = 3840;
    replacement.height = 2161;
    await formats.capture(formatRequest);
    assert.equal(delivered.length, 11);
    assert.equal(replacement.frames.at(-1).closed, true);
    formats.clear();
}
