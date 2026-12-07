"""Small client for Odoo 18's JSON-RPC endpoint."""
from typing import Any

import httpx


class OdooError(Exception):
    """Odoo was unreachable or refused the request."""


class OdooClient:
    def __init__(self, url: str, db: str, username: str, password: str):
        self._endpoint = f"{url.rstrip('/')}/jsonrpc"
        self._db = db
        self._username = username
        self._password = password
        self._uid: int | None = None

    def _rpc(self, service: str, method: str, args: list) -> Any:
        payload = {"jsonrpc": "2.0", "method": "call",
                   "params": {"service": service, "method": method, "args": args}}
        try:
            response = httpx.post(self._endpoint, json=payload, timeout=10)
            response.raise_for_status()
            body = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise OdooError(f"Cannot reach Odoo: {exc}") from exc
        if "error" in body:
            # Odoo reports failures with HTTP 200 and an "error" object.
            detail = body["error"].get("data", {}).get("message") or body["error"].get("message")
            raise OdooError(f"Odoo error: {detail}")
        return body.get("result")

    def execute(self, model: str, method: str, args: list, **kwargs: Any) -> Any:
        if self._uid is None:
            uid = self._rpc("common", "authenticate",
                            [self._db, self._username, self._password, {}])
            if not uid:
                raise OdooError("Odoo rejected the service login")
            self._uid = uid
        return self._rpc("object", "execute_kw",
                         [self._db, self._uid, self._password, model, method, args, kwargs])
