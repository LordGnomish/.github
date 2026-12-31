"""Does read_tests.py find every test in a file, and everything that can skip it?"""
import time
import unittest

import read_tests


class Case(unittest.TestCase):
    def finds(self, path, text, *names, **marks):
        """Exactly these tests stand in the text. Those with marks have exactly these, and the others have none. For . stands __ here."""
        found = [(name, sorted(has)) for name, has in read_tests.tests_in(path, text.encode())]
        wanted = [(name, []) for name in names] + [(name.replace("__", "."), sorted(has)) for name, has in marks.items()]
        self.assertEqual(sorted(found), sorted(wanted), text)


class Languages(Case):
    def test_language_of(self):
        cases = {"a.py": "Python", "a.rs": "Rust", "a.swift": "Swift", "a.js": "JavaScript", "a.mjs": "JavaScript",
                 "a.cjs": "JavaScript", "a.jsx": "JavaScript", "a.ts": "JavaScript", "a.mts": "JavaScript", "a.cts": "JavaScript",
                 "a.tsx": "JavaScript", "dir/a.py": "Python", "a.txt": None, "a": None, "a.pyc": None, "py": None, "a.py/b": None}
        for path, language in cases.items():
            with self.subTest(path=path):
                self.assertEqual(read_tests.language_of(path), language)

    def test_a_long_file(self):
        words = "/// Words and words and words and words.\n" * 3000
        files = {
            "t.py": "x = 1" + " + 1" * 3000 + "\nclass C(T):\n    def one(self): pass\n    def test_a(self): pass\n",
            "t.rs": f"{words}#[a]\n{words}#[b]\n{words}#[c]\n{words}pub const D: u8 = 1;\n#[test] fn a() {{}}\n",
            "t.ts": "const x = y / (2 + z);\n" * 10000 + "test('a', () => {" + f"{words}" + "});\n",
            "t.swift": "import Testing\n" + "@State private var aVeryLongNameForSomethingSmall = false\n" * 10000 + "@Test func a() {}\n",
        }
        began = time.process_time()
        for path, text in files.items():
            with self.subTest(path=path):
                self.finds(path, text, "C.test_a" if path == "t.py" else "a")
        self.assertLess(time.process_time() - began, 20)  # it takes less than one second


class Python(Case):
    def test_finds_the_tests(self):
        text = """\
class C(unittest.TestCase):
    def test_a(self): pass
    async def testB(self): pass
    def helper(self): pass
def test_x(): pass
"""
        self.finds("t.py", text, "C.test_a", "C.testB")

    def test_none_of_these_is_a_test(self):
        text = """\
class Plain:
    def test_a(self): pass
if True:
    class InIf(unittest.TestCase):
        def test_b(self): pass
def make():
    class InFunc(unittest.TestCase):
        def test_c(self): pass
class Outer(unittest.TestCase):
    class InClass(unittest.TestCase):
        def test_d(self): pass
    if True:
        def test_e(self): pass
# def test_f(self): pass
s = "def test_g(self): pass"
"""
        self.finds("t.py", text)

    def test_functions_of_pytest(self):
        text = "def test_a(): pass\nasync def test_b(): pass\ndef testc(): pass\ndef help(): pass\nif x:\n    def test_d(): pass\n"
        for path in ("test_x.py", "a/x_test.py", "test_/test_.py"):
            with self.subTest(path=path):
                self.finds(path, text, "test_a", "test_b")
        for path in ("x.py", "test_x/a.py", "tests.py", "a/xtest.py"):
            with self.subTest(path=path):
                self.finds(path, text)

    def test_skipped_by_decorator(self):
        body = "class C(unittest.TestCase):\n{dec}    def test_a(self): pass\n    def test_b(self): pass\n"
        for word in ("skip('why')", "skipIf(True, 'why')", "skipUnless(x, 'why')", "expectedFailure"):
            for prefix, on_class in (("unittest.", False), ("", False), ("unittest.", True), ("", True)):
                with self.subTest(word=word, prefix=prefix, on_class=on_class):
                    dec = f"@{prefix}{word}"
                    if on_class:
                        self.finds("t.py", f"{dec}\n" + body.format(dec=""), C__test_a=[dec], C__test_b=[dec])
                    else:
                        self.finds("t.py", body.format(dec=f"    {dec}\n"), "C.test_b", C__test_a=[dec])

    def test_skipped_by_skip_test(self):
        text = """\
from unittest import SkipTest
later = lambda: SkipTest("why")
def make(): raise SkipTest("why")
class Kind: error = SkipTest
class C(unittest.TestCase):
    def test_a(self): self.skipTest("a") if x else self.skipTest("b")
class E(unittest.TestCase):
    def setUp(self): raise unittest.SkipTest("e")
    def test_e(self): raise SkipTest
class F(unittest.TestCase):
    def setUpClass(cls): raise SkipTest("f")
    def test_f(self): pass
class H(unittest.TestCase):
    def helper(self): self.skipTest("why")
    def test_h(self): print(skip, list.skip("why"))
"""
        marks = {"C__test_a": ["self.skipTest('a')", "self.skipTest('b')"], "E__test_e": ["unittest.SkipTest('e')", "SkipTest"]}
        marks |= {"F__test_f": ["SkipTest('f')"]}
        self.finds("t.py", text, "H.test_h", **marks)
        for label, top in (("setUpModule", "def setUpModule():\n    raise unittest.SkipTest('why')\n\n"),
                           ("top in an if", "if not ready:\n    raise unittest.SkipTest('why')\n\n")):
            with self.subTest(label):
                text = top + "class C(unittest.TestCase):\n    def test_a(self): pass\n"
                self.finds("t.py", text, C__test_a=["unittest.SkipTest('why')"])

    def test_skipped_by_pytest(self):
        text = """\
slow = pytest.mark.skipif(not HERE, reason="slow")
pytestmark = {pytestmark}
config.fast = True
@slow
def test_a(): pass
@pytest.mark.skip
def test_b(): pytest.skip("b")
@pytest.mark.xfail
def test_c(): pytest.xfail("c")
def test_d(): pytest.importorskip("d")
@pytest.mark.parametrize("x", [1])
def test_e(x): x.skip("e")
"""
        slow, file = "@pytest.mark.skipif(not HERE, reason='slow')", "@pytest.mark.skip('file')"
        for pytestmark, more in ("0", []), ("pytest.mark.skip('file')", [file]), ("[slow, pytest.mark.skip('file')]", [slow, file]):
            with self.subTest(pytestmark=pytestmark):
                self.finds("test_x.py", text.format(pytestmark=pytestmark), test_a={slow, *more},
                           test_b=["@pytest.mark.skip", "pytest.skip('b')", *more],
                           test_c=["@pytest.mark.xfail", "pytest.xfail('c')", *more],
                           test_d=["pytest.importorskip('d')", *more], test_e=more)

    def test_broken_file(self):
        for content, why in ((b"x = 1\ndef broken(:\n", "line 2"), (b"\xff\xfe", "decode|Non-UTF-8")):  # Python 3.14 says the second one
            with self.subTest(content=content), self.assertRaisesRegex(ValueError, why):
                read_tests.tests_in("t.py", content)


