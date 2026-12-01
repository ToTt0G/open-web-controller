# Vendored third-party files

Open Web Controller is played over a LAN, often with no internet, so nothing is loaded from a CDN.

| File | Source | Version | Licence |
| --- | --- | --- | --- |
| `socket.io.min.js` | https://cdn.jsdelivr.net/npm/socket.io-client@4.8.1/dist/socket.io.min.js | 4.8.1 | MIT |
| `qrcode-generator.js` | https://cdn.jsdelivr.net/npm/qrcode-generator@1.4.4/qrcode.js (lobby QR codes, drawn locally) | 1.4.4 | MIT |
| `fonts/unbounded-latin.woff2` | Google Fonts, Unbounded v12 (variable, wght 500–800, latin) | v12 | OFL 1.1 |
| `fonts/figtree-latin.woff2` | Google Fonts, Figtree v9 (variable, wght 400–700, latin) | v9 | OFL 1.1 |
| `fonts/jetbrains-mono-latin.woff2` | Google Fonts, JetBrains Mono v24 (variable, wght 500–700, latin) | v24 | OFL 1.1 |

sha256 of `socket.io.min.js`: `b0e735814f8dcfecd6cdb8a7ce95a297a7e1e5f2727a29e6f5901801d52fa0c5`
sha256 of `qrcode-generator.js`: `18ae399f81182bc9de916e9c77b195df20cc58d6f2d55a62b085a299f1bf1780`

To update: download the new pinned file, replace it here, update this table and bump `CACHE_VERSION` in `static/sw.js`.
