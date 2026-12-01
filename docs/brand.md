# Open Web Controller — brand

Source of truth for the UI, the promo video and the docs. Tokens here match the CSS custom
properties in `static/css/style.css`.

## Name

- Full name: **Open Web Controller** (always three words, title case).
- Short name: **OWC**. PWA home-screen name: **OWC Pad**.
- Never "OpenWebController", "Open-Web-Controller" or "owc".

## Tagline

- Primary: **Every phone is a controller.**
- Secondary / call to action: **Scan. Sit. Play.**
- One-liner: *Turn any phone into an Xbox-style gamepad for your PC. Up to eight players, no app to install.*

## Idea

Hardware, not a website. The UI looks like a matte graphite gamepad lit by one light: **your
player colour**. Everything neutral is graphite; anything alive (pressed, connected, yours)
glows in the colour of your slot. The brand accent, Volt, is used only for the product itself
(logo, primary calls to action, one line of the lobby headline).

**Only what is necessary.** Every screen is stripped to the things a player needs right now.
No decorative illustration (in particular: no drawn controllers), no background patterns, no
status text that restates what a colour already says. Fewer targets also means fewer mis-taps,
which is the first usability rule of the controller.

## Mark

The **quadrant ring**: a ring cut into four arcs, one per player slot, like the light ring on a
console pad. Top-left = P1, top-right = P2, bottom-left = P3, bottom-right = P4. In the app the
arc for your slot is lit in your player colour and the others are dim. In the logo all four are lit.
Slots 5–8 light the same quadrants again (P5 top-left … P8 bottom-right) in their own colours;
the logo keeps the first four.

- File: `static/icons/icon.svg` (app icon: ring on Ink 900, Volt centre dot).
- Clear space: half the ring's diameter on every side. Minimum size 20 px.

## Wordmark

- Typeface: **Unbounded**, weight 700, sentence case, letter-spacing −0.02em.
- Lockup: quadrant ring, then `Open Web Controller` on one line. Gap = ring radius.
- Stacked lockup (square formats): ring above, `Open Web` / `Controller` on two lines.
- Short lockup: ring + `OWC` in Unbounded 800.
- Colour: Snow on dark, Ink 900 on light. Never set the wordmark in Volt or a player colour.

## Palette

### Core (dark is the default theme)

| Token | Hex | Use |
| --- | --- | --- |
| `--ink-950` | `#07090D` | deepest shadow, vignette |
| `--ink-900` | `#0D1017` | app background |
| `--ink-800` | `#151A24` | surfaces, cards |
| `--ink-700` | `#1E2533` | raised controls, button caps |
| `--ink-600` | `#2B3446` | hairlines, borders |
| `--fog-400` | `#8A94A8` | secondary text, idle legends |
| `--fog-200` | `#C9D1E0` | body text on dark |
| `--snow` | `#F4F6FB` | primary text on dark |
| `--volt` | `#D4FF3A` | brand accent: logo dot, primary CTA, QR frame |
| `--volt-ink` | `#1A2000` | text on Volt |

OLED theme: background `#000000`, surfaces `#0A0C10`, everything else unchanged.
Light theme: background `#EEF0F4`, surfaces `#FFFFFF`, text `#10131A`, borders `#D5DAE3`;
Volt is replaced by `#4B6B00` when used as text.

### Player colours (slot 1–8)

| Slot | Name | Hex | Ring quadrant | Text on light |
| --- | --- | --- | --- | --- |
| P1 | Azure | `#3B8BFF` | top-left | `#244A83` |
| P2 | Rose | `#FF4D8D` | top-right | `#7E2E4F` |
| P3 | Teal | `#1FD6B4` | bottom-left | `#176D61` |
| P4 | Tangerine | `#FF9A2E` | bottom-right | `#7E5123` |
| P5 | Violet | `#9B7DFF` | top-left | `#504483` |
| P6 | Lemon | `#FFE04A` | top-right | `#7E7130` |
| P7 | Lime | `#7CD94A` | bottom-left | `#426E30` |
| P8 | Orchid | `#EE7BF0` | bottom-right | `#76437C` |

