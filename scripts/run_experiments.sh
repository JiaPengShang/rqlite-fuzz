#!/bin/bash
# Equal-time comparison: SQLancer baseline vs rqfuzz and two ablations.
# usage: scripts/run_experiments.sh MINUTES REPS [OUTDIR]
set -u
cd "$(dirname "$0")/.."
MIN=${1:-30}; REPS=${2:-3}; OUT=${3:-runs/exp}
PY=.venv/bin/python
mkdir -p "$OUT"
for rep in $(seq 1 "$REPS"); do
  echo "[$(date +%T)] round $rep"
  $PY -m rqfuzz.baseline_sqlancer --minutes "$MIN" --out "$OUT/sqlancer-r$rep" --seed "$rep" --port 4101 > "$OUT/sqlancer-r$rep.log" 2>&1 &
  $PY -m rqfuzz.fuzzer --minutes "$MIN" --out "$OUT/rqfuzz-r$rep" --seed "$rep" --port 4201 > "$OUT/rqfuzz-r$rep.log" 2>&1 &
  $PY -m rqfuzz.fuzzer --minutes "$MIN" --out "$OUT/noguide-r$rep" --seed "$rep" --port 4301 --no-guidance > "$OUT/noguide-r$rep.log" 2>&1 &
  $PY -m rqfuzz.fuzzer --minutes "$MIN" --out "$OUT/plain-r$rep" --seed "$rep" --port 4401 --plain > "$OUT/plain-r$rep.log" 2>&1 &
  wait
  echo "[$(date +%T)] round $rep done"
done
