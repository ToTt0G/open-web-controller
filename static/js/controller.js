/**
 * Open Web Controller — phone controller.
 *
 * Latency rules this file follows (keep them when editing):
 *  - WebSocket first (polling only as a fallback when WebSocket is blocked).
 *  - Button and trigger press/release are emitted synchronously inside the pointer handler,
 *    before any visual or haptic work. Never throttled, never awaited, no acks.
 *  - Stick (and trigger slide) moves are coalesced per animation frame, latest value wins, skipped
 *    when the change is under 0.01, and every control that moved goes out in ONE volatile emit
 *    ({type:'batch', inputs:[...]} when more than one), because back-to-back volatile emits are dropped.
 *  - A release always sends an exact 0 (non-volatile) straight away.
 *  - Move handlers never read layout: rects are cached on pointerdown.
 *  - Input is never buffered. What can't go out right now is dropped, and a reconnect starts from
 *    "everything released" (see emitInput / resync), so nothing can be replayed late and stick.
 *
 * Protocol: see .owc-contract.md.
 */
(() => {
    'use strict';

    // ------------------------------------------------------------------
    // Helpers
    // ------------------------------------------------------------------

    const $ = (sel, root = document) => root.querySelector(sel);
    const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
    const clamp = (v, lo, hi) => (v < lo ? lo : v > hi ? hi : v);
    const now = () => performance.now();

    const root = document.documentElement;
    const pad = $('#pad');
    const CFG = window.OWC_CONFIG || {};
    const SECURE = window.isSecureContext === true;
    const UA = navigator.userAgent || '';
    const IS_IOS = /iPad|iPhone|iPod/.test(UA) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
    const IS_ANDROID = /Android/i.test(UA);
    const COARSE = window.matchMedia('(pointer: coarse)').matches;
    const REDUCED = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    const store = {
        get(key, fallback) {
            try {
                const raw = localStorage.getItem(key);
                return raw === null ? fallback : JSON.parse(raw);
            } catch (e) {
                return fallback;
            }
        },
        set(key, value) {
            try { localStorage.setItem(key, JSON.stringify(value)); } catch (e) { /* private mode */ }
        },
    };

    const session = {
        get(key) { try { return sessionStorage.getItem(key); } catch (e) { return null; } },
        set(key, value) { try { sessionStorage.setItem(key, value); } catch (e) { /* ignore */ } },
    };

    // ------------------------------------------------------------------
    // Settings
    // ------------------------------------------------------------------

    const DEFAULTS = {
        left: 'stick',            // 'stick' | 'dpad' — what sits under the left thumb
        lefty: false,
        stickClick: 'doubletap',  // 'doubletap' | 'buttons' | 'off' — how L3/R3 are pressed
        scale: 100,               // 80–125 %
        deadzone: 8,              // 0–30 %
        sensitivity: 100,         // 50–150 %
        gyro: false,
        gyroInvertX: false,
        gyroInvertY: false,
        haptics: true,
        hapticStrength: 'medium', // 'light' | 'medium' | 'strong'
        theme: 'dark',            // 'dark' | 'oled' | 'light'
        latency: true,
        awake: true,
    };

    const CHOICES = {
        left: ['stick', 'dpad'],
        stickClick: ['doubletap', 'buttons', 'off'],
        hapticStrength: ['light', 'medium', 'strong'],
        theme: ['dark', 'oled', 'light'],
    };
    const RANGES = { scale: [80, 125], deadzone: [0, 30], sensitivity: [50, 150] };

    const settings = Object.assign({}, DEFAULTS);
    {
        const saved = store.get('owc.settings', {});
        if (saved && typeof saved === 'object') {
            for (const key of Object.keys(DEFAULTS)) {
                const v = saved[key];
                if (CHOICES[key]) { if (CHOICES[key].includes(v)) settings[key] = v; }
                else if (RANGES[key]) { if (Number.isFinite(v)) settings[key] = clamp(v, RANGES[key][0], RANGES[key][1]); }
                else if (typeof v === 'boolean') settings[key] = v;
            }
        }
    }

    const THEME_COLORS = { dark: '#0D1017', oled: '#000000', light: '#EEF0F4' };

    function applySettings() {
        root.dataset.left = settings.left;
        root.dataset.hand = settings.lefty ? 'left' : 'right';
        root.dataset.click = settings.stickClick;
        root.dataset.latency = settings.latency ? 'on' : 'off';
        if (settings.theme === 'dark') root.removeAttribute('data-theme');
        else root.dataset.theme = settings.theme;
        const meta = $('meta[name="theme-color"]');
        if (meta) meta.setAttribute('content', THEME_COLORS[settings.theme]);
        fitScale();
    }

    // Button size is cut back to the largest scale at which every control still fits inside its own
    // zone, so nothing can leave the screen or slide under a neighbour. Layout is read here only
    // (settings change, resize, rotation), never from an input handler.
    const FIT = [['#face', '.face-diamond'], ['#dpad', '.dpad-body'], ['#stick-left', '.stick'], ['#stick-right', '.stick']]
        .map(([zone, inner]) => [$(zone), $(zone + ' ' + inner)]);
    let scaleApplied = 0;          // percent in effect, 0 until first measured

    function fitScale() {
        const want = settings.scale / 100;
        pad.style.setProperty('--scale', String(want));
        let k = 1;
        for (const [zone, inner] of FIT) {
            // Computed sizes: exact to the sub-pixel and blind to transforms (a tilted D-pad, a moved stick).
            const ics = getComputedStyle(inner);
            const w = parseFloat(ics.width);
            const h = parseFloat(ics.height);
            if (!(w > 0 && h > 0)) continue;
            const zcs = getComputedStyle(zone);
            const r = zone.getBoundingClientRect();
            const zw = r.width - parseFloat(zcs.paddingLeft) - parseFloat(zcs.paddingRight);
            const zh = r.height - parseFloat(zcs.paddingTop) - parseFloat(zcs.paddingBottom);
            if (zw > 0 && zh > 0) k = Math.min(k, zw / w, zh / h);
        }
        const fit = k < 0.999 ? Math.max(0.5, Math.floor(want * k * 100) / 100) : want;
        if (fit !== want) pad.style.setProperty('--scale', String(fit));
        const applied = Math.round(fit * 100);
        if (applied !== scaleApplied) {
            scaleApplied = applied;
            const out = $('output[data-for="scale"]');
            if (out) out.textContent = scaleLabel();
        }
    }

    function scaleLabel() {
        return scaleApplied && scaleApplied < settings.scale ? scaleApplied + '% max' : settings.scale + '%';
    }

    function saveSettings() {
        store.set('owc.settings', settings);
    }

    // ------------------------------------------------------------------
    // Socket
    // ------------------------------------------------------------------

    // A stable id for this phone, so the server can hand back the same player slot after a reload
    // or a dropped connection without the phone ever asking for an occupied one.
    function deviceId() {
        let id = store.get('owc.device', '');
        if (typeof id === 'string' && /^[a-z0-9-]{8,64}$/i.test(id)) return id;
        try {
            if (window.crypto && crypto.randomUUID) id = crypto.randomUUID();
            else {
                const bytes = new Uint8Array(16);
                crypto.getRandomValues(bytes);
                id = Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
            }
        } catch (e) {
            id = 'd' + Date.now().toString(36) + Math.random().toString(36).slice(2, 12);
        }
        store.set('owc.device', id);
        return id;
    }

    const DEVICE = deviceId();
    let lastSlot = Number(session.get('owc.slot')) || 0;   // the slot we last held in this tab

    // WebSocket first; if it is blocked, fall through to polling within 4 s (also after reconnects).
    const socket = typeof io === 'function'
        ? io({
            transports: ['websocket', 'polling'],
            tryAllTransports: true,
            upgrade: false,
            timeout: 4000,
            reconnectionDelay: 250,
            reconnectionDelayMax: 2000,
            auth: (cb) => cb({ device: DEVICE, slot: lastSlot || null }),
        })
        : null;

    /** True only while a packet written now goes straight onto the wire. */
    function linkOpen() {
        if (!socket || !socket.connected) return false;
        const engine = socket.io && socket.io.engine;
        return !!engine && engine.readyState === 'open';
    }

    /**
     * The one place input leaves the phone. Input is never queued: a press that can't go out now is
     * dropped. Socket.IO would otherwise park it in sendBuffer (also when the heartbeat has just
     * expired but the close hasn't run yet) and replay it after the reconnect, with no release behind it.
     */
    function emitInput(payload, isVolatile) {
        if (!linkOpen()) return;
        // A reliable emit (button/trigger press) briefly makes the transport unwritable, which would
        // push pending analog moves back a frame. Send them first, in the same tick.
        if (!isVolatile && frame) { cancelFlush(); flushAnalog(); }
        if (isVolatile) { socket.volatile.emit('input', payload); return; }
        const parked = socket.sendBuffer.length;
        socket.emit('input', payload);
        if (socket.sendBuffer.length > parked) socket.sendBuffer.length = parked;   // it was buffered: drop it
    }

    /**
     * First thing sent after a reconnect: everything released, then whatever is really held right now
     * (a finger that went down while the link was away). The PC never keeps a state the phone doesn't show.
     * Two packets because the server reads at most 16 items per batch.
     */
    const BUTTON_KEYS = ['a', 'b', 'x', 'y', 'up', 'down', 'left', 'right', 'start', 'back', 'guide', 'lb', 'rb', 'ls', 'rs'];
    function resync() {
        emitInput({ type: 'batch', inputs: BUTTON_KEYS.map((button) => ({ type: 'button', button, pressed: false })) }, false);
        emitInput({
            type: 'batch',
            inputs: [
                { type: 'stick', stick: 'left', x: 0, y: 0 }, { type: 'stick', stick: 'right', x: 0, y: 0 },
                { type: 'trigger', trigger: 'left', value: 0 }, { type: 'trigger', trigger: 'right', value: 0 },
            ],
        }, false);
        for (const key of heldBy.keys()) emitInput({ type: 'button', button: key, pressed: true }, false);
        for (const name of ['left', 'right']) {
            const s = sticks[name];
            const t = triggers[name];
            s.sentX = s.sentY = 0; t.sent = 0;
            s.dirty = t.dirty = true;
        }
        queueFrame();
    }

    // ------------------------------------------------------------------
    // Haptics
    // ------------------------------------------------------------------

    const canVibrate = typeof navigator.vibrate === 'function';
    const TAP_MS = { light: 6, medium: 12, strong: 22 };
    const STRENGTH = { light: 0.55, medium: 0.8, strong: 1 };

    function haptic(kind) {
        if (!canVibrate || !settings.haptics) return;
        const base = TAP_MS[settings.hapticStrength] || 12;
        try { navigator.vibrate(kind === 'edge' ? base + 10 : base); } catch (e) { /* ignore */ }
    }

    // Rumble from the game. Vibration has no amplitude, so intensity becomes a duty cycle.
    const rumbleGlow = $('#rumble-glow');
    let rumbleTimer = 0;
    let rumbleStop = 0;

    function stopRumble() {
        clearInterval(rumbleTimer);
        clearTimeout(rumbleStop);
        rumbleTimer = 0;
        rumbleGlow.style.opacity = '0';
        if (canVibrate) { try { navigator.vibrate(0); } catch (e) { /* ignore */ } }
    }

    function startRumble(large, small) {
        const level = clamp(Math.max(large, small * 0.6), 0, 1) * (STRENGTH[settings.hapticStrength] || 0.8);
        clearInterval(rumbleTimer);
        clearTimeout(rumbleStop);
        rumbleTimer = 0;
        if (level <= 0.02 || !settings.haptics) { stopRumble(); return; }

        rumbleGlow.style.opacity = String(0.25 + level * 0.6);
        const on = Math.round(12 + 38 * level);
        const off = Math.round(34 * (1 - level));
        const pattern = [];
        for (let t = 0; t < 240; t += on + off) { pattern.push(on); pattern.push(off); }
        const buzz = () => { if (canVibrate) { try { navigator.vibrate(pattern); } catch (e) { /* ignore */ } } };
        buzz();
        rumbleTimer = setInterval(buzz, 230);
        // Games that never send a stop should not buzz forever.
        rumbleStop = setTimeout(stopRumble, 6000);
    }

    // ------------------------------------------------------------------
    // Buttons: reference-counted so touch, keyboard and double-tap can overlap safely
    // ------------------------------------------------------------------

    const keyEls = new Map();      // key -> elements that light up
    const heldBy = new Map();      // key -> Set of sources holding it
    const sourceKeys = new Map();  // source -> Set of keys it holds
    const EMPTY = new Set();
    const dpadBody = $('#dpad-body');

    for (const el of $$('[data-key]')) {
        const key = el.dataset.key;
        if (!keyEls.has(key)) keyEls.set(key, []);
        keyEls.get(key).push(el);
    }
    keyEls.get('ls').push($('#stick-left'));
    keyEls.get('rs').push($('#stick-right'));

    function paintKey(key, down) {
        const els = keyEls.get(key);
        if (els) {
            for (const el of els) el.classList.toggle(el.classList.contains('stick-zone') ? 'is-click' : 'is-down', down);
        }
        if (key === 'up' || key === 'down' || key === 'left' || key === 'right') {
            const tx = (heldBy.has('up') ? 1 : 0) - (heldBy.has('down') ? 1 : 0);
            const ty = (heldBy.has('right') ? 1 : 0) - (heldBy.has('left') ? 1 : 0);
            dpadBody.style.transform = tx || ty ? `rotateX(${tx * 9}deg) rotateY(${ty * 9}deg)` : '';
        }
    }

    function pressKey(key, source) {
        let holders = heldBy.get(key);
        if (!holders) { holders = new Set(); heldBy.set(key, holders); }
        const wasUp = holders.size === 0;
        holders.add(source);
        if (wasUp) {
            emitInput({ type: 'button', button: key, pressed: true }, false); // emit first, always
            paintKey(key, true);
            haptic('tap');
        }
    }

    function releaseKey(key, source, silent) {
        const holders = heldBy.get(key);
        if (!holders) return;
        holders.delete(source);
        if (holders.size === 0) {
            heldBy.delete(key);
            if (!silent) emitInput({ type: 'button', button: key, pressed: false }, false);
            paintKey(key, false);
        }
    }

    /** Declare the full set of keys one source (a finger, a keyboard key) is holding right now. */
    function setSource(source, keys) {
        const prev = sourceKeys.get(source) || EMPTY;
        const next = keys && keys.length ? new Set(keys) : EMPTY;
        for (const key of prev) if (!next.has(key)) releaseKey(key, source);
        for (const key of next) if (!prev.has(key)) pressKey(key, source);
        if (next.size) sourceKeys.set(source, next);
        else sourceKeys.delete(source);
    }

    // ------------------------------------------------------------------
    // Analog: sticks and triggers
    // ------------------------------------------------------------------

    const EPS = 0.01;
    const sticks = {
        left: { touch: [0, 0], keys: [0, 0], gyro: [0, 0], sentX: 0, sentY: 0, dirty: false },
        right: { touch: [0, 0], keys: [0, 0], gyro: [0, 0], sentX: 0, sentY: 0, dirty: false },
    };
    const triggers = {
        left: { touch: 0, key: 0, sent: 0, dirty: false, fill: $('#lt .trigger-fill'), el: $('#lt') },
        right: { touch: 0, key: 0, sent: 0, dirty: false, fill: $('#rt .trigger-fill'), el: $('#rt') },
    };
    let frame = 0;          // 0 = idle, -1 = microtask flush queued, >0 = rAF id
    let lastFlushAt = -1e9;

    function stickValue(s) {
        let x = s.touch[0] + s.keys[0] + s.gyro[0];
        let y = s.touch[1] + s.keys[1] + s.gyro[1];
        const mag = Math.hypot(x, y);
        if (mag > 1) { x /= mag; y /= mag; }
        return [Math.round(x * 1000) / 1000, Math.round(y * 1000) / 1000];
    }

    /** Immediate path, used on release: an exact centre always goes out reliably, right now. */
    function sendStick(name, force) {
        const s = sticks[name];
        const [x, y] = stickValue(s);
        if (x === 0 && y === 0) {
            s.dirty = false;                       // drops any pending move for this stick
            if (s.sentX !== 0 || s.sentY !== 0 || force) {
                s.sentX = 0; s.sentY = 0;
                emitInput({ type: 'stick', stick: name, x: 0, y: 0 }, false);
            }
            return;
        }
        s.dirty = true;                            // still deflected by another source: next frame
        queueFrame();
    }

    function triggerValue(t) {
        return Math.round(Math.max(t.touch, t.key) * 1000) / 1000;
    }

    /** Immediate path, used for trigger press and release: reliable, never waits for a frame. */
    function sendTrigger(name) {
        const t = triggers[name];
        t.dirty = false;
        const v = triggerValue(t);
        if (v === t.sent) return;
        t.sent = v;
        emitInput({ type: 'trigger', trigger: name, value: v }, false);
    }

    /** Volatile packets are silently dropped while the transport is mid-write. Ask before sending. */
    function canSendVolatile() {
        const engine = socket && socket.io && socket.io.engine;
        return !!(socket && socket.connected && engine && engine.transport && engine.transport.writable);
    }

    /**
     * Once per animation frame: gather every analog control that moved and send them in ONE packet.
     * (Several volatile emits in a row lose all but the first.) A value only counts as sent after it
     * was really written; otherwise it stays pending and the latest value goes out next frame.
     */
    function flushAnalog() {
        frame = 0;
        const inputs = [];
        let reliable = false;

        for (const name of ['left', 'right']) {
            const s = sticks[name];
            if (!s.dirty) continue;
            const v = stickValue(s);
            const centre = v[0] === 0 && v[1] === 0;
            const changed = centre
                ? (s.sentX !== 0 || s.sentY !== 0)
                : (Math.abs(v[0] - s.sentX) >= EPS || Math.abs(v[1] - s.sentY) >= EPS);
            if (!changed) { s.dirty = false; continue; }
            if (centre) reliable = true;
            inputs.push({ type: 'stick', stick: name, x: v[0], y: v[1] });
        }
        for (const name of ['left', 'right']) {
            const t = triggers[name];
            if (!t.dirty) continue;
            const v = triggerValue(t);
            const changed = v === 0 ? t.sent !== 0 : Math.abs(v - t.sent) >= EPS;
            if (!changed) { t.dirty = false; continue; }
            if (v === 0) reliable = true;
            inputs.push({ type: 'trigger', trigger: name, value: v });
        }
        if (inputs.length === 0) return;
        lastFlushAt = performance.now();

        if (!linkOpen()) {
            // Offline: nothing is queued. releaseAll() resets the sent values when the socket drops.
            sticks.left.dirty = sticks.right.dirty = triggers.left.dirty = triggers.right.dirty = false;
            return;
        }
        if (!reliable && !canSendVolatile()) { frame = requestAnimationFrame(flushAnalog); return; }   // never spin microtasks   // keep pending, retry next frame

        emitInput(inputs.length === 1 ? inputs[0] : { type: 'batch', inputs }, !reliable);

        for (const input of inputs) {
            if (input.type === 'stick') {
                const s = sticks[input.stick];
                s.sentX = input.x; s.sentY = input.y; s.dirty = false;
            } else {
                const t = triggers[input.trigger];
                t.sent = input.value; t.dirty = false;
            }
        }
    }

    /**
     * Leading edge: if nothing went out in the last frame, flush in a microtask (still coalesces every
     * change from the same event) instead of waiting ~8 ms on average for the next animation frame.
     * Under continuous movement this settles into one flush per frame.
     */
    function queueFrame() {
        if (frame) return;
        if (performance.now() - lastFlushAt >= 16) {
            frame = -1;
            queueMicrotask(() => { if (frame === -1) flushAnalog(); });
        } else {
            frame = requestAnimationFrame(flushAnalog);
        }
    }

    function cancelFlush() {
        if (frame > 0) cancelAnimationFrame(frame);
        frame = 0;
    }

    function queueStick(name) {
        sticks[name].dirty = true;
        queueFrame();
    }

    // ---------- Floating sticks ----------

    function makeStick(zone) {
        const name = zone.dataset.stick;
        const clickKey = name === 'left' ? 'ls' : 'rs';
        const stickEl = $('.stick', zone);
        const knob = $('.stick-knob', zone);
        const state = sticks[name];
        let pid = null;
        let ax = 0, ay = 0, maxR = 40;
        let downAt = 0, downX = 0, downY = 0, travelled = 0;
        let lastTapAt = -1e9, lastTapX = 0, lastTapY = 0;
        let clicking = false, atEdge = false;

        function apply(clientX, clientY) {
            const dx = clientX - ax;
            const dy = clientY - ay;
            const dist = Math.hypot(dx, dy);
            const k = dist > maxR ? maxR / dist : 1;
            knob.style.transform = `translate3d(${dx * k}px, ${dy * k}px, 0)`;

            let mag = Math.min(dist / maxR, 1);
            const dz = settings.deadzone / 100;
            mag = mag <= dz ? 0 : (mag - dz) / (1 - dz);
            mag = Math.min(1, mag * (settings.sensitivity / 100));
            if (dist > 0 && mag > 0) {
                state.touch[0] = (dx / dist) * mag;
                state.touch[1] = (dy / dist) * mag;
            } else {
                state.touch[0] = 0;
                state.touch[1] = 0;
            }
            queueStick(name);

            if (dist > travelled) travelled = dist;
            if (mag >= 1 && !atEdge) { atEdge = true; haptic('edge'); }
            else if (mag < 0.92) atEdge = false;
        }

        zone.addEventListener('pointerdown', (e) => {
            if (pid !== null || e.button > 0) return;
            e.preventDefault();
            pid = e.pointerId;
            try { zone.setPointerCapture(pid); } catch (err) { /* synthetic pointers */ }

            // The only layout reads happen here, never while moving.
            const rect = zone.getBoundingClientRect();
            const base = stickEl.offsetWidth || 120;
            const half = base / 2;
            maxR = base * 0.33;
            // The stick is centred exactly where the thumb landed, so a resting touch reads 0,0.
            ax = e.clientX;
            ay = e.clientY;
            // Resting centre from layout offsets (unaffected by any transform still easing back).
            const restX = rect.left + stickEl.offsetLeft + half;
            const restY = rect.top + stickEl.offsetTop + half;
            stickEl.style.transform = `translate3d(${ax - restX}px, ${ay - restY}px, 0)`;
            zone.classList.add('is-active');

            downAt = now(); downX = e.clientX; downY = e.clientY; travelled = 0; atEdge = false;
            if (settings.stickClick === 'doubletap' && downAt - lastTapAt < 320 && Math.hypot(downX - lastTapX, downY - lastTapY) < 56) {
                clicking = true;
                setSource('stickclick:' + name, [clickKey]);
            } else {
                haptic('tap');
            }
            apply(e.clientX, e.clientY);
        });

        zone.addEventListener('pointermove', (e) => {
            if (e.pointerId !== pid) return;
            apply(e.clientX, e.clientY);
        });

        function end(e) {
            if (e && e.pointerId !== pid) return;
            if (pid === null) return;
            pid = null;
            state.touch[0] = 0;
            state.touch[1] = 0;
            sendStick(name);              // centre goes out right now, not next frame
            if (clicking) { clicking = false; setSource('stickclick:' + name, null); }
            if (e && e.type === 'pointerup' && now() - downAt < 260 && travelled < maxR * 0.5) {
                lastTapAt = now(); lastTapX = downX; lastTapY = downY;
            } else {
                lastTapAt = -1e9;
            }
            knob.style.transform = '';
            stickEl.style.transform = '';
            zone.classList.remove('is-active');
        }

        zone.addEventListener('pointerup', end);
        zone.addEventListener('pointercancel', end);
        zone.addEventListener('lostpointercapture', end);
        return { reset: () => end(null) };
    }

    // ---------- Button clusters: slide between buttons, forgiving hit areas ----------

    function makeCluster(zone, measure, resolve) {
        const active = new Set();

        zone.addEventListener('pointerdown', (e) => {
            if (e.button > 0) return;
            e.preventDefault();
            try { zone.setPointerCapture(e.pointerId); } catch (err) { /* synthetic pointers */ }
            if (active.size === 0) measure();
            active.add(e.pointerId);
            setSource(zone.id + ':' + e.pointerId, resolve(e.clientX, e.clientY, true));
        });

        zone.addEventListener('pointermove', (e) => {
            if (!active.has(e.pointerId)) return;
            setSource(zone.id + ':' + e.pointerId, resolve(e.clientX, e.clientY, false));
        });

        function end(e) {
            if (!active.delete(e.pointerId)) return;
            setSource(zone.id + ':' + e.pointerId, null);
        }

        zone.addEventListener('pointerup', end);
        zone.addEventListener('pointercancel', end);
        zone.addEventListener('lostpointercapture', end);
        return { reset() { for (const id of active) setSource(zone.id + ':' + id, null); active.clear(); } };
    }

    function makeFace(zone) {
        const buttons = $$('.face-btn', zone);
        let centres = [];
        let reach = 80;

        function measure() {
            centres = buttons.map((el) => {
                const r = el.getBoundingClientRect();
                reach = r.width * 1.12;
                return { key: el.dataset.key, x: r.left + r.width / 2, y: r.top + r.height / 2 };
            });
        }

        function resolve(x, y) {
            let best = null;
            let bestD = Infinity;
            for (const c of centres) {
                const d = Math.hypot(x - c.x, y - c.y);
                if (d < bestD) { bestD = d; best = c; }
            }
            return best && bestD <= reach ? [best.key] : null;
        }

        return makeCluster(zone, measure, resolve);
    }

    function makeDpad(zone) {
        const body = $('.dpad-body', zone);
        let cx = 0, cy = 0, size = 120;

        function measure() {
            // Centre of the D-pad itself, not of its zone: portrait pins the D-pad to one end of the zone.
            // Layout offsets (not the body's own rect) so a press tilt still easing back can't skew it.
            const r = zone.getBoundingClientRect();
            size = body.offsetWidth || 120;
            cx = r.left + zone.clientLeft + body.offsetLeft + size / 2;
            cy = r.top + zone.clientTop + body.offsetTop + (body.offsetHeight || size) / 2;
        }

        function resolve(x, y, isStart) {
            const dx = x - cx;
            const dy = y - cy;
            const dist = Math.hypot(dx, dy);
            if (dist < size * 0.12) return null;
            if (isStart && dist > size * 0.85) return null;
            // Eight-way, but cardinals are wide (about 64°) and diagonals narrow (about 26°),
            // so a slightly off-centre thumb never presses two directions by accident.
            const ax = Math.abs(dx);
            const ay = Math.abs(dy);
            const keys = [];
            if (ay >= ax * 0.62) keys.push(dy < 0 ? 'up' : 'down');
            if (ax >= ay * 0.62) keys.push(dx < 0 ? 'left' : 'right');
            return keys;
        }

        return makeCluster(zone, measure, resolve);
    }

    // ---------- Single buttons (bumpers, menu row) ----------

    const HOLD_MS = 260;
    const buttonResets = [];

    function bindButton(el) {
        const key = el.dataset.key;
        // Buttons marked data-hold (Guide) only fire after a short hold: a brush never opens the system menu.
        const needsHold = el.dataset.hold === '1';
        let holdTimer = 0;
        let holdFired = false;

        el.addEventListener('pointerdown', (e) => {
            if (e.button > 0) return;
            e.preventDefault();
            try { el.setPointerCapture(e.pointerId); } catch (err) { /* synthetic pointers */ }
            const source = 'btn:' + key + ':' + e.pointerId;
            if (!needsHold) { setSource(source, [key]); return; }
            holdFired = false;
            el.classList.add('is-arming');
            clearTimeout(holdTimer);
            holdTimer = setTimeout(() => {
                holdFired = true;
                el.classList.remove('is-arming');
                setSource(source, [key]);
            }, HOLD_MS);
        });
        const end = (e) => {
            if (needsHold) {
                clearTimeout(holdTimer);
                if (el.classList.contains('is-arming')) {
                    el.classList.remove('is-arming');
                    if (!holdFired && e.type === 'pointerup') toast('Hold the Guide button to press it.', 1800);
                }
            }
            setSource('btn:' + key + ':' + e.pointerId, null);
        };
        el.addEventListener('pointerup', end);
        el.addEventListener('pointercancel', end);
        el.addEventListener('lostpointercapture', end);
        // A reset (app backgrounded, socket dropped) must also disarm a hold that hasn't fired yet.
        buttonResets.push(() => {
            clearTimeout(holdTimer);
            holdTimer = 0;
            holdFired = false;
            el.classList.remove('is-arming');
        });
    }

    /** Space / Enter on a focused control behaves like holding it (keyboard and switch access). */
    function bindFocusKeys(el, onDown, onUp) {
        let down = false;
        el.addEventListener('keydown', (e) => {
            if ((e.key === ' ' || e.key === 'Enter') && !e.repeat) { e.preventDefault(); e.stopPropagation(); down = true; onDown(); }
        });
        el.addEventListener('keyup', (e) => {
            if ((e.key === ' ' || e.key === 'Enter') && down) { e.preventDefault(); e.stopPropagation(); down = false; onUp(); }
        });
        el.addEventListener('blur', () => { if (down) { down = false; onUp(); } });
    }

    // ---------- Analog triggers ----------

    function paintTrigger(t) {
        const v = Math.max(t.touch, t.key);
        t.fill.style.transform = `scaleY(${v})`;
        t.el.classList.toggle('is-down', v > 0.02);
    }

    function setTrigger(name, source, value, immediate) {
        const t = triggers[name];
        t[source] = value;
        if (immediate) sendTrigger(name);          // press and release never wait for a frame
        else { t.dirty = true; queueFrame(); }
        paintTrigger(t);
    }

    function makeTrigger(el) {
        const name = el.dataset.trigger;
        let pid = null;
        let startY = 0;
        let travel = 110;

        el.addEventListener('pointerdown', (e) => {
            if (pid !== null || e.button > 0) return;
            e.preventDefault();
            pid = e.pointerId;
            try { el.setPointerCapture(pid); } catch (err) { /* synthetic pointers */ }
            startY = e.clientY;
            travel = Math.max(90, Math.min(window.innerHeight * 0.3, 150));
            setTrigger(name, 'touch', 1, true);
            haptic('tap');
        });

        el.addEventListener('pointermove', (e) => {
            if (e.pointerId !== pid) return;
            // Full on touch; slide down to ease off. A small slack keeps a resting finger at 1.0.
            const slide = Math.max(0, e.clientY - startY - 18);
            setTrigger(name, 'touch', clamp(1 - slide / travel, 0.04, 1), false);
        });

        const end = (e) => {
            if (e.pointerId !== pid) return;
            pid = null;
            setTrigger(name, 'touch', 0, true);
        };
        el.addEventListener('pointerup', end);
        el.addEventListener('pointercancel', end);
        el.addEventListener('lostpointercapture', end);

        bindFocusKeys(el, () => setTrigger(name, 'key', 1, true), () => setTrigger(name, 'key', 0, true));
        return { reset() { pid = null; } };
    }

    // ---------- Wire up the pad ----------

    const stickL = makeStick($('#stick-left'));
    const stickR = makeStick($('#stick-right'));
    const face = makeFace($('#face'));
    const dpad = makeDpad($('#dpad'));
    const trigL = makeTrigger($('#lt'));
    const trigR = makeTrigger($('#rt'));
    $$('.bumper[data-key], .menu-btn[data-key]').forEach(bindButton);
    $$('button[data-key]').forEach((el) => {
        const key = el.dataset.key;
        bindFocusKeys(el, () => setSource('focus:' + key, [key]), () => setSource('focus:' + key, null));
    });

    /**
     * Let go of everything. Called whenever a finger could have been lost without a pointerup:
     * app backgrounded, window blurred, socket dropped.
     * `silent` skips the emits (used when the socket is already gone).
     */
    function releaseAll(silent) {
        for (const source of Array.from(sourceKeys.keys())) {
            const keys = sourceKeys.get(source);
            sourceKeys.delete(source);
            for (const key of keys) releaseKey(key, source, silent);
        }
        stickL.reset(); stickR.reset(); face.reset(); dpad.reset(); trigL.reset(); trigR.reset();
        for (const reset of buttonResets) reset();
        for (const name of ['left', 'right']) {
            const s = sticks[name];
            s.touch[0] = s.touch[1] = s.keys[0] = s.keys[1] = s.gyro[0] = s.gyro[1] = 0;
            const t = triggers[name];
            t.touch = 0; t.key = 0;
            paintTrigger(t);
            if (silent) { s.sentX = s.sentY = 0; t.sent = 0; s.dirty = false; t.dirty = false; }
            else { sendStick(name, true); sendTrigger(name); }
        }
        heldKeyboard.clear();
    }

    // ------------------------------------------------------------------
    // Keyboard (desktop testing)
    // ------------------------------------------------------------------

    const KEY_BUTTONS = {
        KeyK: 'a', KeyL: 'b', KeyJ: 'x', KeyI: 'y',
        ArrowUp: 'up', ArrowDown: 'down', ArrowLeft: 'left', ArrowRight: 'right',
        KeyQ: 'lb', KeyE: 'rb', KeyV: 'ls', KeyN: 'rs',
        Enter: 'start', Backspace: 'back', Home: 'guide', Backquote: 'guide',
    };
    const KEY_STICKS = {
        KeyW: ['left', 0, -1], KeyS: ['left', 0, 1], KeyA: ['left', -1, 0], KeyD: ['left', 1, 0],
        KeyT: ['right', 0, -1], KeyG: ['right', 0, 1], KeyF: ['right', -1, 0], KeyH: ['right', 1, 0],
    };
    const KEY_TRIGGERS = { Digit1: 'left', KeyZ: 'left', Digit3: 'right', KeyC: 'right' };
    const heldKeyboard = new Set();

    function refreshKeyboardSticks() {
        for (const name of ['left', 'right']) {
            let x = 0, y = 0;
            for (const code of heldKeyboard) {
                const m = KEY_STICKS[code];
                if (m && m[0] === name) { x += m[1]; y += m[2]; }
            }
            const s = sticks[name];
            if (s.keys[0] !== x || s.keys[1] !== y) {
                s.keys[0] = x; s.keys[1] = y;
                const zone = $('#stick-' + name);
                const knob = $('.stick-knob', zone);
                const reach = ($('.stick', zone).offsetWidth || 120) * 0.33 / (Math.hypot(x, y) || 1);
                knob.style.transform = x || y ? `translate3d(${x * reach}px, ${y * reach}px, 0)` : '';
                zone.classList.toggle('is-keyed', !!(x || y));
                if (x === 0 && y === 0) sendStick(name);
                else queueStick(name);
            }
        }
    }

    function overlayOpen() {
        return !!$('.sheet.is-open, .dialog.is-open');
    }

    window.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') { closeTop(); return; }
        if (e.ctrlKey || e.metaKey || e.altKey || overlayOpen()) return;
        const tag = e.target && e.target.tagName;
        if (tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA') return;
        const code = e.code;
        if (!(code in KEY_BUTTONS) && !(code in KEY_STICKS) && !(code in KEY_TRIGGERS)) return;
        if ((code === 'Enter') && tag === 'BUTTON') return; // let a focused control handle it
        e.preventDefault();
        if (e.repeat || heldKeyboard.has(code)) return;
        heldKeyboard.add(code);
        if (KEY_BUTTONS[code]) setSource('kbd:' + code, [KEY_BUTTONS[code]]);
        else if (KEY_TRIGGERS[code]) setTrigger(KEY_TRIGGERS[code], 'key', 1, true);
        else refreshKeyboardSticks();
    });

    window.addEventListener('keyup', (e) => {
        const code = e.code;
        if (!heldKeyboard.delete(code)) return;
        if (KEY_BUTTONS[code]) setSource('kbd:' + code, null);
        else if (KEY_TRIGGERS[code]) setTrigger(KEY_TRIGGERS[code], 'key', 0, true);
        else refreshKeyboardSticks();
    });

    // ------------------------------------------------------------------
    // Gyro aim (tilt -> right stick)
    // ------------------------------------------------------------------

    // Orientation is handled as a rotation (quaternion), never as raw Euler angles: beta/gamma flip by
    // 180° when the phone passes upright in landscape, which used to slam the stick into a corner.
    const gyro = { listening: false, denied: false, asking: false, base: null, prev: null, rel: null, at: 0, angle: -1 };
    const gyroInput = $('#s-gyro');
    const gyroDesc = $('#gyro-desc');
    const gyroExtra = $('#gyro-extra');
    const gyroSupported = SECURE && typeof window.DeviceOrientationEvent !== 'undefined' && (COARSE || IS_IOS || IS_ANDROID);
    const RAD = Math.PI / 180;
    const GYRO_LEASH = 60;      // degrees the reference pose may trail behind the phone

    /** Device attitude as a unit quaternion [w, x, y, z] (W3C order: Z alpha, X beta, Y gamma). */
    function attitude(alpha, beta, gamma) {
        const z = alpha * RAD / 2, x = beta * RAD / 2, y = gamma * RAD / 2;
        const cx = Math.cos(x), cy = Math.cos(y), cz = Math.cos(z);
        const sx = Math.sin(x), sy = Math.sin(y), sz = Math.sin(z);
        return [
            cx * cy * cz - sx * sy * sz,
            sx * cy * cz - cx * sy * sz,
            cx * sy * cz + sx * cy * sz,
            cx * cy * sz + sx * sy * cz,
        ];
    }

    function qmul(a, b) {
        return [
            a[0] * b[0] - a[1] * b[1] - a[2] * b[2] - a[3] * b[3],
            a[0] * b[1] + a[1] * b[0] + a[2] * b[3] - a[3] * b[2],
            a[0] * b[2] - a[1] * b[3] + a[2] * b[0] + a[3] * b[1],
            a[0] * b[3] + a[1] * b[2] - a[2] * b[1] + a[3] * b[0],
        ];
    }

    const qconj = (q) => [q[0], -q[1], -q[2], -q[3]];

    /** Rotation from pose `a` to pose `b`, seen from the phone itself (shortest way round). */
    function qbetween(a, b) {
        const d = qmul(qconj(a), b);
        return d[0] < 0 ? [-d[0], -d[1], -d[2], -d[3]] : d;
    }

    /** Degrees of rotation in a (shortest-way) unit quaternion. */
    const qangle = (q) => 2 * Math.atan2(Math.hypot(q[1], q[2], q[3]), q[0]) / RAD;

    function recentreGyro() {
        gyro.base = gyro.prev = gyro.rel = null;
    }

    function onOrientation(e) {
        if (typeof e.beta !== 'number' || typeof e.gamma !== 'number') return;
        const q = attitude(typeof e.alpha === 'number' ? e.alpha : 0, e.beta, e.gamma);
        if (!(Math.abs(Math.hypot(q[0], q[1], q[2], q[3]) - 1) < 1e-3)) return;   // NaN or garbage
        const t = now();

        // Screen-orientation compensation: which way "right" and "down" point on the glass right now.
        const raw = (screen.orientation && typeof screen.orientation.angle === 'number')
            ? screen.orientation.angle : (Number(window.orientation) || 0);
        const angle = ((Math.round(raw / 90) * 90) % 360 + 360) % 360;
        if (angle !== gyro.angle) { recentreGyro(); gyro.angle = angle; }   // the screen turned: start level

        if (!gyro.base) {
            gyro.base = q;
            gyro.rel = [1, 0, 0, 0];
        } else {
            // A phone can't turn faster than about 1500°/s. Anything bigger between two readings is a
            // sensor glitch or an angle flip: keep the stick where it was and carry on from there.
            const limit = clamp((t - gyro.at) * 1.5, 25, 120);
            if (qangle(qbetween(gyro.prev, q)) > limit) gyro.base = qmul(q, qconj(gyro.rel));
            gyro.rel = qbetween(gyro.base, q);
        }
        gyro.prev = q;
        gyro.at = t;

        // Tilt as a rotation vector in degrees, about the phone's own axes (x: short edge, y: long edge).
        const d = gyro.rel;
        const len = Math.hypot(d[1], d[2], d[3]);
        let total = qangle(d);
        if (total > GYRO_LEASH && len > 0) {
            // Far past full deflection: drag the reference pose along, so coming back is never a long way.
            const h = GYRO_LEASH * RAD / 2;
            const k = Math.sin(h) / len;
            gyro.rel = [Math.cos(h), d[1] * k, d[2] * k, d[3] * k];
            gyro.base = qmul(q, qconj(gyro.rel));
            total = GYRO_LEASH;
        }
        const tiltX = len > 1e-9 ? (d[1] / len) * total : 0;
        const tiltY = len > 1e-9 ? (d[2] / len) * total : 0;

        let x, y;
        if (angle === 90) { x = tiltX; y = tiltY; }
        else if (angle === 270) { x = -tiltX; y = -tiltY; }
        else if (angle === 180) { x = -tiltY; y = tiltX; }
        else { x = tiltY; y = -tiltX; }

        const range = 22 / (settings.sensitivity / 100); // degrees of tilt for full deflection
        x = clamp(x / range, -1, 1);
        y = clamp(y / range, -1, 1);
        if (Math.hypot(x, y) < 0.07) { x = 0; y = 0; }
        if (settings.gyroInvertX) x = -x;
        if (settings.gyroInvertY) y = -y;
        const s = sticks.right;
        s.gyro[0] = x; s.gyro[1] = y;
        queueStick('right');
    }

    function stopGyro() {
        if (gyro.listening) window.removeEventListener('deviceorientation', onOrientation);
        gyro.listening = false;
        recentreGyro();
        sticks.right.gyro[0] = 0;
        sticks.right.gyro[1] = 0;
        sendStick('right');
    }

    /**
     * Must be called from a finished tap on iOS (touchend or click, never pointerdown): that is when
     * Safari lets us ask for motion access. `gyro.denied` is set only by a real "no"; a call that came
     * too early to count as a tap just returns false and can be tried again.
     */
    async function startGyro() {
        if (!gyroSupported || gyro.listening) return gyro.listening;
        try {
            if (typeof DeviceOrientationEvent.requestPermission === 'function') {
                const answer = await DeviceOrientationEvent.requestPermission();
                gyro.denied = answer !== 'granted';
                if (gyro.denied) return false;
            }
        } catch (err) {
            return false;
        }
        if (!settings.gyro) return false;          // switched off while the question was open
        if (gyro.listening) return true;           // two taps raced
        recentreGyro();
        window.addEventListener('deviceorientation', onOrientation);
        gyro.listening = true;
        return true;
    }

    // ------------------------------------------------------------------
    // Keep the screen awake
    // ------------------------------------------------------------------

    const keepVideo = $('#keepawake');
    const hasWakeLock = SECURE && 'wakeLock' in navigator;
    let wakeLock = null;

    async function keepAwake() {
        if (!settings.awake || document.visibilityState !== 'visible') return;
        if (hasWakeLock) {
            if (wakeLock) return;
            try {
                wakeLock = await navigator.wakeLock.request('screen');
                wakeLock.addEventListener('release', () => { wakeLock = null; });
                return;
            } catch (err) {
                wakeLock = null; // fall through to the video fallback
            }
        }
        // No Wake Lock API (plain http, older Safari): a tiny looping video keeps the display on.
        // It has a silent audio track, so it has to be started from a tap.
        if (keepVideo && keepVideo.paused) {
            keepVideo.muted = false;
            const attempt = keepVideo.play();
            if (attempt && attempt.catch) {
                attempt.catch(() => {
                    keepVideo.muted = true;
                    const again = keepVideo.play();
                    if (again && again.catch) again.catch(() => { /* will retry on the next tap */ });
                });
            }
        }
    }

    function letSleep() {
        if (wakeLock) { try { wakeLock.release(); } catch (err) { /* ignore */ } wakeLock = null; }
        if (keepVideo && !keepVideo.paused) keepVideo.pause();
    }

    // ------------------------------------------------------------------
    // Status, toasts, notices
    // ------------------------------------------------------------------

    const ui = {
        pill: $('#player-pill'),
        pillPlayer: $('#pill-player'),
        connDot: $('#conn-dot'),
        connText: $('#conn-text'),
        latency: $('#latency'),
        toast: $('#toast'),
        splash: $('#splash'),
        splashTitle: $('#splash-title'),
        chipDemo: $('#chip-demo'),
        chipShared: $('#chip-shared'),
        about: $('#about-text'),
        slotBox: $('#slots'),
        slots: $$('#slots .slot'),
        pcNote: $('#pc-note'),
        padNote: $('#pad-note'),
        lost: $('#lost'),
        coach: $('#coach'),
        coachPlayer: $('#coach-player'),
        settings: $('#settings'),
        scrim: $('#scrim'),
    };

    const SLOT_LIMIT = 8;      // the most slots any server offers (and the number of player colours)
    const PC_LIMIT = 8;        // PC controllers the server counts at most (it clamps too)

    const game = {
        me: 0,                 // my slot, 0 until assigned
        max: SLOT_LIMIT,       // slots this server offers (server_info / host_info: players_max)
        pc: 0,                 // controllers plugged into the PC; they are numbered before the phones
        padTypes: {},          // slot -> 'xbox' | 'ds4' | ... for the live pads (host_info)
        display: {},           // slot -> player number from the server (host_info / controller_assigned)
        myPad: '',             // my own pad type (controller_assigned), until host_info says otherwise
        occupancy: {},
        haveStatus: false,
        conn: 'connecting',
        everConnected: false,
        backend: '',
        version: '',
        announcedShare: false,
    };

    let toastTimer = 0;
    function toast(message, ms) {
        ui.toast.textContent = message;
        ui.toast.classList.add('is-open');
        clearTimeout(toastTimer);
        toastTimer = setTimeout(() => ui.toast.classList.remove('is-open'), ms || 3200);
    }

    const CONN_COPY = {
        connecting: ['Connecting…', 'is-warn'],
        online: ['', 'is-ok'],
        reconnecting: ['Reconnecting…', 'is-warn'],
        lost: ['Offline', 'is-bad'],
    };

    function setConn(state) {
        game.conn = state;
        pad.dataset.conn = state;
        const [text, dotClass] = CONN_COPY[state];
        ui.connText.textContent = text;
        ui.connText.hidden = !text;
        ui.connDot.className = 'dot ' + dotClass;
        if (state !== 'online') { ui.latency.textContent = '— ms'; ui.latency.removeAttribute('data-q'); }
        ui.pill.setAttribute('aria-label',
            (game.me ? `Player ${shown(game.me)}. ` : '') + (text ? text.replace('…', '') : 'Connected') + '. Open settings');
    }

    /** The number people see. Newer servers send it per live slot (on Windows it is the game's Xbox
     *  order, and it stays put while PC controllers come and go). Otherwise: the PC controllers come
     *  first and phones are counted after them, moved past any number a live slot already shows. */
    function shown(slot) {
        const d = Math.floor(Number(game.display[slot]));
        if (d >= 1) return d;
        const used = new Set();
        for (let i = 1; i <= game.max; i += 1) {
            const v = Math.floor(Number(game.display[i]));
            if (v >= 1) used.add(v);
        }
        let k = game.pc + slot;
        while (used.has(k)) k += 1;
        return k;
    }

    /** One button per slot the server offers, in two rows (one row for four or fewer). */
    function buildSlots() {
        if (ui.slots.length !== game.max) {
            const proto = ui.slots[0];
            ui.slotBox.textContent = '';
            ui.slots = [];
            for (let n = 1; n <= game.max; n += 1) {
                const el = proto.cloneNode(true);
                el.dataset.slot = String(n);
                ui.slotBox.appendChild(el);
                ui.slots.push(el);
            }
        }
        ui.slotBox.style.setProperty('--cols', String(game.max <= 4 ? game.max : Math.ceil(game.max / 2)));
    }

    function padTypeOf(slot) {
        const t = game.padTypes[slot];
        return typeof t === 'string' ? t : (slot === game.me ? game.myPad : '');
    }

    function renderSlots() {
        for (const el of ui.slots) {
            const n = Number(el.dataset.slot);
            const count = game.occupancy[n] || 0;
            const mine = n === game.me;
            const ps = padTypeOf(n) === 'ds4';
            let label = 'Free';
            if (mine) label = count > 1 ? 'You, shared' : 'You';
            else if (count > 0) label = 'In use';
            el.setAttribute('aria-pressed', mine ? 'true' : 'false');
            el.classList.toggle('is-busy', count > 0 && !mine);
            $('.slot-num', el).textContent = String(shown(n));
            $('.slot-state', el).textContent = label;
            $('.slot-tag', el).hidden = !ps;
            el.setAttribute('aria-label', `Player ${shown(n)}, ${label.toLowerCase()}${ps ? ', PlayStation-style pad' : ''}`);
        }
        const sharing = game.me && (game.occupancy[game.me] || 0) > 1;
        ui.chipShared.hidden = !sharing;
        if (sharing) {
            const others = game.occupancy[game.me] - 1;
            ui.chipShared.textContent = `Sharing Player ${shown(game.me)} with ${others === 1 ? 'another phone' : others + ' other phones'}`;
        }
        // Quiet lines, only when there is something to explain.
        ui.pcNote.hidden = game.pc === 0;
        if (game.pc > 0) {
            ui.pcNote.textContent = game.pc === 1
                ? '1 controller is plugged into the PC.'
                : `${game.pc} controllers are plugged into the PC.`;
        }
        ui.padNote.hidden = !(game.me && padTypeOf(game.me) === 'ds4');
    }

    /** Everything that shows my number: the pill, the coach title, the slot picker. */
    function renderIdentity() {
        if (game.me) {
            ui.pillPlayer.textContent = 'P' + shown(game.me);
            ui.coachPlayer.textContent = 'Player ' + shown(game.me);
        }
        setConn(game.conn);
        renderSlots();
    }

    /** `server_info` and `host_info` (newer servers) both land here; every field is optional. */
    function applyHostInfo(info) {
        let layout = false;
        const max = Math.floor(Number(info.players_max));
        if (max >= 1 && max <= SLOT_LIMIT && max !== game.max) { game.max = max; layout = true; }
        if (info.pc_controllers !== undefined) {
            game.pc = clamp(Math.floor(Number(info.pc_controllers)) || 0, 0, PC_LIMIT);
        }
        if (info.pad_types && typeof info.pad_types === 'object') {
            const types = {};
            for (let n = 1; n <= game.max; n += 1) types[n] = info.pad_types[n] !== undefined ? info.pad_types[n] : info.pad_types[String(n)];
            game.padTypes = types;
        }
        if (info.display && typeof info.display === 'object') {
            const shownBy = {};
            for (let n = 1; n <= SLOT_LIMIT; n += 1) shownBy[n] = info.display[n] !== undefined ? info.display[n] : info.display[String(n)];
            game.display = shownBy;
        }
        if (layout) buildSlots();
        renderIdentity();
    }

    function renderAbout() {
        const bits = ['Open Web Controller' + (game.version ? ' ' + game.version : '')];
        if (game.backend) bits.push(game.backend === 'demo' ? 'demo mode' : game.backend + ' driver');
        bits.push(SECURE ? 'secure connection' : 'basic connection');
        ui.about.textContent = bits.join(' · ');
        ui.chipDemo.hidden = game.backend !== 'demo';
    }

    function showSplash(n) {
        ui.splashTitle.textContent = 'Player ' + shown(n);
        ui.splash.classList.remove('is-open');
        void ui.splash.offsetWidth; // restart the animation
        ui.splash.classList.add('is-open');
        pad.classList.remove('is-spinning');
        void pad.offsetWidth;
        pad.classList.add('is-spinning');
    }

    function setPlayer(n) {
        const changed = n !== game.me;
        game.me = n;
        root.dataset.player = String(n);
        renderIdentity();
        return changed;
    }

    // ------------------------------------------------------------------
    // Sheets and dialogs
    // ------------------------------------------------------------------

    let lastFocus = null;

    // Fingers currently on a control. While any are down, the status pill ignores taps,
    // so a stray thumb can never pop Settings open in the middle of a game.
    const touching = new Set();
    let lastTouchEnd = -1e9;
    window.addEventListener('pointerdown', (e) => {
        if (e.target && e.target.closest && e.target.closest('.stage, .shoulder')) touching.add(e.pointerId);
    }, true);
    const untouch = (e) => { if (touching.delete(e.pointerId)) lastTouchEnd = now(); };
    window.addEventListener('pointerup', untouch, true);
    window.addEventListener('pointercancel', untouch, true);

    function openSettingsFromPill() {
        if (touching.size > 0 || now() - lastTouchEnd < 350) return;
        openSettings();
    }

    function openSettings() {
        if (ui.settings.classList.contains('is-open')) return;
        releaseAll(false);
        touching.clear();
        lastFocus = document.activeElement;
        ui.settings.classList.add('is-open');
        ui.scrim.classList.add('is-open');
        ui.settings.focus({ preventScroll: true });
    }

    function closeSettings() {
        if (!ui.settings.classList.contains('is-open')) return;
        ui.settings.classList.remove('is-open');
        ui.scrim.classList.remove('is-open');
        if (lastFocus && lastFocus.focus) lastFocus.focus({ preventScroll: true });
    }

    function closeTop() {
        if (ui.coach.classList.contains('is-open')) closeCoach();
        else if (ui.lost.classList.contains('is-open')) ui.lost.classList.remove('is-open');
        else closeSettings();
    }

    ui.pill.addEventListener('click', openSettingsFromPill);
    $('#settings-close').addEventListener('click', closeSettings);
    ui.scrim.addEventListener('click', closeSettings);

    // ---------- Settings controls ----------

    const LABELS = { scale: scaleLabel, deadzone: (v) => v + '%', sensitivity: (v) => v + '%' };

    function syncControls() {
        for (const group of $$('.seg[data-setting]')) {
            const value = settings[group.dataset.setting];
            for (const btn of $$('button', group)) {
                const on = btn.dataset.value === value;
                btn.setAttribute('aria-checked', on ? 'true' : 'false');
                btn.tabIndex = on ? 0 : -1;
            }
        }
        for (const input of $$('input[type="checkbox"][data-setting]')) input.checked = !!settings[input.dataset.setting];
        for (const input of $$('input[type="range"][data-setting]')) {
            input.value = settings[input.dataset.setting];
            const out = $(`output[data-for="${input.dataset.setting}"]`);
            if (out) out.textContent = LABELS[input.dataset.setting](settings[input.dataset.setting]);
        }
        for (const btn of $$('[data-toggle]')) btn.setAttribute('aria-pressed', settings[btn.dataset.toggle] ? 'true' : 'false');
        gyroExtra.hidden = !(settings.gyro && gyroSupported);
        const strength = $('.seg[data-setting="hapticStrength"]');
        strength.closest('.row').style.opacity = settings.haptics && canVibrate ? '' : '.45';
    }

    function commit() {
        applySettings();
        saveSettings();
        syncControls();
    }

    for (const group of $$('.seg[data-setting]')) {
        group.addEventListener('click', (e) => {
            const btn = e.target.closest('button[data-value]');
            if (!btn) return;
            settings[group.dataset.setting] = btn.dataset.value;
            commit();
            if (group.dataset.setting === 'hapticStrength') haptic('tap');
        });
        group.addEventListener('keydown', (e) => {
            if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
            const buttons = $$('button', group);
            const i = buttons.findIndex((b) => b.getAttribute('aria-checked') === 'true');
            const next = buttons[(i + (e.key === 'ArrowRight' ? 1 : buttons.length - 1)) % buttons.length];
            next.click();
            next.focus();
            e.preventDefault();
        });
    }

    for (const input of $$('input[type="range"][data-setting]')) {
        input.addEventListener('input', () => {
            settings[input.dataset.setting] = Number(input.value);
            commit();
        });
    }

    for (const input of $$('input[type="checkbox"][data-setting]')) {
        input.addEventListener('change', async () => {
            const key = input.dataset.setting;
            settings[key] = input.checked;
            if (key === 'gyro') {
                if (input.checked) {
                    const ok = await startGyro();
                    if (!ok) {
                        settings.gyro = false;
                        toast('Motion access was declined. Allow it in your browser settings to use gyro aim.', 4200);
                    } else {
                        toast('Gyro aim is on. Hold your phone how you like, then tap Re-centre.');
                    }
                } else {
                    stopGyro();
                }
            }
            if (key === 'awake') { if (input.checked) keepAwake(); else letSleep(); }
            if (key === 'haptics' && input.checked) haptic('tap');
            if (key === 'haptics' && !input.checked) stopRumble();
            commit();
        });
    }

    for (const btn of $$('[data-toggle]')) {
        btn.addEventListener('click', () => {
            settings[btn.dataset.toggle] = !settings[btn.dataset.toggle];
            commit();
        });
    }

    $('#gyro-center').addEventListener('click', () => {
        recentreGyro();
        toast('Centred.', 1200);
    });

    let confirmSlot = 0;
    let confirmAt = 0;
    ui.slotBox.addEventListener('click', (e) => {
        const el = e.target.closest('.slot');
        if (!el) return;
        const n = Number(el.dataset.slot);
        if (n === game.me) return;
        if (!socket || !socket.connected) { toast('Not connected yet. Hang on a second.'); return; }
        // Joining someone else's slot means two phones drive one controller: ask for a second tap.
        if ((game.occupancy[n] || 0) > 0 && !(confirmSlot === n && now() - confirmAt < 3500)) {
            confirmSlot = n;
            confirmAt = now();
            toast(`Player ${shown(n)} is taken. Tap again to share that controller.`, 3400);
            return;
        }
        confirmSlot = 0;
        releaseAll(false);
        socket.emit('select_controller', { controller: n });
    });

    // Gyro availability
    if (!gyroSupported) {
        gyroInput.disabled = true;
        settings.gyro = false;
        gyroDesc.textContent = !SECURE
            ? 'Needs the secure (https) link shown on the TV.'
            : "This device doesn't have a motion sensor we can use.";
    }
    if (!canVibrate) {
        $('#haptics-desc').textContent = IS_IOS
            ? "Safari on iPhone doesn't allow vibration. Rumble shows as a glow instead."
            : "This browser doesn't support vibration. Rumble shows as a glow instead.";
    }
    if (!COARSE) $('#g-keys-group').hidden = false;

    // ------------------------------------------------------------------
    // Coach (first run)
    // ------------------------------------------------------------------

    const coachNext = $('#coach-next');

    function openCoach() {
        releaseAll(false);
        ui.coach.classList.add('is-open');
        $('.card', ui.coach).focus({ preventScroll: true });
    }

    function closeCoach() {
        ui.coach.classList.remove('is-open');
        store.set('owc.coachDone', true);
        setTimeout(() => maybeShowInstall(true), 1800);
    }

    coachNext.addEventListener('click', closeCoach);
    $('#replay-coach').addEventListener('click', () => { closeSettings(); openCoach(); });

    // ------------------------------------------------------------------
    // Install hint
    // ------------------------------------------------------------------

    const install = {
        el: $('#install-hint'),
        title: $('#install-title'),
        text: $('#install-text'),
        action: $('#install-action'),
        deferred: null,
    };
    const STANDALONE = window.matchMedia('(display-mode: standalone), (display-mode: fullscreen)').matches
        || navigator.standalone === true;
    const SHARE_ICON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 15V3M8 7l4-4 4 4M6 11H5a1 1 0 0 0-1 1v8a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-8a1 1 0 0 0-1-1h-1"/></svg>';
    const secureUrl = typeof CFG.joinUrl === 'string' && CFG.joinUrl.indexOf('https://') === 0 ? CFG.joinUrl : '';

    function fillInstall() {
        install.action.hidden = true;
        install.action.removeAttribute('data-mode');
        install.action.setAttribute('href', '#');
        if (install.deferred) {
            install.title.textContent = 'Install OWC Pad';
            install.text.textContent = 'One tap, then it opens full screen from your Home Screen.';
            install.action.textContent = 'Install';
            install.action.dataset.mode = 'prompt';
            install.action.hidden = false;
        } else if (IS_IOS) {
            install.title.textContent = 'Add to Home Screen';
            install.text.innerHTML = 'Tap ' + SHARE_ICON + ' Share, then <b style="display:inline">Add to Home Screen</b>. It opens full screen, like an app.';
        } else if (!SECURE) {
            install.title.textContent = 'Want it as an app?';
            if (secureUrl) {
                install.text.textContent = 'Installing needs the secure link. Switch over, then install from there.';
                install.action.textContent = 'Switch';
                install.action.setAttribute('href', secureUrl);
                install.action.dataset.mode = 'link';
                install.action.hidden = false;
            } else {
                install.text.textContent = 'Installing needs the secure (https) link. Scan the main code on the TV to get it. Everything else works right here.';
            }
        } else {
            install.title.textContent = 'Add to Home Screen';
            install.text.textContent = 'Open your browser menu and choose Install app or Add to Home screen.';
        }
    }

    function maybeShowInstall(automatic) {
        if (STANDALONE) {
            if (!automatic) toast("You're already using the installed app.");
            return;
        }
        if (automatic) {
            if (store.get('owc.installHintDone', false)) return;
            if (!(IS_IOS || IS_ANDROID || install.deferred)) return;
            if (overlayOpen() || $('#rotate-hint').classList.contains('is-open')) return;
        }
        fillInstall();
        install.el.classList.add('is-open');
        if (automatic) store.set('owc.installHintDone', true);
    }

    window.addEventListener('beforeinstallprompt', (e) => {
        e.preventDefault();
        install.deferred = e;
        if (store.get('owc.coachDone', false)) maybeShowInstall(true);
    });
    window.addEventListener('appinstalled', () => {
        install.deferred = null;
        install.el.classList.remove('is-open');
        toast('Installed. Find OWC Pad on your Home Screen.');
    });
    install.action.addEventListener('click', async (e) => {
        if (install.action.dataset.mode !== 'prompt') return; // plain link
        e.preventDefault();
        const prompt = install.deferred;
        if (!prompt) return;
        install.deferred = null;
        install.el.classList.remove('is-open');
        try { prompt.prompt(); await prompt.userChoice; } catch (err) { /* dismissed */ }
    });
    $('#install-dismiss').addEventListener('click', () => {
        install.el.classList.remove('is-open');
        store.set('owc.installHintDone', true);
    });
    $('#open-install').addEventListener('click', () => { closeSettings(); maybeShowInstall(false); });

    // ---------- Rotate hint ----------

    const rotateHint = $('#rotate-hint');
    const portrait = window.matchMedia('(orientation: portrait)');
    function syncRotateHint() {
        const show = portrait.matches && COARSE && session.get('owc.rotateDismissed') !== '1';
        rotateHint.classList.toggle('is-open', show);
    }
    $('#rotate-dismiss').addEventListener('click', () => {
        session.set('owc.rotateDismissed', '1');
        syncRotateHint();
    });
    if (portrait.addEventListener) portrait.addEventListener('change', syncRotateHint);
    else if (portrait.addListener) portrait.addListener(syncRotateHint);

    // ---------- Full screen ----------

    const fsButton = $('#btn-fullscreen');
    const fsRequest = root.requestFullscreen || root.webkitRequestFullscreen;
    const fsExit = document.exitFullscreen || document.webkitExitFullscreen;
    const fsElement = () => document.fullscreenElement || document.webkitFullscreenElement;
    if (fsRequest && (document.fullscreenEnabled || document.webkitFullscreenEnabled) && !STANDALONE) {
        $('#row-fullscreen').hidden = false;
        fsButton.addEventListener('click', async () => {
            try {
                if (fsElement()) { await fsExit.call(document); return; }
                await fsRequest.call(root, { navigationUI: 'hide' });
                closeSettings();
                if (screen.orientation && screen.orientation.lock) {
                    screen.orientation.lock('landscape').catch(() => { /* not allowed here */ });
                }
            } catch (err) {
                toast("Full screen isn't available in this browser.");
            }
        });
        const syncFs = () => { fsButton.textContent = fsElement() ? 'Exit' : 'Enter'; };
        document.addEventListener('fullscreenchange', syncFs);
        document.addEventListener('webkitfullscreenchange', syncFs);
    }

    // ------------------------------------------------------------------
    // Connection lifecycle
    // ------------------------------------------------------------------

    let lostTimer = 0;
    let pingTimer = 0;
    let rtt = 0;
    let pingMisses = 0;
    let pingAnswered = false;

    function armLostTimer() {
        if (lostTimer) return;
        lostTimer = setTimeout(() => {
            lostTimer = 0;
            if (game.conn === 'online') return;
            setConn('lost');
            if (!ui.coach.classList.contains('is-open')) ui.lost.classList.add('is-open');
        }, 8000);
    }

    function disarmLostTimer() {
        clearTimeout(lostTimer);
        lostTimer = 0;
        ui.lost.classList.remove('is-open');
    }

    /**
     * App-level heartbeat, every 2 s. Besides the latency badge it is our dead-link detector: a
     * silently lost network (walked out of Wi-Fi range) would otherwise leave buttons held on the PC
     * until the transport times out. Two missed acks in a row: let go of everything and reconnect.
     */
    function measureLatency() {
        if (!socket || !socket.connected || document.visibilityState !== 'visible') return;
        const t0 = now();
        socket.timeout(1000).emit('ping', (err) => {
            if (err) {
                // Servers that never ack `ping` (older builds) must not cause reconnect loops.
                if (!pingAnswered || !socket.connected) return;
                pingMisses += 1;
                if (pingMisses >= 2) {
                    pingMisses = 0;
                    releaseAll(false);
                    setConn('reconnecting');
                    armLostTimer();
                    socket.disconnect();
                    socket.connect();
                }
                return;
            }
            pingAnswered = true;
            pingMisses = 0;
            if (game.conn !== 'online') return;
            const sample = now() - t0;
            rtt = rtt ? rtt * 0.6 + sample * 0.4 : sample;
            const ms = Math.max(1, Math.round(rtt));
            ui.latency.textContent = ms + ' ms';
            ui.latency.dataset.q = ms < 40 ? 'good' : ms < 110 ? 'ok' : 'bad';
        });
    }

    function normaliseStatus(status) {
        const out = {};
        if (!status || typeof status !== 'object') return out;
        const src = status.controllers && typeof status.controllers === 'object' ? status.controllers : status;
        for (let n = 1; n <= SLOT_LIMIT; n += 1) {
            out[n] = 0;
            const v = src[n] !== undefined ? src[n] : src[String(n)];
            if (typeof v === 'number') out[n] = v;
            else if (typeof v === 'boolean') out[n] = v ? 1 : 0;
            else if (Array.isArray(v)) out[n] = v.length;
            else if (v && typeof v === 'object') {
                if (typeof v.clients === 'number') out[n] = v.clients;
                else if (Array.isArray(v.clients)) out[n] = v.clients.length;
                else if (typeof v.count === 'number') out[n] = v.count;
                else if (v.connected) out[n] = 1;
            }
        }
        return out;
    }

    if (socket) {
        // The server released our inputs after a stall (input lease) but the link survived:
        // re-send what is really held right now so the PC matches the phone again.
        socket.on('resync', () => resync());
        socket.on('connect', () => {
            pingMisses = 0;
            if (game.everConnected) resync();      // before anything else goes out on the new session
            game.everConnected = true;
            disarmLostTimer();
            setConn('online');
            keepAwake();
            clearInterval(pingTimer);
            rtt = 0;
            measureLatency();
            pingTimer = setInterval(measureLatency, 2000);
        });

        socket.on('disconnect', () => {
            socket.sendBuffer.length = 0;          // nothing may be replayed after the reconnect
            releaseAll(true);
            stopRumble();
            clearInterval(pingTimer);
            setConn(game.everConnected ? 'reconnecting' : 'connecting');
            armLostTimer();
        });

        socket.on('connect_error', () => {
            if (game.conn !== 'lost') setConn(game.everConnected ? 'reconnecting' : 'connecting');
            armLostTimer();
        });

        socket.on('server_info', (info) => {
            if (!info || typeof info !== 'object') return;
            if (typeof info.backend === 'string') game.backend = info.backend;
            if (typeof info.version === 'string') game.version = info.version;
            renderAbout();
            applyHostInfo(info);
        });

        // Newer servers: slots on offer, controllers plugged into the PC, pad type per slot.
        // Older servers never send it, and everything above keeps its defaults.
        socket.on('host_info', (info) => {
            if (info && typeof info === 'object') applyHostInfo(info);
        });

        socket.on('controller_assigned', (data) => {
            if (!data || typeof data !== 'object') return;
            const n = Number(data.controller);
            if (typeof data.backend === 'string') { game.backend = data.backend; renderAbout(); }
            if (!(n >= 1 && n <= SLOT_LIMIT)) return;

            if (data.success === false) {
                toast(`Player ${shown(n)} isn't available right now. Pick another slot.`, 3600);
                renderSlots();
                return;
            }

            const first = game.me === 0;
            game.myPad = typeof data.pad_type === 'string' ? data.pad_type : '';
            if (data.display !== undefined) game.display = { ...game.display, [n]: data.display };
            const changed = setPlayer(n);

            // Remember it for the next handshake. Getting a previous slot back is the server's call
            // (it knows this device id); the phone never asks for an occupied slot by itself.
            lastSlot = n;
            session.set('owc.slot', String(n));
            if (!changed) return;

            if (first && !store.get('owc.coachDone', false)) {
                openCoach();
            } else {
                showSplash(n);
                if (first) setTimeout(() => maybeShowInstall(true), 2600);
            }
            if (data.auto_assigned && (game.occupancy[n] || 0) > 1 && !game.announcedShare) {
                game.announcedShare = true;
                toast(`Every slot is taken, so you're sharing Player ${shown(n)}.`, 4200);
            }
        });

        socket.on('controller_status', (status) => {
            game.occupancy = normaliseStatus(status);
            game.haveStatus = true;
            renderSlots();
        });

        socket.on('rumble', (data) => {
            if (!data || typeof data !== 'object') return;
            if (data.controller !== undefined && Number(data.controller) !== game.me) return;
            startRumble(clamp(Number(data.large) || 0, 0, 1), clamp(Number(data.small) || 0, 0, 1));
        });
    } else {
        // The bundled Socket.IO client failed to load.
        setConn('lost');
        $('#lost-text').textContent = "The page didn't load completely. Reload to try again.";
        ui.lost.classList.add('is-open');
    }

    $('#lost-retry').addEventListener('click', () => {
        if (!socket) { location.reload(); return; }
        ui.lost.classList.remove('is-open');
        setConn('reconnecting');
        armLostTimer();
        socket.disconnect();
        socket.connect();
    });
    $('#lost-wait').addEventListener('click', () => ui.lost.classList.remove('is-open'));

    window.addEventListener('offline', () => {
        if (game.conn === 'online') return; // LAN can be up with no internet
        toast('Your phone lost Wi-Fi. Reconnecting when it comes back.', 4000);
    });

    // ------------------------------------------------------------------
    // Never leave anything stuck
    // ------------------------------------------------------------------

    document.addEventListener('visibilitychange', () => {
        if (document.visibilityState === 'visible') {
            keepAwake();
            recentreGyro();
            measureLatency();
        } else {
            releaseAll(false);
            stopRumble();
            if (keepVideo && !keepVideo.paused) keepVideo.pause();
        }
    });
    window.addEventListener('blur', () => releaseAll(false));
    window.addEventListener('pagehide', () => releaseAll(false));

    // First touch: things browsers only allow after a gesture.
    window.addEventListener('pointerdown', keepAwake, { capture: true, passive: true });

    // Gyro aim saved as on. Where the browser has to ask (iOS), it only may from a finished tap:
    // touchend or click, not pointerdown. A "no", or a tap that came too early, never changes the
    // saved setting; the player gets one quiet line instead.
    let gyroTries = 0;
    function primeGyro(e) {
        if (!settings.gyro || !gyroSupported || gyro.listening || gyro.denied || gyro.asking || gyroTries >= 3) return;
        if (e) gyroTries += 1;
        gyro.asking = true;
        startGyro().then((ok) => {
            gyro.asking = false;
            if (ok || !settings.gyro || !(gyro.denied || gyroTries >= 3)) return;
            if (session.get('owc.gyroHint')) return;
            session.set('owc.gyroHint', '1');
            toast('Gyro aim is paused until motion access is allowed. Switch it on again in Settings.', 4200);
        });
    }
    primeGyro();   // right away where nothing has to be asked, or it was already answered this session
    window.addEventListener('touchend', primeGyro, { capture: true, passive: true });
    window.addEventListener('click', primeGyro, { capture: true, passive: true });

    // ------------------------------------------------------------------
    // Stop the browser getting in the way
    // ------------------------------------------------------------------

    const allowNative = (target) => !!(target && target.closest && target.closest('.sheet-body, .card'));
    document.addEventListener('contextmenu', (e) => e.preventDefault());
    document.addEventListener('selectstart', (e) => e.preventDefault());
    document.addEventListener('dragstart', (e) => e.preventDefault());
    document.addEventListener('gesturestart', (e) => e.preventDefault());
    document.addEventListener('dblclick', (e) => e.preventDefault());
    document.addEventListener('touchmove', (e) => {
        if (!allowNative(e.target)) e.preventDefault(); // no rubber-banding, no pull-to-refresh
    }, { passive: false });

    // ------------------------------------------------------------------
    // Service worker (secure contexts only)
    // ------------------------------------------------------------------

    if (SECURE && 'serviceWorker' in navigator) {
        window.addEventListener('load', () => {
            navigator.serviceWorker.register('/sw.js').catch(() => { /* optional */ });
        });
    }

    // ------------------------------------------------------------------
    // Go
    // ------------------------------------------------------------------

    applySettings();
    syncControls();
    // Re-fit the button size whenever the play area changes shape (rotation, browser bars, split view).
    if (typeof ResizeObserver === 'function') new ResizeObserver(fitScale).observe($('.stage'));
    else window.addEventListener('resize', fitScale);
    renderAbout();
    buildSlots();
    renderSlots();
    setConn(socket ? 'connecting' : 'lost');
    syncRotateHint();
    if (socket) armLostTimer();
    if (new URLSearchParams(location.search).get('settings') === 'open') {
        openSettings();
        try { history.replaceState({}, '', '/'); } catch (e) { /* ignore */ }
    }
    if (REDUCED) pad.classList.add('is-reduced');
})();
