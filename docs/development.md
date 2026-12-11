# GLKVM Relay development

The version in `glkvm_relay/config.yaml` is the app version. At release time, update it together with the project metadata and the newest numbered heading in the app changelog. The version check also compares the tag when CI checks out a tag.

```bash
python -m pip install ruff yamllint shellcheck-py PyYAML
python tests/check_version.py
python -m unittest discover -s tests
ruff check . && ruff format --check .
shellcheck glkvm_relay/run.sh glkvm_relay/serve.sh tests/turn_rotation_test.sh tests/turn_peers_test.sh tests/run_image.sh
bash tests/turn_rotation_test.sh
docker buildx build --load --platform linux/amd64 --build-arg BUILD_ARCH=amd64 -t glkvm-relay:dev glkvm_relay
docker buildx build --load --platform linux/arm64 --build-arg BUILD_ARCH=aarch64 -t glkvm-relay:dev-aarch64 glkvm_relay
bash tests/run_image.sh glkvm-relay:dev
python tests/relay_probe.py <relay host>
```

`tests/turn_rotation_test.sh` needs bash, jq and openssl. `tests/run_image.sh` starts the image with only the two credentials set, probes it, runs `tests/turn_peers_test.sh` inside it, and checks that TURN relays to a private peer only once a KVM has registered from it. `tests/relay_probe.py` checks the web console, device and proxy listeners, and a successful IPv4 STUN Binding response. It accepts the fresh-install self-signed certificate. Use `--web-port`, `--device-port`, `--proxy-port` or `--turn-port` to match custom app settings.
