"""Approximate round-trip charges for an NSE intraday (MIS) equity trade, in INR.

Rates follow Zerodha's published equity-intraday schedule (brokerage capped at
INR 20 an order, STT on the sell side, NSE transaction charge, SEBI fee, GST,
stamp duty on the buy side). They change from time to time: treat the result as
an estimate and check your contract note. Slippage is separate and configurable.
"""
from __future__ import annotations
from dataclasses import dataclass


@dataclass(frozen=True)
class IntradayCharges:
    brokerage_pct: float = 0.03       # % of turnover per order...
    brokerage_cap: float = 20.0       # ...capped at INR 20 an order
    stt_sell_pct: float = 0.025       # securities transaction tax, sell side
    exchange_pct: float = 0.00297     # NSE transaction charge, both sides
    sebi_per_crore: float = 10.0      # SEBI turnover fee
    gst_pct: float = 18.0             # on brokerage + exchange + SEBI
    stamp_buy_pct: float = 0.003      # stamp duty, buy side

    def round_trip(self, buy_value: float, sell_value: float) -> float:
        if buy_value < 0 or sell_value < 0:
            raise ValueError("Trade values must be non-negative")
        turnover = buy_value + sell_value
        brokerage = (min(self.brokerage_cap, buy_value * self.brokerage_pct / 100)
                     + min(self.brokerage_cap, sell_value * self.brokerage_pct / 100))
        exchange = turnover * self.exchange_pct / 100
        sebi = turnover * self.sebi_per_crore / 1e7
        gst = (brokerage + exchange + sebi) * self.gst_pct / 100
        stt = sell_value * self.stt_sell_pct / 100
        stamp = buy_value * self.stamp_buy_pct / 100
        return round(brokerage + exchange + sebi + gst + stt + stamp, 2)


ZERODHA_INTRADAY = IntradayCharges()


@dataclass(frozen=True)
class DeliveryCharges:
    """Zerodha equity delivery (CNC): no brokerage, STT 0.1% on both sides, stamp duty
    0.015% on the buy, NSE transaction charge, SEBI fee, GST, and a DP charge per sell.
    An estimate: check your contract note."""
    stt_pct: float = 0.1
    exchange_pct: float = 0.00297
    sebi_per_crore: float = 10.0
    gst_pct: float = 18.0
    stamp_buy_pct: float = 0.015
    dp_per_sell: float = 15.34

    def round_trip(self, buy_value: float, sell_value: float) -> float:
        if buy_value < 0 or sell_value < 0:
            raise ValueError("Trade values must be non-negative")
        turnover = buy_value + sell_value
        exchange = turnover * self.exchange_pct / 100
        sebi = turnover * self.sebi_per_crore / 1e7
        gst = (exchange + sebi) * self.gst_pct / 100
        stt = turnover * self.stt_pct / 100
        stamp = buy_value * self.stamp_buy_pct / 100
        return round(exchange + sebi + gst + stt + stamp + self.dp_per_sell, 2)


ZERODHA_DELIVERY = DeliveryCharges()
