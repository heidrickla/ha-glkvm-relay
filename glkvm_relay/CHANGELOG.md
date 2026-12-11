# Changelog

## Unreleased

## 0.5.2

- The HTTPS console requires TLS 1.2 or later and uses only authenticated-encryption cipher suites.

- The relay drops privileges before serving network traffic.

- The README leads with the console screenshot and links the app documentation, changelog, contributing commands and license.

## 0.5.0

- The app installs on aarch64 (Raspberry Pi 4 and 5, Home Assistant Green and Yellow) as well as amd64.
- `rttys` and its web console are built from GL.iNet's `glkvm-cloud` source at the v2.8.0 commit when the image is built, in place of the binary copied from GL.iNet's amd64-only image.

## 0.4.0

- TURN learns each KVM's address when the KVM registers with the relay, and may relay to it within about fifteen seconds, with no restart; a KVM disabled in the web console is dropped. `turn_learn_peers` turns this off; `turn_allowed_peers` still adds addresses.
- Only the admin password and the device token are shown on the Configuration tab; every other option is optional with a default.
- The app page has an Open Web UI button, and the log names the console's address and where the password is.
- The image is built from `ghcr.io/home-assistant/base:3.24` named in the Dockerfile; `build.yaml` is gone.
- coturn's start-up no longer logs an error for the retired `no-cli` setting.

## 0.3.0

- The app runs under its own AppArmor profile.
- The store shows an icon, a logo and a short description, and the app's link opens its GitHub repository.

## 0.2.1

- `rttys` runs at log level warn, so its start-up print of its parsed config no longer reaches the log.
- The option `turn_secret_generation` replaces the TURN credential when raised and the add-on restarts; the log gives the hash prefix of the one in use.

## 0.2.0

- TURN relays to public addresses and the addresses in `turn_allowed_peers`; other private, shared, link-local and loopback addresses, the host's own included, are refused.

## 0.1.0

- GLKVM Cloud relay (`rttys` v2.8.0, image digest pinned) and coturn in one add-on on the host network.
- Admin password and device token generated into the options when empty; TURN credentials generated into `/data`.
- Certificate from `/ssl`, or a self-signed one for the access address.
