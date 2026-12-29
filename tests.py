#!/usr/bin/env python3
"""Runs the tests of every shared check.

checks.toml names every check, its files, and its tests. This compares that list
with the source and with the tests that ran. A name that is gone, new, renamed,
skipped or expected to fail is red, and so is a folder that nobody has named, a
hidden one and a link.
"""

import ast
import hashlib
import io
import json
import platform
import stat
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
RUNNER = r"""
import json, sys, unittest

class Report(unittest.TestResult):
    def __init__(self):
        super().__init__()
        self.ran = []
    def startTest(self, test):
        super().startTest(test)
        self.ran.append(test.id())

suite = unittest.TestLoader().discover(".", pattern="test_*.py")
result = Report()
suite.run(result)
with open(sys.argv[1], "w") as out:
    json.dump({
        "ran": result.ran,
        "failures": [test.id() for test, _ in result.failures],
        "errors": [test.id() for test, _ in result.errors],
        "skipped": [test.id() for test, _ in result.skipped],
        "expectedFailures": [test.id() for test, _ in result.expectedFailures],
        "unexpectedSuccesses": [test.id() for test in result.unexpectedSuccesses],
    }, out)
"""


class Bad(Exception):
    """A form that is not allowed."""


def plain_name(name):
    return bool(name) and name not in {".", ".."} and "/" not in name and "\\" not in name and not name.startswith(".") and all(char.isalnum() or char in "._-" for char in name)


def listed_checks():
    path = ROOT / "checks.toml"
    if path.is_symlink() or not path.is_file():
        raise Bad("checks.toml is missing or a link")
    checks = tomllib.loads(path.read_text()).get("checks")
    if not isinstance(checks, dict):
        raise Bad("checks.toml has no checks table")
    listed = {}
    for name, body in checks.items():
        if not plain_name(name):
            raise Bad(f"{name} is not one plain folder name")
        if not isinstance(body, dict) or set(body) != {"files", "tests"}:
            raise Bad(f"{name} must name its files and its tests")
        files, tests = body["files"], body["tests"]
        if not isinstance(files, list) or not isinstance(tests, list) or not all(isinstance(one, str) for one in [*files, *tests]):
            raise Bad(f"{name} must name its files and its tests")
        listed[name] = {"files": files, "tests": tests}
    return listed


def layout_problems(listed):
    found = []
    for path in sorted(ROOT.iterdir()):
        if path.is_symlink():
            found.append(f"{path.name} is a link")
        elif path.name == "__pycache__" and path.is_dir():
            found.extend(tree_problems(path))
        elif path.is_dir() and path.name.startswith("."):
            if path.name == ".github":
                found.extend(tree_problems(path))
            elif path.name != ".git":
                found.append(f"{path.name} is hidden")
        elif path.is_dir() and path.name not in listed:
            found.append(f"{path.name} is a folder that nobody has named")
    for name in listed:
        folder = ROOT / name
        if folder.is_symlink() or not folder.is_dir():
            found.append(f"{name} is gone")
    return found


def tree_problems(folder):
    found = []
    for path in sorted(folder.rglob("*")):
        if path.is_symlink():
            found.append(f"{path.relative_to(ROOT)} is a link")
        elif path.name.startswith("."):
            found.append(f"{path.relative_to(ROOT)} is hidden")
    return found


def folder_files(folder):
    names = []
    for path in sorted(folder.iterdir()):
        if path.is_symlink():
            raise Bad(f"{path.name} is a link")
        if path.name == "__pycache__" and path.is_dir():
            hidden = tree_problems(path)
            if hidden:
                raise Bad(hidden[0])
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


def parse_action(text):
    lines = text.splitlines()
    value, index = parse_block(lines, 0, 0)
    while index < len(lines) and empty(lines[index]):
        index += 1
    if index != len(lines) or not isinstance(value, dict):
        raise Bad("action.yml has a form that is not allowed")
    return value


def empty(line):
    stripped = line.strip()
    return not stripped or stripped.startswith("#")


def indent_of(line):
    lead = line[: len(line) - len(line.lstrip(" \t"))]
    if "\t" in lead:
        raise Bad("action.yml has a form that is not allowed")
    return len(lead)


