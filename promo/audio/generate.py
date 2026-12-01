#!/usr/bin/env python3
"""Original soundtrack for the Open Web Controller promo: music bed + synced sound effects.

Everything is synthesised here from oscillators and seeded noise (no samples, no downloaded
material), so the result is original work covered by the repo's MIT licence.

Reads promo/src/timings.json (the same timings the Remotion composition uses), writes
  promo/public/audio/promo-mix.m4a   stereo 48 kHz AAC 192k, used by <Audio> and muxed into demo.mp4
  promo/out/audio/*.wav|png          stems, mix and analysis images (git-ignored)

Usage: python audio/generate.py [--no-encode]
Needs numpy + scipy (audio/requirements.txt) and ffmpeg on PATH.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

import numpy as np
from scipy import ndimage, signal
from scipy.io import wavfile

HERE = Path(__file__).resolve().parent
PROMO = HERE.parent
TIM = json.loads((PROMO / "src" / "timings.json").read_text())
OUT = PROMO / "out" / "audio"
PUBLIC = PROMO / "public" / "audio"

SR = 48000
FPS = TIM["fps"]
DUR = TIM["durationInFrames"] / FPS
N = int(round(DUR * SR))
BPM = TIM["music"]["bpm"]
BEAT = 60.0 / BPM
T0 = TIM["music"]["beat0Frame"] / FPS

TARGET_LUFS = -16.0  # final mix, integrated
CEILING_DBTP = -1.5  # limiter ceiling before AAC (AAC adds a few tenths)


def rng(seed: str) -> np.random.Generator:
    return np.random.default_rng(abs(hash_str(seed)))


def hash_str(s: str) -> int:
    h = 2166136261
    for c in s.encode():
        h = ((h ^ c) * 16777619) & 0xFFFFFFFF
    return h


# ----------------------------------------------------------------------------- time helpers
def beat(i: float) -> float:
    return T0 + i * BEAT


def fr(scene: str, off: float = 0) -> float:
    return (TIM["scenes"][scene]["from"] + off) / FPS


def ev(scene: str, key: str):
    return TIM["scenes"][scene]["events"][key]


def secs(n: int) -> np.ndarray:
    return np.arange(n) / SR


def ns(t: float) -> int:
    return max(1, int(round(t * SR)))


def mtof(m: float) -> float:
    return 440.0 * 2 ** ((m - 69) / 12)


def db(x: float) -> float:
    return 10 ** (x / 20)


# ----------------------------------------------------------------------------- buses
class Bus:
    def __init__(self) -> None:
        self.x = np.zeros((N, 2))

    def add(self, sig: np.ndarray, t: float, gain: float = 1.0, pan: float = 0.0) -> None:
        if sig.ndim == 1:
            a = (pan + 1) * np.pi / 4
            sig = np.stack([sig * np.cos(a), sig * np.sin(a)], 1) * np.sqrt(2)
        i0 = int(round(t * SR))
        s0 = 0
        if i0 < 0:
            s0, i0 = -i0, 0
        n = min(len(sig) - s0, N - i0)
        if n > 0:
            seg = sig[s0 : s0 + n] * gain
            k = min(240, n)  # 5 ms anti-click fade on every one-shot tail
            seg[-k:] *= np.linspace(1, 0, k)[:, None]
            self.x[i0 : i0 + n] += seg


# ----------------------------------------------------------------------------- dsp
def _sos(kind: str, fc, order: int = 2):
    if kind == "band":
        lo, hi = fc
        return signal.butter(order, [max(20, lo), min(hi, SR * 0.45)], "band", fs=SR, output="sos")
    return signal.butter(order, min(max(fc, 20), SR * 0.45), kind, fs=SR, output="sos")


def filt(x: np.ndarray, kind: str, fc, order: int = 2) -> np.ndarray:
    return signal.sosfilt(_sos(kind, fc, order), x, axis=0)


def sweep(x: np.ndarray, fcs: np.ndarray, kind: str = "low", width: float = 1.5, block: int = 256) -> np.ndarray:
    """Time-varying filter: coefficients change per block, state carries over."""
    out = np.empty_like(x)
    zi = None
    for s in range(0, len(x), block):
        fc = float(fcs[min(s, len(fcs) - 1)])
        sos = _sos("band", (fc / width, fc * width), 2) if kind == "band" else _sos(kind, fc, 2)
        if zi is None:
            zi = np.zeros((sos.shape[0], 2) + x.shape[1:])
        out[s : s + block], zi = signal.sosfilt(sos, x[s : s + block], axis=0, zi=zi)
    return out


def saw(freq, n: int, ph0: float = 0.0) -> np.ndarray:
    f = np.broadcast_to(np.asarray(freq, float), (n,))
    dt = f / SR
    ph = (ph0 + np.cumsum(dt)) % 1.0
    y = 2 * ph - 1
    m = ph < dt
    t = ph[m] / dt[m]
    y[m] -= t + t - t * t - 1
    m = ph > 1 - dt
    t = (ph[m] - 1) / dt[m]
    y[m] -= t * t + t + t + 1
    return y


def sine(freq, n: int, ph0: float = 0.0) -> np.ndarray:
    f = np.broadcast_to(np.asarray(freq, float), (n,))
    return np.sin(2 * np.pi * (ph0 + np.cumsum(f) / SR))


def noise(n: int, seed: str, ch: int = 1) -> np.ndarray:
    r = rng(seed).standard_normal((n, ch) if ch > 1 else n)
    return r


def ar(n: int, attack: float, tau: float) -> np.ndarray:
    t = secs(n)
    return np.minimum(t / max(attack, 1e-4), 1.0) * np.exp(-np.maximum(t - attack, 0) / tau)


def hold_env(n: int, attack: float, release: float) -> np.ndarray:
    t = secs(n)
    e = np.minimum(t / max(attack, 1e-4), 1.0)
    rl = ns(release)
    if rl < n:
        e[-rl:] *= 0.5 + 0.5 * np.cos(np.linspace(0, np.pi, rl))
    return e


def soft(x: np.ndarray, drive: float = 1.5) -> np.ndarray:
    return np.tanh(drive * x) / np.tanh(drive)


def make_ir(rt60: float, length: float, predelay: float, damp: float, seed: str) -> np.ndarray:
    n = ns(length)
    t = secs(n)
    ir = noise(n, seed, 2) * np.exp(-6.9 * t / rt60)[:, None]
    ir = filt(ir, "low", damp, 1)
    ir[: ns(0.004)] *= np.linspace(0, 1, ns(0.004))[:, None]
    ir = np.concatenate([np.zeros((ns(predelay), 2)), ir])
    return ir / np.sqrt((ir**2).sum(0, keepdims=True))


def reverb(x: np.ndarray, ir: np.ndarray) -> np.ndarray:
    mid = x.mean(1)
    out = np.stack([signal.fftconvolve(mid, ir[:, c])[: len(x)] for c in range(2)], 1)
    return out


def pingpong(x: np.ndarray, delay: float, fb: float = 0.42, taps: int = 6, damp: float = 3500) -> np.ndarray:
    mono = filt(x.mean(1), "low", damp, 1)
    out = np.zeros_like(x)
    d = ns(delay)
    for k in range(1, taps + 1):
        g = fb**k
        sh = k * d
        if sh >= len(x):
            break
        ch = (k + 1) % 2
        out[sh:, ch] += mono[: len(x) - sh] * g
    return out


def duck(kicks: list[float], depth: float = 0.55, rel: float = 0.14) -> np.ndarray:
    g = np.ones(N)
    n = ns(0.6)
    t = secs(n)
    curve = 1 - depth * np.minimum(t / 0.006, 1) * np.exp(-t / rel)
    for k in kicks:
        i = int(round(k * SR))
        if 0 <= i < N:
            m = min(n, N - i)
            g[i : i + m] = np.minimum(g[i : i + m], curve[:m])
    return g


# ----------------------------------------------------------------------------- instruments
def kick(tag: str = "k", length: float = 0.5) -> np.ndarray:
    n = ns(length)
    t = secs(n)
    f = 50 + 115 * np.exp(-t / 0.032) + 40 * np.exp(-t / 0.004)
    body = sine(f, n) * np.exp(-t / 0.24)
    click = filt(noise(n, tag) * np.exp(-t / 0.0015), "high", 2500) * 0.35
    return soft(body + click, 1.8) * hold_env(n, 0.0005, 0.03)


def clap(tag: str) -> np.ndarray:
    n = ns(0.4)
    t = secs(n)
    env = np.zeros(n)
    for k, o in enumerate((0.0, 0.009, 0.018)):
        e = np.where(t >= o, np.exp(-(t - o) / 0.0045), 0)
        env += e * (0.8 + 0.1 * k)
    env += np.where(t >= 0.026, np.exp(-(t - 0.026) / 0.095), 0) * 0.9
    x = filt(noise(n, tag), "band", (950, 5200)) * env
    return x * 1.4


def hat(tag: str, open_: bool = False) -> np.ndarray:
    n = ns(0.35 if open_ else 0.08)
    t = secs(n)
    x = filt(noise(n, tag), "high", 7200)
    metal = sum(np.sign(sine(f, n)) for f in (3110, 4720, 6040, 7930)) * 0.04
    return (x + filt(metal, "high", 6000)) * ar(n, 0.0007, 0.16 if open_ else 0.022)


def snare(tag: str, tone: float = 1.0) -> np.ndarray:
    n = ns(0.3)
    t = secs(n)
    body = sine(190 + 40 * np.exp(-t / 0.01), n) * np.exp(-t / 0.05) * 0.55 * tone
    sn = filt(noise(n, tag), "band", (1500, 9000)) * np.exp(-t / 0.12)
    return body + sn


def crash(tag: str, length: float = 2.6) -> np.ndarray:
    n = ns(length)
    t = secs(n)
    x = filt(noise(n, tag, 2), "high", 3800) * np.exp(-t / 0.9)[:, None]
    r = rng(tag + "p")
    part = sum(sine(r.uniform(3200, 9500), n, r.random()) * r.uniform(0.3, 1) for _ in range(10))
    part = (part * np.exp(-t / 0.7) * 0.06)[:, None]
    return (x + part) * (np.minimum(t / 0.002, 1) * hold_env(n, 0.0, length * 0.35))[:, None]


def impact(tag: str, length: float = 2.2, f0: float = 58) -> np.ndarray:
    n = ns(length)
    t = secs(n)
    boom = sine(f0 * (0.55 + 0.45 * np.exp(-t / 0.18)), n) * np.exp(-t / 0.75)
    thud = filt(noise(n, tag), "low", 220) * np.exp(-t / 0.12) * 1.2
    return soft(boom + thud, 1.4)


def riser(tag: str, length: float, f_lo: float = 300, f_hi: float = 7000) -> np.ndarray:
    n = ns(length)
    p = np.linspace(0, 1, n)
    fcs = f_lo * (f_hi / f_lo) ** (p**1.6)
    x = sweep(noise(n, tag, 2), fcs, "band", 1.35)
    tone = sum(saw(mtof(m) * (1 + p**2), n, k * 0.31) for k, m in enumerate((45, 52, 57)))
    tone = filt(tone, "low", 2400)[:, None] * 0.12
    return (x + tone) * (p**2.2)[:, None]


def reverse_crash(tag: str, length: float) -> np.ndarray:
    c = crash(tag, length + 0.2)[::-1][-ns(length) :]
    p = np.linspace(0, 1, len(c))
    return c * (p**1.5)[:, None]


def supersaw(midi_notes, length: float, tag: str, cutoff: float, attack: float = 0.25, release: float = 0.4) -> np.ndarray:
    n = ns(length + release)
    out = np.zeros((n, 2))
    r = rng(tag)
    for m in midi_notes:
        f = mtof(m)
        for k, cents in enumerate((-14, -6, 0, 6, 14)):
            v = saw(f * 2 ** (cents / 1200), n, r.random())
            pan = (k - 2) / 2.4
            a = (pan + 1) * np.pi / 4
            out[:, 0] += v * np.cos(a)
            out[:, 1] += v * np.sin(a)
    out = filt(out, "low", cutoff)
    env = np.minimum(secs(n) / attack, 1.0)
    rl = ns(release)
    env[-rl:] *= np.linspace(1, 0, rl) ** 2
    return out * env[:, None] / (len(midi_notes) * 3.0)


def pluck(midi: float, tag: str, length: float = 0.45, bright: float = 1.0) -> np.ndarray:
    n = ns(length)
    t = secs(n)
    f = mtof(midi)
    r = rng(tag)
    y = np.zeros(n)
    for h in range(1, 14):
        if f * h > 15000:
            break
        y += np.sin(2 * np.pi * f * h * t + r.random() * 6.28) / h * np.exp(-t * (5 + 3.2 * h / bright))
    return y * np.minimum(t / 0.0015, 1) * 0.5


def bell(midi: float, length: float = 2.4, index: float = 2.0, tag: str = "b") -> np.ndarray:
    n = ns(length)
    t = secs(n)
    f = mtof(midi)
    mod = np.sin(2 * np.pi * 3.5 * f * t) * index * np.exp(-t / 0.22)
    y = np.sin(2 * np.pi * f * t + mod) * np.exp(-t / 1.1)
    y += 0.25 * np.sin(2 * np.pi * 2.0 * f * t) * np.exp(-t / 0.5)
    return y * np.minimum(t / 0.002, 1) * 0.5


def bass_note(midi: float, length: float, grit: float = 0.25) -> np.ndarray:
    n = ns(length)
    f = mtof(midi)
    sub = sine(f, n)
    mid = filt(saw(f * 2, n, 0.2), "low", 420) * grit
    return soft(sub + mid, 1.3) * hold_env(n, 0.004, min(0.03, length / 3))


# ----------------------------------------------------------------------------- music
CHORDS = {
    "Fmaj9": ([53, 57, 60, 64, 67], 41),
    "G6": ([55, 59, 62, 64, 71], 43),
    "Am9": ([57, 60, 64, 67, 71], 45),
    "Em7": ([52, 55, 59, 62, 67], 40),
    "Esus": ([52, 57, 59, 64, 65], 40),
    "Cmaj9": ([60, 64, 67, 71, 74], 36),
}

END_BEAT = (DUR - T0) / BEAT
INTRO_START = -T0 / BEAT

# (start beat, end beat, chord)
PROGRESSION = [
    (INTRO_START, 0, "Am9"),
    (0, 4, "Fmaj9"), (4, 8, "G6"),
    (8, 12, "Fmaj9"), (12, 16, "Am9"), (16, 20, "G6"), (20, 22, "Em7"),
    (22, 26, "Fmaj9"), (26, 30, "Am9"), (30, 34, "G6"), (34, 36, "Em7"),
    (36, 39, "Esus"),
    (39, 43, "Fmaj9"), (43, 47, "G6"), (47, 51, "Am9"), (51, 55, "Cmaj9"),
    (55, 57, "Fmaj9"), (57, 58, "G6"),
    (58, END_BEAT, "Cmaj9"),
]

SECTIONS = {"title": (0, 8), "join": (8, 22), "feat": (22, 34), "fill": (34, 36), "tension": (36, 39), "hero": (39, 55), "pre": (55, 58), "end": (58, END_BEAT)}


def chord_at(b: float) -> str:
    for s, e, c in PROGRESSION:
        if s <= b < e:
            return c
    return PROGRESSION[-1][2]


def build_music() -> dict[str, np.ndarray]:
    drums, bass, pads, arp, bells, fx = Bus(), Bus(), Bus(), Bus(), Bus(), Bus()
    kicks: list[float] = []

    def K(b: float, g: float = 1.0) -> None:
        drums.add(kick(f"k{b}"), beat(b), 0.8 * g)
        kicks.append(beat(b))

    # --- drums
    for b in (0, 4):
        K(b)
    for b in (2, 6):
        drums.add(clap(f"c{b}"), beat(b), 0.28)
    for i in range(16):
        b = 2 + i * 0.5
        if b < 8:
            drums.add(hat(f"h{b}"), beat(b), 0.10 if i % 2 else 0.06, 0.25)
    for lo, hi, opn in ((8, 22, False), (22, 34, False), (39, 55, True)):
        for b in np.arange(lo, hi, 1.0):
            K(b, 1.0 if (b - lo) % 4 == 0 else 0.92)
            if int(b - lo) % 2 == 1:
                drums.add(clap(f"c{b}"), beat(b), 0.34)
            drums.add(hat(f"h{b}o", open_=opn), beat(b + 0.5), 0.12 if opn else 0.13, 0.2)
            for q in (0.25, 0.75):
                drums.add(hat(f"h{b}{q}"), beat(b + q), 0.045, -0.3)
    # fill 34-36 and tension roll 36-39
    for b in (34, 35):
        K(b, 0.9)
    for b in (35, 35.5, 35.75):
        drums.add(snare(f"s{b}"), beat(b), 0.22)
    rolls = list(np.arange(37, 38, 0.25)) + list(np.arange(38, 38.875, 0.125))
    for k, b in enumerate(rolls):
        drums.add(snare(f"r{b}", 0.6), beat(b), 0.07 + 0.22 * k / len(rolls), 0.15 * np.sin(k))
    # pre-end 55-58
    for b in (55, 56):
        K(b, 0.85)
    for k, b in enumerate(np.arange(57, 58, 0.25)):
        drums.add(snare(f"p{b}", 0.6), beat(b), 0.08 + 0.05 * k)

    # --- impacts / crashes / risers (musical fx)
    fx.add(impact("i0"), beat(0), 0.40)
    fx.add(crash("x0"), beat(0), 0.20)
    fx.add(crash("x8", 2.0), beat(8), 0.13)
    fx.add(crash("x22", 2.0), beat(22), 0.11)
    fx.add(impact("i39", 2.4, 52), beat(39), 0.44)
    fx.add(crash("x39"), beat(39), 0.24)
    fx.add(crash("x47", 2.0), beat(47), 0.14)
    fx.add(impact("i58", 3.2, 48), beat(58), 0.46)
    fx.add(crash("x58", 3.4), beat(58), 0.24)
    fx.add(riser("rs0", beat(0) - 0.4), 0.4, 0.16)
    fx.add(reverse_crash("rc0", 1.4), beat(0) - 1.4, 0.16)
    fx.add(riser("rs8", BEAT * 2, 600, 6000), beat(6), 0.07)
    fx.add(riser("rs39", BEAT * 3, 250, 9000), beat(36), 0.22)
    fx.add(reverse_crash("rc58", BEAT * 2), beat(56), 0.16)

    # --- bass
    def bass_line(lo: float, hi: float, mode: str) -> None:
        b = lo
        while b < hi - 1e-6:
            root = CHORDS[chord_at(b)][1]
            if mode == "whole":
                ln = min(4, hi - b)
                bass.add(bass_note(root, ln * BEAT * 0.98, 0.15), beat(b), 0.55)
                b += 4
                continue
            step = 0.5
            octave = mode == "bounce" and round((b - lo) / step) % 2 == 1
            bass.add(bass_note(root + (12 if octave else 0), BEAT * step * 0.85, 0.5), beat(b), 0.62 if not octave else 0.42)
            b += step

    bass_line(0, 8, "whole")
    bass_line(8, 34, "eighths")
    bass_line(34, 36, "eighths")
    bass.add(bass_note(40, BEAT * 2.9, 0.4) * np.linspace(0.3, 1, ns(BEAT * 2.9)), beat(36), 0.5)
    bass_line(39, 55, "bounce")
    bass_line(55, 57, "eighths")
    bass.add(bass_note(36, (END_BEAT - 58) * BEAT, 0.12) * np.exp(-secs(ns((END_BEAT - 58) * BEAT)) / 2.2), beat(58), 0.6)

    # --- pads
    for s, e, c in PROGRESSION:
        notes = CHORDS[c][0]
        t_s = max(0.0, beat(s))
        length = beat(e) - t_s
        if c == "Esus":
            cutoff = 900
        elif s < 0:
            cutoff = 1400
        elif 39 <= s < 55 or s >= 58:
            cutoff = 3600
        elif s >= 8:
            cutoff = 2600
        else:
            cutoff = 2200
        attack = 1.6 if s < 0 else (0.08 if s in (0, 39, 58) else 0.18)
        rel = 2.2 if s >= 58 else 0.35
        pad = supersaw(notes, length, f"pad{s}", cutoff, attack, rel)
        if s >= 58:
            pad *= np.exp(-secs(len(pad)) / 6)[:, None]
        pads.add(pad, t_s, 0.55)
    # intro: open the filter as the phone wakes up
    i_end = ns(beat(0))
    pads.x[:i_end] = sweep(pads.x[:i_end], np.geomspace(220, 2400, i_end), "low")

    # --- arp (16ths, chord tones up and down)
    pattern = [0, 2, 4, 1, 3, 4, 2, 0]
    b = -4.0
    k = 0
    while b < 58:
        sec = "intro" if b < 0 else next((nm for nm, (lo, hi) in SECTIONS.items() if lo <= b < hi), "end")
        if sec == "tension":
            b += 0.25
            k += 1
            continue
        step = 0.5 if sec == "intro" else 0.25
        notes = CHORDS[chord_at(b)][0]
        m = notes[pattern[k % len(pattern)]] + (12 if sec in ("hero",) and k % 8 >= 4 else 0)
        g = {"intro": 0.05, "title": 0.08, "join": 0.10, "feat": 0.11, "fill": 0.08, "hero": 0.12, "pre": 0.07}.get(sec, 0.08)
        bright = {"intro": 0.5, "title": 0.8, "hero": 1.4}.get(sec, 1.0)
        arp.add(pluck(m + 12, f"a{k}", 0.4, bright), beat(b), g * (1.0 if k % 4 == 0 else 0.75), 0.35 * np.sin(k * 0.7))
        b += step
        k += 1

    # --- bells: hook in the hero section, player motif at the title and end
    hook = [(0, 76), (0.75, 79), (1.5, 81), (2.5, 79), (3, 76), (4, 74), (4.75, 76), (5.5, 79), (6.5, 76)]
    for rep in range(2):
        for off, m in hook:
            bb = 39 + rep * 8 + off
            if bb < 55:
                bells.add(bell(m, 1.8, 1.6, f"bh{bb}"), beat(bb), 0.16, 0.2)
    for i, m in enumerate((76, 79, 83, 86)):  # E5 G5 B5 D6, the player motif
        bells.add(bell(m, 2.6, 2.2, f"bt{i}"), fr("title", ev("title", "ringDraw")[i]), 0.11, -0.45 + 0.3 * i)
    for i, m in enumerate((72, 76, 79, 83, 86)):  # Cmaj9 bloom on the end card
        bells.add(bell(m, 3.6, 1.8, f"be{i}"), beat(58) + i * BEAT / 2, 0.12, -0.4 + 0.2 * i)

    # --- sidechain pump + reverb
    g = duck(kicks)[:, None]
    pads.x *= g
    bass.x *= 0.35 + 0.65 * g
    arp.x *= 0.5 + 0.5 * g
    ir = make_ir(2.6, 3.2, 0.025, 5500, "hall")
    wet = reverb(pads.x * 0.25 + arp.x * 0.6 + bells.x * 0.7 + drums.x * 0.05 + fx.x * 0.15, ir)
    dly = pingpong(arp.x + bells.x * 0.6, BEAT * 0.75, 0.38, 5)
    music = drums.x * 1.0 + bass.x * 0.7 + pads.x * 1.35 + arp.x * 1.25 + bells.x * 1.1 + fx.x * 1.0 + wet * 0.55 + dly * 0.35
    music = filt(music, "high", 36)
    return {"music": music, "drums": drums.x, "bass": bass.x, "pads": pads.x}


# ----------------------------------------------------------------------------- sound effects
def whoosh(tag: str, length: float, f_lo: float = 250, f_hi: float = 2600, pan_from: float = -0.6, pan_to: float = 0.6, peak: float = 0.55) -> np.ndarray:
    n = ns(length)
    p = np.linspace(0, 1, n)
    shape = np.where(p < peak, p / peak, (1 - p) / (1 - peak))
    shape = np.sin(shape * np.pi / 2) ** 2
    fcs = f_lo + (f_hi - f_lo) * shape
    x = sweep(noise(n, tag), fcs, "band", 1.6) * shape
    pan = pan_from + (pan_to - pan_from) * p
    a = (pan + 1) * np.pi / 4
    return np.stack([x * np.cos(a), x * np.sin(a)], 1) * np.sqrt(2)


def tap(tag: str, f: float = 1900, gain: float = 1.0) -> np.ndarray:
    n = ns(0.06)
    t = secs(n)
    tick = filt(noise(n, tag) * np.exp(-t / 0.0012), "high", 1800) * 0.5
    blip = sine(f * (1 + 0.25 * np.exp(-t / 0.004)), n) * np.exp(-t / 0.012)
    return filt(tick + blip * 0.5, "low", 7000) * gain


def pop_note(midi: float, tag: str) -> np.ndarray:
    n = ns(0.5)
    t = secs(n)
    f = mtof(midi)
    body = sine(f * (1 + 0.5 * np.exp(-t / 0.008)), n) * np.exp(-t / 0.16)
    body += 0.3 * sine(2 * f, n) * np.exp(-t / 0.06)
    click = filt(noise(n, tag) * np.exp(-t / 0.001), "high", 3000) * 0.25
    return (body + click) * 0.6


def stamp(tag: str) -> np.ndarray:
    n = ns(0.3)
    t = secs(n)
    body = sine(105 * (1 + 0.6 * np.exp(-t / 0.01)), n) * np.exp(-t / 0.09)
    click = filt(noise(n, tag) * np.exp(-t / 0.002), "band", (1500, 6000)) * 0.4
    return soft(body + click, 1.5) * 0.8


def shatter(tag: str) -> np.ndarray:
    n = ns(1.6)
    t = secs(n)
    out = np.zeros((n, 2))
    burst = filt(noise(n, tag, 2), "high", 1800) * (np.exp(-t / 0.05) * np.minimum(t / 0.0008, 1))[:, None]
    out += burst * 0.9
    thump = (sine(80 * (1 + np.exp(-t / 0.02)), n) * np.exp(-t / 0.12))[:, None] * 0.7
    out += thump
    r = rng(tag + "tinkle")
    for k in range(70):
        st = r.exponential(0.12)
        if st > 1.1:
            continue
        f = r.uniform(2400, 9500)
        m = ns(0.25)
        tt = secs(m)
        ping = np.sin(2 * np.pi * f * tt + r.random() * 6) * np.exp(-tt / r.uniform(0.015, 0.08))
        ping += 0.5 * np.sin(2 * np.pi * f * 1.51 * tt) * np.exp(-tt / 0.02)
        g = r.uniform(0.08, 0.28) * np.exp(-st / 0.5)
        i = ns(st)
        e = min(i + m, n)
        pan = r.uniform(-0.9, 0.9)
        a = (pan + 1) * np.pi / 4
        out[i:e, 0] += ping[: e - i] * g * np.cos(a) * 1.4
        out[i:e, 1] += ping[: e - i] * g * np.sin(a) * 1.4
    return out


def thunk(tag: str) -> np.ndarray:
    n = ns(0.6)
    t = secs(n)
    body = sine(150 * (0.38 + 0.62 * np.exp(-t / 0.025)), n) * np.exp(-t / 0.14)
    wood = filt(noise(n, tag) * np.exp(-t / 0.03), "band", (280, 900)) * 0.6
    tick = filt(noise(n, tag + "t") * np.exp(-t / 0.0015), "high", 3500) * 0.25
    return soft(body + wood + tick, 1.6)


def buzz(tag: str, length: float) -> np.ndarray:
    """Phone vibration motor: a gritty ~170 Hz buzz with a sub thump."""
    n = ns(length)
    t = secs(n)
    wob = 172 + 6 * np.sin(2 * np.pi * 9 * t)
    motor = np.sign(sine(wob, n)) * 0.5 + saw(wob * 2, n) * 0.2
    motor = filt(motor, "band", (90, 900)) * (0.7 + 0.3 * np.sin(2 * np.pi * 23 * t))
    sub = sine(48, n) * np.exp(-t / 0.18)
    env = hold_env(n, 0.006, 0.05)
    return (motor * 0.6 + sub * 0.8) * env


def scanner(tag: str, length: float) -> np.ndarray:
    n = ns(length)
    p = np.linspace(0, 1, n)
    f = 700 + 900 * p
    y = sine(f, n) * (0.55 + 0.45 * np.sin(2 * np.pi * 28 * secs(n)))
    y = filt(y + 0.15 * filt(noise(n, tag), "band", (2000, 5000)), "low", 4000)
    return y * np.sin(np.pi * p) ** 0.6 * 0.4


def chime(notes, tag: str, gap: float = 0.07) -> np.ndarray:
    n = ns(0.6 + gap * len(notes))
    out = np.zeros(n)
    for i, m in enumerate(notes):
        b = bell(m, 0.6, 0.8, f"{tag}{i}")
        s = ns(i * gap)
        out[s : s + len(b)] += b[: n - s]
    return out


def shimmer(tag: str, notes=(84, 88, 91, 95, 98), length: float = 2.4) -> np.ndarray:
    n = ns(length)
    out = np.zeros((n, 2))
    for i, m in enumerate(notes):
        b = bell(m, length - i * 0.04, 1.2, f"{tag}{i}") * 0.6
        s = ns(i * 0.04)
        pan = -0.6 + 1.2 * i / (len(notes) - 1)
        a = (pan + 1) * np.pi / 4
        out[s:, 0] += b[: n - s] * np.cos(a)
        out[s:, 1] += b[: n - s] * np.sin(a)
    p = np.linspace(0, 1, n)
    air = filt(noise(n, tag + "air", 2), "high", 7000) * (np.exp(-p * 6) * np.minimum(p * 40, 1))[:, None] * 0.25
    return out + air


def zip_(tag: str, length: float) -> np.ndarray:
    n = ns(length)
    p = np.linspace(0, 1, n)
    x = sweep(noise(n, tag), 900 * (8 ** p), "band", 1.3)
    return x * np.sin(np.pi * p) ** 0.5


def warn(tag: str) -> np.ndarray:
    n = ns(0.5)
    t = secs(n)
    y = np.zeros(n)
    for o, f in ((0.0, 233.1), (0.16, 207.7)):  # Bb3 -> Ab3, low and soft
        m = t >= o
        tt = t[m] - o
        y[m] += filt(saw(f, m.sum()), "low", 1100) * np.exp(-tt / 0.09)
    return y * 0.5


def flicker(tag: str) -> np.ndarray:
    n = ns(0.05)
    t = secs(n)
    return filt(noise(n, tag) * np.exp(-t / 0.004), "band", (1500, 7000)) + sine(120, n) * np.exp(-t / 0.02) * 0.4


def type_ticks(scene: str, chars: int) -> list[float]:
    """One tick per frame in which the typed text grows (matches the on-screen typing)."""
    a, b = ev(scene, "typeStart"), ev(scene, "typeEnd")
    out = []
    prev = 0
    for f in range(a, b + 1):
        typed = int(np.floor((f - a) / (b - a) * chars)) if b > a else chars
        if typed > prev:
            out.append(fr(scene, f))
            prev = typed
    return out


def build_sfx() -> np.ndarray:
    s = Bus()
    # cold open: the phone drifts in, its screen flickers on
    s.add(whoosh("w-arrive", 1.4, 150, 1100, 0.7, 0.2, 0.45), fr("coldOpen", ev("coldOpen", "arrive")), 0.22)
    on, on_end = ev("coldOpen", "screenOn"), ev("coldOpen", "screenOnEnd")
    prev = None
    for f in range(on, on_end):
        lit = np.sin(f * 2.7) > 0.2
        if lit != prev:
            s.add(flicker(f"fl{f}"), fr("coldOpen", f), 0.10, 0.35)
            prev = lit
    s.add(chime([69, 76], "on", 0.05), fr("coldOpen", on_end - 2), 0.10, 0.3)
    s.add(whoosh("w-exit", 0.7, 300, 3200, -0.2, 0.3, 0.8), fr("coldOpen", ev("coldOpen", "exit")) + 0.15, 0.30)

    # title: logo dot, light sweep, exit
    s.add(shimmer("sh-title", (84, 88, 91, 95)), fr("title", ev("title", "dot")), 0.17)
    s.add(whoosh("w-sweep", 0.8, 3000, 9000, -0.7, 0.7, 0.5), fr("title", ev("title", "sweep")), 0.07)
    s.add(whoosh("w-title-out", 0.6, 300, 2800, 0.4, -0.4, 0.7), fr("title", ev("title", "exit")), 0.22)

    # Scan. Sit. Play.
    for k, key in enumerate(("scan", "sit", "play")):
        s.add(stamp(f"st{k}"), fr("join", ev("join", key)), 0.30, -0.45)
    s.add(whoosh("w-fly", 1.0, 200, 2200, 0.8, 0.3, 0.55), fr("join", ev("join", "flyIn")), 0.26)
    s.add(scanner("scan", (ev("join", "beamEnd") - ev("join", "beam")) / FPS), fr("join", ev("join", "beam")), 0.16, 0.2)
    s.add(chime([88, 95], "lock", 0.06), fr("join", ev("join", "lockEnd")), 0.14, 0.35)
    s.add(whoosh("w-rot", 0.45, 500, 3000, 0.3, 0.0, 0.5), fr("join", ev("join", "sit") - 4), 0.16)
    for i, (f, m) in enumerate(zip(ev("join", "join"), (76, 79, 83, 86))):
        if i:
            s.add(whoosh(f"w-p{i}", 0.5, 300, 2400, 0.8, 0.2 * i, 0.6), fr("join", f - 12), 0.10)
        s.add(pop_note(m, f"pop{i}"), fr("join", f), 0.30, -0.3 + 0.25 * i)
    for i in range(4):
        s.add(tap(f"tp{i}", 1700 + 120 * i, 0.9), fr("join", ev("join", "play") + i * ev("join", "bounceStep")), 0.16, -0.3 + 0.25 * i)
    s.add(whoosh("w-push", 0.9, 200, 3500, 0.0, 0.0, 0.75), fr("join", ev("join", "exit")), 0.30)

    # controls: phone sweeps in, a few soft thumb taps on glass
    s.add(whoosh("w-ctl", 0.7, 250, 2400, 0.9, 0.3, 0.45), fr("controls", ev("controls", "enter")), 0.22)
    for i, off in enumerate((12, 20, 26, 34, 44, 50, 58, 66)):
        s.add(tap(f"ct{i}", 1500 + (i % 3) * 260, 0.8), fr("controls", off), 0.09, 0.2 + 0.1 * (i % 3))
    s.add(whoosh("w-ctl-out", 0.5, 300, 2600, 0.3, 0.9, 0.6), fr("controls", ev("controls", "exit")), 0.16)

    # rumble + gyro
    for a, b in ev("feel", "rumble"):
        s.add(buzz(f"bz{a}", (b - a) / FPS), fr("feel", a), 0.42, 0.25)
    s.add(whoosh("w-gyro", 1.5, 200, 1200, -0.5, 0.6, 0.5), fr("feel", ev("feel", "gyro")), 0.14)
    s.add(chime([91], "xh", 0.0), fr("feel", ev("feel", "crosshair")), 0.08, 0.3)
    s.add(whoosh("w-feel-out", 0.5, 300, 2600, 0.3, 0.9, 0.6), fr("feel", ev("feel", "exit")), 0.14)

    # zero certificates: warning, strike, shatter, the app icon lands, the URL types in
    s.add(warn("warn"), fr("zeroCert", ev("zeroCert", "card")) + 0.05, 0.22, 0.35)
    s.add(zip_("zip", (ev("zeroCert", "strikeEnd") - ev("zeroCert", "strike")) / FPS), fr("zeroCert", ev("zeroCert", "strike")), 0.20, 0.3)
    s.add(shatter("glass"), fr("zeroCert", ev("zeroCert", "shatter")), 0.42)
    s.add(whoosh("w-phone", 0.9, 180, 1600, 0.4, 0.3, 0.6), fr("zeroCert", ev("zeroCert", "phoneIn")), 0.20)
    drop = ev("zeroCert", "iconDrop")
    s.add(whoosh("w-drop", 0.25, 800, 3500, 0.35, 0.35, 0.8), fr("zeroCert", drop), 0.10)
    s.add(thunk("thunk"), fr("zeroCert", drop + ev("zeroCert", "iconLand")), 0.55, 0.3)
    s.add(chime([84, 91], "landed", 0.05), fr("zeroCert", drop + ev("zeroCert", "landed")), 0.12, 0.35)
    for k, t in enumerate(type_ticks("zeroCert", len("https://192-168-1-42.local-ip.sh:5000"))):
        s.add(tap(f"ty{k}", 2600 + 500 * rng(f"tz{k}").random(), 0.6), t, 0.07 * (0.8 + 0.4 * rng(f"tg{k}").random()), -0.4)
    s.add(whoosh("w-zc-out", 0.5, 300, 2600, 0.3, 0.9, 0.6), fr("zeroCert", ev("zeroCert", "exit")), 0.16)

    # platforms: two cards flip in
    for i, f in enumerate(ev("platforms", "cards")):
        s.add(whoosh(f"w-card{i}", 0.4, 400, 3000, 0.1 + 0.4 * i, 0.3 + 0.4 * i, 0.6), fr("platforms", f), 0.14)
        s.add(tap(f"card{i}", 900, 0.8), fr("platforms", f + 9), 0.10, 0.3 + 0.3 * i)
    # latency: a speed pass and the ping pill
    s.add(whoosh("w-speed", 0.8, 1200, 6000, 0.9, -0.9, 0.35), fr("latency", 0), 0.16)
    s.add(pop_note(91, "pill"), fr("latency", ev("latency", "pill")), 0.18, 0.4)

    # end card: ring draws (player motif lives in the music), logo shimmer, chips, URL, CTA
    s.add(whoosh("w-end", 0.6, 300, 2800, -0.3, 0.3, 0.7), fr("end", 0) - 0.3, 0.18)
    s.add(shimmer("sh-end"), fr("end", ev("end", "dot")), 0.22)
    for i, f in enumerate(ev("end", "chips")):
        s.add(tap(f"chip{i}", 2200 + 180 * i, 0.7), fr("end", f), 0.07, -0.5 + 0.25 * i)
    for k, t in enumerate(type_ticks("end", len("github.com/ToTt0G/open-web-controller"))):
        s.add(tap(f"te{k}", 2600 + 500 * rng(f"tez{k}").random(), 0.6), t, 0.06 * (0.8 + 0.4 * rng(f"teg{k}").random()), -0.2)
    s.add(pop_note(84, "cta"), fr("end", ev("end", "cta")), 0.22, 0.25)
    s.add(chime([88, 91, 96], "cta-sparkle", 0.05), fr("end", ev("end", "cta")) + 0.05, 0.06, 0.3)
    # only the first light sweep gets a sound; the last one stays silent so the outro ends clean
    s.add(whoosh("w-esw", 1.0, 3000, 9000, -0.7, 0.7, 0.5), fr("end", ev("end", "sweeps")[0]), 0.05)

    ir = make_ir(1.6, 2.0, 0.015, 7000, "room")
    return s.x + reverb(s.x, ir) * 0.18


# ----------------------------------------------------------------------------- loudness
_K1 = ([1.53512485958697, -2.69169618940638, 1.19839281085285], [1.0, -1.69065929318241, 0.73248077421585])
_K2 = ([1.0, -2.0, 1.0], [1.0, -1.99004745483398, 0.99007225036621])


def _kweight(x: np.ndarray) -> np.ndarray:
    return signal.lfilter(*_K2, signal.lfilter(*_K1, x, axis=0), axis=0)


def lufs(x: np.ndarray) -> float:
    """ITU-R BS.1770-4 integrated loudness (48 kHz)."""
    y = _kweight(x)
    e = np.concatenate([[0.0], np.cumsum((y**2).sum(1))])
    blk, hop = ns(0.4), ns(0.1)
    idx = np.arange(0, len(y) - blk + 1, hop)
    ms = (e[idx + blk] - e[idx]) / blk
    lk = -0.691 + 10 * np.log10(ms + 1e-20)
    g = ms[lk > -70]
    if not len(g):
        return -70.0
    rel = -0.691 + 10 * np.log10(g.mean()) - 10
    g2 = g[-0.691 + 10 * np.log10(g) > rel]
    return float(-0.691 + 10 * np.log10(g2.mean()))


def short_term(x: np.ndarray, t0: float, t1: float) -> float:
    y = _kweight(x[ns(t0) : ns(t1)])
    return float(-0.691 + 10 * np.log10((y**2).sum(1).mean() + 1e-20))


def true_peak_db(x: np.ndarray) -> float:
    up = signal.resample_poly(x, 4, 1, axis=0)
    return float(20 * np.log10(np.abs(up).max() + 1e-12))


def limiter(x: np.ndarray, ceiling_db: float, look: float = 0.004, release: float = 0.12) -> np.ndarray:
    c = db(ceiling_db)
    up = np.abs(signal.resample_poly(x, 4, 1, axis=0)).max(1)
    pk = np.pad(up, (0, (-len(up)) % 4)).reshape(-1, 4).max(1)[: len(x)]
    need = np.minimum(1.0, c / np.maximum(pk, 1e-9))
    la = ns(look)
    need = ndimage.minimum_filter1d(need, 2 * la + 1, mode="nearest")
    # instant attack (lookahead already), smooth release
    a = np.exp(-1 / (release * SR))
    g = np.empty_like(need)
    cur = 1.0
    for i, v in enumerate(need):
        cur = v if v < cur else v + (cur - v) * a
        g[i] = cur
    g = ndimage.uniform_filter1d(g, la)  # remove zipper from the min filter
    return x * g[:, None]


def fades(x: np.ndarray, fin: float = 0.05, fout: float = 1.1) -> np.ndarray:
    a, b = ns(fin), ns(fout)
    x[:a] *= np.linspace(0, 1, a)[:, None]
    x[-b:] *= (np.cos(np.linspace(0, np.pi / 2, b)) ** 2)[:, None]
    return x


# ----------------------------------------------------------------------------- main
def ffmpeg_loudness(path: Path) -> tuple[float, float]:
    r = subprocess.run(["ffmpeg", "-nostats", "-hide_banner", "-i", str(path), "-filter_complex", "ebur128=peak=true", "-f", "null", "-"], capture_output=True, text=True)
    tail = r.stderr[r.stderr.rfind("Summary:") :]
    i = float(re.search(r"I:\s+(-?[\d.]+) LUFS", tail).group(1))
    tp = float(re.search(r"True peak:\s+Peak:\s+(-?[\d.]+|-inf) dBFS", tail).group(1))
    return i, tp


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-encode", action="store_true")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    PUBLIC.mkdir(parents=True, exist_ok=True)

    print(f"[audio] {DUR:.3f} s @ {SR} Hz, {BPM} BPM, beat 0 at {T0:.3f} s")
    stems = build_music()
    music = stems["music"]
    sfx = build_sfx()

    # music bed sits ~1.5 LU under the final target; SFX on top
    music *= db(TARGET_LUFS - 1.5 - lufs(music))
    sfx *= db(TARGET_LUFS - 5.5 - lufs(sfx))
    # AAC drops content above ~19 kHz; band-limit first so the encoder doesn't add peaks.
    raw = filt(music + sfx, "low", 17500, 4)
    music, sfx = filt(music, "low", 17500, 4), filt(sfx, "low", 17500, 4)

    def master(ceiling: float):
        g1 = db(TARGET_LUFS - lufs(raw))
        m = limiter(raw * g1, ceiling)
        g2 = db(TARGET_LUFS - lufs(m))  # the limiter shaved a little; restore the level
        return fades(limiter(m * g2, ceiling)), g1 * g2

    ceiling = CEILING_DBTP
    mix, gain = master(ceiling)
    music, sfx = fades(music * gain), fades(sfx * gain)  # stems at their level inside the final mix

    wav = OUT / "promo-mix.wav"
    m4a = PUBLIC / "promo-mix.m4a"
    for attempt in range(5):
        wavfile.write(wav, SR, mix.astype(np.float32))
        if args.no_encode:
            break
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav), "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", str(m4a)], check=True)
        i, tp = ffmpeg_loudness(m4a)
        print(f"[audio] encode {attempt + 1}: ceiling {ceiling:.1f} dBTP -> AAC {i:.1f} LUFS, {tp:.1f} dBTP")
        if tp <= -1.0:
            break
        ceiling -= tp + 1.0 + 0.2
        mix, _ = master(ceiling)

    print(f"[audio] mix {lufs(mix):.2f} LUFS integrated, true peak {true_peak_db(mix):.2f} dBTP (pre-encode)")
    print(f"[audio]   music stem {lufs(music):.2f} LUFS, sfx stem {lufs(sfx):.2f} LUFS (as mixed)")
    for k, sc in TIM["scenes"].items():
        a, b = sc["from"] / FPS, min((sc["from"] + sc["dur"]) / FPS, DUR)
        print(f"[audio]   {k:10s} {a:5.2f}-{b:5.2f}s  mix {short_term(mix, a, b):6.1f} LUFS  music {short_term(music, a, b):6.1f}  sfx {short_term(sfx, a, b):6.1f}")
    wavfile.write(OUT / "stem-music.wav", SR, music.astype(np.float32))
    wavfile.write(OUT / "stem-sfx.wav", SR, sfx.astype(np.float32))
    if args.no_encode:
        return
    print(f"[audio] {m4a.relative_to(PROMO)}: {i:.1f} LUFS integrated, {tp:.1f} dBTP true peak (ffmpeg ebur128), {m4a.stat().st_size / 1e6:.2f} MB")
    for name, vf in (("spectrogram.png", "showspectrumpic=s=1600x500:legend=1:color=intensity:scale=log"), ("waveform.png", "showwavespic=s=1600x360:split_channels=1:colors=#3B8BFF|#FF4D8D")):
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(m4a), "-lavfi", vf, "-frames:v", "1", str(OUT / name)], check=True)
    print(f"[audio] analysis images in {OUT.relative_to(PROMO)}/")


if __name__ == "__main__":
    main()
