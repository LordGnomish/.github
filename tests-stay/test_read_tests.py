"""Does read_tests.py find every test in a file, and everything that can skip it?"""
import time
import unittest

import read_tests


class Case(unittest.TestCase):
    def finds(self, path, text, *names, **marks):
        """Exactly these tests stand in the text. Those with marks have exactly these, and the others have none."""
        found = [(name, sorted(has)) for name, has in read_tests.tests_in(path, text.encode())]
        wanted = [(name, []) for name in names] + [(name, sorted(has)) for name, has in marks.items()]
        self.assertEqual(sorted(found), sorted(wanted), text)


class Languages(Case):
    def test_language_of(self):
        cases = {"a.rs": "Rust", "dir/a.rs": "Rust", "a.txt": None, "a": None, "a.rsx": None, "rs": None, "a.rs/b": None}
        for path, language in cases.items():
            with self.subTest(path=path):
                self.assertEqual(read_tests.language_of(path), language)

    def test_a_long_file(self):
        words = "/// Words and words and words and words.\n" * 3000
        files = {
            "t.rs": f"{words}#[a]\n{words}#[b]\n{words}#[c]\n{words}pub const D: u8 = 1;\n#[test] fn a() {{}}\n",
        }
        began = time.process_time()
        for path, text in files.items():
            with self.subTest(path=path):
                self.finds(path, text, "a")
        self.assertLess(time.process_time() - began, 20)  # it takes less than one second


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
