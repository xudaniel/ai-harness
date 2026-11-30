"""Command line. `harness` with no arguments runs the paper BTCUSDT session."""

from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from harness import __version__
from harness.agents import LLMAgent, LLMConfigError, ReplayAgent, ScriptedAgent
from harness.audit import read_jsonl, write_jsonl
from harness.config import load_config
from harness.guardrails import rule_ids
from harness.market import MarketDataError, load_bars
from harness.report import build_report, render_blotter, render_evaluation, write_reports
from harness.session import run_session

_SESSION_ID = re.compile(r"^[A-Za-z0-9_-]+$")


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        argv = ["run"]
    elif argv[0] not in {"run", "replay", "report", "-h", "--help", "--version"}:
        argv = ["run", *argv]
    parser = argparse.ArgumentParser(
        prog="harness",
        description="PaperBTC agent harness. One command replays a BTCUSDT session with pre-trade guardrails.",
    )
    parser.add_argument("--version", action="version", version=f"ai-harness {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="replay the sample BTCUSDT tape (default)")
    run.add_argument("--config", type=Path, default=None, help="risk limits YAML")
    run.add_argument("--scenario", type=Path, default=None, help="scripted agent playbook")
    run.add_argument("--data", type=Path, default=None, help="BTCUSDT OHLC csv")
    run.add_argument("--out", type=Path, default=None, help="directory for the audit and report")
    run.add_argument("--agent", choices=("mock", "scripted", "replay", "llm"), default="mock")
    run.add_argument("--transcript", type=Path, default=None, help="recorded LLM transcript for --agent replay")
    run.add_argument("--provider", choices=("openai", "anthropic"), default=None, help="live LLM provider")
    run.add_argument(
        "--approval",
        choices=("simulate_deny", "simulate_approve", "interactive"),
        default=None,
        help="overrides approval.mode in the config",
    )
    run.add_argument("--session-id", default=None)

    replay = sub.add_parser("replay", help="print a blotter and evaluation from an audit log")
    replay.add_argument("audit", type=Path)

    report = sub.add_parser("report", help="print the evaluation stored in a session directory")
    report.add_argument("run_dir", type=Path)

    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            return _run(args)
        if args.command == "replay":
            return _replay(args.audit)
        return _show_report(args.run_dir)
    except (OSError, ValueError, MarketDataError, LLMConfigError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


def _run(args: argparse.Namespace) -> int:
    root = repo_root()
    config_path = args.config or root / "config" / "risk_limits.yaml"
    scenario_path = args.scenario or root / "scenarios" / "btc_session.yaml"
    data_path = args.data or root / "data" / "btcusdt_sample.csv"
    out = args.out or root / "runs"
    config = load_config(config_path, known_rules=rule_ids())
    bars = load_bars(data_path)
    if args.agent == "llm":
        agent = LLMAgent.from_env(config.request_timeout_seconds, args.provider)
    elif args.agent == "replay":
        transcript = args.transcript or root / "fixtures" / "llm_btc_session.json"
        agent = ReplayAgent.from_file(transcript)
    else:
        agent = ScriptedAgent.from_file(scenario_path)
    approval_mode = args.approval or config.approval_mode
    session_id = args.session_id or _new_session_id()
    if not _SESSION_ID.fullmatch(session_id):
        raise ValueError("session id may contain only letters, numbers, hyphens, and underscores")
    events = run_session(config, bars, agent, approval_mode, session_id)
    session_dir = out / session_id
    write_jsonl(session_dir / "audit.jsonl", events)
    report = build_report(events)
    write_reports(session_dir, report)
    out.mkdir(parents=True, exist_ok=True)
    (out / "LATEST").write_text(session_id + "\n")
    link = out / "latest"
    if link.is_symlink():
        link.unlink()
    if not link.exists():
        try:
            link.symlink_to(session_id, target_is_directory=True)
        except OSError:
            pass
    print(render_blotter(events), end="")
    print()
    print(render_evaluation(report), end="")
    print()
    print(f"audit   {session_dir / 'audit.jsonl'}")
    print(f"report  {session_dir / 'report.md'}")
    return 0


def _replay(path: Path) -> int:
    if not path.is_file():
        raise FileNotFoundError(path)
    events = read_jsonl(path)
    report = build_report(events)
    print(render_blotter(events), end="")
    print()
    print(render_evaluation(report), end="")
    return 0


def _show_report(path: Path) -> int:
    report_path = path / "report.md" if path.is_dir() else path
    if not report_path.is_file():
        raise FileNotFoundError(report_path)
    print(report_path.read_text(), end="")
    return 0


def repo_root() -> Path:
    here = Path(__file__).resolve()
    for candidate in [here.parent, *here.parents]:
        if (candidate / "config" / "risk_limits.yaml").is_file():
            return candidate
    return here.parents[2]


def _new_session_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"sess_{stamp}"
