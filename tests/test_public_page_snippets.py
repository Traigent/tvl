"""Every TVL module, bundle, constraint and command line printed on a public page runs.

The public pages are the Markdown and MDX under README.md, docs/, tvl_book/website_content/,
website/client/src/book/ and book/support-bot/, plus the editor README. This test extracts from them

* every command line that starts with a ``tvl-`` tool and checks that the tool exists and
  accepts every ``--flag`` the line uses, and that a ``tvl-ci-gate`` line passes ``--config``;
* every YAML fence that is a whole module (it has ``tvl`` and ``tvars``) and checks that
  ``tvl-validate`` accepts it, except the fences listed in ``DELIBERATELY_INVALID`` with the
  code that ``tvl-validate`` must give them;
* every YAML fence that is a whole measurement bundle (no ``...`` placeholder) and checks it
  against the measurement schema;
* every constraint string (``expr``, ``when``, ``then``) in a YAML fence and checks that the
  structural parser reads it.

Runtime-block snippets in the Requirements guide and chapter 6 are covered in more depth by
tests/test_runtime_doc_snippets.py; the book's example files by tests/test_book_examples.py.
"""

from __future__ import annotations

import io
import json
import re
import shlex
import sys
from contextlib import redirect_stderr, redirect_stdout
from functools import lru_cache
from importlib import import_module
from pathlib import Path

import pytest
import yaml

from tvl.schema import measurement_validator
from tvl.structural_parser import parse_expression
from tvl_tools.tvl_validate.cli import main as validate_main

ROOT = Path(__file__).resolve().parents[1]
SCOPE = [
    "README.md",
    "docs",
    "tvl_book/website_content",
    "website/client/src/book",
    "book/support-bot",
    "vscode-tvl/README.md",
    "editor_shared",
]
FENCE = re.compile(r"^([ \t]*)```(\w*)[^\n]*\n(.*?)^\1```[ \t]*$", re.M | re.S)

# (file, module name) -> the code tvl-validate must report. The page says the module fails.
DELIBERATELY_INVALID = {
    ("docs/reference/language.md", "examples.realizations.release_requirements"): "realization_too_few_examples",
}


def _pages():
    for entry in SCOPE:
        base = ROOT / entry
        files = [base] if base.is_file() else sorted(base.rglob("*"))
        for path in files:
            if path.suffix in {".md", ".mdx"} and "node_modules" not in path.parts:
                yield path


def _fences():
    out = []
    for path in _pages():
        text = path.read_text(encoding="utf-8")
        for match in FENCE.finditer(text):
            line = text[: match.start()].count("\n") + 1
            out.append((path.relative_to(ROOT).as_posix(), line, match.group(2), match.group(3)))
    return out


FENCES = _fences()


def _scripts():
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    section = pyproject.split("[project.scripts]", 1)[1].split("\n[", 1)[0]
    return dict(re.findall(r'^(tvl-[a-z-]+) = "([^"]+):main"', section, re.M))


SCRIPTS = _scripts()


@lru_cache(maxsize=None)
def _help_text(tool):
    main = getattr(import_module(SCRIPTS[tool]), "main")
    out = io.StringIO()
    old = sys.argv
    sys.argv = [tool, "--help"]
    try:
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            try:
                main()
            except SystemExit:
                pass  # --help exits after printing; the captured output is what is asserted
    finally:
        sys.argv = old
    return out.getvalue()


def _commands():
    found = []
    for path, line, lang, body in FENCES:
        if lang not in {"bash", "sh", "console", ""}:
            continue
        for raw in body.replace("\\\n", " ").splitlines():
            text = re.sub(r"\s+#.*$", "", raw.strip())
            text = text[2:] if text.startswith("$ ") else text
            if re.match(r"tvl-[a-z-]+(\s|$)", text):
                found.append((path, line, text))
    return found


COMMANDS = _commands()


