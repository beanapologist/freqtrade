"""Money-flow ledger for a freqtrade dry-run database.

Usage:
    python silentverify_bot/ledger.py --db user_data/tradesv3.dryrun.sqlite --wallet 1000

Reads the sqlite database only (never writes). All amounts are simulated
stake-currency units; nothing here touches a real exchange account.
"""

from __future__ import annotations

import argparse
import sqlite3
from dataclasses import dataclass


@dataclass
class TradeRow:
    id: int
    pair: str
    is_open: bool
    open_date: str
    close_date: str | None
    invested: float  # stake plus entry fee, i.e. cash that left the wallet
    entry_fee: float
    exit_fee: float
    profit: float | None  # absolute profit after fees, closed trades only
    exit_reason: str | None

    @property
    def returned(self) -> float | None:
        return None if self.profit is None else self.invested + self.profit

    @property
    def fees(self) -> float:
        return self.entry_fee + self.exit_fee


def load_trades(db_path: str) -> list[TradeRow]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT id, pair, is_open, open_date, close_date, open_trade_value, "
            "COALESCE(fee_open_cost, 0), COALESCE(fee_close_cost, 0), close_profit_abs, exit_reason "
            "FROM trades ORDER BY id"
        ).fetchall()
    finally:
        con.close()
    return [
        TradeRow(
            id=r[0],
            pair=r[1],
            is_open=bool(r[2]),
            open_date=str(r[3]),
            close_date=None if r[4] is None else str(r[4]),
            invested=float(r[5] or 0),
            entry_fee=float(r[6]),
            exit_fee=float(r[7]),
            profit=None if r[8] is None else float(r[8]),
            exit_reason=r[9],
        )
        for r in rows
    ]


def summarize(trades: list[TradeRow], wallet: float) -> dict[str, float]:
    closed = [t for t in trades if not t.is_open]
    open_ = [t for t in trades if t.is_open]
    realized = sum(t.profit or 0.0 for t in closed)
    locked = sum(t.invested for t in open_)
    return {
        "start": wallet,
        "invested_total": sum(t.invested for t in trades),
        "returned_total": sum(t.returned or 0.0 for t in closed),
        "fees_total": sum(t.fees for t in trades),
        "realized_pnl": realized,
        "open_exposure": locked,
        "cash": wallet + realized - locked,
        "equity_at_cost": wallet + realized,
        "closed": float(len(closed)),
        "open": float(len(open_)),
        "wins": float(sum(1 for t in closed if (t.profit or 0) > 0)),
    }


def render(trades: list[TradeRow], wallet: float, currency: str = "USDT") -> str:
    s = summarize(trades, wallet)
    out = [
        f"{'id':>4} {'pair':<10} {'state':<7} {'out of wallet':>14} {'back to wallet':>15} {'fees':>8} {'P&L':>9}  exit",
    ]
    for t in trades:
        ret = "-" if t.returned is None else f"{t.returned:,.2f}"
        pnl = "-" if t.profit is None else f"{t.profit:+,.2f}"
        out.append(
            f"{t.id:>4} {t.pair:<10} {'open' if t.is_open else 'closed':<7} "
            f"{t.invested:>14,.2f} {ret:>15} {t.fees:>8.3f} {pnl:>9}  {t.exit_reason or ''}"
        )
    out += [
        "",
        f"Starting wallet        {s['start']:>12,.2f} {currency}",
        f"Cash out (all entries) {s['invested_total']:>12,.2f}",
        f"Cash back (exits)      {s['returned_total']:>12,.2f}",
        f"Fees paid              {s['fees_total']:>12,.3f}",
        f"Realized P&L           {s['realized_pnl']:>+12,.2f}",
        f"Still invested (open)  {s['open_exposure']:>12,.2f}",
        f"Free cash              {s['cash']:>12,.2f}",
        f"Equity at cost         {s['equity_at_cost']:>12,.2f}",
        f"Trades: {int(s['closed'])} closed ({int(s['wins'])} wins), {int(s['open'])} open",
    ]
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--db", required=True, help="freqtrade sqlite database path")
    ap.add_argument("--wallet", type=float, default=1000.0, help="dry_run_wallet from your config")
    ap.add_argument("--currency", default="USDT")
    args = ap.parse_args()
    print(render(load_trades(args.db), args.wallet, args.currency))


if __name__ == "__main__":
    main()
