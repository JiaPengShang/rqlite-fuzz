"""Bookkeeping common to every fuzzing campaign: the cluster, the time budget,
periodic coverage snapshots, and de-duplicated findings."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from .cluster import Cluster
from .coverage import CoverageTracker


class Campaign:
    def __init__(self, name: str, out_dir: Path, minutes: float, cluster_size: int = 3,
                 base_port: int = 4101, cov_interval: float = 10.0, coverage: bool = True):
        self.name = name
        self.out = Path(out_dir)
        self.out.mkdir(parents=True, exist_ok=True)
        self.budget = minutes * 60
        self.cov_interval = cov_interval
        # Node data lives on a RAM disk when one is available (see README), so
        # Raft fsyncs do not dominate run time; results stay in out_dir.
        data_root = Path(os.environ.get("RQFUZZ_DATA", "/Volumes/rqram"))
        if not data_root.is_dir():
            data_root = self.out
        # Same cluster configuration for every tool: frequent Raft snapshots, so
        # that restarts exercise snapshot restore and log replay.
        self.cluster = Cluster(data_root / f"{self.out.name}-cluster", size=cluster_size,
                               coverage=coverage, base_port=base_port,
                               extra_args=["-raft-snap", "128", "-raft-snap-int", "2s"])
        self.cov = CoverageTracker()
        self.findings: dict[str, dict] = {}   # signature -> first occurrence + count
        self.counters: dict[str, int] = {}
        self.t0 = 0.0
        self._last_cov = 0.0
        self.findings_log = open(self.out / "findings.jsonl", "a")

    # ---------------------------------------------------------------- timing
    def start(self) -> None:
        self.t0 = time.time()
        self.cluster.start()
        self.snapshot(force=True)

    @property
    def elapsed(self) -> float:
        return time.time() - self.t0

    def time_left(self) -> bool:
        return self.elapsed < self.budget

    # -------------------------------------------------------------- coverage
    def snapshot(self, force: bool = False) -> int | None:
        """Sample coverage if the interval has passed (or force). Returns the
        number of newly covered blocks, or None if no sample was taken."""
        if not force and time.time() - self._last_cov < self.cov_interval:
            return None
        self._last_cov = time.time()
        new = self.cov.ingest(self.cluster.snapshot_coverage())
        self.cov.record(self.elapsed)
        return new

    # -------------------------------------------------------------- findings
    def count(self, key: str, n: int = 1) -> None:
        self.counters[key] = self.counters.get(key, 0) + n

    def finding(self, oracle: str, signature: str, detail: dict) -> bool:
        """Record a finding. Returns True if the signature is new."""
        key = f"{oracle}:{signature}"
        rec = {"t": round(self.elapsed, 2), "oracle": oracle, "signature": signature, **detail}
        self.findings_log.write(json.dumps(rec, default=str) + "\n")
        self.findings_log.flush()
        if key in self.findings:
            self.findings[key]["count"] += 1
            return False
        self.findings[key] = {**rec, "count": 1}
        return True

    # ------------------------------------------------------------------ end
    def finish(self, extra: dict | None = None) -> dict:
        self.snapshot(force=True)
        self.cluster.stop()
        summary = {
            "name": self.name,
            "elapsed_s": round(self.elapsed, 1),
            "coverage_pct": round(self.cov.percent, 3),
            "covered_statements": self.cov.covered_statements,
            "total_statements": self.cov.total_statements,
            "coverage_history": self.cov.history,
            "coverage_by_package": self.cov.by_package(),
            "counters": self.counters,
            "unique_findings": len(self.findings),
            "findings": list(self.findings.values()),
            **(extra or {}),
        }
        (self.out / "summary.json").write_text(json.dumps(summary, indent=1, default=str))
        self.cov.save(self.out / "covered_blocks.txt")
        self.findings_log.close()
        return summary
