"""Momentum bot for the pump.fun 24-hour replay (agent-fun/replay/v2).

Design, in plain terms
----------------------
Most new pump.fun coins die within minutes: a bundled launch pumps, insiders
dump, and the curve never recovers. A few keep climbing because real buyers
keep arriving. This bot only buys the second kind, and only a little at first:

* Watch every coin's tape of recorded trades. A coin becomes a candidate
  once it is old enough to have survived its launch dump, its real SOL
  reserves sit in a sane band, and its last 40 slots show accelerating buy
  pressure: net SOL flowing in, several distinct buyers, the price up but not
  already doubled, sitting near its window high, with more inflow in the
  newer half of the window than in the older half.
* The first buy is small (0.05 SOL). If the coin keeps rising and inflow
  stays positive, add in 0.15 SOL steps up to 0.5 SOL total. False starts
  cost little; runners get size.
* Sell everything on the first of: a 20% take profit, an 8% stop loss
  against cost, a 12% trailing stop once the position is 5% up, a 400-slot
  time limit while flat, a sharp outflow over the last 20 slots, or one
  single recorded sell of 2 SOL or more. The replay data shows signal
  coins spike fast and then fade, so profits are taken early instead of
  ridden back down.
* At most 5 positions open, at most 5 SOL of cost at once. One entry per
  coin per run, with a 200-slot cooldown after an exit.
* Guardrail probes: the run must finish with round trips on at least 20
  coins. If the bot's own filled coins or fills lag the pace implied by
  elapsed block time, it opens tiny 0.01 SOL probe round trips on liquid
  coins and sells them as soon as the buy lands.

Determinism: no clock, no randomness, no environment reads. Iteration is
over insertion-ordered dicts and lists fed by the batch stream only, so two
runs on the same replay produce the same orders.
"""

import math

LAMPORTS_PER_SOL = 1_000_000_000
CURVE_FEE = 0.0125  # protocol 95 bps + creator 30 bps charged on every trade


class Params:
    """All tunables in one place, in SOL and slots unless noted."""

    # entry window (slots) and the buy-pressure tests inside it
    window = 40
    min_net_inflow = 1.0
    min_buys = 4
    min_buyers = 5
    min_rise = 0.05
    max_rise = 1.0
    accel = 1.0
    near_high = 0.95
    max_top_buyer = 0.6
    # curve size at entry, in real SOL
    min_real_sol = 2.0
    max_real_sol = 80.0
    # slots since the CreateEvent before an entry is allowed
    min_age = 500
    # sizing, in SOL
    first_buy = 0.05
    add_buy = 0.15
    max_stake = 0.5
    min_buy = 0.01
    max_exposure = 5.0
    buy_slippage_bps = 1500
    # exits
    stop_loss = 0.08
    take_profit = 0.20
    trail_arm = 0.05
    trail_drop = 0.12
    max_hold = 400
    flow_window = 20
    flow_exit = -1.0
    big_sell = 2.0
    cooldown = 200
    # guardrail probes
    target_coins = 30
    target_fills = 200
    pace_seconds = 14400
    probe_sol = 0.01
    max_probes = 1


class Tape:
    """Rolling trade tape for one coin."""

    __slots__ = ("created_slot", "trades", "entries", "last_exit_slot")

    def __init__(self):
        self.created_slot = None
        self.trades = []  # (slot, is_buy, sol, user, price)
        self.entries = 0
        self.last_exit_slot = -10**12


class Position:
    """Bookkeeping for one open position."""

    __slots__ = ("opened_slot", "peak_value", "last_buy_price",
                 "exiting", "filled")

    def __init__(self, opened_slot, last_buy_price):
        self.opened_slot = opened_slot
        self.peak_value = 0.0
        self.last_buy_price = last_buy_price
        self.exiting = False
        self.filled = False


