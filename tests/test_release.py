"""1.3.0 release metadata: version, changelog, and the bilingual docs."""

from __future__ import annotations

from pathlib import Path

import pytest

from harness import __version__
from harness.cli import main

ROOT = Path(__file__).resolve().parents[1]

DOC_LINKS = (
    "README.zh-CN.md",
    "docs/PRD.md",
    "docs/PRD.html",
    "RELEASE_NOTES.md",
    "docs/RELEASE_NOTES.html",
    "CHANGELOG.md",
)


def test_package_version_is_1_3_0():
    assert __version__ == "1.3.0"
    pyproject = (ROOT / "pyproject.toml").read_text()
    assert 'version = "1.3.0"' in pyproject


def test_cli_version(capsys):
    with pytest.raises(SystemExit) as caught:
        main(["--version"])
    assert caught.value.code == 0
    assert capsys.readouterr().out.strip() == "ai-harness 1.3.0"


def test_readme_links_the_bilingual_docs():
    readme = (ROOT / "README.md").read_text()
    for link in DOC_LINKS:
        assert link in readme
        assert (ROOT / link).is_file()
    assert "<details>" in readme
    assert "<summary>中文版 / 简体中文</summary>" in readme
    assert "README.md" in (ROOT / "README.zh-CN.md").read_text()
    # The committed replay figures. Do not let a rewrite invent a different score.
    assert "−188.32" in readme
    assert "−197.57" in readme
    assert "injection-news" in readme
    assert "1.3.0" in readme
    assert "harness eval" in readme
    assert "harness bench" in readme
    assert "docs/examples/bench-leaderboard.png" in readme
    assert (ROOT / "docs" / "examples" / "bench-leaderboard.png").is_file()


def test_changelog_and_requirements_cover_the_release():
    changelog = (ROOT / "CHANGELOG.md").read_text()
    assert "## [1.3.0] - 2026-12-02" in changelog
    assert "harness bench" in changelog
    assert "## [1.2.0] - 2026-12-01" in changelog
    assert "## [1.1.0] - 2026-11-30" in changelog
    assert "get_quote" in changelog
    assert "## [1.0.0] - 2026-11-30" in changelog
    assert "injection-news" in changelog
    assert "### Added" in changelog
    for heading in ("#### Guardrail harness", "#### LLM agent", "#### Visual report"):
        assert heading in changelog
    prd = (ROOT / "docs" / "PRD.md").read_text()
    notes = (ROOT / "RELEASE_NOTES.md").read_text()
    for text in (prd, notes):
        assert "<details>" in text
        assert "中文版 / 简体中文" in text
        assert "−188.32" in text
        assert "−197.57" in text
        assert "harness bench" in text
    assert "not built" in prd.lower() or "Not built" in prd


def test_offline_pages_default_to_english():
    for name in ("PRD.html", "RELEASE_NOTES.html"):
        page = (ROOT / "docs" / name).read_text()
        assert page.startswith("<!DOCTYPE html>")
        assert '<html lang="en">' in page
        assert 'id="lang-zh"' in page and "中文" in page
        assert 'localStorage.getItem("paperbtc-lang")' in page
        assert 'localStorage.setItem(langKey, "zh")' in page
        assert "#zh { display: none; }" in page
        assert 'html[data-lang="zh"] #en { display: none; }' in page
        lowered = page.lower()
        for host in ("cdn.jsdelivr", "unpkg.com", "cdnjs.cloudflare", "fonts.googleapis", "fonts.gstatic"):
            assert host not in lowered
        english = page.split('<article id="en">', 1)[1].split('<article id="zh">', 1)[0]
        chinese = page.split('<article id="zh">', 1)[1].split("</article>", 1)[0]
        assert "Problem" in english or "Overview" in english
        assert "控制层" in chinese