def strip_comment(text):
    cut = text.find(" #")
    return text if cut < 0 else text[:cut].rstrip()


def parse_block(lines, index, indent):
    while index < len(lines) and empty(lines[index]):
        index += 1
    if index == len(lines) or indent_of(lines[index]) < indent:
        return {}, index
    if indent_of(lines[index]) > indent:
        raise Bad("action.yml has a form that is not allowed")
    if lines[index].lstrip(" ").startswith("- "):
        return parse_list(lines, index, indent)
    return parse_map(lines, index, indent)


def parse_map(lines, index, indent):
    mapping = {}
    while index < len(lines):
        if empty(lines[index]):
            index += 1
            continue
        here = indent_of(lines[index])
        if here < indent:
            break
        if here > indent or lines[index].lstrip(" ").startswith("- "):
            raise Bad("action.yml has a form that is not allowed")
        key, value, index = parse_pair(strip_comment(lines[index].lstrip(" ")), lines, index, indent)
        if key in mapping:
            raise Bad("action.yml has a form that is not allowed")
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
            raise Bad("action.yml has a form that is not allowed")
        rest = body[2:]
        if rest.startswith((" ", "\t")):
            raise Bad("action.yml has a form that is not allowed")
        index += 1
        if ":" in rest:
            key, value, index = parse_pair(rest, lines, index - 1, indent + 2)
            item = {key: value}
            nested, index = parse_map(lines, index, indent + 2)
            if set(item) & set(nested):
                raise Bad("action.yml has a form that is not allowed")
            item.update(nested)
            items.append(item)
        else:
            items.append(parse_scalar(rest))
    return items, index


def parse_pair(body, lines, index, indent):
    if body.startswith(("'", '"')):
        raise Bad("a name in quotes")
    if body.endswith(":") and ": " not in body:
        key, raw = body[:-1], None
    elif ": " in body:
        key, raw = body.split(": ", 1)
    else:
        raise Bad("action.yml has a form that is not allowed")
    if not key or any(char in key for char in "\"'[]{}|>&*!,"):
        raise Bad("a name in quotes" if any(char in key for char in "\"'") else "action.yml has a form that is not allowed")
    if not key.replace("-", "").replace("_", "").isalnum() or key[0].isdigit() or " " in key:
        raise Bad("action.yml has a form that is not allowed")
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
        raise Bad("action.yml has a form that is not allowed")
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
    return "\n".join(collected), index


def canonical_part(part):
    return bool(part) and part not in {".", ".."} and all(char.isalnum() or char in "._-" for char in part)


def check_one_uses(value):
    if not isinstance(value, str):
        raise Bad("an action without a full commit")
    if value.startswith("./") or value.startswith("../") or value in {".", ".."}:
        raise Bad("./ is refused")
    name, sep, commit = value.partition("@")
    parts = name.split("/")
    if not sep or len(parts) < 2 or not all(canonical_part(part) for part in parts) or len(commit) != 40 or any(char not in "0123456789abcdef" for char in commit):
        raise Bad("an action without a full commit")


def check_uses(node):
    if isinstance(node, dict):
        if "uses" in node:
            check_one_uses(node["uses"])
        for child in node.values():
            check_uses(child)
    elif isinstance(node, list):
        for child in node:
            check_uses(child)


def real_action(data):
    runs = data.get("runs")
    if not isinstance(runs, dict) or not isinstance(runs.get("using"), str) or not runs["using"]:
        raise Bad("it is not a real action")


def load_yaml(text):
    parser = Yaml(text)
    value = parser.parse_block(0)
    parser.skip()
    if parser.i != len(parser.lines):
        raise Bad("a workflow is not right")
    return value


