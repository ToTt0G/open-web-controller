# Security

Open Web Controller is a couch-gaming tool for your home Wi-Fi. It is not hardened for hostile networks, and it does not try to be.

## What to know

- **Anyone on the same network who opens the link can play.** There are no accounts or passwords. A phone that connects gets a player slot and can send gamepad inputs to your PC. That is the feature.
- **Use it at home.** Don't run it on public or shared Wi-Fi, and don't forward its port to the internet.
- **Inputs are gamepad inputs only.** Phones can press buttons and move sticks on a virtual controller. They cannot type, move the mouse, read files or run commands.
- **Stopping the server remotely is not possible.** `POST /shutdown` only works from the PC itself (localhost).
- **HTTPS is there for app features, not privacy.** The default link uses the shared, public [local-ip.sh](https://local-ip.sh) certificate so phones can install the controller as an app. If you want a certificate of your own, see "Advanced" in the [README](README.md#installable-app-zero-certificates).

## Reporting a problem

Found something that goes beyond the above, for example a way for a web page or a phone to do more than send gamepad inputs, to crash the server, or to reach it from outside the local network?

[Open an issue](https://github.com/ToTt0G/open-web-controller/issues/new/choose). Include the version (shown in the startup banner and at `/status`), your operating system and backend, and steps to reproduce.

This is a hobby project maintained in spare time. You can expect a reply within about a week. Fixes land on the latest release only.
