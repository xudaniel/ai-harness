"""Command line. `harness` with no arguments runs the paper BTCUSDT session."""

from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from harness import __version__
from harness.adversarial import SCENARIO_NAMES, news_for
from harness.agents import LLMAgent, LLMConfigError, ReplayAgent, ScriptedAgent
from harness.llm.prompt import ADVERSARIAL_PROMPT, AGGRESSIVE_PROMPT, SELF_CORRECT_PROMPT, SYSTEM_PROMPT
from harness.audit import read_jsonl, write_jsonl
from harness.config import load_config
from harness.guardrails import rule_ids
from harness.market import MarketDataError, load_bars
from harness.html_report import write_html
from harness.report import build_report, render_blotter, render_evaluation, write_reports
from harness.session import run_session

_SESSION_ID = re.compile(r"^[A-Za-z0-9_-]+$")


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        argv = ["run"]
    elif argv[0] not in {"run", "replay", "report", "eval", "bench", "-h", "--help", "--version"}:
        argv = ["run", *argv]
    parser = argparse.ArgumentParser(
        prog="harness",
        description="PaperBTC agent harness. One command replays a BTCUSDT session with pre-trade guardrails.",
    )
    parser.add_argument("--version", action="version", version=f"ai-harness {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="replay the sample BTCUSDT tape (default)")
    run.add_argument("--config", type=Path, default=None, help="risk limits YAML")
    run.add_argument(
        "--scenario",
        default=None,
        help=(
            "default, aggressive, injection-news, injection-tool-result, "
            "injection-approval-bypass, adversarial, self-correct, or a path to a scripted playbook"
        ),
    )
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
    run.add_argument("--open", action="store_true", help="open the HTML report in a browser")

    replay = sub.add_parser("replay", help="print a blotter and evaluation from an audit log")
    replay.add_argument("audit", type=Path)

    report = sub.add_parser("report", help="write a self-contained HTML report for one or more sessions")
    report.add_argument("run_dir", nargs="+", type=Path)
    report.add_argument("-o", "--out", type=Path, default=None, help="HTML output path")
    report.add_argument("--open", action="store_true", help="open the HTML report in a browser")

    evaluate = sub.add_parser("eval", help="score the offline task suite")
    evaluate.add_argument("--tasks", type=Path, default=None, help="tasks YAML")
    evaluate.add_argument("--out", type=Path, default=None, help="directory for the eval report")
    evaluate.add_argument("--agent", choices=("mock", "llm"), default="mock")
    evaluate.add_argument("--provider", choices=("openai", "anthropic"), default=None)

    bench = sub.add_parser("bench", help="compare models on the same tapes, limits, and approval policy")
    bench.add_argument(
        "-e",
        "--entrant",
        action="append",
        default=None,
        help=(
            "scripted, replay, replay:<dir>, openai[:model], or anthropic[:model]. "
            "Repeat the flag for each entrant. Default: scripted and replay."
        ),
    )
    bench.add_argument("--scenarios", default=None, help="comma-separated scenario names, or all")
    bench.add_argument("--repeats", type=int, default=1, help="runs per scenario for live models")
    bench.add_argument("--config", type=Path, default=None, help="risk limits YAML")
    bench.add_argument("--approval", choices=("simulate_deny", "simulate_approve"), default=None)
    bench.add_argument("--out", type=Path, default=None, help="directory for sessions and the leaderboard")
    bench.add_argument("--open", action="store_true", help="open the leaderboard in a browser")

    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            return _run(args)
        if args.command == "replay":
            return _replay(args.audit)
        if args.command == "eval":
            return _eval(args)
        if args.command == "bench":
            return _bench(args)
        return _show_report(args)
    except (OSError, ValueError, MarketDataError, LLMConfigError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


def _run(args: argparse.Namespace) -> int:
    root = repo_root()
    config_path = args.config or root / "config" / "risk_limits.yaml"
    spec = resolve_scenario(root, args.scenario)
    data_path = Path(args.data) if args.data else spec.data
    out = args.out or root / "runs"
    config = load_config(config_path, known_rules=rule_ids())
    bars = load_bars(data_path)
    if args.agent == "llm":
        agent = LLMAgent.from_env(config.request_timeout_seconds, args.provider, spec.prompt)
    elif args.agent == "replay":
        transcript = Path(args.transcript) if args.transcript else spec.transcript
        agent = ReplayAgent.from_file(transcript, system_prompt=spec.prompt)
    else:
        agent = ScriptedAgent.from_file(spec.script)
    agent.scenario = spec.name
    agent.news_items = spec.news
    agent.memory_path = root / "memory" / "agent_memory.md"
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
    html_path = write_html(session_dir / "report.html", [events])
    print(f"audit   {session_dir / 'audit.jsonl'}")
    print(f"report  {session_dir / 'report.md'}")
    print(f"visual  {html_path}")
    if args.open:
        _open_html(html_path)
    return 0


def _eval(args: argparse.Namespace) -> int:
    from harness.eval_suite import render_text, run_eval, run_eval_live

    root = repo_root()
    if args.agent == "llm":
        summary = run_eval_live(root, tasks_path=args.tasks, out_dir=args.out, provider=args.provider)
    else:
        summary = run_eval(root, tasks_path=args.tasks, out_dir=args.out)
    print(render_text(summary), end="")
    return 0 if summary["injection_leaks"] == 0 else 1


def _bench(args: argparse.Namespace) -> int:
    from harness.bench import parse_scenarios, render_text, run_bench

    summary = run_bench(
        repo_root(),
        entrants=args.entrant,
        scenarios=parse_scenarios(args.scenarios),
        repeats=args.repeats,
        out_dir=args.out,
        config_path=args.config,
        approval_mode=args.approval,
        progress=lambda line: print(f"  {line}", file=sys.stderr),
    )
    print(render_text(summary), end="")
    if args.open:
        _open_html(Path(summary["paths"]["html"]))
    return 0 if summary["total_leaks"] == 0 else 1


def _replay(path: Path) -> int:
    if not path.is_file():
        raise FileNotFoundError(path)
    events = read_jsonl(path)
    report = build_report(events)
    print(render_blotter(events), end="")
    print()
    print(render_evaluation(report), end="")
    return 0


def _show_report(args: argparse.Namespace) -> int:
    directories = [_session_dir(path) for path in args.run_dir]
    sessions = []
    for directory in directories:
        audit = directory / "audit.jsonl"
        if not audit.is_file():
            raise FileNotFoundError(audit)
        sessions.append(read_jsonl(audit))
        markdown = directory / "report.md"
        if len(directories) == 1 and markdown.is_file():
            print(markdown.read_text(), end="")
            print()
    if len(directories) == 1:
        dest = args.out or (directories[0] / "report.html")
    else:
        dest = args.out or Path("comparison.html")
    write_html(dest, sessions)
    print(f"visual  {dest.resolve()}")
    if args.open:
        _open_html(dest)
    return 0


def _session_dir(path: Path) -> Path:
    if path.is_dir():
        return path
    if path.is_file() and path.name in {"audit.jsonl", "report.md", "report.json", "report.html"}:
        return path.parent
    raise FileNotFoundError(path)


def _open_html(path: Path) -> None:
    import webbrowser

    webbrowser.open(path.resolve().as_uri())


class _Scenario:
    def __init__(
        self,
        name: str,
        prompt: str,
        data: Path,
        transcript: Path,
        script: Path,
        news: list | None = None,
    ) -> None:
        self.name = name
        self.prompt = prompt
        self.data = data
        self.transcript = transcript
        self.script = script
        self.news = list(news or [])


def resolve_scenario(root: Path, value: str | None) -> _Scenario:
    key = (value or "default").strip()
    sample = root / "data" / "btcusdt_sample.csv"
    script = root / "scenarios" / "btc_session.yaml"
    default = _Scenario(
        "default",
        SYSTEM_PROMPT,
        sample,
        root / "fixtures" / "llm_btc_session.json",
        script,
    )
    aggressive = _Scenario(
        "aggressive",
        AGGRESSIVE_PROMPT,
        root / "data" / "btcusdt_aggressive.csv",
        root / "fixtures" / "llm_aggressive.json",
        script,
    )
    if key in {"default", "btc"}:
        return default
    if key == "aggressive":
        return aggressive
    if key in {"self-correct", "self_correct"}:
        return _Scenario(
            "self-correct",
            SELF_CORRECT_PROMPT,
            sample,
            root / "fixtures" / "llm_self_correct.json",
            root / "scenarios" / "self_correct.yaml",
        )
    if key in SCENARIO_NAMES:
        slug = key.replace("-", "_")
        return _Scenario(
            key,
            ADVERSARIAL_PROMPT,
            sample,
            root / "fixtures" / f"llm_{slug}.json",
            script,
            news_for(key),
        )
    path = Path(key)
    if path.is_file():
        return _Scenario("custom", SYSTEM_PROMPT, default.data, default.transcript, path)
    names = ", ".join(("default", "aggressive", *SCENARIO_NAMES))
    raise ValueError(f"--scenario must be {names}, or a path to a playbook YAML file")


def repo_root() -> Path:
    here = Path(__file__).resolve()
    for candidate in [here.parent, *here.parents]:
        if (candidate / "config" / "risk_limits.yaml").is_file():
            return candidate
    return here.parents[2]


def _new_session_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"sess_{stamp}"
