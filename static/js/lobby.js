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

    const SLOT_LIMIT = 8;
    const PC_LIMIT = 8;        // PC controllers the server counts at most (it clamps too)      // the most phone slots any server offers (and the number of player colours)
    const PS_TIP = 'PlayStation-style pad. Steam and most modern games see it; older Xbox-only games see at most 4 controllers.';

    const list = $('#players');
    const host = {
        max: clamp(Math.floor(Number(list.dataset.max)) || SLOT_LIMIT, 1, SLOT_LIMIT),
        pc: 0,                 // controllers plugged into the PC: listed first, phones are numbered after them
        pcNames: [],
        padTypes: {},          // slot -> 'xbox' | 'ds4' | ... for the live pads
        display: {},           // slot -> player number from the server (live slots; newer servers)
    };

    /** Player number for a phone slot: the server's number while the slot is live (it follows the
     *  game's Xbox order on Windows and stays put when PC controllers come and go), otherwise the
     *  PC controllers plus the slot, moved past any number a live slot already shows. */
    function numberOf(n) {
        const d = Math.floor(Number(host.display[n]));
        if (d >= 1) return d;
        const used = new Set();
        for (let i = 1; i <= host.max; i += 1) {
            const v = Math.floor(Number(host.display[i]));
            if (v >= 1) used.add(v);
        }
        let k = host.pc + n;
        while (used.has(k)) k += 1;
        return k;
    }
    let players = {};          // slot -> tile state
    let occupancy = {};        // slot -> phones on it, as last reported

    function make(tag, className, text) {
        const el = document.createElement(tag);
        if (className) el.className = className;
        if (text !== undefined) el.textContent = text;
        el.setAttribute('aria-hidden', 'true');
        return el;
    }

    function tile(number) {
        const el = document.createElement('li');
        el.className = number > 9 ? 'player is-wide' : 'player';
        return el;
    }

    /** (Re)builds the tiles. Only runs when the layout itself changes, never for joins or input. */
    function build() {
        const frag = document.createDocumentFragment();
        const next = {};
        for (let i = 1; i <= host.pc; i += 1) {
            const el = tile(i);
            const name = typeof host.pcNames[i - 1] === 'string' ? host.pcNames[i - 1] : '';
            el.classList.add('is-pc');
            el.setAttribute('aria-label', `Player ${i}, controller on the PC`);
            el.title = name || 'Controller connected to the PC';
            el.append(make('b', '', String(i)), make('span', 'player-tag', 'PC'));
            frag.appendChild(el);
        }
        for (let n = 1; n <= host.max; n += 1) {
            const number = numberOf(n);
            const el = tile(number);
            const old = players[n];
            el.dataset.slot = String(n);
            const glow = make('span', 'player-glow');
            const shared = make('span', 'player-shared');
            const tag = make('span', 'player-tag', 'PS');
            const num = make('b', '', String(number));
            el.append(glow, num, shared, tag);
            frag.appendChild(el);
            next[n] = { el, glow, num, shared, tag, number, count: -1, energy: old ? old.energy : 0, shown: -1 };
        }
        const total = host.pc + host.max;
        list.style.setProperty('--cols', String(total <= 4 ? total : Math.max(4, Math.ceil(total / 2))));
        list.replaceChildren(frag);
        players = next;
        renderPlayers(false);
        schedule();
    }

    function renderPlayers(animate) {
        for (let n = 1; n <= host.max; n += 1) {
            const p = players[n];
            const count = occupancy[n] || 0;
            const ps = count > 0 && host.padTypes[n] === 'ds4';
            if (p.tag.hidden !== !ps) {
                p.tag.hidden = !ps;
                if (ps) p.el.title = PS_TIP;
                else p.el.removeAttribute('title');
            }
            const number = numberOf(n);
            const renumber = number !== p.number;
            if (renumber) {
                p.number = number;
                p.num.textContent = String(number);
                p.el.classList.toggle('is-wide', number > 9);
            }
            if (count === p.count && !renumber) continue;
            const joined = animate && count > 0 && p.count === 0;
            p.count = count;
            p.el.classList.toggle('is-on', count > 0);
            p.el.setAttribute('aria-label', `Player ${number}, ${count === 0 ? 'waiting' : count === 1 ? 'connected' : count + ' phones sharing'}`);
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

    /** `server_info`, `host_info` (newer servers) and /status all land here; every field is optional. */
    function applyHostInfo(info) {
        if (!info || typeof info !== 'object') return;
        let layout = false;
        const max = Math.floor(Number(info.players_max));
        if (max >= 1 && max <= SLOT_LIMIT && max !== host.max) { host.max = max; layout = true; }
        if (info.pc_controllers !== undefined) {
            const pc = clamp(Math.floor(Number(info.pc_controllers)) || 0, 0, PC_LIMIT);
            if (pc !== host.pc) { host.pc = pc; layout = true; }
        }
        if (Array.isArray(info.pc_controller_names)) {
            const names = info.pc_controller_names.slice(0, 8);
            if (names.join('\n') !== host.pcNames.join('\n')) { host.pcNames = names; layout = layout || host.pc > 0; }
        }
        if (info.pad_types && typeof info.pad_types === 'object') {
            const types = {};
            for (let n = 1; n <= SLOT_LIMIT; n += 1) types[n] = info.pad_types[n] !== undefined ? info.pad_types[n] : info.pad_types[String(n)];
            host.padTypes = types;
        }
        if (info.display && typeof info.display === 'object') {
            const shown = {};
            for (let n = 1; n <= SLOT_LIMIT; n += 1) shown[n] = info.display[n] !== undefined ? info.display[n] : info.display[String(n)];
            host.display = shown;
        }
        if (layout) build();
        else renderPlayers(true);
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
        for (let n = 1; n <= host.max; n += 1) {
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

    function onStatus(status) {
        occupancy = normaliseStatus(status);
        renderPlayers(true);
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
            if (!info || typeof info !== 'object') return;
            chipDemo.hidden = info.backend !== 'demo';
            applyHostInfo(info);
        });
        // Newer servers only. Without it the lobby just shows the phone slots, numbered from 1.
        socket.on('host_info', (info) => { hostKnown = true; applyHostInfo(info); });
    } else {
        setLive('wait');
        liveText.textContent = 'Reload this page';
    }

    // Until the socket has spoken, also ask /status, so the demo chip and the tiles are right
    // straight away (and on servers that never send the newer events).
    let hostKnown = false;
    fetch('/status').then((r) => (r.ok ? r.json() : null)).then((s) => {
        if (!s) return;
        if (s.backend === 'demo') chipDemo.hidden = false;
        if (!hostKnown) applyHostInfo(s);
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

    build();
})();
