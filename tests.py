#!/usr/bin/env python3
"""Runs the tests of every shared check.

checks.toml names every check, its files, and its tests. This compares that list
with the source and with the tests that ran. A name that is gone, new, renamed,
skipped or expected to fail is red, and so is a file or a folder that nobody has
named, a hidden one and a link. Every action comes with its full commit.
"""

import ast
import functools
import hashlib
import io
import json
import platform
import re
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ACTIONLINT = "1.7.12"
ARCHIVES = {
    ("Linux", "x86_64"): ("linux_amd64", "8aca8db96f1b94770f1b0d72b6dddcb1ebb8123cb3712530b08cc387b349a3d8"),
    ("Linux", "aarch64"): ("linux_arm64", "325e971b6ba9bfa504672e29be93c24981eeb1c07576d730e9f7c8805afff0c6"),
}
FILES = {".git", ".gitignore", "LICENSE", "README.md", "checks.toml", "test_tests.py", "tests.py"}  # .git is a file in a second working folder
TOP = {"name", "description", "inputs", "outputs", "runs"}
STEP = {"name", "id", "if", "uses", "with", "env", "run", "shell", "working-directory"}
PINNED = re.compile(r"[A-Za-z0-9][\w.-]*(/[\w-][\w.-]*)+@[0-9a-f]{40}", re.ASCII)
SCRIPT = re.compile(r'"\$GITHUB_ACTION_PATH/([a-z][a-z0-9_]*\.py)"')
RUNNER = r"""
import json, sys, unittest

class Report(unittest.TestResult):
    def __init__(self):
        super().__init__()
        self.ran = []

    def startTest(self, test):
        super().startTest(test)
        self.ran.append(test.id())

result = Report()
unittest.TestLoader().discover(".", pattern="test_*.py").run(result)
kinds = ("failures", "errors", "skipped", "expectedFailures", "unexpectedSuccesses")
with open(sys.argv[1], "w") as out:
    json.dump({"ran": result.ran} | {kind: len(getattr(result, kind)) for kind in kinds}, out)
"""


class Bad(Exception):
    """A form that is not allowed."""


def listed_checks():
    path = ROOT / "checks.toml"
    if path.is_symlink() or not path.is_file():
        raise Bad("checks.toml is missing or a link")
    checks = tomllib.loads(path.read_text()).get("checks")
    if not isinstance(checks, dict):
        raise Bad("checks.toml has no checks table")
    listed = {}
    for name, body in checks.items():
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", name):
            raise Bad(f"{name} is not the name of a folder")
        if not isinstance(body, dict) or set(body) != {"files", "tests"}:
            raise Bad(f"{name} must name its files and its tests")
        files, tests = body["files"], body["tests"]
        if not isinstance(files, list) or not isinstance(tests, list) or not all(isinstance(one, str) for one in [*files, *tests]):
            raise Bad(f"{name} must name its files and its tests")
        if len(files) != len(set(files)) or len(tests) != len(set(tests)):
            raise Bad(f"{name} names something twice")
        listed[name] = {"files": files, "tests": tests}
    return listed


def layout_problems(listed):
    """Whatever lies around without a name: Python would take a json.py next to this file in place of its own."""
    found = [f"{name} is gone" for name in listed if not (ROOT / name).is_dir()]
    for path in sorted(ROOT.iterdir()):
        if path.is_symlink():
            found.append(f"{path.name} is a link")
        elif path.name not in ({*listed, ".github", ".git", "__pycache__"} if path.is_dir() else FILES):
            found.append(f"{path.name} is something that nobody has named")
    for path in sorted((ROOT / ".github").rglob("*")):
        name = str(path.relative_to(ROOT))
        if path.is_symlink():
            found.append(f"{name} is a link")
        elif not re.fullmatch(r"\.github/(workflows|actionlint\.yaml|workflows/[a-z][a-z0-9-]*\.yml)", name):
            found.append(f"{name} is something that nobody has named")
    return found


def folder_files(folder):
    names = []
    for path in sorted(folder.iterdir()):
        if path.is_symlink():
            raise Bad(f"{path.name} is a link")
        if path.name == "__pycache__":
            continue
        if path.name.startswith("."):
            raise Bad(f"{path.name} is hidden")
        if path.is_dir():
            raise Bad(f"{path.name} is a folder that nobody has named")
        names.append(path.name)
    return names


def source_tests(folder):
    names = []
    for path in sorted(folder.glob("test_*.py")):
        tree = ast.parse(path.read_text(), filename=path.name)
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                for item in node.body:
                    if isinstance(item, ast.FunctionDef) and item.name.startswith("test"):
                        names.append(f"{path.stem}.{node.name}.{item.name}")
    if len(names) != len(set(names)):
        raise Bad("two tests have the same name, and only the last one runs")
    return names