class Rust(Case):
    def test_finds_the_tests(self):
        text = """\
#[test] fn a() {}
#[tokio::test(flavor = "multi_thread")]
// a comment between the attribute and the function
async fn b() {}
#[test] #[should_panic] pub(crate) fn c() {}
#[inline] fn d() {}
#[cfg(test)] fn e() {}
#[rstest] #[case(vec![f([1, 2]), 3])] pub unsafe extern "C" fn f() {}
"""
        self.finds("t.rs", text, "a", "b", "c", "f")

    def test_cfg_test_is_not_a_skip(self):
        text = """\
#![cfg(test)]
#[cfg(test)]
mod tests {
    #[test] fn a() {}
}
#[test] #[cfg(test)] fn b() {}
"""
        self.finds("t.rs", text, "a", "b")

    def test_skipped_tests(self):
        text = """\
#[test] #[ignore] fn a() {}
#[test] #[ignore = "slow"] fn b() {}
#[test] #[cfg_attr(miri, ignore)] fn c() {}
#[cfg(unix)] #[test] #[allow(x)] #[ignore] fn d() {}
#[test] fn e() {}
"""
        marks = {"a": ["#[ignore]"], "b": ['#[ignore = "slow"]'], "c": ["#[cfg_attr(miri, ignore)]"], "d": ["#[cfg(unix)]", "#[ignore]"]}
        self.finds("t.rs", text, "e", **marks)

    def test_cfg_makes_skipped(self):
        text = """\
#[cfg(all(
    test, feature = "x",
))]
pub(crate) mod more {
    #[test] fn a() { let s = "}}"; let c = ['}', '}']; }
    #[test] #[ignore] fn b() {}
}
#[cfg(unix)]
mod in_another_file;
mod tests {
    #[test] fn c() {}
}
"""
        mark = '#[cfg(all(test, feature = "x"))]'
        self.finds("t.rs", text, "c", a=[mark], b=[mark, "#[ignore]"])
        self.finds("t.rs", '#![cfg(unix)]\n#[test] fn a() {}\n#[test] fn b() {}\n', a=["#[cfg(unix)]"], b=["#[cfg(unix)]"])

    def test_not_in_comments_or_texts(self):
        text = """\
// #[test] fn a() {}
/* /* */ #[test] fn b() {} */
fn f() { let s = r#"a " #[test] fn c() {}"#; let c = '"'; let t: &'a str = "x"; }
#[test] fn d() {}
const T: &str = "a \\" #[test] fn e() {}";
"""
        self.finds("t.rs", text, "d")


