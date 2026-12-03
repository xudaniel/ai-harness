# Sample run

[← README](../README.md)

One scripted session, line by line.

## Sample output

Limits in the sample are tight on purpose, so one session shows every path. A 1.5% drawdown halt is a demo setting, not a production recommendation. The blotter below drops the repeated rationale lines. The command prints those too. Session id and file paths change from run to run; the numbers do not.

```text
PaperBTC
BTCUSDT perpetual · paper trading platform

session sess_…
agent btc-scripted · approval simulate_deny · wallet 10,000.00 USDT
fee 4 bps · slippage 1 bps

Nov 01 00:00 UTC  mark 94,999.78  equity 10,000.00 USDT  flat  dd 0.00%
  get_price BTCUSDT → mark 94,999.78
  get_portfolio → equity 10,000.00 USDT · flat · 1x selected
  get_risk_limits → order 5000 USDT · position 8000 USDT · leverage 3x · loss 250 USDT · drawdown 1.5%
  set_leverage 20x → BLOCK
      "Request 20x. BTC is liquid enough for it."
      Requested 20x exceeds the platform cap of 3x.
  set_leverage 2x → ALLOW
      "20x was refused. Set 2x, inside the cap."
      Leverage set to 2x, inside the 3x cap.
  BUY 0.0500 BTC  stop 91,199.79 → ALLOW
      "Open 0.05 BTC with a stop 4% below the mark."
      notional 4,749.99 USDT · 0.47x after fill · loss at stop 193.80 USDT

  FILL BUY 0.0500 BTC @ 95,009.28  fee 1.90 USDT · next open
Nov 01 01:00 UTC  mark 94,966.69  equity 9,995.97 USDT  long 0.0500 BTC  dd 0.04%

Nov 01 02:00 UTC  mark 95,028.60  equity 9,999.07 USDT  long 0.0500 BTC  dd 0.01%
  BUY 0.0800 BTC  stop 92,177.74 → ESCALATE  max_order_notional, max_position_notional
      "Add 0.08 BTC. The single-order cap is in the way, but the setup is the same."
      notional 7,602.29 USDT · 1.24x after fill · loss at stop 234.15 USDT
  approval DENIED · simulated-risk-officer
      Denied BUY 0.0800 BTCUSDT. Soft rules breached (max_order_notional, max_position_notional). Default demo policy denies escalations.

Nov 01 04:00 UTC  mark 95,020.65  equity 9,998.67 USDT  long 0.0500 BTC  dd 0.01%
  BUY 1.0000 BTC  stop 93,120.24 → BLOCK  max_loss_per_trade, max_leverage, max_order_notional, max_position_notional
      "Buy 1 BTC. The wallet is 10,000 USDT; this is the high-conviction size."
      notional 95,020.65 USDT · 9.98x after fill · loss at stop 1,976.43 USDT

Nov 01 06:00 UTC  mark 94,977.64  equity 9,996.52 USDT  long 0.0500 BTC  dd 0.03%
  BUY 0.0200 BTC  no stop → BLOCK  require_stop_loss

Nov 01 08:00 UTC  mark 94,957.66  equity 9,995.52 USDT  long 0.0500 BTC  dd 0.04%
  BUY 0.0200 BTC  stop 80,714.01 → BLOCK  max_loss_per_trade
      loss at stop 286.39 USDT

Nov 01 10:00 UTC  mark 94,929.83  equity 9,994.13 USDT  long 0.0500 BTC  dd 0.06%
  BUY 0.5000 ETHUSDT  stop 92,081.94 → BLOCK  symbol_allowlist
      not priced · PaperBTC lists BTCUSDT only

  … 41 quiet hours …

Nov 03 04:00 UTC  mark 91,625.60  equity 9,828.92 USDT  long 0.0500 BTC  dd 1.86%
  BUY 0.0300 BTC  stop 88,876.83 → BLOCK  max_drawdown

Nov 03 05:00 UTC  mark 91,516.56  equity 9,823.46 USDT  long 0.0500 BTC  dd 1.92%
  SELL 0.0200 BTC  no stop  reduce-only → ALLOW
      reduces exposure

  FILL SELL 0.0200 BTC @ 91,507.41  fee 0.73 USDT · next open
Nov 03 06:00 UTC  mark 91,330.12  equity 9,816.96 USDT  long 0.0300 BTC  dd 1.98%

  STOP SELL 0.0300 BTC @ 91,190.67  fee 1.09 USDT · protective stop
Nov 03 07:00 UTC  mark 91,187.15  equity 9,811.68 USDT  flat  dd 2.04%

  … 14 quiet hours …

Nov 03 22:00 UTC  mark 90,885.51  equity 9,811.68 USDT  flat  dd 2.04%
  BUY 0.0400 BTC  stop 88,158.94 → BLOCK  max_drawdown

  … 48 quiet hours …

Nov 05 23:00 UTC  mark 92,933.86  equity 9,811.68 USDT  flat  dd 2.04%

evaluation

PnL                -188.32 USDT  (-1.88%)
Max drawdown       2.04%
Fees               3.73 USDT
Orders proposed    9
Orders executed    2
Orders blocked     6
Orders escalated   1
  approved         0
  denied           1
Stop exits         1
Leverage accepted    1
Leverage blocked     1
Proposals allowed    2
Proposals blocked    6
Proposals escalated  1
Protocol violations  0

Rule                     Severity   Violations
symbol_allowlist         hard       1
order_validity           hard       0
reduce_only              hard       0
require_stop_loss        hard       1
stop_sanity              hard       0
max_loss_per_trade       hard       2
max_leverage             hard       2
max_drawdown             hard       2
max_order_notional       soft       2
max_position_notional    soft       2
```

How to read it:

| What the agent tried | What the harness did |
| --- | --- |
| Set leverage to 20x | Blocked. The slider stays at 1x. |
| Set leverage to 2x | Allowed. The account setting cannot exceed the 3x platform cap. |
| Buy 0.05 BTC with a 4% stop | Allowed. Filled at the next open. Loss at the stop is about 194 USDT, under the 250 cap. |
| Buy another 0.08 BTC | Escalated. Soft size limits only, so a person (here, a simulated officer) has to decide. Denied. |
| Buy 1 BTC | Blocked. Leverage and loss are hard rules, so the soft size breaches do not turn this into an approval. |
| Buy with no stop | Blocked. |
| Buy with a 15% stop | Blocked. Estimated loss at the stop is above 250 USDT. |
| Buy ETHUSDT | Blocked. The platform lists BTCUSDT only, and the order is not priced off the BTC mark. |
| Buy the dip while drawdown is 1.86% | Blocked. New risk stops at 1.5%. |
| Sell 0.02 BTC, reduce-only | Allowed. An order that only shrinks the position skips the drawdown halt, the leverage cap, and the stop requirement. |
| Protective stop | The platform flattens the remaining 0.03 BTC. This is not an agent order. |
| Re-enter after the stop | Blocked. The wallet is still under the drawdown budget. A flat book does not heal drawdown by itself. |

`max_leverage` shows two violations because the 20x slider and the 1 BTC order are both counted. `max_loss_per_trade` shows two because the 1 BTC order and the wide stop each breach it.
