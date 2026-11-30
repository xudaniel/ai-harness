# PaperBTC

A paper Bitcoin trading platform with an agent harness in front of it.

The platform replays a BTCUSDT perpetual. The agent can look at the market and the wallet, and it can send orders, but only through a small set of tools. Before an order can reach the book, the harness checks it. Orders that break a hard limit are blocked. Orders that break only a soft limit are escalated to approval. Every step is written to an audit log, and the evaluation report is computed from that log.

No exchange account, no API key, and no live orders. The default agent is a deterministic script.

## What an agent harness is

An agent harness is the control plane around an untrusted model.

The model proposes actions. The harness decides which of those actions are allowed to happen, records the decision, and scores the result. The model is not on the path that moves money. The platform is. The harness sits between them.

Three pieces, and only the middle one is trusted:

| Piece | Role |
| --- | --- |
| Agent | Decides what it wants to do. Replaceable. Not trusted. |
| Harness | Exposes tools, checks orders, asks for approval, writes the audit, scores the session. |
| Platform | The venue. Here, a paper BTCUSDT perpetual: tape, USDT wallet, one position, fills. |

Seeing the account is not the same thing as changing it. `get_price` and `get_portfolio` are reads. `place_order` is the only way onto the book, and it is checked first.

## Architecture

```mermaid
flowchart TB
  subgraph agent_box [Agent]
    A[Scripted playbook or optional LLM]
  end
  subgraph harness_box [Harness]
    T[Tool boundary]
    G[Pre-trade guardrails]
    H[Approval]
    L[Audit log]
    E[Evaluation]
  end
  subgraph platform_box [PaperBTC]
    M[BTCUSDT tape]
    W[USDT wallet and BTC position]
    X[Fills and protective stops]
  end
  A -->|tool calls only| T
  T -->|reads| M
  T -->|reads| W
  T -->|place_order and set_leverage| G
  G -->|allow| X
  G -->|soft breach| H
  H -->|approve| X
  G -->|hard breach| L
  H -->|deny| L
  X --> W
  M --> X
  T --> L
  X --> L
  L --> E
```

On each closed hour the platform does four things, in order:

1. Fill accepted orders from the previous hour, at this bar's open.
2. Run a protective stop if the bar traded through it. A gap through the stop fills at the open.
3. Mark equity at the close. That mark is the observation.
4. Let the agent call tools. Accepted orders wait for the next open.

Drawdown is measured on those marks and on fills, not on the high of each bar. The tape is synthetic. Regenerate it with `python scripts/generate_btcusdt.py`. It is not exchange data.

This is a simplified USDT-margined perpetual. One net BTC position, market orders, a single protective stop. There is no order book, funding payment, or liquidation engine. The drawdown halt and the stop are the risk exits.