@pytest.mark.parametrize("path,line,command", COMMANDS, ids=[f"{p}:{n}:{c.split()[0]}" for p, n, c in COMMANDS])
def test_documented_command_line_uses_real_flags(path, line, command):
    tool = command.split()[0]
    assert tool in SCRIPTS, f"{path}:{line} names a tool the package does not install: {tool}"
    helptext = _help_text(tool)
    tokens = command.split("#")[0].split()
    for token in tokens[1:]:
        if token.startswith("--"):
            flag = token.split("=")[0]
            assert re.search(rf"(?<![\w-]){re.escape(flag)}(?![\w-])", helptext), f"{path}:{line}: {tool} has no {flag}"
    if tool == "tvl-ci-gate":
        assert "--config" in tokens, f"{path}:{line}: tvl-ci-gate requires --config"
        assert "--policy" not in tokens


def _yaml_docs(kind):
    out = []
    for path, line, lang, body in FENCES:
        if lang not in {"yaml", "yml"}:
            continue
        try:
            doc = yaml.safe_load(body)
        except yaml.YAMLError:
            continue
        if not isinstance(doc, dict):
            continue
        if kind == "module" and "tvl" in doc and "tvars" in doc:
            out.append((path, line, body, doc))
        if kind == "bundle" and "objective_values" in doc and "bundle_id" in doc and "..." not in body:
            out.append((path, line, body, doc))
    return out


MODULES = _yaml_docs("module")
BUNDLES = _yaml_docs("bundle")


@pytest.mark.parametrize("path,line,body,doc", MODULES, ids=[f"{p}:{n}" for p, n, _, _ in MODULES])
def test_documented_module_validates(path, line, body, doc, tmp_path, monkeypatch):
    module = doc["tvl"]["module"] if isinstance(doc["tvl"], dict) else None
    snippet = tmp_path / "snippet.tvl.yml"
    snippet.write_text(body, encoding="utf-8")
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr(sys, "argv", ["tvl-validate", str(snippet), "--format", "json"])
    code = 0
    with redirect_stdout(out), redirect_stderr(err):
        try:
            validate_main()
        except SystemExit as exc:
            code = exc.code or 0
    report = json.loads(out.getvalue())
    expected = DELIBERATELY_INVALID.get((path, module))
    if expected is None:
        assert code == 0 and report["ok"], report
    else:
        assert code == 2 and expected in {issue["code"] for issue in report["issues"]}, report


@pytest.mark.parametrize("path,line,body,doc", BUNDLES, ids=[f"{p}:{n}" for p, n, _, _ in BUNDLES])
def test_documented_bundle_matches_measurement_schema(path, line, body, doc):
    assert list(measurement_validator().iter_errors(doc)) == []


def _constraint_strings():
    found = []

    def walk(node, where):
        if isinstance(node, dict):
            for key, value in node.items():
                if key in {"expr", "when", "then"} and isinstance(value, str):
                    found.append((*where, value))
                else:
                    walk(value, where)
        elif isinstance(node, list):
            for value in node:
                walk(value, where)

    for path, line, lang, body in FENCES:
        if lang in {"yaml", "yml"}:
            try:
                doc = yaml.safe_load(body)
            except yaml.YAMLError:
                continue
            walk(doc, (path, line))
    return found


CONSTRAINTS = _constraint_strings()


@pytest.mark.parametrize("path,line,text", CONSTRAINTS, ids=[f"{p}:{n}:{t[:30]}" for p, n, t in CONSTRAINTS])
def test_documented_constraint_parses(path, line, text):
    parse_expression(text)


@pytest.mark.parametrize("bad", ['model == "a"', "flag = True", 'model in ["a", "b"]'])
def test_parser_refuses_the_forms_the_pages_say_are_refused(bad):
    with pytest.raises(Exception):
        parse_expression(bad)


def test_the_extractor_found_what_the_pages_hold():
    assert len(COMMANDS) >= 50 and len(MODULES) >= 15 and len(CONSTRAINTS) >= 80
    assert shlex.split("tvl-ci-gate m i c --config x")[0] in SCRIPTS
