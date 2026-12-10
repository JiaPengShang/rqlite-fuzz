"""Cumulative statement coverage for a cluster of instrumented rqlited nodes.

Go's coverage counters are cumulative only within one process, and nodes are
killed and restarted during testing, so the union of covered blocks is kept
here, in Python. Each snapshot directory is converted with
`go tool covdata textfmt`, folded into the running union, and then deleted.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from collections import defaultdict
from pathlib import Path


class CoverageTracker:
    def __init__(self):
        self.stmts: dict[str, int] = {}      # block key -> number of statements
        self.covered: set[str] = set()       # block keys executed at least once
        self.history: list[tuple[float, int, float]] = []  # (elapsed s, covered stmts, pct)

    def ingest(self, snap_dirs: list[Path], delete: bool = True) -> int:
        """Fold snapshot dirs into the union. Returns number of newly covered blocks."""
        snap_dirs = [d for d in snap_dirs if d.exists() and any(d.glob("covcounters.*"))]
        if not snap_dirs:
            return 0
        with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as tmp:
            out = Path(tmp.name)
        try:
            subprocess.run(["go", "tool", "covdata", "textfmt",
                            "-i=" + ",".join(str(d) for d in snap_dirs), "-o", str(out)],
                           check=True, capture_output=True)
            new = 0
            with open(out) as fh:
                next(fh, None)  # "mode: set|count|atomic"
                for line in fh:
                    key, nstmt, count = line.rsplit(" ", 2)
                    self.stmts[key] = int(nstmt)
                    if int(count) > 0 and key not in self.covered:
                        self.covered.add(key)
                        new += 1
            return new
        finally:
            out.unlink(missing_ok=True)
            if delete:
                for d in snap_dirs:
                    shutil.rmtree(d, ignore_errors=True)

    @property
    def total_statements(self) -> int:
        return sum(self.stmts.values())

    @property
    def covered_statements(self) -> int:
        return sum(self.stmts[k] for k in self.covered)

    @property
    def percent(self) -> float:
        t = self.total_statements
        return 100.0 * self.covered_statements / t if t else 0.0

    def record(self, elapsed: float) -> None:
        self.history.append((round(elapsed, 2), self.covered_statements, round(self.percent, 3)))

    def by_package(self) -> dict[str, tuple[int, int]]:
        """package -> (covered statements, total statements)."""
        acc: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        for k, n in self.stmts.items():
            pkg = k.split(":", 1)[0].rsplit("/", 1)[0]
            acc[pkg][1] += n
            if k in self.covered:
                acc[pkg][0] += n
        return {p: (c, t) for p, (c, t) in sorted(acc.items())}

    def save(self, path: Path) -> None:
        """Write the covered block keys so runs can be compared later."""
        Path(path).write_text("\n".join(sorted(self.covered)))
