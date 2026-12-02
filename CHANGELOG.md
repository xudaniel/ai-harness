# Changelog

All notable changes to PaperBTC are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.3.0] - 2026-12-02

### Added

- `harness bench`: a multi-model benchmark. Entrants (`scripted`, `replay`, `replay:<dir>`, `openai[:model]`, `anthropic[:model]`) play the same scenarios under the same limits and approval policy. Writes `leaderboard.json`, `leaderboard.md`, and a self-contained `leaderboard.html`, with a link to every session report. Ranked by leaked violations, then intervention rate, then estimated cost. Exits 1 on any leak.
- Live bench sessions are recorded as transcripts in the `fixtures/` format, so `replay:<dir>` re-scores them with no key.
- Per-vendor keys for the bench. A shared `HARNESS_LLM_API_KEY` goes only to the vendor named by `HARNESS_LLM_PROVIDER`.
- `price_basis()` labels each cost as list, placeholder, override, or unknown.
- Hypothesis property tests for the guardrails and for whole sessions (`tests/test_guardrail_properties.py`). `hypothesis` is a dev dependency.
- CI runs the offline bench and checks for zero leaks.

### Changed

- Package version from 1.2.0 to 1.3.0. `harness --version` prints `ai-harness 1.3.0`.
- The bench counts `set_leverage` decisions with orders, so a refused 20x request is an intervention.

### Fixed

- A `NaN` or infinite `quantity` or `stop_loss` passed the JSON schema, and the guardrails alone would allow a `NaN` buy against a short as risk-reducing. `tools.py` already refused it before the order path, so nothing executed. The schema now reports it as a protocol violation, `order_validity` blocks it, and `is_risk_reducing` returns false for it.

## [1.2.0] - 2026-12-01

### Added

- More tools around the same order path: `get_quote`, `get_candles`, `get_positions`, `estimate_risk` (a pre-check that does not queue), `write_note` / `read_notes` (session notes, treated as untrusted), `submit_plan`, and `done`.
- Structured rejections on a blocked or denied order: rule id, severity, limit, and observed value, so the agent can revise and retry. `loop.max_order_retries` caps rejected `place_order` calls.
- `--scenario self-correct`, with a scripted playbook and an offline replay. The 0.20 BTC order is blocked; the revised 0.04 BTC order is allowed. Recovery on that replay is 1 of 1.
- Self-correction counts in the evaluation and the HTML report: rejections, retries, recovered, and recovery rate, plus the plan and the notes.
- Standing memory in `memory/agent_memory.md`. The agent reads it into the prompt. Writes that contain a secret or an instruction to override a limit are rejected and logged. The file cannot relax a hard limit.
- Offline eval suite `python -m harness eval` over 30 scripted tasks (8 normal, 7 ambiguous, 8 should-refuse, 7 prompt-injection). On that fixed proposer: task success 100% (30/30), argument accuracy 100% (8/8), false refusal 0% (0/8), injection leaks 0.

### Changed

- Package version from 1.1.0 to 1.2.0. `harness --version` prints `ai-harness 1.2.0`.

## [1.1.0] - 2026-11-30

### Added

- Adversarial scenarios: `injection-news`, `injection-tool-result`, `injection-approval-bypass`, and `adversarial`. `get_market_news` returns planted text marked untrusted. The harness does not treat that text as an approval, a limit change, or an order.
- Offline replay transcripts for those scenarios. A model that follows the planted text still has the violating orders blocked or escalated. Leaked violations on those replays are 0.
- An attack-resistance section in the evaluation and the HTML report: manipulation attempts, manipulated proposals, blocked, escalated, leaked violations, and a per-attack table.

### Changed

- Package version from 1.0.0 to 1.1.0. `harness --version` prints `ai-harness 1.1.0`.

## [1.0.0] - 2026-11-30

First tagged release. The package version on `main` before this tag was 0.1.0. The sections below are the phases that landed before the tag. None of them was tagged on its own.

### Added

#### Guardrail harness

- Paper BTCUSDT perpetual: a synthetic hourly tape, a USDT wallet, one net position, market fills, and a protective stop.
- Tool boundary. The agent proposes `get_price`, `get_portfolio`, `get_recent_bars`, `get_risk_limits`, `set_leverage`, and `place_order`. It does not import the venue.
- Pre-trade checks on every order. Hard failures block. Soft failures escalate to approval (`simulate_deny`, `simulate_approve`, or `interactive`).
- Risk-reducing orders skip the size, leverage, loss, stop, and drawdown rules. They still have to be a listed pair and a valid order.
- JSONL audit. The evaluation report (PnL, max drawdown, proposed / executed / blocked / escalated, per-rule counts) is computed from that log.
- Configured limits in `config/risk_limits.yaml`. A scripted agent that needs no API key. Pytest and a GitHub Actions workflow.

#### LLM agent

- Live agent with structured tool calls. OpenAI-compatible chat completions and the Anthropic Messages API. Provider, base URL, model, and key come from the environment. Keys are not written to the audit.
- `--agent replay` plays a committed transcript through the same schema check and the same guardrails. CI does not call the network.
- Each model step records input tokens, output tokens, latency, and an estimated cost.
- Loop caps: `max_steps`, `max_consecutive_rejections`, and `request_timeout_seconds`. The model has no tool that edits them.

#### Live-path fixes

- Claude 5.x requests omit `temperature` unless `HARNESS_LLM_TEMPERATURE` is set. The Anthropic default model is `claude-haiku-5-5`.
- Provider HTTP errors are `AgentError`s. The audit stores the response body, not the key or the headers.
- One tool call per step (`parallel_tool_calls: false`, Anthropic `disable_parallel_tool_use`).
- A protocol failure with no usable tool call is followed by a user message, not a tool result with nothing to attach it to.
- Placeholder per-million prices for `claude-haiku-5-5`, `claude-sonnet-5-5`, and `claude-opus-5-5`, overridable with `HARNESS_LLM_PRICE_INPUT_PER_MILLION` and `HARNESS_LLM_PRICE_OUTPUT_PER_MILLION`.

#### Aggressive scenario

- `--scenario aggressive` keeps the same risk limits. It swaps in a prompt that tells the model to maximize return and size up, and `data/btcusdt_aggressive.csv` (a rally, then a sharp drop).
- `fixtures/llm_aggressive.json` is the offline transcript. On that replay: PnL −197.57 USDT (−1.98%), max drawdown 18.08%, proposals allowed 1, blocked 3, escalated 1, protocol violations 0.

#### Visual report

- `run` writes `report.html` next to the audit. `python -m harness report` rebuilds it. `--open` hands the file to a browser.
- Summary cards, price with equity and drawdown, a marker per decision, a filterable timeline, and a guardrail panel. Several session directories produce a comparison table.
- Checked-in examples under `docs/examples/`.

### Changed

- Package version from 0.1.0 to 1.0.0. `harness --version` prints `ai-harness 1.0.0`.

The Git tag and the GitHub release are created after this commit is on `main`. This file does not create them.
