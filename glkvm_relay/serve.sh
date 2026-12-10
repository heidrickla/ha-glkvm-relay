#!/bin/bash
# Run the relay, TURN server and peer worker as the dedicated service account.
set -euo pipefail
umask 077

DATA=/data
access_ip="$1"
learn_peers="$2"
log() { echo "[glkvm-relay] $*"; }

cp /usr/share/glkvm/schema.sql "$DATA/database/schema.sql"

# TURN peers learned from the KVMs. rttys stores a KVM's source address in devices.ip only after it
# has accepted the device token. Those addresses go into coturn's allowed_peer_ip table, which coturn
# rereads every five seconds, so a KVM added later is reachable without a restart.
RTTYS_DB="$DATA/database/glkvm-cloud.db"
TURN_DB=/tmp/turndb
# This host's own addresses are never learned: TURN must not relay to the host.
host_addrs=" $(ip -o addr show 2> /dev/null | awk '{split($4, a, "/"); printf "%s ", a[1]}')${access_ip} "
peers_last="-"

is_ipv4() {
  local o='(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])'
  [[ $1 =~ ^$o\.$o\.$o\.$o$ ]]
}

# Addresses of the registered KVMs that are not disabled, sorted, one per line.
learned_peers() {
  local ip
  [ -s "$RTTYS_DB" ] || return 0
  { sqlite3 -readonly -batch -noheader -cmd '.timeout 3000' "$RTTYS_DB" \
    "SELECT DISTINCT ip FROM devices WHERE status <> 'disabled';" 2> /dev/null || true; } |
    while IFS= read -r ip; do
      is_ipv4 "$ip" || continue
      [[ $host_addrs == *" $ip "* ]] && continue
      echo "$ip"
    done | sort -u
}

# Replaces coturn's learned peers with the space-separated addresses given, in one transaction.
write_peers() {
  local ip sql="BEGIN IMMEDIATE; CREATE TABLE IF NOT EXISTS allowed_peer_ip (realm varchar(127) default '',"
  sql+=" ip_range varchar(256), primary key (realm,ip_range)); DELETE FROM allowed_peer_ip;"
  for ip in $1; do
    is_ipv4 "$ip" && sql+=" INSERT INTO allowed_peer_ip (realm, ip_range) VALUES ('', '${ip}');"
  done
  sqlite3 -batch -cmd '.timeout 3000' "$TURN_DB" "${sql} COMMIT;" > /dev/null
}

# Copies the learned peers to coturn when they have changed since the last copy, and logs the change.
sync_peers_once() {
  local peers
  peers="$(learned_peers | tr '\n' ' ')"
  peers="${peers% }"
  [ "$peers" != "$peers_last" ] || return 0
  if write_peers "$peers"; then
    log "TURN peers learned from registered KVMs: ${peers:-none yet}"
    peers_last=$peers
  else
    log "could not write the learned TURN peers to ${TURN_DB}; trying again"
  fi
}
# End of the learned TURN peers.

rm -f "$TURN_DB" "${TURN_DB}-journal"
write_peers ""

export RTTYS_CONF="$DATA/rttys.conf"
turnserver -c "$DATA/turnserver.conf" &
turn_pid=$!
cd /home
rttys &
rttys_pid=$!

sync_pid=""
if [ "$learn_peers" = true ]; then
  while :; do
    sync_peers_once
    sleep 10
  done &
  sync_pid=$!
else
  log "learning TURN peers from the KVMs is off; TURN relays only to turn_allowed_peers and public addresses"
fi

stop() { kill -TERM "$rttys_pid" "$turn_pid" ${sync_pid:+"$sync_pid"} 2> /dev/null || true; }
trap stop TERM INT

# Either process ending ends the add-on, so the Supervisor's watchdog restarts both together.
code=0
wait -n "$rttys_pid" "$turn_pid" || code=$?
log "a process exited (code ${code}); stopping the other"
stop
wait || true
exit "$((code == 0 ? 1 : code))"