- 5–8 sit in the hue gaps of 1–4 at the same brightness and saturation, so the eight read as
  one family. Every colour is at least 5.7:1 on Ink 900, and Ink 950 text on a filled tile is
  at least 6:1.
- Colour is never the only signal: a tile, badge or slot always carries its number too.
- As **text** on the light theme a player colour is mixed 46% with `#10131A` (the "Text on
  light" column, `--player-text-mix` in `tokens.css`), which keeps all eight above 4.5:1 on
  white. Fills, borders and glows use the plain colour on every theme.
- Lemon and Lime are player colours only. Volt stays the brand accent and is never a player.

### Numbering and marks

- Controllers plugged into the PC come first; phones are numbered after them (three PC
  controllers: the first phone is Player 4). A phone keeps the colour of its own slot, so the
  first phone is always Azure whatever its number.
- A PC controller is a quiet graphite tile (Ink 800, Fog 400 number) with a small `PC` mark. It
  has no colour and no actions.
- A slot whose pad is PlayStation-style carries a small `PS` mark in the same place. Marks are
  Figtree 700, uppercase, +0.1em, at 75% opacity. No icons, no logos.

### Face buttons (legend colour on a dark cap, Xbox convention)

| Button | Hex |
| --- | --- |
| A | `#5BE37D` |
| B | `#FF5A5F` |
| X | `#4DA3FF` |
| Y | `#FFD23F` |

### Status

| State | Hex |
| --- | --- |
| Connected | `#3DDC84` |
| Reconnecting | `#FFB020` |
| Offline | `#FF5A5F` |

## Typography

All three are open-source Google Fonts and are vendored as variable woff2 in
`static/vendor/fonts/` so the app works with no internet (LAN play).

| Role | Family | Weights | Notes |
| --- | --- | --- | --- |
| Display | **Unbounded** | 500–800 | wordmark, player numbers, big headings, button legends |
| Text | **Figtree** | 400–700 | body copy, labels, settings |
| Data | **JetBrains Mono** | 500–700 | URLs, IP addresses, latency, key hints |

Fallback stack: `system-ui, -apple-system, "Segoe UI", Roboto, sans-serif`.
Headings are tight (−0.02em). Small caps-style labels are Figtree 700, uppercase, +0.12em.

## Shape and surface

- Corners: 14 px on cards, 22 px on sheets, full radius on pills and round buttons.
- Controls are matte caps with a 1 px top highlight and a soft drop shadow; pressed caps sink
  (scale 0.94, shadow collapses) and light up in the player colour.
- Background: flat Ink 900. No patterns, no glossy gradients, no glassmorphism, no purple.

## Motion

- Fast and physical. Press in: 70 ms. Release: 180 ms with a slight overshoot
  `cubic-bezier(.2, .9, .3, 1.3)`.
- Standard ease for sheets and overlays: `cubic-bezier(.2, .8, .2, 1)`, 240–320 ms.
- Only `transform` and `opacity` animate. Nothing loops while you play.
- Signature moments: the quadrant ring spins once and settles on your slot when you connect;
  a lobby player tile pops in when a phone joins and flashes its colour on every input.
- `prefers-reduced-motion`: no overshoot, no spin — instant state changes with a 120 ms fade.

## Voice

Clear, warm, short. Talk like a friend handing you a controller.

- Say what to do, not what went wrong: "Reconnecting…" not "Socket error".
- Sentence case everywhere. No exclamation marks in UI. No emoji in UI copy.
- Numbers for players: "Player 1", never "P-One" (the compact form "P1" is fine on badges).
- Words we use: phone, TV, PC, player, slot, join, scan. Words we avoid: client, device ID,
  socket, node, virtual HID.

## For the video and social card

- Background Ink 900, wordmark in Snow, one Volt element per frame at most.
- Introduce players in slot order with their colours (Azure, Rose, Teal, Tangerine, then Violet,
  Lemon, Lime, Orchid); the ring filling quadrant by quadrant is the recurring motif. In the
  lobby each player is a rounded square tile holding only its number, in two rows of four:
  outlined when empty, filled with the player colour when in.
- End card: quadrant ring, wordmark, "Every phone is a controller.", repo URL in JetBrains Mono.
