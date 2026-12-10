# Helpers to start a local rqlite cluster for the issue reproductions.
# RQLITED may point to the rqlited binary; data goes to a fresh temp directory.
RQ=${RQLITED:-rqlited}
DIR=$(mktemp -d -t rqrepro)
PIDS=()
start_node() {  # id http raft [join]
  local extra=()
  [ -n "${4:-}" ] && extra=(-join "$4")
  "$RQ" -node-id "$1" -http-addr "localhost:$2" -raft-addr "localhost:$3" "${extra[@]}" "$DIR/node$1" > "$DIR/node$1.log" 2>&1 &
  PIDS+=($!)
  for _ in $(seq 1 100); do curl -sf "localhost:$2/readyz" > /dev/null && return; sleep 0.1; done
  echo "node $1 not ready"; cat "$DIR/node$1.log"; exit 1
}
start_cluster() {  # 1 or 3 nodes
  start_node 1 4001 4002
  if [ "${1:-3}" = 3 ]; then start_node 2 4011 4012 localhost:4002; start_node 3 4021 4022 localhost:4002; fi
}
stop_cluster() { kill "${PIDS[@]}" 2>/dev/null; wait 2>/dev/null; rm -rf "$DIR"; }
trap stop_cluster EXIT
x() { curl -s -XPOST "localhost:4001/db/execute" -H 'Content-Type: application/json' -d "$1"; echo; }
each() { for p in 4001 4011 4021; do printf "node :%s  " $p; curl -s -G "localhost:$p/db/query" --data-urlencode "level=none" --data-urlencode "q=$1"; echo; done; }