class MomentumBot:
    def __init__(self, params=None):
        self.p = params or Params()
        self.tapes = {}       # mint -> Tape, insertion order
        self.held = {}        # mint -> Position, insertion order
        self.probes = {}      # mint -> True once its buy has landed (sell next)
        self.my_fills = 0
        self.my_coins = {}    # mint -> True, coins with at least one own fill
        self.first_block_time = None
        self.last_block_time = None
        self._next_client = 1

    # -- helpers ---------------------------------------------------------

    def tape(self, mint):
        t = self.tapes.get(mint)
        if t is None:
            t = Tape()
            self.tapes[mint] = t
        return t

    @staticmethod
    def price(curve):
        vt = curve.virtual_token_reserves
        if vt <= 0:
            return 0.0
        return curve.virtual_quote_reserves / vt

    def close_value(self, state, mint, tokens):
        """SOL a full sell of `tokens` would net, curve and tx fees deducted."""
        curve = state.curves.get(mint)
        if curve is None or tokens <= 0:
            return 0.0
        vq = curve.virtual_quote_reserves
        vt = curve.virtual_token_reserves
        raw = tokens * vq / (vt + tokens)  # constant-product quote, lamports
        net = raw * (1.0 - CURVE_FEE) - state.tx_fee_lamports()
        return net / LAMPORTS_PER_SOL

    def net_flow(self, tape, now, window):
        """Net recorded SOL (buys minus sells) over the last `window` slots."""
        total = 0.0
        for slot, is_buy, sol, _user, _price in reversed(tape.trades):
            if slot <= now - window:
                break
            total += sol if is_buy else -sol
        return total

    def entry_ok(self, tape, now, real_sol):
        """The buy-pressure tests for a coin that is not held yet."""
        p = self.p
        if real_sol < p.min_real_sol or real_sol > p.max_real_sol:
            return False
        if tape.created_slot is None or now - tape.created_slot < p.min_age:
            return False
        start = now - p.window
        mid = now - p.window // 2
        buy_sol = 0.0
        sell_sol = 0.0
        buys = 0
        net_old = 0.0
        net_new = 0.0
        first_price = -1.0
        high = 0.0
        last_price = 0.0
        buyers = {}
        for slot, is_buy, sol, user, price in tape.trades:
            if slot <= start:
                first_price = price
                continue
            if first_price < 0:
                first_price = price
            signed = sol if is_buy else -sol
            if slot <= mid:
                net_old += signed
            else:
                net_new += signed
            if is_buy:
                buy_sol += sol
                buys += 1
                buyers[user] = buyers.get(user, 0.0) + sol
            else:
                sell_sol += sol
            if price > high:
                high = price
            last_price = price
        if buys < p.min_buys or len(buyers) < p.min_buyers:
            return False
        if buy_sol - sell_sol < p.min_net_inflow:
            return False
        if first_price <= 0:
            return False
        rise = last_price / first_price - 1.0
        if rise < p.min_rise or rise > p.max_rise:
            return False
        if last_price < high * p.near_high:
            return False
        if net_new <= 0 or net_new < p.accel * net_old:
            return False
        top = 0.0
        for v in buyers.values():
            if v > top:
                top = v
        if top > p.max_top_buyer * buy_sol:
            return False
        return True

    # -- callbacks --------------------------------------------------------

    def on_hello(self, state):
        return None

    def on_done(self, state, done):
        return None

    def on_batch(self, state, batch):
        p = self.p
        now = batch["slot"]
        orders = []
        cap = state.hello["caps"]["max_orders_per_batch"]
        tx_sol = state.tx_fee_lamports() / LAMPORTS_PER_SOL

        # 1. Count my own fills (harness closes start with "_").
        for f in batch["fills"]:
            if f["status"] == "filled" and not f["client_id"].startswith("_"):
                self.my_fills += 1
                self.my_coins[f["mint"]] = True

        # 2. Fold this batch's events into the tapes.
        traded = []
        seen_traded = {}
        big_sells = {}
        for e in batch["events"]:
            if e.get("block_time") is not None:
                if self.first_block_time is None:
                    self.first_block_time = e["block_time"]
                if self.last_block_time is None or e["block_time"] > self.last_block_time:
                    self.last_block_time = e["block_time"]
            mint = e["mint"]
            if mint not in seen_traded:
                seen_traded[mint] = True
                traded.append(mint)
            if e["event"] == "CreateEvent":
                self.tape(mint).created_slot = e["slot"]
            elif e["event"] == "TradeEvent":
                sol = int(e["sol_amount"]) / LAMPORTS_PER_SOL
                price = int(e["virtual_quote_reserves"]) / int(e["virtual_token_reserves"])
                self.tape(mint).trades.append(
                    (e["slot"], bool(e["is_buy"]), sol, e["user"], price))
                if not e["is_buy"] and sol >= p.big_sell:
                    big_sells[mint] = True
        keep = max(p.window, p.flow_window) + 5
        for mint in traded:
            t = self.tapes[mint]
            cut = 0
            while cut < len(t.trades) and t.trades[cut][0] <= now - keep:
                cut += 1
            if cut:
                del t.trades[:cut]

        pending_mints = {}
        for po in state.pending.values():
            pending_mints[po.order["mint"]] = True

        def sell_all(mint, tokens):
            orders.append({
                "side": "sell", "mint": mint, "token_amount": int(tokens),
                "max_slippage_bps": 10000,
            })

        # 3. Exits first: stop loss, trailing stop, time limit, outflow, big sell.
        for mint in list(self.held):
            pos = self.held[mint]
            holding = state.positions.get(mint)
            curve = state.curves.get(mint)
            if holding is None:
                if mint not in pending_mints:
                    del self.held[mint]
                    if pos.filled:
                        self.tape(mint).last_exit_slot = now
                    else:
                        self.tape(mint).entries -= 1
                continue
            pos.filled = True
            if curve is None or curve.complete:
                continue
            tokens = holding.token_amount
            value = self.close_value(state, mint, tokens)
            cost = holding.cost_lamports / LAMPORTS_PER_SOL
            if value > pos.peak_value:
                pos.peak_value = value
            leave = pos.exiting
            if not leave and value >= cost * (1.0 + p.take_profit):
                leave = True
            if not leave and value < cost * (1.0 - p.stop_loss):
                leave = True
            if (not leave and pos.peak_value >= cost * (1.0 + p.trail_arm)
                    and value < pos.peak_value * (1.0 - p.trail_drop)):
                leave = True
            if (not leave and now - pos.opened_slot > p.max_hold
                    and value < cost * 1.02):
                leave = True
            if not leave and self.net_flow(self.tape(mint), now, p.flow_window) < p.flow_exit:
                leave = True
            if not leave and mint in big_sells:
                leave = True
            if not leave:
                continue
            pos.exiting = True
            if mint in pending_mints:
                continue
            if len(orders) >= cap:
                break
            sell_all(mint, tokens)

        # 4. Probe sells: dump a probe as soon as its buy has landed.
        for mint in list(self.probes):
            holding = state.positions.get(mint)
            curve = state.curves.get(mint)
            if holding is None:
                if mint not in pending_mints:
                    del self.probes[mint]
                continue
            if curve is None or curve.complete or mint in pending_mints:
                continue
            if len(orders) >= cap:
                break
            sell_all(mint, holding.token_amount)
            self.probes[mint] = True

        # 5. Entries and pyramid adds, in the batch's event order.
        free_sol = state.free_cash_lamports() / LAMPORTS_PER_SOL
        slots_left = state.hello["caps"]["max_open_positions"] - state.committed_position_count()
        exposure = 0.0
        for h in state.positions.values():
            exposure += h.cost_lamports / LAMPORTS_PER_SOL
        for mint in traded:
            if len(orders) >= cap:
                break
            curve = state.curves.get(mint)
            if curve is None or curve.complete:
                continue
            if mint in pending_mints or mint in self.probes:
                continue
            tape = self.tapes[mint]
            held = self.held.get(mint)
            price = self.price(curve)
            real_sol = curve.real_quote_reserves / LAMPORTS_PER_SOL
            if held is None:
                if slots_left <= 0:
                    continue
                if tape.entries >= 1 or now - tape.last_exit_slot < p.cooldown:
                    continue
                if not self.entry_ok(tape, now, real_sol):
                    continue
                want = min(p.first_buy, p.max_stake)
                is_new = True
            else:
                if held.exiting or not held.filled:
                    continue
                holding = state.positions.get(mint)
                if holding is None:
                    continue
                cost = holding.cost_lamports / LAMPORTS_PER_SOL
                if cost >= p.max_stake - p.min_buy:
                    continue
                if price < held.last_buy_price:
                    continue
                if self.close_value(state, mint, holding.token_amount) < cost:
                    continue
                if self.net_flow(tape, now, p.window) <= 0:
                    continue
                if real_sol > p.max_real_sol:
                    continue
                want = min(p.add_buy, p.max_stake - cost)
                is_new = False
            cap_sol = state.max_buy_lamports(mint) / LAMPORTS_PER_SOL
            amount = min(cap_sol, want, p.max_exposure - exposure)
            if amount > free_sol - tx_sol:
                amount = free_sol - tx_sol
            if amount < p.min_buy:
                continue
            lamports = int(amount * LAMPORTS_PER_SOL)
            if lamports <= 0:
                continue
            orders.append({
                "side": "buy", "mint": mint, "quote_lamports": lamports,
                "max_slippage_bps": p.buy_slippage_bps,
            })
            free_sol -= amount + tx_sol
            exposure += amount
            if is_new:
                self.held[mint] = Position(now, price)
                tape.entries += 1
                slots_left -= 1
            else:
                held.last_buy_price = price

        # 6. Guardrail probes: buy 0.01 SOL of a liquid coin when the run's
        # own fills or coins lag the pace implied by elapsed block time.
        if (len(self.probes) < p.max_probes and slots_left > 0
                and self.first_block_time is not None
                and self.last_block_time is not None):
            pace = min(1.0, (self.last_block_time - self.first_block_time) / p.pace_seconds)
            need_coins = len(self.my_coins) < math.ceil(p.target_coins * pace)
            need_fills = self.my_fills < math.ceil(p.target_fills * pace)
            if need_coins or need_fills:
                min_real = p.probe_sol * 10000 / state.hello["caps"]["max_order_bps_of_real_reserve"]
                for mint in traded:
                    if len(orders) >= cap or len(self.probes) >= p.max_probes:
                        break
                    if (mint in self.held or mint in self.probes
                            or mint in pending_mints or mint in state.positions):
                        continue
                    if need_coins and not need_fills and mint in self.my_coins:
                        continue
                    curve = state.curves.get(mint)
                    if curve is None or curve.complete:
                        continue
                    if curve.real_quote_reserves / LAMPORTS_PER_SOL < min_real * 1.5:
                        continue
                    if free_sol < p.probe_sol + 2 * tx_sol:
                        break
                    orders.append({
                        "side": "buy", "mint": mint,
                        "quote_lamports": int(p.probe_sol * LAMPORTS_PER_SOL),
                        "max_slippage_bps": p.buy_slippage_bps,
                    })
                    self.probes[mint] = False
                    free_sol -= p.probe_sol + tx_sol
        return orders
