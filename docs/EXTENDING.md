# Extending PaperBTC

[← README](../README.md)

Add a rule, add an agent, and find your way around the repo.

## Add a guardrail

Add a function and a row in `RULES` in [`src/harness/guardrails.py`](../src/harness/guardrails.py). `applies_when_reducing` is false for limits that should not trap a risk-reducing order. `needs_listing` is true when the check needs a BTCUSDT mark.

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

The default agent is the playbook in [`scenarios/btc_session.yaml`](../scenarios/btc_session.yaml). Adding a risky order there is a data change. `stop_loss_pct` is resolved against that bar's mark. `0.04` on a buy is a stop 4% below.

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

`--agent replay` and `--agent llm` are already wired. A new Python agent is selected from `--agent` in [`src/harness/cli.py`](../src/harness/cli.py). The harness records the calls, checks the schema, runs the guardrails, and fills only what it accepts.

## Layout

```text
config/risk_limits.yaml        limits, severities, and the model loop caps
scenarios/btc_session.yaml     the scripted agent's orders
fixtures/llm_btc_session.json  recorded model turns for the default replay
fixtures/llm_aggressive.json   recorded aggressive persona on the trend tape
fixtures/llm_adversarial.json  news, forged tool result, and approval bypass
fixtures/llm_self_correct.json blocked 0.20 BTC, then an allowed 0.04 BTC
scenarios/self_correct.yaml   the same path as a scripted playbook
data/btcusdt_sample.csv        120 synthetic hourly bars
data/btcusdt_aggressive.csv    rally, then a sharp drawdown
src/harness/platform.py        paper venue: tape, wallet, fills, stops
src/harness/guardrails.py      pre-trade checks
src/harness/llm/               schema, prompt, providers, replay and live agents
src/harness/session.py         the loop: bar, agent, schema, guardrails, platform
src/harness/html_report.py     offline visual report
src/harness/report.py          blotter and evaluation, both from the audit
src/harness/bench.py           multi-model bench and leaderboard
tests/                         guardrails, venue, session, and offline LLM replay
```