def ran_tests(folder):
    with tempfile.NamedTemporaryFile("w+", suffix=".json", delete=False) as handle:
        path = Path(handle.name)
    try:
        done = subprocess.run([sys.executable, "-B", "-c", RUNNER, str(path)], cwd=folder, capture_output=True, text=True, check=False)
        if done.returncode:
            raise Bad("its tests do not pass")
        try:
            return json.loads(path.read_text())
        except json.JSONDecodeError as error:
            raise Bad("its tests do not pass") from error
    finally:
        path.unlink(missing_ok=True)


def same_names(kind, listed, found):
    listed, found = set(listed), set(found)
    problems = []
    if gone := sorted(listed - found):
        problems.append(f"{kind} gone: {gone}")
    if new := sorted(found - listed):
        problems.append(f"{kind} new: {new}")
    return problems


def parse_strict(text):
    lines = text.splitlines()
    if any("\t" in line for line in lines):
        raise Bad("a form that is not allowed")
    value, index = parse_block(lines, 0, 0)
    while index < len(lines) and empty(lines[index]):
        index += 1
    if index != len(lines) or not isinstance(value, dict):
        raise Bad("a form that is not allowed")
    return value


def empty(line):
    stripped = line.strip()
    return not stripped or stripped.startswith("#")


def indent_of(line):
    return len(line) - len(line.lstrip(" "))


def strip_comment(text):
    cut = text.find(" #")
    return text if cut < 0 else text[:cut].rstrip()


def parse_block(lines, index, indent):
    start = index
    while index < len(lines) and empty(lines[index]):
        index += 1
    if index == len(lines) or indent_of(lines[index]) < indent:
        return {}, index
    if indent_of(lines[index]) > indent:
        raise Bad("a form that is not allowed")
    value, index = parse_list(lines, index, indent) if lines[index].lstrip(" ").startswith("- ") else parse_map(lines, index, indent)
    if index <= start:
        raise Bad("a form that is not allowed")
    return value, index


def parse_map(lines, index, indent):
    mapping = {}
    while index < len(lines):
        if empty(lines[index]):
            index += 1
            continue
        here = indent_of(lines[index])
        if here < indent:
            break
        if here > indent or lines[index].lstrip(" ").startswith("-"):
            raise Bad("a form that is not allowed")
        start = index
        key, value, index = parse_pair(strip_comment(lines[index].lstrip(" ")), lines, index, indent)
        if index <= start or key in mapping:
            raise Bad("a form that is not allowed")
        mapping[key] = value
    return mapping, index


def parse_list(lines, index, indent):
    items = []
    while index < len(lines):
        if empty(lines[index]):
            index += 1
            continue
        here = indent_of(lines[index])
        if here < indent:
            break
        body = strip_comment(lines[index].lstrip(" "))
        if here > indent or not body.startswith("- ") or body.startswith("-  "):
            raise Bad("a form that is not allowed")
        rest = body[2:]
        start = index
        index += 1
        if ":" in rest:
            key, value, index = parse_pair(rest, lines, index - 1, indent + 2)
            item = {key: value}
            nested, index = parse_map(lines, index, indent + 2)
            if set(item) & set(nested):
                raise Bad("a form that is not allowed")
            item.update(nested)
            items.append(item)
        else:
            items.append(parse_scalar(rest))
        if index <= start:
            raise Bad("a form that is not allowed")
    return items, index


def parse_pair(body, lines, index, indent):
    if body.startswith(("'", '"')):
        raise Bad("a name in quotes")
    if body.endswith(":") and ": " not in body:
        key, raw = body[:-1], None
    elif ": " in body:
        key, raw = body.split(": ", 1)
    else:
        raise Bad("a form that is not allowed")
    if not key or not key.replace("-", "").replace("_", "").isalnum() or key[0].isdigit():
        raise Bad("a name in quotes" if any(c in key for c in "\"'") else "a form that is not allowed")
    index += 1
    if raw is None:
        value, index = parse_block(lines, index, indent + 2)
        return key, value, index
    if raw == "|":
        value, index = parse_literal(lines, index, indent)
        return key, value, index
    return key, parse_scalar(raw), index


def parse_scalar(raw):
    if not raw:
        raise Bad("a form that is not allowed")
    if raw[0] in "\"'":
        raise Bad("a name in quotes")
    if raw[0] in "[{":
        raise Bad("a list on one line")
    if raw[0] in "|>&*!":
        raise Bad("a value that is put together")
    return raw


def parse_literal(lines, index, indent):
    collected = []
    block = None
    start = index
    while index < len(lines):
        line = lines[index]
        if not line.strip():
            collected.append("")
            index += 1
            continue
        here = indent_of(line)
        if here <= indent:
            break
        if block is None:
            block = here
        if here < block:
            break
        collected.append(line[block:])
        index += 1
    if index < len(lines) and index == start and lines[index].strip():
        raise Bad("a form that is not allowed")
    return "\n".join(collected), index


