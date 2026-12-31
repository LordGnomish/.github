"""Which tests stand in one file, and which of them are skipped? It only looks at the text. Nothing of the file is started.

It finds a method of a class in Python, a function with an attribute such as #[test] in Rust, a call of test or it in JavaScript and in
TypeScript, and a function for XCTest or with @Test in Swift. It does not find a test that a macro makes, one whose name is put together
while it runs, and a function outside of a class in Python. It does not see that a test stands behind an if in JavaScript or #if in Swift.
"""
import ast
import re

LANGUAGES = {".py": "Python", ".rs": "Rust", ".swift": "Swift"}
LANGUAGES |= dict.fromkeys((".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx"), "JavaScript")
FUNCTIONS = ast.FunctionDef, ast.AsyncFunctionDef
MARKS = {"skip", "skipIf", "skipUnless", "expectedFailure"}

# A regular expression. Its / stands at the beginning of a line, behind return, or behind one of these signs.
REGULAR = r"(?:^|(?<=[(,=:\[!&|?{};+*%<>~^])|(?<=\breturn))[ \t]*/(?![/*])(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\n\[])+/"
# Every comment and every text of a language. A comment that can have another one inside is only found by its beginning.
HIDDEN = {
    "Rust": r"""//[^\n]*|/\*|\b[bc]?r(#*)".*?"\1|"(?:\\.|[^"\\])*"|'(?:\\[^\n]+?|[^'\\\n])'""",
    "Swift": r'''//[^\n]*|/\*|(#*)""".*?"""\1|(#+)".*?"\2|"(?:\\.|[^"\\\n])*"''',
    "JavaScript": rf"""//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`|{REGULAR}""",
}
HIDDEN = {language: re.compile(pattern, re.DOTALL | re.MULTILINE) for language, pattern in HIDDEN.items()}

# What stands between two brackets. There can be more brackets in it, up to five deep.
INSIDE = r"[^()\[\]]*+"
for _ in range(5):
    INSIDE = rf"(?:[^()\[\]]++|[(\[]{INSIDE}[)\]])*+"
# In Rust and in Swift: all attributes, then words such as pub(crate) and async, and then what it is, and its name.
DECLARED = re.compile(
    rf"((?:(?:#\s*\[{INSIDE}\]|@[\w.]++(?:\({INSIDE}\))?)\s*+)++)(?:\w++\s*+(?:\({INSIDE}\)\s*+)?)*?"
    r"\b(fn|mod|func|struct|class(?!\s+func\b)|actor|enum)\s+(\w+|`[^`\n]*`)"
)
# In JavaScript: one of the four words, with what stands behind it, such as .skip. Then a name, and the beginning of an object behind it.
CALL = re.compile(r"(?<![\w$.])(test|it|describe|suite)((?:\s*\.\s*[\w$]+)*)\s*\(")
NAME = re.compile(r"\s*(['\"`])(\s*)\1(?:\s*,\s*(\{))?")


def language_of(path):
    """The language of a file, by the end of its name: "Python", "Rust", "JavaScript", "Swift" or None."""
    _, point, end = path.rpartition(".")
    return LANGUAGES.get(point + end)


def tests_in(path, content):
    """A list with a pair for each test in the file: its name, and whether it is skipped. content is bytes.

    The same name can stand there twice. A file that cannot be read is a ValueError.
    """
    language = language_of(path)
    if language == "Python":
        return python(path, content)
    text = content.decode()
    code = blanked(text, language)
    found, out = {"Rust": rust, "JavaScript": javascript, "Swift": swift}[language](code, pairs_in(code), text)
    return [(name, is_out or any(begin < place < end for begin, end in out)) for name, place, is_out in found]


def last_word(node):
    """The word skip for unittest.skip, and also for unittest.skip("why")."""
    node = node.func if isinstance(node, ast.Call) else node
    return getattr(node, "attr", getattr(node, "id", ""))


def is_marked(node):
    return any(last_word(one) in MARKS for one in node.decorator_list)


def gives_up(nodes, outside=False):
    """Is skipTest or SkipTest used in one of them? With outside it does not look into a class or a function."""
    waiting = list(nodes)
    while waiting:
        node = waiting.pop()
        if last_word(node) in ("skipTest", "SkipTest"):
            return True
        if not outside or not isinstance(node, (ast.ClassDef, ast.Lambda, *FUNCTIONS)):
            waiting += ast.iter_child_nodes(node)
    return False