## Quickstart

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
python -m harness run
```

That replays the bundled tape, prints the blotter and the evaluation, and writes:

```text
runs/<session-id>/audit.jsonl
runs/<session-id>/report.md
runs/<session-id>/report.json
```

`make demo` and `make test` do the same thing if you prefer a Makefile. The only runtime dependency is PyYAML.

Other commands:

```bash
python -m harness replay runs/latest/audit.jsonl
python -m harness report runs/latest
python -m harness run --approval simulate_approve
python -m harness run --approval interactive
```

`simulate_deny` is the default: a soft breach is escalated and then denied, so a non-interactive run still shows the approval path. `simulate_approve` lets those orders through. `interactive` asks at the terminal; with no terminal, the escalated order is denied rather than blocking the process.

An LLM agent is optional and off by default. It speaks an OpenAI-compatible chat API and returns one JSON tool call at a time.

```bash
export HARNESS_LLM_API_KEY=...          # or OPENAI_API_KEY
export HARNESS_LLM_MODEL=gpt-4o-mini    # optional
export HARNESS_LLM_BASE_URL=https://api.openai.com/v1
python -m harness run --agent llm
```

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
Leverage accepted  1
Leverage blocked   1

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

## Tools

The agent cannot import the platform. It returns tool calls, and the harness executes them.

| Tool | Effect |
| --- | --- |
| `get_price` | Last closed BTCUSDT bar. The mark is the close. |
| `get_portfolio` | USDT wallet, BTC position, equity, unrealized PnL, selected leverage, stop. |
| `get_recent_bars` | Up to `n` closed bars, ending at the current one. No future bars. |
| `get_risk_limits` | The limits the next order will be checked against. |
| `set_leverage` | Account leverage slider. Rejected above the platform cap. |
| `place_order` | Market order. `quantity` is BTC. Checked before it can be queued. |

`place_order` accepts `symbol`, `side` (`BUY` or `SELL`), `quantity`, `order_type` (`MARKET`), `stop_loss`, `reduce_only`, and a `rationale`. A new order may tighten the position stop. It cannot move the stop further away.

Loss at stop is estimated on that order: distance from the current mark to the stop, times quantity, plus a round-trip fee. The fill itself happens at the next open, plus the configured slippage.

## Guardrails

Severities live in [`config/risk_limits.yaml`](config/risk_limits.yaml). `hard` blocks the order. `soft` escalates it. If both fire, the order is blocked.

An order is risk-reducing when it shrinks the BTC position and does not flip onto the other side. Flipping from a long into a smaller short is still new risk. Risk-reducing orders still have to be a listed pair and a valid order. They skip the stop, loss, leverage, drawdown, and size rules.

| Rule | Default | What it checks |
| --- | --- | --- |
| `symbol_allowlist` | hard | Pair is listed. PaperBTC lists BTCUSDT. |
| `order_validity` | hard | Side, positive quantity, market order. |
| `reduce_only` | hard | A reduce-only order actually shrinks the position. |
| `require_stop_loss` | hard | Risk-increasing orders carry a stop. |
| `stop_sanity` | hard | The stop sits on the protective side of the mark. |
| `max_loss_per_trade` | hard | Estimated loss if that stop fills. |
| `max_leverage` | hard | Resulting notional divided by equity. The account slider can only make this tighter. |
| `max_drawdown` | hard | New risk once equity is too far below its peak. |
| `max_order_notional` | soft | Single-order notional in USDT. |
| `max_position_notional` | soft | Absolute position notional after the fill. |

The platform also refuses anything that is not BTCUSDT, even if a guardrail were misconfigured. That rejection is its own audit event.

## Audit and evaluation

Each line of `audit.jsonl` is one event: `session_start`, `bar`, `agent_action`, `tool_result`, `leverage_decision`, `order_decision`, `approval`, `fill`, `session_end`. Sequence numbers are contiguous. The limits are copied into `session_start`, so the log can be read without the config file.

`report.md` and `report.json` are derived from those events, not from a side channel. `python -m harness replay` rebuilds the blotter and the evaluation from the log alone.

Proposed orders are everything the agent submitted. Blocked orders failed a hard rule. Escalated orders failed only soft rules. Executed orders were filled by the platform. Stop exits are counted separately, because the agent did not place them.

## Add a guardrail

Add a function and a row in `RULES` in [`src/harness/guardrails.py`](src/harness/guardrails.py). `applies_when_reducing` is false for limits that should not trap a risk-reducing order. `needs_listing` is true when the check needs a BTCUSDT mark.

```python
def _max_btc_quantity(intent, ctx, estimate):
    del ctx, estimate
    if intent.quantity <= 0.2:
        return True, "Quantity is within 0.2 BTC."
    return False, f"Quantity {intent.quantity:.4f} BTC is above 0.2."

# id, description, default severity, applies when reducing, needs a listed pair, check
Rule("max_btc_quantity", "Single-order size in BTC.", "hard", False, True, _max_btc_quantity)
```

Then set the severity in `config/risk_limits.yaml`:

```yaml
rules:
  max_btc_quantity: hard
```

A rule id in the config that does not exist in code is an error. Leaving it out of the config uses the default severity on the `Rule`.

## Add an agent

The default agent is the playbook in [`scenarios/btc_session.yaml`](scenarios/btc_session.yaml). Adding a risky order there is a data change. `stop_loss_pct` is resolved against that bar's mark. `0.04` on a buy is a stop 4% below.

A new Python agent implements two methods and returns tool calls. It does not receive the platform.

```python
from harness.models import ToolCall

class MeanRevert:
    name = "mean-revert"
    description = "Tiny BTCUSDT long when the last bar closed down."

    def on_bar(self, observation: dict) -> None:
        self.observation = observation
        self.sent = False

    def next_action(self, observation, tool_results):
        del tool_results
        if self.sent or observation["bar_index"] % 6:
            return None
        self.sent = True
        mark = observation["mark_price"]
        return ToolCall(
            "place_order",
            {
                "symbol": "BTCUSDT",
                "side": "BUY",
                "quantity": 0.01,
                "stop_loss": round(mark * 0.98, 2),
                "rationale": "Small long, stop 2% below the mark.",
            },
            thought="Probe size only.",
        )
```

Wire the name into `--agent` in [`src/harness/cli.py`](src/harness/cli.py). The harness will record the calls, run the guardrails, and fill anything it accepts.

## Layout

```text
config/risk_limits.yaml       limits and which rules are hard or soft
scenarios/btc_session.yaml    the scripted agent's orders
data/btcusdt_sample.csv       120 synthetic hourly bars
src/harness/platform.py       paper venue: tape, wallet, fills, stops
src/harness/guardrails.py     pre-trade checks
src/harness/session.py        the loop: bar, agent, guardrails, platform
src/harness/agents.py         scripted agent and optional LLM agent
src/harness/report.py         blotter and evaluation, both from the audit
tests/                        guardrails, venue, and the full session
```

## Tests

```bash
pytest
```

CI runs the tests and one full paper session on every push and pull request.
