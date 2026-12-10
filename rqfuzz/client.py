"""Minimal rqlite HTTP API client used by the fuzzer."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import requests

from .cluster import http_session


@dataclass
class Resp:
    status: int
    body: Any          # parsed JSON, or raw text if the body was not JSON
    elapsed: float

    @property
    def results(self) -> list[dict]:
        if isinstance(self.body, dict):
            return self.body.get("results", []) or []
        return []

    @property
    def errors(self) -> list[str]:
        out = []
        if isinstance(self.body, dict) and self.body.get("error"):
            out.append(self.body["error"])
        out += [r["error"] for r in self.results if isinstance(r, dict) and r.get("error")]
        return out


class Client:
    def __init__(self, base_url: str, timeout: float = 10):
        self.base = base_url.rstrip("/")
        self.timeout = timeout
        self.s: requests.Session = http_session()

    def _post(self, path: str, body: Any, params: dict | None = None) -> Resp:
        try:
            r = self.s.post(self.base + path, params=params or {}, data=json.dumps(body),
                            headers={"Content-Type": "application/json"}, timeout=self.timeout)
        except requests.Timeout:
            return Resp(-1, {"error": "client timeout"}, self.timeout)
        except requests.ConnectionError as e:
            return Resp(-2, {"error": f"connection error: {e}"}, 0.0)
        try:
            parsed = r.json()
        except ValueError:
            parsed = r.text
        return Resp(r.status_code, parsed, r.elapsed.total_seconds())

    @staticmethod
    def _flags(**flags) -> dict:
        # rqlite treats the presence of a flag (e.g. ?transaction) as "true".
        out = {}
        for k, v in flags.items():
            if v is True:
                out[k] = ""
            elif v not in (None, False):
                out[k] = v
        return out

    def execute(self, stmts: list, **flags) -> Resp:
        return self._post("/db/execute", stmts, self._flags(**flags))

    def query(self, stmts: list, level: str = "weak", **flags) -> Resp:
        return self._post("/db/query", stmts, self._flags(level=level, **flags))

    def request(self, stmts: list, level: str = "weak", **flags) -> Resp:
        return self._post("/db/request", stmts, self._flags(level=level, **flags))

    def raw(self, method: str, path: str, **kw) -> requests.Response:
        return self.s.request(method, self.base + path, timeout=self.timeout, **kw)
