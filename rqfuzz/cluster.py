"""Start, stop and inspect a local multi-node rqlite cluster.

Every node runs as its own rqlited process on 127.0.0.1 with its own data
directory. When the coverage-instrumented binary is used, each node writes
coverage data to its own GOCOVERDIR, and `snapshot_coverage()` asks every live
node (SIGUSR1, see patches/zz_coverage_hook.go) to dump its counters.
"""

from __future__ import annotations

import atexit
import os
import shutil
import signal
import socket
import sys
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
BIN_DIR = ROOT / "bin"


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sk:
        sk.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sk.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def _exit_on_sigterm(*_):
    sys.exit(143)  # run atexit handlers, which stop the cluster


signal.signal(signal.SIGTERM, _exit_on_sigterm)


def http_session() -> requests.Session:
    s = requests.Session()
    s.trust_env = False  # never send localhost traffic through the system proxy
    return s


@dataclass
class Node:
    idx: int
    http_port: int
    raft_port: int
    data_dir: Path
    cov_dir: Path
    log_path: Path
    proc: subprocess.Popen | None = None
    log_fh: object | None = None
    extra_args: list[str] = field(default_factory=list)

    @property
    def node_id(self) -> str:
        return f"n{self.idx}"

    @property
    def http_addr(self) -> str:
        return f"127.0.0.1:{self.http_port}"

    @property
    def raft_addr(self) -> str:
        return f"127.0.0.1:{self.raft_port}"

    @property
    def url(self) -> str:
        return f"http://{self.http_addr}"

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None


