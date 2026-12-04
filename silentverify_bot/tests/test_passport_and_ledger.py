import json
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from eth_account import Account
from eth_account.messages import encode_defunct


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import ledger
import passport_trail as pt


KEY = "0x" + "11" * 32


class FakeIssuer(pt.PassportTrail):
    """Replaces the HTTP call; echoes the request back as a cert-shaped wire."""

    fail = False

    def _issue(self, body):
        if self.fail:
            raise RuntimeError("issuer down")
        return {
            "q": 31,
            "o": 1,
            "pubkey_fp": "fp-test",
            "digest_y": [0],
            "metadata": {
                "agent_did": body["agent_did"],
                "previous_cert_digest": body.get("previous_cert_digest"),
                "task_context": body["task_context"],
            },
        }


def order(side="buy", price=100.0, amount=0.5):
    return SimpleNamespace(
        ft_order_side=side,
        safe_price=price,
        safe_filled=amount,
        safe_cost=price * amount,
        order_id="o1",
    )


def trade(exit_reason=None):
    return SimpleNamespace(id=7, exit_reason=exit_reason)


@pytest.fixture
def trail(tmp_path):
    return FakeIssuer(KEY, str(tmp_path / "trail.json"))


def test_genesis_wallet_binding_recovers_to_address(trail):
    trail.record_fill("BTC/USDT", trade(), order())
    genesis = trail.entries[0]["wire"]["metadata"]["task_context"]["wallet_binding"]
    recovered = Account.recover_message(
        encode_defunct(text=genesis["message"]), signature=genesis["signature"]
    )
    assert recovered == trail._account.address
    assert trail.did in genesis["message"]


def test_entries_are_hash_chained_and_signed(trail):
    trail.record_fill("BTC/USDT", trade(), order("buy"))
    trail.record_fill("BTC/USDT", trade("roi"), order("sell", 102.0))
    assert [e["kind"] for e in trail.entries] == ["genesis", "entry", "exit"]
    assert [e["seq"] for e in trail.entries] == [0, 1, 2]
    for i in (1, 2):
        wire = trail.entries[i]["wire"]
        assert wire["metadata"]["previous_cert_digest"] == pt.wire_digest(
            trail.entries[i - 1]["wire"]
        )
        sig = wire["metadata"]["task_context"]["wallet_signature"]
        assert Account.recover_message(
            encode_defunct(text=sig["message"]), signature=sig["signature"]
        ) == (trail._account.address)
    assert trail.entries[2]["wire"]["metadata"]["task_context"]["data"]["exit_reason"] == "roi"


def test_signed_message_commits_to_data(trail):
    trail.record_fill("ETH/USDT", trade(), order())
    tc = trail.entries[1]["wire"]["metadata"]["task_context"]
    assert (
        f"Data: {pt.sha256_digest(pt.canonical_json(tc['data']))}"
        in tc["wallet_signature"]["message"]
    )


def test_floats_are_rejected_but_fills_use_strings(trail):
    with pytest.raises(ValueError):
        pt.canonical_json({"price": 1.5})
    trail.record_fill("BTC/USDT", trade(), order(price=49254.1))
    data = trail.entries[1]["wire"]["metadata"]["task_context"]["data"]
    assert data["price"] == "49254.10000000"
    assert all(not isinstance(v, float) for v in data.values())


def test_chain_resumes_after_restart(tmp_path):
    path = str(tmp_path / "trail.json")
    first = FakeIssuer(KEY, path)
    first.record_fill("BTC/USDT", trade(), order())
    second = FakeIssuer(KEY, path)
    second.record_fill("BTC/USDT", trade("roi"), order("sell"))
    assert [e["seq"] for e in second.entries] == [0, 1, 2]
    assert json.loads(Path(path).read_text())["did"] == second.did


def test_different_wallet_starts_a_fresh_chain(tmp_path):
    path = str(tmp_path / "trail.json")
    FakeIssuer(KEY, path).record_fill("BTC/USDT", trade(), order())
    other = FakeIssuer("0x" + "22" * 32, path)
    assert other.entries == []


def test_issuer_failure_never_raises(trail):
    trail.fail = True
    trail.record_fill("BTC/USDT", trade(), order())
    assert trail.entries == []


def test_disabled_without_key(monkeypatch):
    monkeypatch.delenv("PASSPORT_PRIVATE_KEY", raising=False)
    assert pt.PassportTrail.from_env() is None


def _db(tmp_path, rows):
    path = tmp_path / "t.sqlite"
    con = sqlite3.connect(path)
    con.execute(
        "CREATE TABLE trades (id INTEGER, pair TEXT, is_open INTEGER, open_date TEXT, close_date TEXT, "
        "open_trade_value REAL, fee_open_cost REAL, fee_close_cost REAL, close_profit_abs REAL, exit_reason TEXT)"
    )
    con.executemany("INSERT INTO trades VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
    con.commit()
    con.close()
    return str(path)


def test_ledger_reconciles(tmp_path):
    db = _db(
        tmp_path,
        [
            (1, "BTC/USDT", 0, "a", "b", 100.1, 0.1, 0.1, -0.3, "roi"),
            (2, "ETH/USDT", 0, "a", "b", 100.1, 0.1, 0.1, 2.0, "roi"),
            (3, "SOL/USDT", 1, "a", None, 100.1, 0.1, 0.0, None, None),
        ],
    )
    s = ledger.summarize(ledger.load_trades(db), 1000.0)
    assert s["realized_pnl"] == pytest.approx(1.7)
    assert s["open_exposure"] == pytest.approx(100.1)
    assert s["cash"] == pytest.approx(1000 + 1.7 - 100.1)
    assert s["returned_total"] == pytest.approx(99.8 + 102.1)
    assert (s["closed"], s["open"], s["wins"]) == (2, 1, 1)
    assert "Realized P&L" in ledger.render(ledger.load_trades(db), 1000.0)
