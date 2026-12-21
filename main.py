"""Graduation-track momentum bot for the pumpfun-replay/v2 hello/batch/orders protocol.

Idea, from studying the kit's dev window: chasing early momentum loses after the
2-slot latency and ~1.25% curve fees per side, because the pump is usually over
by the time a fill lands. The one pocket that held up was coins already deep
into their bonding curve (real reserves above ~52 SOL, on the way to the ~85 SOL
completion) whose creator had never sold and whose recent flow was still
buy-dominated: those either complete (price roughly doubles from there) or at
least offer a trailing-stop exit. So the bot concentrates its real size there,
with a hard stop, a take-profit and a trailing stop, and otherwise sits in cash.

The guardrails also require a round trip of at least 0.01 SOL on each of at
least 20 distinct coins, so alongside the main trades the bot places small
0.012 SOL "filler" round trips on liquid coins at a steady pace, each with a
tight stop. Their expected cost is a few thousandths of a SOL in total; they
exist so the entry qualifies, not to make money.

Deterministic: no clock, no randomness, candidates sorted by (score, mint).
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bot

SOL = 1_000_000_000

# Main (graduation-track) entries.
MAIN_MIN_REAL_SOL = 52.0        # real quote reserves needed before size goes on
MAIN_FLOW_FREE_SOL = 55.0       # above this, flow confirmation is skipped
MAIN_MAX_AGE_SLOTS = 8000       # stale coins that crawled here rarely complete
MAIN_MIN_FLOW_SOL = 4.0         # buy volume in the last FLOW_WINDOW slots
MAIN_FLOW_RATIO = 1.5           # ... and at least this multiple of sell volume
MAIN_PEAK_FRAC = 0.85           # price must be within 15% of its peak
MAIN_MAX_SIZE_SOL = 0.65        # also capped by the harness 1%-of-reserve cap
MAIN_TAKE_PROFIT = 0.35
MAIN_STOP_LOSS = -0.28
MAIN_TRAIL_ARM = 0.20
MAIN_TRAIL = 0.25
MAIN_TIME_STOP = 8000

# Filler round trips for the 20-coin guardrail.
FILLER_SIZE_SOL = 0.012
FILLER_TARGET_COINS = 24
FILLER_INTERVAL_SLOTS = 1600
FILLER_MIN_REAL_SOL = 8.0
FILLER_MAX_REAL_SOL = 60.0
FILLER_TAKE_PROFIT = 0.07
FILLER_STOP_LOSS = -0.07
FILLER_TIME_STOP = 700

FLOW_WINDOW = 200
MAX_OPEN = 5
DRAWDOWN_HALT = 0.35            # stop opening main trades past this drawdown


class Coin:
    __slots__ = ("creator", "created_slot", "creator_sold", "peak_price", "flow")

    def __init__(self, creator, slot):
        self.creator = creator
        self.created_slot = slot
        self.creator_sold = False
        self.peak_price = 0.0
        self.flow = deque()     # (slot, signed quote lamports)


class Bot:
    def __init__(self):
        self.coins = {}
        self.meta = {}          # mint -> dict(kind, entry_slot, peak_price)
        self.bought_coins = set()
        self.done_coins = set()
        self.first_slot = None
        self.filler_sent = 0
        self.last_filler_slot = None
        self.peak_equity = None
        self.halted = False

    # -- bookkeeping -----------------------------------------------------
    def observe(self, batch):
        slot = batch["slot"]
        if self.first_slot is None:
            self.first_slot = slot
        touched = []
        for event in batch["events"]:
            mint = event["mint"]
            kind = event["event"]
            if kind == "CreateEvent":
                if mint not in self.coins:
                    self.coins[mint] = Coin(event.get("creator"), event["slot"])
                continue
            coin = self.coins.get(mint)
            if coin is None:
                coin = self.coins[mint] = Coin(None, event["slot"])
            if kind == "TradeEvent":
                amount = int(event["quote_amount"])
                if event["is_buy"]:
                    coin.flow.append((event["slot"], amount))
                else:
                    coin.flow.append((event["slot"], -amount))
                    if coin.creator is not None and event.get("user") == coin.creator:
                        coin.creator_sold = True
                while coin.flow and coin.flow[0][0] < slot - FLOW_WINDOW:
                    coin.flow.popleft()
                touched.append(mint)
        for fill in batch["fills"]:
            if fill["status"] != "filled":
                continue
            if fill["side"] == "buy":
                self.bought_coins.add(fill["mint"])
                meta = self.meta.get(fill["mint"])
                if meta is not None and meta["entry_slot"] is None:
                    meta["entry_slot"] = fill["slot"]
            elif fill["mint"] in self.bought_coins:
                self.done_coins.add(fill["mint"])
        return touched

    def price(self, state, mint):
        curve = state.curves.get(mint)
        if curve is None or curve.virtual_token_reserves <= 0:
            return 0.0
        return curve.virtual_quote_reserves / curve.virtual_token_reserves

    def sell_proceeds(self, state, mint, tokens):
        curve = state.curves.get(mint)
        if curve is None or tokens <= 0:
            return 0
        gross = tokens * curve.virtual_quote_reserves // (curve.virtual_token_reserves + tokens)
        fees = (gross * 95 + 9999) // 10000 + (gross * 30 + 9999) // 10000
        return gross - fees

    def update_equity(self, state):
        equity = state.cash
        for mint, holding in state.positions.items():
            equity += self.sell_proceeds(state, mint, holding.token_amount)
        if self.peak_equity is None or equity > self.peak_equity:
            self.peak_equity = equity
        if self.peak_equity and equity < self.peak_equity * (1 - DRAWDOWN_HALT):
            self.halted = True

    # -- exits -----------------------------------------------------------
    def exits(self, state, slot):
        orders = []
        pending_sells = {p.order["mint"] for p in state.pending.values()
                         if p.order["side"] == "sell"}
        for mint in sorted(state.positions):
            if mint in pending_sells:
                continue
            meta = self.meta.get(mint)
            if meta is None:
                meta = self.meta[mint] = {"kind": "main", "entry_slot": slot,
                                           "peak_price": self.price(state, mint)}
            holding = state.positions[mint]
            proceeds = self.sell_proceeds(state, mint, holding.token_amount)
            if holding.cost_lamports <= 0:
                continue
            ret = proceeds / holding.cost_lamports - 1
            price = self.price(state, mint)
            if price > meta["peak_price"]:
                meta["peak_price"] = price
            entry_slot = meta["entry_slot"] if meta["entry_slot"] is not None else slot
            age = slot - entry_slot
            if meta["kind"] == "filler":
                reason = (ret >= FILLER_TAKE_PROFIT or ret <= FILLER_STOP_LOSS
                          or age >= FILLER_TIME_STOP)
            else:
                peak_ret = 0.0
                if meta.get("entry_price"):
                    peak_ret = meta["peak_price"] / meta["entry_price"] - 1
                coin = self.coins.get(mint)
                creator_dumped = coin is not None and coin.creator_sold
                reason = (
                    ret >= MAIN_TAKE_PROFIT
                    or ret <= MAIN_STOP_LOSS
                    or age >= MAIN_TIME_STOP
                    or (creator_dumped and ret < 0)
                    or (peak_ret >= MAIN_TRAIL_ARM
                        and price <= meta["peak_price"] * (1 - MAIN_TRAIL))
                )
            if reason:
                orders.append({"side": "sell", "mint": mint,
                               "token_amount": holding.token_amount,
                               "max_slippage_bps": 1200})
        return orders

    # -- entries ---------------------------------------------------------
    def flow(self, coin, slot):
        buy = sell = 0
        for flow_slot, amount in coin.flow:
            if flow_slot < slot - FLOW_WINDOW:
                continue
            if amount > 0:
                buy += amount
            else:
                sell -= amount
        return buy, sell

    def main_candidate(self, state, mint, slot):
        coin = self.coins[mint]
        curve = state.curves.get(mint)
        if curve is None or curve.complete or coin.creator_sold:
            return None
        real_sol = curve.real_quote_reserves / SOL
        if real_sol < MAIN_MIN_REAL_SOL:
            return None
        if slot - coin.created_slot > MAIN_MAX_AGE_SLOTS:
            return None
        price = self.price(state, mint)
        if coin.peak_price > 0 and price < coin.peak_price * MAIN_PEAK_FRAC:
            return None
        if real_sol < MAIN_FLOW_FREE_SOL:
            buy, sell = self.flow(coin, slot)
            if buy < MAIN_MIN_FLOW_SOL * SOL or buy < MAIN_FLOW_RATIO * sell:
                return None
        return real_sol

    def filler_candidate(self, state, mint, slot):
        coin = self.coins[mint]
        curve = state.curves.get(mint)
        if curve is None or curve.complete or coin.creator_sold:
            return None
        real_sol = curve.real_quote_reserves / SOL
        if not FILLER_MIN_REAL_SOL <= real_sol <= FILLER_MAX_REAL_SOL:
            return None
        buy, sell = self.flow(coin, slot)
        if buy < 0.5 * SOL or buy < 1.5 * sell:
            return None
        return real_sol

    def entries(self, state, slot, touched, exit_orders):
        orders = []
        committed = state.committed_position_count()
        selling = {o["mint"] for o in exit_orders}
        free_slots = MAX_OPEN - committed
        if free_slots <= 0:
            return orders
        pending_mints = {p.order["mint"] for p in state.pending.values()}
        seen = set()
        main = []
        for mint in touched:
            if mint in seen or mint in state.positions or mint in pending_mints:
                continue
            if mint in selling or mint in self.bought_coins:
                continue
            seen.add(mint)
            score = self.main_candidate(state, mint, slot)
            if score is not None:
                main.append((score, mint))
        main.sort(key=lambda item: (-item[0], item[1]))
        if not self.halted:
            for _score, mint in main[:free_slots]:
                cap = state.max_buy_lamports(mint)
                size = min(int(MAIN_MAX_SIZE_SOL * SOL), cap,
                           state.free_cash_lamports() // 4)
                if size < 12_000_000:
                    continue
                self.meta[mint] = {"kind": "main", "entry_slot": None,
                                   "peak_price": self.price(state, mint),
                                   "entry_price": self.price(state, mint)}
                orders.append({"side": "buy", "mint": mint,
                               "quote_lamports": size, "max_slippage_bps": 600})
                free_slots -= 1
        # Filler pace: one small round trip per interval until enough distinct
        # coins are covered, keeping at least two slots free for main trades.
        covered = len(self.done_coins | self.bought_coins)
        due = (self.last_filler_slot is None
               or slot - self.last_filler_slot >= FILLER_INTERVAL_SLOTS)
        if (due and covered < FILLER_TARGET_COINS and free_slots >= 3
                and not orders):
            best = None
            for mint in sorted(seen):
                if mint in self.bought_coins:
                    continue
                score = self.filler_candidate(state, mint, slot)
                if score is not None and (best is None or score > best[0]):
                    best = (score, mint)
            if best is not None:
                mint = best[1]
                size = min(int(FILLER_SIZE_SOL * SOL), state.max_buy_lamports(mint))
                if size >= 10_500_000:
                    self.meta[mint] = {"kind": "filler", "entry_slot": None,
                                       "peak_price": self.price(state, mint),
                                       "entry_price": self.price(state, mint)}
                    orders.append({"side": "buy", "mint": mint,
                                   "quote_lamports": size, "max_slippage_bps": 600})
                    self.filler_sent += 1
                    self.last_filler_slot = slot
        return orders

    def on_batch(self, state, batch):
        slot = batch["slot"]
        touched = self.observe(batch)
        for mint in touched:
            coin = self.coins[mint]
            price = self.price(state, mint)
            if price > coin.peak_price:
                coin.peak_price = price
        self.update_equity(state)
        exit_orders = self.exits(state, slot)
        entry_orders = self.entries(state, slot, touched, exit_orders)
        return (exit_orders + entry_orders)[:16]


BOT = Bot()


def on_batch(state, batch):
    return BOT.on_batch(state, batch)


if __name__ == "__main__":
    makefun_bot.run(on_batch)