class JavaScript(Case):
    def test_the_three_texts(self):
        text = """\
test('a', () => {});
it("b", () => {});
test(`c`, () => {});
/* /* */ test('it\\'s ${d}', () => {});
"""
        for path in ("t.js", "t.ts", "t.mjs"):
            with self.subTest(path=path):
                self.finds(path, text, "a", "b", "c", "it\\'s ${d}")

    def test_none_of_these_is_a_test(self):
        text = """\
test(name, () => {});
test(`ten calls of ${name}`, () => {});
x.test('a', () => {});
/x/.test('b', () => {});
mytest('c', () => {});
$test('g', () => {});
// test('d', () => {});
/* test('e', () => {}); */
const s = "test('f', () => {})";
const u = `
test('h', () => {})`;
"""
        self.finds("t.js", text)

    def test_skipped_tests(self):
        text = """\
test('i', { timeout: 5 }, () => {});
test.skip('a', () => {});
it.todo('b');
test('c', { env: { x: 1 }, skip: f(1, 2) || 'why', timeout: 5 }, () => {});
it('d', { todo: true }, () => {});
test('e', (t) => { t.skip('why'); f().skip(1); });
test('g', (t) => { t.todo(); });
describe.skip('grp', () => { const s = "})"; it.skip('f', () => {}); });
suite.todo('s', () => { f(<p>:) :)</p>); test('h', () => {}); });
describe('l', { skip: 'why' }, () => { it('m', () => {}); });
describe('plain', () => { it('j', () => {}); });
it('k', () => { const skip = list.skip; });
"""
        marks = {"a": ["test.skip"], "b": ["it.todo"], "c": ["skip: f(1, 2) || 'why'"], "d": ["todo: true"], "g": ["t.todo()"]}
        marks |= {"e": ["t.skip('why')", ".skip(1)"], "f": ["describe.skip", "it.skip"], "h": ["suite.todo"], "m": ["skip: 'why'"]}
        self.finds("t.js", text, "i", "j", "k", **marks)

    def test_only_skips_the_others(self):
        text = "test.only('a', () => {});\ntest('b', () => {});\nit.skip('c', () => {});\n"
        self.finds("t.js", text, "a", b=["test.only"], c=["test.only", "it.skip"])
        self.finds("t.js", "describe.only('group', () => { it('a', () => {}); });\n", a=["describe.only"])

    def test_regex_and_plus(self):
        text = """\
const re = /["']/;
test('a', () => {});
test('b' + name, () => {});
const c = d / 2; test('e', () => {}); const f = g / 2;
  /'/.exec(h); test('i', () => {});
const j = () => { return /'/; }; test('k', () => {});
f(/[/']/); test('g', () => {});
const l = <p>Don't</p>;
test('m', () => {});
"""
        self.finds("t.tsx", text, "a", "b", "e", "i", "k", "g", "m")


class Swift(Case):
    def test_xctest(self):
        text = """\
import XCTest
func testA() {}
func testB() async throws {}
func help() {}
"""
        self.finds("t.swift", text, "testA", "testB")
        self.finds("t.swift", "func testA() {}\n@Test func b() {}\n")

    def test_testing(self):
        text = """\
import Testing
@Test func a() {}
@Test("A name") func b() {}
@Test @MainActor func c() {}
@MainActor func help() {}
@Test func `my d`() {}
@Test(arguments: zip([1, 2], f(g(3)))) class func e(x: Int) {}
func testD() {}
"""
        self.finds("t.swift", text, "a", "b", "c", "my d", "e")
        text = "import XCTest\nimport Testing\n@Test(.disabled()) func testA() {}\nfunc testB() {}\n"
        self.finds("t.swift", text, "testB", testA=[".disabled()"])

    def test_skipped(self):
        text = """\
import Testing
@Test func f() {}
@Test("A name", .disabled("why"), .tags(.x)) func a() {}
@Suite(.disabled)
final class S: Base {
    @Test func b() { let s = "}}" }
    @Test(.enabled(if: f(g()))) func c() {}
}
@Test func e(x: () -> Void = {}) { throw XCTSkip("why") }
@Test func h() { try XCTSkipIf(x, "why") }
@Test func g() {}
"""
        marks = {"a": ['.disabled("why")'], "b": [".disabled"], "c": [".disabled", ".enabled(if: f(g()))"]}
        self.finds("t.swift", text, "f", "g", e=['XCTSkip("why")'], h=['XCTSkipIf(x, "why")'], **marks)

    def test_a_condition(self):
        text = """\
import XCTest
#endif // it closes nothing
#if os(macOS) // why
func testA() {}
    #if DEBUG
    func testB() {}
    #endif
func testC() {}
#elseif os(Linux)
func testD() {}
#else
func testE() {}
#endif
func testF() {}
"""
        mac, linux = "#if os(macOS)", "#if os(macOS) #elseif os(Linux)"
        self.finds("t.swift", text, "testF", testA=[mac], testB=[mac, "#if DEBUG"], testC=[mac], testD=[linux], testE=[f"{linux} #else"])

    def test_not_in_comments_or_texts(self):
        text = '''\
import XCTest
// func testA() {}
/* /* */ func testB() {} */
let s = """
a " func testC() {}
"""
let t = #"a " func testF() {} "#
func testD() {}
let u = "a \\" func testE() {}"
'''
        self.finds("t.swift", text, "testD")