class Yaml:
    def __init__(self, text):
        self.lines = text.splitlines()
        self.i = 0

    def skip(self):
        while self.i < len(self.lines) and empty(self.lines[self.i]):
            self.i += 1

    def parse_block(self, indent):
        self.skip()
        if self.i == len(self.lines) or indent_of(self.lines[self.i]) < indent:
            return {}
        if indent_of(self.lines[self.i]) > indent:
            raise Bad("a workflow is not right")
        if self.lines[self.i].lstrip(" ").startswith("-"):
            return self.parse_list(indent)
        return self.parse_map(indent)

    def parse_map(self, indent):
        mapping = {}
        while self.i < len(self.lines):
            if empty(self.lines[self.i]):
                self.i += 1
                continue
            here = indent_of(self.lines[self.i])
            if here < indent:
                break
            if here > indent or self.lines[self.i].lstrip(" ").startswith("-"):
                raise Bad("a workflow is not right")
            key, raw = split_pair(strip_comment_yaml(self.lines[self.i].lstrip(" ")))
            if key in mapping:
                raise Bad("a workflow is not right")
            self.i += 1
            mapping[key] = self.parse_value(raw, indent)
        return mapping

    def parse_list(self, indent):
        items = []
        while self.i < len(self.lines):
            if empty(self.lines[self.i]):
                self.i += 1
                continue
            here = indent_of(self.lines[self.i])
            if here < indent:
                break
            body = strip_comment_yaml(self.lines[self.i].lstrip(" "))
            if here > indent or not body.startswith("-"):
                raise Bad("a workflow is not right")
            rest = body[1:].lstrip(" ")
            self.i += 1
            if rest == "":
                items.append(self.parse_block(indent + 2))
            elif looks_like_pair(rest):
                key, raw = split_pair(rest)
                item = {key: self.parse_value(raw, indent + 2)}
                nested = self.parse_map(indent + 2) if self.continues_map(indent + 2) else {}
                if set(item) & set(nested):
                    raise Bad("a workflow is not right")
                item.update(nested)
                items.append(item)
            else:
                items.append(self.parse_flow_or_scalar(rest))
        return items

    def continues_map(self, indent):
        at = self.i
        self.skip()
        yes = self.i < len(self.lines) and indent_of(self.lines[self.i]) == indent and not self.lines[self.i].lstrip(" ").startswith("-")
        self.i = at
        return yes

    def parse_value(self, raw, indent):
        if raw is None or raw == "":
            return self.parse_block(indent + 2)
        if raw in {"|", ">", "|-", ">-", "|+", ">+"}:
            return self.parse_literal(indent)
        return self.parse_flow_or_scalar(raw)

    def parse_literal(self, indent):
        collected = []
        while self.i < len(self.lines):
            line = self.lines[self.i]
            if line.strip() and indent_of(line) <= indent:
                break
            collected.append(line)
            self.i += 1
        return "\n".join(collected)

    def parse_flow_or_scalar(self, raw):
        raw = raw.strip()
        if raw[:1] in "[{":
            value, rest = parse_flow(raw)
            if rest.strip():
                raise Bad("a workflow is not right")
            return value
        if raw[:1] in "\"'":
            value, rest = parse_quoted(raw)
            if rest.strip():
                raise Bad("a workflow is not right")
            return value
        return raw


def strip_comment_yaml(text):
    if text[:1] in "\"'":
        return text
    cut = text.find(" #")
    return text if cut < 0 else text[:cut].rstrip()


def looks_like_pair(text):
    if text[:1] in "[{":
        return False
    if text[:1] in "\"'":
        try:
            _, rest = parse_quoted(text)
        except Bad:
            return False
        rest = rest.lstrip(" ")
        return rest.startswith(":")
    return ": " in text or text.endswith(":")


def split_pair(text):
    if text[:1] in "\"'":
        key, rest = parse_quoted(text)
        rest = rest.lstrip(" ")
        if not rest.startswith(":"):
            raise Bad("a workflow is not right")
        raw = rest[1:].strip()
        return key, None if raw == "" else raw
    if text.endswith(":") and ": " not in text:
        return unquote_key(text[:-1]), None
    if ": " not in text:
        raise Bad("a workflow is not right")
    key, raw = text.split(": ", 1)
    return unquote_key(key), raw


def unquote_key(key):
    key = key.strip()
    if key[:1] in "\"'":
        value, rest = parse_quoted(key)
        if rest.strip():
            raise Bad("a workflow is not right")
        return value
    if not key:
        raise Bad("a workflow is not right")
    return key


def parse_quoted(text):
    quote = text[0]
    out = []
    i = 1
    while i < len(text):
        char = text[i]
        if char == quote:
            return "".join(out), text[i + 1 :]
        if char == "\\" and quote == '"' and i + 1 < len(text):
            out.append(text[i + 1])
            i += 2
            continue
        out.append(char)
        i += 1
    raise Bad("a workflow is not right")


