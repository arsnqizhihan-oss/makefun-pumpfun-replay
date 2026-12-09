"""PumpFun 24-hour replay trading bot (agent-fun/replay/v2, Python 3.13).

The grader runs this as ``python3 -P -s /bot/main.py`` with
``PYTHONHASHSEED=0``. It speaks the replay protocol on stdin/stdout through
the vendored shim (vendor/makefun_bot.py, the kit's official Python shim):
one ``hello`` line, then one ``batch`` per slot (the slot's universe events,
marks, fills and account), one ``reply`` per batch with the orders decided
on that slot, and a final ``done``. Orders fill two slots later.

The strategy lives in strategy.py: a momentum bot that buys coins showing
accelerating buy pressure, pyramids into strength, and exits on a stop loss,
a trailing stop, a time limit, sharp outflow, or one big recorded sell,
with tiny probe round trips keeping the run above the 20-coin guardrail.

Diagnostics go to stderr; stdout carries replies only. The bot reads no
clock, no randomness and no environment, so two runs on the same replay
produce the same action log.
"""

import os
import sys

# -P leaves the script's own directory off sys.path, so add it (for
# strategy.py) and vendor/ (for the shim) ourselves.
_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.join(_HERE, "vendor"))

import makefun_bot  # noqa: E402  (after the sys.path line: -P leaves the script directory off sys.path)
from strategy import MomentumBot  # noqa: E402


def main():
    bot = MomentumBot()
    makefun_bot.run(bot.on_batch, on_hello=bot.on_hello, on_done=bot.on_done)


if __name__ == "__main__":
    main()
