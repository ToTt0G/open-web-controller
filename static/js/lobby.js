/**
 * Open Web Controller — lobby (TV / PC home screen).
 *
 * Input activity is never rendered per event: socket handlers only write into plain state and
 * mark a player dirty; one requestAnimationFrame loop paints whatever changed, at most once a frame.
 */
(() => {
    'use strict';

    const $ = (sel, root = document) => root.querySelector(sel);
    const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
    const clamp = (v, lo, hi) => (v < lo ? lo : v > hi ? hi : v);
    const lobby = $('#lobby');

    // ------------------------------------------------------------------
    // QR codes, drawn locally as crisp SVG
    // ------------------------------------------------------------------

    function drawQr(el) {
        const text = el.dataset.qr;
        if (!text || typeof qrcode !== 'function') {
            // Generator missing: fall back to the server-rendered join code.
            if (!el.querySelector('img')) {
                const img = new Image();
                img.alt = el.dataset.label || 'QR code';
                img.src = '/lobby/qr-join.png';
                el.appendChild(img);
            }
            return;
        }
        try {
            const qr = qrcode(0, el.dataset.ec || 'M');
            qr.addData(text);
            qr.make();
            const n = qr.getModuleCount();
            let d = '';
            for (let r = 0; r < n; r += 1) {
                for (let c = 0; c < n; c += 1) {
                    if (qr.isDark(r, c)) d += `M${c} ${r}h1v1h-1z`;
                }
            }
            const NS = 'http://www.w3.org/2000/svg';
            const svg = document.createElementNS(NS, 'svg');
            svg.setAttribute('viewBox', `0 0 ${n} ${n}`);
            svg.setAttribute('shape-rendering', 'crispEdges');
            svg.setAttribute('role', 'img');
            svg.setAttribute('aria-label', el.dataset.label || 'QR code');
            const path = document.createElementNS(NS, 'path');
            path.setAttribute('d', d);
            path.setAttribute('fill', '#0D1017');
            svg.appendChild(path);
            el.textContent = '';
            el.appendChild(svg);
        } catch (err) {
            /* leave whatever is there */
        }
    }

    $$('.qr[data-qr]').forEach(drawQr);

    // ------------------------------------------------------------------
    // The URL, big, with the part you actually type emphasised
    // ------------------------------------------------------------------

    const urlEl = $('#join-url');

    function renderUrl() {
        const raw = urlEl.dataset.url || urlEl.textContent.trim();
        const m = /^(https?:\/\/)(.+)$/.exec(raw);
        urlEl.textContent = '';
        if (m) {
            const dim = document.createElement('span');
            dim.className = 'u-dim';
            dim.textContent = m[1];
            urlEl.appendChild(dim);
            urlEl.appendChild(document.createTextNode(m[2]));
        } else {
            urlEl.textContent = raw;
        }
    }

    function fitUrl() {
        urlEl.style.fontSize = '';
        const box = urlEl.parentElement.clientWidth;
        if (!box) return;
        const natural = urlEl.scrollWidth;
        if (natural > box) {
            const current = parseFloat(getComputedStyle(urlEl).fontSize);
            urlEl.style.fontSize = Math.max(12, Math.floor(current * (box / natural) * 100) / 100) + 'px';
        }
    }

    renderUrl();
    fitUrl();
    window.addEventListener('resize', fitUrl);
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(fitUrl);

    // ------------------------------------------------------------------
    // Players: a tile per slot. Lit when someone is in, flashes on their input.
    // ------------------------------------------------------------------

    const players = {};
    for (let n = 1; n <= 4; n += 1) {
        const el = $('#player-' + n);
        players[n] = { el, glow: $('.player-glow', el), shared: $('[data-role="shared"]', el), count: 0, energy: 0, shown: 0 };
    }

    let raf = 0;
    let lastFrame = 0;

    function schedule() {
        if (!raf) raf = requestAnimationFrame(paint);
    }

    function paint(t) {
        raf = 0;
        const dt = lastFrame ? Math.min(64, t - lastFrame) : 16;
        lastFrame = t;
        let busy = false;
        for (let n = 1; n <= 4; n += 1) {
            const p = players[n];
            if (p.energy !== p.shown) {
                p.shown = p.energy;
                p.glow.style.opacity = p.energy.toFixed(3);
            }
            if (p.energy > 0) {
                p.energy *= Math.pow(0.86, dt / 16);
                if (p.energy < 0.02) p.energy = 0;
                busy = true;
            }
        }
        if (busy) schedule();
        else lastFrame = 0;
    }

    /** Socket handler: touches no DOM, just records how hard to flash. */
    function onInput(payload) {
        if (!payload || typeof payload !== 'object') return;
        const p = players[Number(payload.controller)];
        const input = payload.input;
        if (!p || !input || typeof input !== 'object') return;
        if (p.count === 0) return;   // late packets for a slot that already emptied: no ghost flashes
        let level = 0;
        if (input.type === 'button') level = input.pressed ? 1 : 0;
        else if (input.type === 'stick') level = Math.min(1, Math.hypot(Number(input.x) || 0, Number(input.y) || 0)) * 0.8;
        else if (input.type === 'trigger') level = clamp(Number(input.value) || 0, 0, 1) * 0.9;
        if (level > p.energy) { p.energy = level; schedule(); }
    }

    function normaliseStatus(status) {
        const out = { 1: 0, 2: 0, 3: 0, 4: 0 };
        if (!status || typeof status !== 'object') return out;
        const src = status.controllers && typeof status.controllers === 'object' ? status.controllers : status;
        for (let n = 1; n <= 4; n += 1) {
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

    function onStatus(status) {
        const occ = normaliseStatus(status);
        for (let n = 1; n <= 4; n += 1) {
            const p = players[n];
            const count = occ[n];
            if (count === p.count) continue;
            const joined = count > 0 && p.count === 0;
            p.count = count;
            p.el.classList.toggle('is-on', count > 0);
            p.el.setAttribute('aria-label', `Player ${n}, ${count === 0 ? 'waiting' : count === 1 ? 'connected' : count + ' phones sharing'}`);
            p.shared.hidden = count < 2;
            p.shared.textContent = '×' + count;
            if (count === 0 && p.energy > 0) { p.energy = 0; schedule(); }
            if (joined) {
                p.el.classList.remove('just-joined');
                void p.el.offsetWidth;
                p.el.classList.add('just-joined');
                p.energy = 1;
                schedule();
            }
        }
    }

    // ------------------------------------------------------------------
    // Socket
    // ------------------------------------------------------------------

    const chipLive = $('#chip-live');
    const liveText = $('#live-text');
    const chipDemo = $('#chip-demo');

    /** The status chip only appears when there is something to say. */
    function setLive(state) {
        chipLive.hidden = state === 'live';
        liveText.textContent = state === 'start' ? 'Starting…' : 'Reconnecting…';
        lobby.classList.toggle('is-offline', state === 'wait');
    }

    if (typeof io === 'function') {
        const socket = io({
            query: { type: 'lobby' },
            transports: ['websocket', 'polling'],
            tryAllTransports: true,
            upgrade: false,
            timeout: 4000,
            reconnectionDelay: 250,
            reconnectionDelayMax: 2000,
        });
        let everConnected = false;

        socket.on('connect', () => {
            everConnected = true;
            socket.emit('join_lobby');
            setLive('live');
        });
        socket.on('disconnect', () => setLive('wait'));
        socket.on('connect_error', () => setLive(everConnected ? 'wait' : 'start'));
        socket.on('controller_status', onStatus);
        socket.on('controller_input', onInput);
        socket.on('server_info', (info) => {
            if (info && typeof info === 'object') chipDemo.hidden = info.backend !== 'demo';
        });
    } else {
        setLive('wait');
        liveText.textContent = 'Reload this page';
    }

    // Until the first status arrives, also ask /status so the demo chip is right on old servers.
    fetch('/status').then((r) => (r.ok ? r.json() : null)).then((s) => {
        if (s && s.backend === 'demo') chipDemo.hidden = false;
    }).catch(() => { /* optional */ });

    // ------------------------------------------------------------------
    // Help drawer and full screen
    // ------------------------------------------------------------------

    const help = $('#help');
    const helpScrim = $('#help-scrim');
    const helpOpen = $('#help-open');

    function setHelp(open) {
        help.classList.toggle('is-open', open);
        helpScrim.classList.toggle('is-open', open);
        helpOpen.setAttribute('aria-expanded', open ? 'true' : 'false');
        if (open) $('#help-close').focus({ preventScroll: true });
        else helpOpen.focus({ preventScroll: true });
    }

    helpOpen.addEventListener('click', () => setHelp(true));
    $('#help-close').addEventListener('click', () => setHelp(false));
    helpScrim.addEventListener('click', () => setHelp(false));

    // Full screen: press F (no on-screen button to keep the screen clean).
    const root = document.documentElement;
    const fsRequest = root.requestFullscreen || root.webkitRequestFullscreen;
    const fsExit = document.exitFullscreen || document.webkitExitFullscreen;
    const fsElement = () => document.fullscreenElement || document.webkitFullscreenElement;

    function toggleFullscreen() {
        if (!fsRequest) return;
        try {
            if (fsElement()) fsExit.call(document);
            else fsRequest.call(root);
        } catch (err) { /* not allowed */ }
    }

    window.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && help.classList.contains('is-open')) setHelp(false);
        else if (e.key === '?' || e.key === 'h' || e.key === 'H') setHelp(!help.classList.contains('is-open'));
        else if (e.key === 'f' || e.key === 'F') toggleFullscreen();
    });

    // Service worker (secure contexts only). For the lobby it does one thing: if this page is reloaded
    // while the server is restarting, it shows the "can't reach your PC" page, which returns here by itself.
    if (window.isSecureContext === true && 'serviceWorker' in navigator) {
        window.addEventListener('load', () => {
            navigator.serviceWorker.register('/sw.js').catch(() => { /* optional */ });
        });
    }

    onStatus(null);
})();
