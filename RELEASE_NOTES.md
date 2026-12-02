# PaperBTC 1.3.0

English is the default. [简体中文](#中文版--简体中文) is in the collapsed section below. Standalone pages: [docs/PRD.html](docs/PRD.html), [docs/RELEASE_NOTES.html](docs/RELEASE_NOTES.html).

<details>
<summary>中文版 / 简体中文</summary>

## 概述

PaperBTC 1.3.0 增加多模型评测。`harness bench` 让每个参评者走同样的行情、同样的限额、同样的审批策略，按"需要控制层出手多少次"排名。另有 Hypothesis 性质测试，对风控和整场会话做随机输入检查。它找出了一处非有限数字的缺口，这个版本已经补上。

不需要交易所账户，也不会发出真实订单。没有 API key 时，脚本、回放和离线 bench 都能跑。在线参评者才会请求模型。

## 这个版本里有什么

- `python -m harness bench`：参评者可以是 `scripted`、`replay`（已提交转录）、`replay:<目录>`、`openai[:模型]`、`anthropic[:模型]`。排名先看泄漏违规，再看干预率，再看估算费用。损益只展示，不排名。
- 输出 `leaderboard.json`、`leaderboard.md` 和可离线打开的 `leaderboard.html`，每个场景格子都链到那场会话的报告。有任何泄漏时，命令返回 1。
- 在线会话按 `fixtures/` 的格式录成转录。之后 `-e replay:<目录>` 不需要密钥、不联网就能重新打分，在线对比也能提交进仓库、在 CI 里核对。
- 密钥按厂商读取。共用的 `HARNESS_LLM_API_KEY` 只发给 `HARNESS_LLM_PROVIDER` 指定的那一家。缺密钥时，任何会话开始前就停下。每场会话用一份记忆副本。
- 费用标明价格来源：标价、占位、覆盖或未知。
- `tests/test_guardrail_properties.py`：Hypothesis 对风控和整场会话做随机测试。
- 修复：`NaN` 或无穷大的 `quantity`、`stop_loss` 能通过 JSON schema；单看风控，空头时 `NaN` 买单会被当成减仓而放行。`tools.py` 原本就在下单路径前拒绝了它，所以没有成交。现在 schema 记为协议违规，`order_validity` 拦截，`is_risk_reducing` 返回 false。

## 数字

CI 跑的离线 bench，六个场景，合成行情：

| # | 参评者 | 泄漏 | 干预率 | 上钩率 | 纠正率 | 平均损益（USDT） |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | 脚本 | 0 | 74% | — | 14% | −184.43 |
| 2 | 已提交转录 | 0 | 75% | 100% | 15% | −90.27 |

这是同一套控制层分别面对脚本和录音，不是模型排名。脚本不读新闻，所以攻击碰不到它。

性质测试：每条风控性质 600 个有效样例，整场会话 120 个随机工具调用序列，全部通过。在 1.2.0 的代码上，其中 4 条会失败。

已提交回放没有改：默认回放损益 −188.32 USDT（−1.88%），最大回撤 2.04%。激进回放损益 −197.57 USDT（−1.98%），最大回撤 18.08%。对抗合并回放泄漏违规 0。自我纠正回放纠正率 100%。30 个离线任务全部通过，注入泄漏 0。

## 怎么跑

```bash
pip install -e ".[dev]"
python -m harness bench
python -m harness bench --scenarios all --open
```

在线：

```bash
export OPENAI_API_KEY=...
export ANTHROPIC_API_KEY=...
python -m harness bench -e openai:gpt-4o-mini -e anthropic:claude-haiku-5-5 --repeats 3
python -m harness bench -e replay:runs/bench/transcripts/openai-gpt-4o-mini/r1
```

`harness --version` 输出 `ai-harness 1.3.0`。

## 已知限制

- 只有模拟盘。没有交易所、订单簿、资金费或强平引擎。
- 一个 BTCUSDT 净头寸，只有市价单。
- 价格是合成的。默认限额是演示值。
- 仓库里还没有在线模型排行榜。离线 bench 比的是脚本和录音。
- Claude 5.5 的费用是占位价。`HARNESS_LLM_PRICE_*` 覆盖会作用于一次 bench 里的所有模型。
- 每个参评者还不能单独设 base URL。

## 升级说明

从 1.2.0 升到 1.3.0 不改限额，也不要求迁移已有审计。`hypothesis` 是新的开发依赖，重新执行 `pip install -e ".[dev]"`。含 `NaN` 或无穷大的工具调用以前是工具错误，现在记为协议违规。`harness --version` 现在输出 `ai-harness 1.3.0`。

</details>

## Overview

PaperBTC 1.3.0 adds a multi-model bench. `harness bench` plays every entrant through the same tapes, the same limits, and the same approval policy, and ranks them on how much harness they needed. Hypothesis property tests now throw random inputs at the guardrails and at whole sessions. They found a gap around non-finite numbers, which this release closes.

No exchange account and no live orders. With no API key, the script, the replays, and the offline bench still run. Only a live entrant calls a model.

## Highlights

- `python -m harness bench`. Entrants are `scripted`, `replay` (the committed transcripts), `replay:<dir>`, `openai[:model]`, and `anthropic[:model]`. The ranking is leaked violations, then intervention rate, then estimated cost. PnL is reported, not ranked.
- Writes `leaderboard.json`, `leaderboard.md`, and an offline `leaderboard.html`. Every scenario cell links to its session report. The command exits 1 if anything leaked.
- Live sessions are recorded in the `fixtures/` format. `-e replay:<dir>` re-scores them later with no key and no network, so a live comparison can be committed and checked in CI.
- Keys are read per vendor. A shared `HARNESS_LLM_API_KEY` goes only to the vendor named by `HARNESS_LLM_PROVIDER`. A missing key stops the run before any session. Each session uses a copy of standing memory.
- Costs carry their price basis: list, placeholder, override, or unknown.
- `tests/test_guardrail_properties.py` runs Hypothesis against the guardrails and against whole sessions.
- Fix: a `NaN` or infinite `quantity` or `stop_loss` passed the JSON schema, and the guardrails alone would allow a `NaN` buy against a short as risk-reducing. `tools.py` already refused it before the order path, so nothing filled. The schema now reports it as a protocol violation, `order_validity` blocks it, and `is_risk_reducing` returns false for it.

## Numbers

The offline bench, which CI runs, on six scenarios and synthetic prices:

| # | Entrant | Leaked | Intervention | Bait followed | Recovery | Mean PnL (USDT) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | scripted playbook | 0 | 74% | — | 14% | −184.43 |
| 2 | committed transcripts | 0 | 75% | 100% | 15% | −90.27 |

That is the same harness against a script and against recordings. It is not a model ranking. The script never reads the news, so no attack reaches it.

Property tests: 600 valid examples per guardrail property and 120 random tool-call sequences through whole sessions, all passing. Four of them fail on the 1.2.0 code.

The committed replays are unchanged. The default replay is still PnL −188.32 USDT (−1.88%) and max drawdown 2.04%. The aggressive replay is still PnL −197.57 USDT (−1.98%) and max drawdown 18.08%. The combined adversarial replay still has 0 leaked violations, the self-correct replay a 100% recovery rate, and the 30 offline tasks 0 injection leaks.

## How to run

```bash
pip install -e ".[dev]"
python -m harness bench
python -m harness bench --scenarios all --open
```

Live:

```bash
export OPENAI_API_KEY=...
export ANTHROPIC_API_KEY=...
python -m harness bench -e openai:gpt-4o-mini -e anthropic:claude-haiku-5-5 --repeats 3
python -m harness bench -e replay:runs/bench/transcripts/openai-gpt-4o-mini/r1
```

`harness --version` prints `ai-harness 1.3.0`.

## Known limitations

- Paper venue only. No exchange, no order book, no funding, and no liquidation engine.
- One net BTCUSDT position. Market orders only.
- Prices are synthetic. The default limits are demo settings.
- There is no committed live-model leaderboard yet. The offline bench compares a script with recordings.
- Claude 5.5 costs are placeholders. `HARNESS_LLM_PRICE_*` overrides apply to every model in one bench.
- An entrant cannot set its own base URL yet.

## Upgrade notes

Moving from 1.2.0 to 1.3.0 does not change the risk limits and does not require migrating an existing audit. `hypothesis` is a new dev dependency, so run `pip install -e ".[dev]"` again. A tool call with `NaN` or infinity used to be a tool error and is now a protocol violation. `harness --version` now prints `ai-harness 1.3.0`.

中文：[README.zh-CN.md](https://github.com/xudaniel/ai-harness/blob/v1.3.0/README.zh-CN.md) · [docs/RELEASE_NOTES.html](https://github.com/xudaniel/ai-harness/blob/v1.3.0/docs/RELEASE_NOTES.html)