class Cluster:
    def __init__(self, run_dir: Path, size: int = 3, coverage: bool = True,
                 base_port: int = 4101, extra_args: list[str] | None = None):
        self.run_dir = Path(run_dir)
        self.size = size
        self.coverage = coverage
        self.binary = BIN_DIR / ("rqlited-cov" if coverage else "rqlited")
        self.extra_args = extra_args or []
        self.session = http_session()
        self.nodes: list[Node] = []
        for i in range(size):
            hp = base_port + 2 * i
            nd = self.run_dir / f"node{i + 1}"
            self.nodes.append(Node(
                idx=i + 1, http_port=hp, raft_port=hp + 1,
                data_dir=nd / "data", cov_dir=nd / "cov", log_path=nd / "rqlited.log",
            ))
        self.crash_reports: list[dict] = []
        self._log_pos: dict[int, int] = {}
        atexit.register(self.stop, False)

    # ------------------------------------------------------------------ life
    def _cmd(self, node: Node, join: bool) -> list[str]:
        cmd = [str(self.binary), "-node-id", node.node_id,
               "-http-addr", node.http_addr, "-raft-addr", node.raft_addr,
               "-raft-election-timeout", "500ms", "-raft-heartbeat-timeout", "500ms",
               *self.extra_args, *node.extra_args]
        if join:
            # Join through every other member, so any node can be (re)joined.
            cmd += ["-join", ",".join(n.raft_addr for n in self.nodes if n is not node)]
        cmd.append(str(node.data_dir))
        return cmd

    def _spawn(self, node: Node, join: bool) -> None:
        node.data_dir.parent.mkdir(parents=True, exist_ok=True)
        node.cov_dir.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ)
        for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
            env.pop(k, None)
        if self.coverage:
            env["GOCOVERDIR"] = str(node.cov_dir)
        node.log_fh = open(node.log_path, "ab")
        node.proc = subprocess.Popen(self._cmd(node, join), stdout=node.log_fh,
                                     stderr=subprocess.STDOUT, env=env)

    def start(self, fresh: bool = True, timeout: float = 30) -> None:
        busy = [p for n in self.nodes for p in (n.http_port, n.raft_port)
                if not n.alive() and not _port_free(p)]
        if busy:
            raise RuntimeError(f"ports already in use: {busy}")
        if fresh and self.run_dir.exists():
            shutil.rmtree(self.run_dir)
            self._log_pos = {}
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self._spawn(self.nodes[0], join=False)
        self.wait_ready(self.nodes[0], timeout)
        for n in self.nodes[1:]:
            self._spawn(n, join=True)
        for n in self.nodes[1:]:
            self.wait_ready(n, timeout)
        self.wait_members(self.size, timeout)

    def wait_ready(self, node: Node, timeout: float = 30) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if not node.alive():
                raise RuntimeError(f"{node.node_id} exited during startup, see {node.log_path}")
            try:
                r = self.session.get(node.url + "/readyz", timeout=1)
                if r.status_code == 200:
                    return
            except requests.RequestException:
                pass
            time.sleep(0.1)
        raise TimeoutError(f"{node.node_id} not ready after {timeout}s")

    def wait_members(self, n: int, timeout: float = 30) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                r = self.session.get(self.leader().url + "/nodes?nonvoters", timeout=2)
                if r.status_code == 200 and len(r.json()) >= n:
                    return
            except Exception:
                pass
            time.sleep(0.2)
        raise TimeoutError(f"cluster did not reach {n} members")

    def stop(self, graceful: bool = True) -> None:
        for n in self.nodes:
            self.stop_node(n, graceful)

    def stop_node(self, node: Node, graceful: bool = True, timeout: float = 15) -> int | None:
        if node.proc is None:
            return None
        if node.alive():
            node.proc.send_signal(signal.SIGTERM if graceful else signal.SIGKILL)
            try:
                node.proc.wait(timeout)
            except subprocess.TimeoutExpired:
                node.proc.kill()
                node.proc.wait()
        rc = node.proc.returncode
        if node.log_fh:
            node.log_fh.close()
            node.log_fh = None
        node.proc = None
        return rc

    def restart_node(self, node: Node, timeout: float = 30) -> None:
        self.stop_node(node)
        self._spawn(node, join=node.idx != 1)
        self.wait_ready(node, timeout)

    # ------------------------------------------------------------ inspection
    def leader(self) -> Node:
        for n in self.nodes:
            if not n.alive():
                continue
            try:
                st = self.session.get(n.url + "/status", timeout=2).json()
                if st["store"]["raft"]["state"] == "Leader":
                    return n
            except Exception:
                continue
        raise RuntimeError("no leader")

    def followers(self) -> list[Node]:
        ld = self.leader()
        return [n for n in self.nodes if n.alive() and n is not ld]

    def check_crashes(self) -> list[dict]:
        """Return a record for every node which died, or logged a Go panic or a
        fatal error since the previous check."""
        found = []
        for n in self.nodes:
            died = n.proc is not None and n.proc.poll() is not None
            text = ""
            if n.log_path.exists():
                with open(n.log_path, "rb") as fh:
                    fh.seek(self._log_pos.get(n.idx, 0))
                    text = fh.read().decode(errors="replace")
                    self._log_pos[n.idx] = fh.tell()
            panic = "panic:" in text or "fatal error" in text or "SIGSEGV" in text
            if died or panic:
                found.append({"node": n.node_id, "exit_code": n.proc.returncode if died else None,
                              "panic": panic, "log_tail": text[-4000:]})
        return found

    def restart_node_fresh(self, node: Node, timeout: float = 30) -> None:
        """Kill a node, wipe its disk, remove it from the cluster and re-join it."""
        self.stop_node(node, graceful=False)
        shutil.rmtree(node.data_dir, ignore_errors=True)
        leader = self.leader()
        self.session.delete(leader.url + "/remove", json={"id": node.node_id}, timeout=10)
        self._spawn(node, join=True)
        self.wait_ready(node, timeout)

    def applied_index(self, node: Node) -> int:
        st = self.session.get(node.url + "/status", timeout=2).json()
        return int(st["store"]["raft"].get("applied_index", 0))

    def fsm_index(self, node: Node) -> int:
        """Index of the last command rqlite has applied to SQLite on this node.
        raft.applied_index is not enough: hashicorp/raft advances it when it hands
        entries to the FSM goroutine, so a node that is replaying its log after a
        restart reports the leader's index while SQLite is still far behind."""
        st = self.session.get(node.url + "/status", timeout=2).json()
        return int(st["store"].get("fsm_index", 0))

    def wait_converged(self, timeout: float = 10) -> bool:
        """Wait until every live node has received the leader's last log entry and
        applied the leader's last command to its database."""
        deadline = time.time() + timeout
        leader = self.leader()
        target, fsm_target = self.applied_index(leader), self.fsm_index(leader)
        while time.time() < deadline:
            try:
                live = [n for n in self.nodes if n.alive()]
                if (all(self.applied_index(n) >= target for n in live)
                        and all(self.fsm_index(n) >= fsm_target for n in live)):
                    return True
            except Exception:
                pass
            time.sleep(0.05)
        return False

    # --------------------------------------------------------------- coverage
    def snapshot_coverage(self, settle: float = 0.0) -> list[Path]:
        """Ask every live node to dump coverage; return the snapshot dirs."""
        if not self.coverage:
            return []
        before = {}
        for n in self.nodes:
            latest = n.cov_dir / "latest"
            before[n.idx] = latest.read_text() if latest.exists() else ""
            if n.alive():
                n.proc.send_signal(signal.SIGUSR1)
        dirs = []
        deadline = time.time() + 10
        for n in self.nodes:
            latest = n.cov_dir / "latest"
            while n.alive() and time.time() < deadline:
                cur = latest.read_text() if latest.exists() else ""
                if cur and cur != before[n.idx]:
                    break
                time.sleep(0.02)
            time.sleep(settle / len(self.nodes))
            # Fall back to the newest earlier snapshot of a dead node.
            snaps = sorted(n.cov_dir.glob("snap-*"))
            if snaps:
                dirs.append(snaps[-1])
        return dirs
