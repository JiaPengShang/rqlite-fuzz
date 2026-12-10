#!/usr/bin/env bash
# Build rqlited twice from third_party/rqlite: a plain binary and a
# coverage-instrumented one (atomic counters, so they can be dumped while the
# node is running; see patches/zz_coverage_hook.go).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/third_party/rqlite"
cp "$ROOT/patches/zz_coverage_hook.go" "$SRC/cmd/rqlited/"
COMMIT="$(cut -c1-8 "$SRC/.commit")"
LD="-X github.com/rqlite/rqlite/v10/cmd.Version=v10.9.0 -X github.com/rqlite/rqlite/v10/cmd.Commit=$COMMIT"
cd "$SRC"
go build -ldflags "$LD" -o "$ROOT/bin/rqlited" ./cmd/rqlited
go build -cover -covermode=atomic \
  -coverpkg=github.com/rqlite/rqlite/v10/...,github.com/rqlite/sql \
  -ldflags "$LD" -o "$ROOT/bin/rqlited-cov" ./cmd/rqlited
go build -o "$ROOT/bin/rqlite" ./cmd/rqlite
"$ROOT/bin/rqlited" -version
