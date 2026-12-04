"""
Optional Agent Passport audit trail for a freqtrade strategy.

Every filled order becomes a SilentVerify agent certificate, hash-chained to the previous one and
signed by a wallet key (EIP-191). The resulting JSON bundle can be imported on
https://silentverify.vercel.app/passport to re-verify the whole trail in a browser.

Enabled only when PASSPORT_PRIVATE_KEY is set. It never blocks or alters trading: every failure is
logged and swallowed. Use a throwaway key; it only signs messages and never holds or moves funds.

Environment:
    PASSPORT_PRIVATE_KEY  hex key of the signing wallet (required to enable)
    PASSPORT_API_URL      default https://silentverify.up.railway.app
    PASSPORT_API_KEY      SilentVerify API key (default: request a free key; 100 issuances per month)
    PASSPORT_OUT          bundle path (default user_data/passport-trail.json)
    PASSPORT_AGENT_NAME   default "freqtrade-simple-ema"
"""

import hashlib
import json
import logging
import os
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


logger = logging.getLogger(__name__)

DEFAULT_API = "https://silentverify.up.railway.app"


def canonical_json(value: Any) -> str:
    """Same canonical form as the SilentVerify backend and the browser verifier."""
    _reject_floats(value)
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _reject_floats(value: Any) -> None:
    if isinstance(value, float):
        raise ValueError("floats are not allowed in signed claims; use strings or integers")
    if isinstance(value, dict):
        for v in value.values():
            _reject_floats(v)
    elif isinstance(value, list):
        for v in value:
            _reject_floats(v)


