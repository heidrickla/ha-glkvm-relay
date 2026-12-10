#!/bin/bash
# Starts a built image as the Supervisor would on a fresh install (only the two shown options set, no
# /ssl), probes it from inside its network namespace, checks that the log holds none of the
# credentials, and checks that TURN relays to a private peer only once a KVM has registered from it.
# Usage: tests/run_image.sh <image tag>   (needs docker; run from the repository root)
set -euo pipefail

image="$1"
name="glkvm-relay-test-$$-${RANDOM}"
work="$(mktemp -d)"
trap 'docker rm -f "$name" "$name-peer" > /dev/null 2>&1 || true; rm -rf "$work"' EXIT

# Read the complete log before matching so grep cannot close Docker's pipe early.
capture_relay_log() { docker logs "$name" > "$work/relay.log" 2>&1; }

echo "== learned TURN peer block, in the image"
docker run -i --rm --entrypoint bash -e RUN=/serve.sh "$image" -s < tests/turn_peers_test.sh

mkdir -p "$work/data"
cat > "$work/data/options.json" << 'JSON'
{"password": "test-password-1", "device_token": "test-token-1"}
JSON

docker create --sysctl net.ipv4.ip_unprivileged_port_start=1024 --name "$name" "$image" > /dev/null
docker cp "$work/data/." "$name:/data"
docker start "$name" > /dev/null

ok=0
for _ in $(seq 1 30); do
  if docker run -i --rm --network "container:$name" python:3.14-alpine python - 127.0.0.1 < tests/relay_probe.py; then
    ok=1
    break
  fi
  sleep 2
done
[ "$ok" = 1 ] || { echo "FAIL: the relay did not answer the probe"; exit 1; }

echo "== service identity and privileges"
docker exec -i "$name" /bin/sh -s <<'SH'
set -eu
uid=$(id -u glkvm)
for service in rttys turnserver; do
  pid=$(pidof "$service") || { echo "FAIL: $service process not found"; exit 1; }
  awk -v uid="$uid" '
    $1 == "Uid:" { user = ($2 == uid && $3 == uid && $4 == uid && $5 == uid) }
    $1 == "CapEff:" { effective = ($2 == "0000000000000400") }
    $1 == "CapBnd:" { bound = ($2 == "0000000000000400") }
    $1 == "NoNewPrivs:" { locked = ($2 == 1) }
    END { exit !(user && effective && bound && locked) }
  ' "/proc/$pid/status" || { echo "FAIL: unexpected privileges for $service"; exit 1; }
done
SH

# The fresh-install certificate is ECDSA. Test the console's real TLS 1.2 listener.
docker run -i --rm --network "container:$name" python:3.14-alpine python - <<'PY'
import socket
import ssl

context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
context.check_hostname = False
context.verify_mode = ssl.CERT_NONE
context.minimum_version = ssl.TLSVersion.TLSv1_2
context.maximum_version = ssl.TLSVersion.TLSv1_2

def handshake(cipher):
    context.set_ciphers(cipher)
    with socket.create_connection(("127.0.0.1", 443), timeout=5) as conn:
        with context.wrap_socket(conn, server_hostname="glkvm-relay") as tls:
            assert tls.cipher()[0] == cipher

handshake("ECDHE-ECDSA-AES128-GCM-SHA256")
for cipher in ("ECDHE-ECDSA-AES128-SHA", "ECDHE-ECDSA-AES256-SHA"):
    try:
        handshake(cipher)
    except ssl.SSLError as exc:
        if exc.reason != "SSLV3_ALERT_HANDSHAKE_FAILURE":
            raise
    else:
        raise SystemExit(f"The console accepted {cipher}")
print("ok   HTTPS console accepts TLS 1.2 AES-GCM and rejects both CBC suites")
PY

if ! docker exec "$name" cat /data/turn.secret > "$work/turn-secret" 2>/dev/null || [ ! -s "$work/turn-secret" ]; then
  echo "FAIL: the relay did not supply a TURN credential for the log check"
  exit 1
fi
if ! capture_relay_log; then
  echo "FAIL: could not read the relay log"
  exit 1
fi
if grep -a -q -F -e test-password-1 -e test-token-1 -f "$work/turn-secret" "$work/relay.log"; then
  echo "FAIL: a credential reached the log"
  exit 1
elif [ "$?" -ne 1 ]; then
  echo "FAIL: could not check the relay log for credentials"
  exit 1
fi
echo "ok   the relay answers with no option but the two credentials, and its log holds no credential"

# A UDP echo on the container network stands in for a KVM: its address is private, so TURN refuses it
# until a device row with that address appears in the relay's database, as a KVM's registration writes.
docker run -d --name "$name-peer" python:3.14-alpine python -c '
import socket
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.bind(("0.0.0.0", 5000))
while True:
    d, a = s.recvfrom(65535)
    s.sendto(d, a)' > /dev/null
addr() { docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$1"; }
peer="$(addr "$name-peer")"
self="$(addr "$name")"
# The client reaches TURN on the container's own address: a relay bound to loopback cannot send out.
relay() {
  docker exec "$name" sh -c "turnutils_uclient -u glkvm -w \"\$(cat /data/turn.secret)\" -e $peer -r 5000 -n 5 -m 1 -c $self" 2>&1 |
    grep -a -c 'Total lost packets 0 ' || true
}

[ "$(relay)" = 0 ] || { echo "FAIL: TURN relayed to the private peer $peer before any KVM registered from it"; exit 1; }
echo "ok   TURN refuses the private peer $peer while no KVM has registered from it"

docker exec "$name" sqlite3 /data/database/glkvm-cloud.db \
  "INSERT INTO devices (ddns, mac, ip, status) VALUES ('testkvm', '000000000001', '${peer}', 'online');"
learned=0
for _ in $(seq 1 15); do
  if capture_relay_log && grep -a -q -F "TURN peers learned from registered KVMs: ${peer}" "$work/relay.log"; then
    learned=1
    break
  fi
  sleep 2
done
[ "$learned" = 1 ] || { echo "FAIL: the registered address $peer was not learned"; exit 1; }
# coturn rereads its peer table every five seconds.
relayed=0
for _ in $(seq 1 6); do
  if [ "$(relay)" = 1 ]; then
    relayed=1
    break
  fi
  sleep 2
done
[ "$relayed" = 1 ] || { echo "FAIL: TURN did not relay to $peer after it was learned"; exit 1; }
echo "ok   TURN relays to $peer once a KVM has registered from it, with no restart"