def python(path, content):
    try:
        tree = ast.parse(content, path)
    except SyntaxError as error:
        raise ValueError(str(error)) from error
    whole = gives_up(tree.body, outside=True) or gives_up(one for one in tree.body if getattr(one, "name", "") == "setUpModule")
    found = []
    for group in tree.body:
        if isinstance(group, ast.ClassDef) and group.bases:
            methods = [one for one in group.body if isinstance(one, FUNCTIONS)]
            is_out = whole or is_marked(group) or gives_up(one for one in methods if one.name in ("setUp", "setUpClass"))
            tests = [one for one in methods if one.name.startswith("test")]
            found += [(f"{group.name}.{one.name}", is_out or is_marked(one) or gives_up([one])) for one in tests]
    return found


def blanked(text, language):
    """The same text with blanks in place of every comment and of the inside of every text. So each place stays where it is."""
    parts, at = [], 0
    while found := HIDDEN[language].search(text, at):
        begin, end = found.span()
        if found[0] == "/*":
            end = comment_end(text, end)
        blank = re.sub(r"[^\n]", " ", text[begin:end])
        if language == "JavaScript" and found[0][0] in "'\"`":  # the signs around a name are needed to find it
            blank = found[0][0] + blank[1:-1] + found[0][0]
        parts += [text[at:begin], blank]
        at = end
    return "".join([*parts, text[at:]])


def comment_end(text, at):
    """Behind the end of a comment that can have other ones inside."""
    deep = 1
    for sign in re.compile(r"/\*|\*/").finditer(text, at):
        deep += 1 if sign[0] == "/*" else -1
        if not deep:
            return sign.end()
    return len(text)


def pairs_in(code):
    """The place of each bracket that opens, with the place of the one that closes it."""
    waiting, pairs = [], {}
    for sign in re.finditer(r"[(\[{}\])]", code):
        if sign[0] in "([{":
            waiting.append(sign)
        elif waiting and waiting[-1][0] + sign[0] in ("()", "[]", "{}"):
            pairs[waiting.pop().start()] = sign.start()
    return pairs


def block(code, pairs, at):
    """Where the next { stands, and the } that closes it."""
    begin = code.find("{", at)
    return begin, pairs.get(begin, len(code))


def rust(code, pairs, _):
    """The tests as name, place, and whether they are skipped. Then each piece of the file in which all of them are."""
    condition = r"cfg\((?!\s*test\s*\))"
    found, out = [], [(-1, len(code)) for one in re.finditer(rf"#!\[\s*{condition}", code)]
    for one in DECLARED.finditer(code):
        attributes = re.findall(rf"\[\s*({INSIDE})\]", one[1])
        is_out = any(re.search(rf"\bignore\b|^{condition}", attribute) for attribute in attributes)
        if one[2] == "fn" and any(re.match(r"[\w:]*", attribute)[0].endswith("test") for attribute in attributes):
            found.append((one[3], one.start(), is_out))
        elif is_out and re.compile(r"\s*\{").match(code, one.end()):  # a mod can also stand in a file of its own
            out.append(block(code, pairs, one.end()))
    return found, out


def swift(code, pairs, _):
    """The same as rust. When a file has both imports, a function counts once."""
    found, out = {}, []
    has_testing, has_xctest = (re.search(rf"\bimport\s+{name}\b", code) for name in ("Testing", "XCTest"))
    for one in DECLARED.finditer(code):
        is_out = re.search(r"\.\s*(?:disabled|enabled)\b", one[1]) is not None
        if one[2] == "func" and has_testing and re.search(r"@Test\b", one[1]):
            found[one.start(3)] = one[3].strip("`"), is_out
        elif is_out:
            out.append(block(code, pairs, one.end()))
    for one in re.finditer(r"\bfunc\s+(test\w*)\(", code) if has_xctest else ():
        found.setdefault(one.start(1), (one[1], False))
    for place, (name, is_out) in found.items():
        begin, end = block(code, pairs, pairs.get(code.find("(", place), place))
        found[place] = name, place, is_out or "XCTSkip" in code[begin:end]
    return found.values(), out


def javascript(code, pairs, text):
    """The same as rust. A name comes out of the text as it was."""
    found, out, only = [], [], False
    for one in CALL.finditer(code):
        words, end = set(re.findall(r"[\w$]+", one[2])), pairs.get(one.end() - 1, len(code))
        only = only or "only" in words
        name = NAME.match(code, one.end())
        options = code[name.start(3):pairs.get(name.start(3), end)] if name and name[3] else ""
        is_out = bool(words & {"skip", "todo"}) or re.search(r"\b(?:skip|todo)\b", options) is not None
        if one[1] in ("describe", "suite"):
            out += [(one.start(), end)] if is_out else []
        elif name and not (name[1] == "`" and "${" in text[name.start(2):name.end(2)]):
            is_out = is_out or re.search(r"\.\s*(?:skip|todo)\s*\(", code[name.end():end]) is not None
            found.append((text[name.start(2):name.end(2)], one.start(), is_out, "only" in words))
    return [(name, place, is_out or only and not is_only) for name, place, is_out, is_only in found], out
