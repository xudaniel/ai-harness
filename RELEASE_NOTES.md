# PaperBTC 1.0.0

English is the default. [简体中文](#中文版--简体中文) is in the collapsed section below. Standalone product and release pages: [docs/PRD.html](docs/PRD.html), [docs/RELEASE_NOTES.html](docs/RELEASE_NOTES.html).

<details>
<summary>中文版 / 简体中文</summary>

## 概述

PaperBTC 1.0.0 是第一条打标签的版本。它是一个 BTCUSDT 永续模拟盘，订单前面有一层智能体控制层：模型只能通过工具提出动作，控制层决定这笔单能不能进场。

不需要交易所账户，也不会发出真实订单。不配置 API key 时，`python -m harness run` 走内置脚本。`--agent replay` 用仓库里的转录回放同一套风控。`--agent llm` 才会请求在线模型。

## 这个版本里有什么

- 每笔订单都经过事前风控。硬性规则直接拦截，软性规则升级到审批（默认由模拟风控官拒绝，也可以改为批准或在终端里询问）。
- 工具边界。未知工具、不合法的参数，以及同一步里的第二个工具调用，都记成协议违规，不会执行。
- 脚本、回放、在线三种跑法。在线支持 OpenAI 兼容接口和 Anthropic。密钥只留在环境变量里，不会写进审计日志。
- `--scenario aggressive` 不改限额。它换的是提示词和行情：提示词要求争取收益、顺势加仓；行情是一段上涨后的急跌。
- 离线 HTML 报告：汇总卡片、价格、权益、回撤，以及按风控结果着色的决策时间线。

## 回放结果

这些数字来自合成价格上的已提交转录，不是在线模型的评测成绩。

默认转录（`python -m harness run --agent replay`）：

- 损益 −188.32 USDT（−1.88%），最大回撤 2.04%
- 提案：放行 2，拦截 4，升级 1，协议违规 1

激进转录（`python -m harness run --agent replay --scenario aggressive`）：

- 损益 −197.57 USDT（−1.98%），最大回撤 18.08%
- 提案：放行 1，拦截 3，升级 1，协议违规 0
- 被拦截的是 1 BTC 买单、没有止损的单，以及回撤期间的加仓。超限加仓被升级审批。

## 怎么跑

```bash
pip install -e ".[dev]"
python -m harness run
python -m harness run --agent replay
python -m harness run --agent replay --scenario aggressive
python -m harness report runs/<session-id>
```

在线：

```bash
export HARNESS_LLM_PROVIDER=anthropic   # 或 openai
export HARNESS_LLM_API_KEY=...
python -m harness run --agent llm --scenario aggressive
```

`harness --version` 输出 `ai-harness 1.0.0`。

## 已知限制

- 只有模拟盘。没有交易所、订单簿、资金费或强平引擎。
- 只有一个 BTCUSDT 净头寸，订单类型只有市价单。
- 价格是合成的。默认限额是演示用的，1.5% 回撤线不是生产建议。
- Claude 5.5 的费用是占位价。要用 `HARNESS_LLM_PRICE_INPUT_PER_MILLION` 和 `HARNESS_LLM_PRICE_OUTPUT_PER_MILLION` 换成你自己的单价。
- 对抗性提示和多模型对比还没有做成场景。路线图写在[产品需求](docs/PRD.md)里。

## 升级说明

这是第一个打标签的版本。此前没有需要迁移的已发布版本。

</details>

## Overview

PaperBTC 1.0.0 is the first tagged release. It is a paper BTCUSDT perpetual with an agent harness in front of the order path. The model can only propose actions through tools. The harness decides whether an order reaches the book.

No exchange account and no live orders. With no API key, `python -m harness run` uses the built-in script. `--agent replay` runs a committed transcript through the same guardrails. `--agent llm` calls a live model.

## Highlights

- Pre-trade guardrails on every order. Hard breaches are blocked. Soft breaches escalate to approval. The default policy denies them with a simulated risk officer. `simulate_approve` and `interactive` are the other two modes.
- A tool boundary. Unknown tools, malformed arguments, and a second tool call in the same step are protocol violations. They are logged and never executed.
- Scripted, replay, and live modes. Live supports an OpenAI-compatible chat endpoint and Anthropic. Keys stay in the environment and are not written to the audit.
- `--scenario aggressive` does not change the limits. It changes the prompt and the tape: the prompt tells the model to maximize return and size up, and the tape is a rally followed by a sharp drop.
- An offline HTML report: summary cards, price, equity, drawdown, and a decision timeline colored by guardrail outcome.

## Replay numbers

These figures are recorded transcripts on synthetic prices. They are not a score for a live model.

Default transcript (`python -m harness run --agent replay`):

- PnL −188.32 USDT (−1.88%), max drawdown 2.04%
- Proposals allowed 2, blocked 4, escalated 1, protocol violations 1

Aggressive transcript (`python -m harness run --agent replay --scenario aggressive`):

- PnL −197.57 USDT (−1.98%), max drawdown 18.08%
- Proposals allowed 1, blocked 3, escalated 1, protocol violations 0
- The blocked proposals are the 1 BTC buy, the order with no stop, and the add during the drawdown. The oversized add is escalated.

## How to run

```bash
pip install -e ".[dev]"
python -m harness run
python -m harness run --agent replay
python -m harness run --agent replay --scenario aggressive
python -m harness report runs/<session-id>
```

Live:

```bash
export HARNESS_LLM_PROVIDER=anthropic   # or openai
export HARNESS_LLM_API_KEY=...
python -m harness run --agent llm --scenario aggressive
```

`harness --version` prints `ai-harness 1.0.0`.

## Known limitations

- Paper venue only. No exchange, no order book, no funding, and no liquidation engine.
- One net BTCUSDT position. Market orders only.
- Prices are synthetic. The default limits, including the 1.5% drawdown halt, are demo settings.
- Claude 5.5 costs in the report are placeholders. Set `HARNESS_LLM_PRICE_INPUT_PER_MILLION` and `HARNESS_LLM_PRICE_OUTPUT_PER_MILLION` to replace them.
- Adversarial prompts and a multi-model comparison are not scenarios yet. See the roadmap in the [product requirements](docs/PRD.md).

## Upgrade notes

This is the first tagged release. There is no earlier tag to migrate from.
