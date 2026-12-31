"""Does read_tests.py find every test in a file, and does it know which one is skipped?"""
import time
import unittest

import read_tests


class Case(unittest.TestCase):
    def finds(self, path, text, *names, skipped=()):
        """Exactly these tests stand in the text, those in skipped are skipped, and no others."""
        found = read_tests.tests_in(path, text.encode())
        wanted = [(name, False) for name in names] + [(name, True) for name in skipped]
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
            "t.ts": "const x = y / (2 + z);\n" * 10000 + "test('a', () => {});\n",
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

    def test_skipped_by_decorator(self):
        body = "class C(unittest.TestCase):\n{dec}    def test_a(self): pass\n    def test_b(self): pass\n"
        for word in ("skip('why')", "skipIf(True, 'why')", "skipUnless(x, 'why')", "expectedFailure"):
            for prefix, on_class in (("unittest.", False), ("", False), ("unittest.", True), ("", True)):
                with self.subTest(word=word, prefix=prefix, on_class=on_class):
                    dec = f"@{prefix}{word}\n"
                    if on_class:
                        self.finds("t.py", dec + body.format(dec=""), skipped=("C.test_a", "C.test_b"))
                    else:
                        self.finds("t.py", body.format(dec=f"    {dec}"), "C.test_b", skipped=("C.test_a",))

    def test_skipped_by_skip_test(self):
        text = """\
from unittest import SkipTest
later = lambda: SkipTest("why")
def make(): raise SkipTest("why")
class Kind: error = SkipTest
class C(unittest.TestCase):
    def test_a(self): self.skipTest("why")
class E(unittest.TestCase):
    def setUp(self): raise unittest.SkipTest("why")
    def test_e(self): pass
class F(unittest.TestCase):
    def setUpClass(cls): raise SkipTest("why")
    def test_f(self): pass
class H(unittest.TestCase):
    def helper(self): self.skipTest("why")
    def test_h(self): print(skip)
"""
        self.finds("t.py", text, "H.test_h", skipped=("C.test_a", "E.test_e", "F.test_f"))
        for label, top in (("setUpModule", "def setUpModule():\n    raise unittest.SkipTest('why')\n\n"),
                           ("top in an if", "if not ready:\n    raise unittest.SkipTest('why')\n\n")):
            with self.subTest(label):
                self.finds("t.py", top + "class C(unittest.TestCase):\n    def test_a(self): pass\n", skipped=("C.test_a",))

    def test_broken_file(self):
        for content, why in ((b"x = 1\ndef broken(:\n", "line 2"), (b"\xff\xfe", "decode")):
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
#[test] #[cfg(unix)] fn d() {}
#[test] fn e() {}
"""
        self.finds("t.rs", text, "e", skipped=("a", "b", "c", "d"))

    def test_cfg_makes_skipped(self):
        text = """\
#[cfg(feature = "x")]
pub(crate) mod more {
    #[test] fn a() { let s = "}}"; let c = ['}', '}']; }
    #[test] fn b() {}
}
#[cfg(unix)]
mod in_another_file;
mod tests {
    #[test] fn c() {}
}
"""
        self.finds("t.rs", text, "c", skipped=("a", "b"))
        self.finds("t.rs", '#![cfg(feature = "x")]\n#[test] fn a() {}\n#[test] fn b() {}\n', skipped=("a", "b"))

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
test('c', { env: { x: 1 }, skip: true }, () => {});
it('d', { todo: true }, () => {});
test('e', (t) => { t.skip('why'); });
test('g', (t) => { t.todo(); });
describe.skip('grp', () => { const s = "})"; it('f', () => {}); });
suite.todo('s', () => { f(<p>:) :)</p>); test('h', () => {}); });
describe('l', { skip: 'why' }, () => { it('m', () => {}); });
describe('plain', () => { it('j', () => {}); });
it('k', () => { const skip = list.skip; });
"""
        self.finds("t.js", text, "i", "j", "k", skipped=("a", "b", "c", "d", "e", "g", "f", "h", "m"))

    def test_only_skips_the_others(self):
        self.finds("t.js", "test.only('a', () => {});\ntest('b', () => {});\nit('c', () => {});\n", "a", skipped=("b", "c"))
        self.finds("t.js", "describe.only('group', () => { it('a', () => {}); });\n", skipped=("a",))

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
        self.finds("t.swift", text, "testB", skipped=("testA",))

    def test_skipped(self):
        text = """\
import Testing
@Test func f() {}
@Test(.disabled("why")) func a() {}
@Suite(.disabled())
final class S: Base {
    @Test func b() { let s = "}}" }
    @Test func c() {}
}
@Test(.enabled(if: f(g()))) func d() {}
@Test func e(x: () -> Void = {}) { throw XCTSkip("why") }
@Test func g() {}
"""
        self.finds("t.swift", text, "f", "g", skipped=("a", "b", "c", "d", "e"))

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
