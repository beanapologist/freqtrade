import sys
from datetime import datetime
from pathlib import Path

import talib.abstract as ta
from pandas import DataFrame

from freqtrade.persistence import Order, Trade
from freqtrade.strategy import IStrategy


# Freqtrade loads strategies by file path, so sibling modules are not importable by default.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from passport_trail import PassportTrail


class SimpleEmaCross(IStrategy):
    """
    Deliberately simple strategy for watching money move in dry-run.

    Buy when the fast EMA crosses above the slow EMA, sell when it crosses back below.
    Fixed take-profit and stop-loss cap each trade. This is a teaching example, not an edge:
    expect it to lose money after fees in most markets.

    If PASSPORT_PRIVATE_KEY is set, each filled order is also recorded in a wallet-signed,
    hash-chained audit trail (see passport_trail.py).
    """

    INTERFACE_VERSION = 3

    timeframe = "1h"
    can_short = False
    startup_candle_count = 30

    minimal_roi = {"0": 0.02}
    stoploss = -0.03
    trailing_stop = False

    process_only_new_candles = True
    use_exit_signal = True
    exit_profit_only = False

    fast_period = 9
    slow_period = 21

    trail: PassportTrail | None = None

    def bot_start(self, **kwargs) -> None:
        mode = "dry_run" if self.config.get("dry_run") else "live"
        self.trail = PassportTrail.from_env(mode)

    def populate_indicators(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        dataframe["ema_fast"] = ta.EMA(dataframe, timeperiod=self.fast_period)
        dataframe["ema_slow"] = ta.EMA(dataframe, timeperiod=self.slow_period)
        return dataframe

    def populate_entry_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        crossed_up = (dataframe["ema_fast"] > dataframe["ema_slow"]) & (
            dataframe["ema_fast"].shift(1) <= dataframe["ema_slow"].shift(1)
        )
        dataframe.loc[crossed_up & (dataframe["volume"] > 0), ["enter_long", "enter_tag"]] = (
            1,
            "ema_cross_up",
        )
        return dataframe

    def populate_exit_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        crossed_down = (dataframe["ema_fast"] < dataframe["ema_slow"]) & (
            dataframe["ema_fast"].shift(1) >= dataframe["ema_slow"].shift(1)
        )
        dataframe.loc[crossed_down & (dataframe["volume"] > 0), ["exit_long", "exit_tag"]] = (
            1,
            "ema_cross_down",
        )
        return dataframe

    def order_filled(
        self, pair: str, trade: Trade, order: Order, current_time: datetime, **kwargs
    ) -> None:
        if self.trail is not None:
            self.trail.record_fill(pair, trade, order)