def check_uses(node):
    if isinstance(node, dict) and "uses" in node and not (isinstance(node["uses"], str) and PINNED.fullmatch(node["uses"])):
        raise Bad(f"an action without a full commit: {node['uses']}")
    for child in node.values() if isinstance(node, dict) else node if isinstance(node, list) else ():
        check_uses(child)


def check_action(action, files):
    """An action is a row of steps that runs a script of its own folder, and nothing stands in it that is not in TOP and STEP."""
    runs = action.get("runs")
    if set(action) - TOP or not isinstance(runs, dict) or set(runs) != {"using", "steps"} or runs["using"] != "composite" or not isinstance(runs["steps"], list):
        raise Bad("it is not an action with steps, or a name stands in it that is not allowed")
    if any(not isinstance(step, dict) or set(step) - STEP for step in runs["steps"]):
        raise Bad("a step with a name that is not allowed")
    check_uses(action)
    called = {name for step in runs["steps"] for name in SCRIPT.findall(str(step.get("run", "")))}
    if not called or not called <= {name for name in files if not name.startswith("test_")}:
        raise Bad("it does not run a script of its own folder")


@functools.cache
def actionlint():
    """The program, fresh from its release. A copy that lies around somewhere could be another one."""
    kind, digest = ARCHIVES.get((platform.system(), platform.machine()), ("", ""))
    if not kind:
        raise Bad("it has no checksum here for this machine")
    with urllib.request.urlopen(f"https://github.com/rhysd/actionlint/releases/download/v{ACTIONLINT}/actionlint_{ACTIONLINT}_{kind}.tar.gz", timeout=60) as response:
        archive = response.read()
    if hashlib.sha256(archive).hexdigest() != digest:
        raise Bad("it does not have its checksum")
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as files:
        return files.extractfile("actionlint").read()


def workflow_problems():
    """Our own workflows stand in the same few forms as an action, so one reader is enough. actionlint knows whether GitHub understands them."""
    files = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
    if not files:
        return ["no workflow runs this"]
    found = []
    for path in files:
        try:
            check_uses(parse_strict(path.read_text()))
        except Bad as error:
            found.append(f"{path.name}: {error}")
    with tempfile.TemporaryDirectory() as place:
        program = Path(place, "actionlint")
        try:
            program.write_bytes(actionlint())
        except (Bad, OSError) as error:
            return [*found, f"actionlint: {error}"]
        program.chmod(0o700)
        options = ["-config-file", ROOT / ".github" / "actionlint.yaml", "-shellcheck=", "-pyflakes="]
        done = subprocess.run([program, *options, *files], cwd=ROOT, capture_output=True, text=True, check=False)
    if done.returncode:
        print(done.stdout + done.stderr, file=sys.stderr)
        found.append("a workflow is not right")
    return found


def problems(name, spec):
    folder = ROOT / name
    if folder.is_symlink() or not folder.is_dir():
        return ["a check that was deleted"]
    try:
        files = folder_files(folder)
    except Bad as error:
        return [str(error)]
    found = same_names("a file", spec["files"], files)
    action = folder / "action.yml"
    if "action.yml" not in files or not action.is_file():
        found.append("it has no action.yml")
    else:
        try:
            check_action(parse_strict(action.read_text()), files)
        except Bad as error:
            found.append(str(error))
    try:
        source = source_tests(folder)
    except (Bad, SyntaxError, OSError) as error:
        return [*found, f"its tests cannot be read: {error}"]
    found.extend(same_names("a test", spec["tests"], source))
    if not spec["tests"]:
        found.append("it has no tests")
        return found
    try:
        result = ran_tests(folder)
    except Bad as error:
        return [*found, str(error)]
    found.extend(same_names("a test that ran", spec["tests"], result["ran"]))
    if result["skipped"]:
        found.append("a test was left out")
    if result["expectedFailures"] or result["unexpectedSuccesses"]:
        found.append("a test is expected to fail")
    if result["failures"] or result["errors"]:
        found.append("its tests do not pass")
    return found


def main():
    try:
        listed = listed_checks()
    except (Bad, tomllib.TOMLDecodeError) as error:
        print(str(error), file=sys.stderr)
        return True
    other = [*layout_problems(listed), *workflow_problems()]
    wrong = {name: found for name, spec in listed.items() if (found := problems(name, spec))}
    for item in other:
        print(item, file=sys.stderr)
    for name, found in wrong.items():
        print(f"{name}: {'; '.join(found)}", file=sys.stderr)
    print(f"{len(listed)} checks, {len(wrong) + len(other)} with a problem")
    return bool(wrong or other)


if __name__ == "__main__":
    sys.exit(main())