def parse_flow(text):
    text = text.strip()
    if text[0] == "[":
        return parse_flow_seq(text)
    if text[0] == "{":
        return parse_flow_map(text)
    raise Bad("a workflow is not right")


def parse_flow_seq(text):
    items = []
    i = 1
    while i < len(text):
        while i < len(text) and text[i] in " \t,":
            i += 1
        if i < len(text) and text[i] == "]":
            return items, text[i + 1 :]
        value, used = parse_flow_value(text[i:])
        items.append(value)
        i += used
    raise Bad("a workflow is not right")


def parse_flow_map(text):
    mapping = {}
    i = 1
    while i < len(text):
        while i < len(text) and text[i] in " \t,":
            i += 1
        if i < len(text) and text[i] == "}":
            return mapping, text[i + 1 :]
        key, used = parse_flow_value(text[i:])
        i += used
        while i < len(text) and text[i] in " \t":
            i += 1
        if i >= len(text) or text[i] != ":":
            raise Bad("a workflow is not right")
        i += 1
        while i < len(text) and text[i] in " \t":
            i += 1
        value, used = parse_flow_value(text[i:])
        mapping[key] = value
        i += used
    raise Bad("a workflow is not right")


def parse_flow_value(text):
    text_stripped = text.lstrip(" ")
    skipped = len(text) - len(text_stripped)
    if not text_stripped:
        raise Bad("a workflow is not right")
    if text_stripped[0] in "\"'":
        value, rest = parse_quoted(text_stripped)
        return value, skipped + len(text_stripped) - len(rest)
    if text_stripped[0] in "[{":
        value, rest = parse_flow(text_stripped)
        return value, skipped + len(text_stripped) - len(rest)
    i = 0
    while i < len(text_stripped) and text_stripped[i] not in ",]}:":
        i += 1
    return text_stripped[:i].strip(), skipped + i


_ACTIONLINT = None


def actionlint_bin():
    global _ACTIONLINT
    if _ACTIONLINT is not None:
        return _ACTIONLINT
    key = (platform.system(), platform.machine())
    if key not in ARCHIVES:
        raise Bad("actionlint is not pinned for this machine")
    kind, digest = ARCHIVES[key]
    url = f"https://github.com/rhysd/actionlint/releases/download/v{ACTIONLINT}/actionlint_{ACTIONLINT}_{kind}.tar.gz"
    with urllib.request.urlopen(url) as response:
        blob = response.read()
    if hashlib.sha256(blob).hexdigest() != digest:
        raise Bad("actionlint does not match its checksum")
    folder = Path(tempfile.mkdtemp(prefix="actionlint-"))
    binary = folder / "actionlint"
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as archive:
        extracted = archive.extractfile("actionlint")
        if extracted is None:
            raise Bad("actionlint is missing from its archive")
        binary.write_bytes(extracted.read())
    binary.chmod(binary.stat().st_mode | stat.S_IEXEC)
    _ACTIONLINT = binary
    return binary


def workflow_problems():
    github = ROOT / ".github"
    workflows = github / "workflows"
    if github.is_symlink() or workflows.is_symlink() or not workflows.is_dir():
        return ["the workflows folder is missing"]
    found = []
    files = sorted([*workflows.glob("*.yml"), *workflows.glob("*.yaml")])
    if not files:
        return ["the workflows folder is missing"]
    for path in files:
        if path.is_symlink() or not path.is_file():
            found.append(f"{path.relative_to(ROOT)} is a link")
            continue
        try:
            check_uses(load_yaml(path.read_text()))
        except Bad as error:
            found.append(str(error))
    try:
        binary = actionlint_bin()
    except (Bad, OSError) as error:
        return [*found, str(error)]
    done = subprocess.run([str(binary), "-shellcheck=", "-pyflakes=", *[str(path) for path in files]], cwd=ROOT, capture_output=True, text=True, check=False)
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
            data = parse_action(action.read_text())
            real_action(data)
            check_uses(data)
        except Bad as error:
            found.append(str(error))
    try:
        source = source_tests(folder)
    except (SyntaxError, OSError) as error:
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