def sha256_digest(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def wire_digest(wire: dict) -> str:
    return sha256_digest(canonical_json(wire))


def binding_message(did: str, agent_name: str, nonce: str, issued_at: str) -> str:
    return "\n".join(
        [
            "SilentVerify Agent Passport",
            "",
            "I authorize this wallet as the controller of the agent identity below.",
            "",
            f"DID: {did}",
            f"Agent: {agent_name}",
            f"Nonce: {nonce}",
            f"Issued At: {issued_at}",
        ]
    )


def action_message(did: str, seq: int, previous_digest: str, data_sha256: str) -> str:
    return "\n".join(
        [
            "SilentVerify Agent Passport action",
            "",
            f"DID: {did}",
            f"Seq: {seq}",
            f"Previous: {previous_digest}",
            f"Data: {data_sha256}",
        ]
    )


def _num(x: Any) -> str:
    """Floats are not allowed in signed claims, so numbers are recorded as fixed-point strings."""
    return f"{float(x or 0):.8f}"


class PassportTrail:
    def __init__(
        self,
        private_key: str,
        out_path: str,
        api_url: str = DEFAULT_API,
        api_key: str | None = None,
        agent_name: str = "freqtrade-simple-ema",
        mode: str = "dry_run",
    ):
        from eth_account import Account

        self._account = Account.from_key(private_key)
        self.did = f"did:pkh:eip155:1:{self._account.address}"
        self.out_path = Path(out_path)
        self.api = api_url.rstrip("/") + "/api/v1"
        self._api_key = api_key
        self.agent_name = agent_name
        self.mode = mode
        self.entries: list[dict] = []
        self._lock = threading.Lock()
        self._load()

    @classmethod
    def from_env(cls, mode: str = "dry_run") -> "PassportTrail | None":
        key = os.environ.get("PASSPORT_PRIVATE_KEY")
        if not key:
            return None
        try:
            return cls(
                key,
                os.environ.get("PASSPORT_OUT", "user_data/passport-trail.json"),
                os.environ.get("PASSPORT_API_URL", DEFAULT_API),
                os.environ.get("PASSPORT_API_KEY"),
                os.environ.get("PASSPORT_AGENT_NAME", "freqtrade-simple-ema"),
                mode,
            )
        except Exception:
            logger.exception("Passport trail disabled: could not initialise")
            return None

    def _load(self) -> None:
        """Resume the chain after a restart, but only for the same wallet."""
        if not self.out_path.exists():
            return
        bundle = json.loads(self.out_path.read_text())
        if bundle.get("did") == self.did:
            self.entries = bundle.get("entries", [])

    def _save(self) -> None:
        self.out_path.parent.mkdir(parents=True, exist_ok=True)
        bundle = {"version": 1, "did": self.did, "entries": self.entries}
        tmp = self.out_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(bundle, indent=1))
        tmp.replace(self.out_path)

    def _sign(self, message: str) -> dict:
        from eth_account.messages import encode_defunct

        signed = self._account.sign_message(encode_defunct(text=message))
        sig = signed.signature.hex()
        return {
            "scheme": "eip191",
            "address": self._account.address,
            "message": message,
            "signature": sig if sig.startswith("0x") else "0x" + sig,
        }

    def _issue(self, body: dict) -> dict:
        import httpx

        if not self._api_key:
            r = httpx.post(f"{self.api}/billing/free-key", timeout=30)
            r.raise_for_status()
            self._api_key = r.json()["api_key"]
        r = httpx.post(
            f"{self.api}/certs/agent/issue",
            json=body,
            headers={"X-API-Key": self._api_key},
            timeout=30,
        )
        if r.status_code >= 400:
            raise RuntimeError(f"issue failed: {r.status_code} {r.text[:300]}")
        return r.json()["cert"]

    def _append(self, kind: str, summary: str, wire: dict) -> None:
        seq = int(wire["metadata"]["task_context"]["seq"])
        self.entries.append(
            {
                "seq": seq,
                "kind": kind,
                "summary": summary,
                "createdAt": datetime.now(UTC).isoformat(),
                "wire": wire,
                "digest": wire_digest(wire),
            }
        )
        self._save()

    def _genesis(self) -> None:
        message = binding_message(
            self.did,
            self.agent_name,
            uuid.uuid4().hex,
            datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        )
        body = {
            "agent_did": self.did,
            "capabilities": {"passport": True, "agent_type": "trading"},
            "task_context": {
                "seq": 0,
                "kind": "genesis",
                "agent_name": self.agent_name,
                "wallet_binding": self._sign(message),
            },
            "expires_in_days": 365,
        }
        self._append("genesis", "Wallet bound to agent identity", self._issue(body))

    def record(self, kind: str, summary: str, data: dict) -> None:
        """Append one chained, wallet-signed entry. Never raises."""
        try:
            with self._lock:
                if not self.entries:
                    self._genesis()
                seq = len(self.entries)
                previous = self.entries[-1]["digest"]
                msg = action_message(self.did, seq, previous, sha256_digest(canonical_json(data)))
                body = {
                    "agent_did": self.did,
                    "capabilities": {"passport": True, "action": kind},
                    "previous_cert_digest": previous,
                    "task_context": {
                        "seq": seq,
                        "kind": kind,
                        "summary": summary,
                        "data": data,
                        "wallet_signature": self._sign(msg),
                    },
                    "expires_in_days": 365,
                }
                self._append(kind, summary, self._issue(body))
        except Exception:
            logger.exception("Passport trail: failed to record %s (trading continues)", kind)

    def record_fill(self, pair: str, trade: Any, order: Any) -> None:
        side = str(getattr(order, "ft_order_side", "") or "unknown")
        price = getattr(order, "safe_price", None)
        amount = getattr(order, "safe_filled", None)
        data = {
            "mode": self.mode,
            "pair": pair,
            "side": side,
            "trade_id": int(trade.id),
            "order_id": str(getattr(order, "order_id", "")),
            "amount": _num(amount),
            "price": _num(price),
            "cost": _num(getattr(order, "safe_cost", None)),
        }
        if side != "buy" and getattr(trade, "exit_reason", None):
            data["exit_reason"] = str(trade.exit_reason)
        kind = "entry" if side == "buy" else "exit"
        self.record(kind, f"{side} {data['amount']} {pair} @ {data['price']}", data)
