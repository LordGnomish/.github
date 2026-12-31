"""Does algorithms.py find every name of an old kind of key, and nothing else? Each test makes a small repository with git."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Nothing of this computer comes in: no setting of git, and no name.
ENVIRONMENT = {"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
ENVIRONMENT |= {f"GIT_{who}_{what}": "nobody@example.com" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}
LIST = ".github/algorithms.toml"
UNKNOWN = f"names {{}}, and {LIST} does not say why"


class Repository(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name)
        self.git("init", "-q", "-b", "main")

    def git(self, *words):
        subprocess.run(["git", *words], cwd=self.repo, env=ENVIRONMENT, check=True, capture_output=True)

    def commit(self, files):
        """A dict of names and texts in a new commit. None takes a file away."""
        for name, text in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.unlink(missing_ok=True)
            if text is not None:
                path.write_text(text)
        self.git("add", "--all")
        self.git("commit", "-q", "--allow-empty", "-m", "a change")

    def start(self):
        """Starts the check. Gives back three things: how it ends, the sorted red sentences without "RED: ", and the other lines."""
        command = [sys.executable, "-I", HERE / "algorithms.py"]
        done = subprocess.run(command, cwd=self.repo, env=ENVIRONMENT, capture_output=True, text=True, timeout=60, check=False)
        self.assertNotIn("Traceback", done.stderr)
        lines = done.stdout.splitlines()
        red = sorted(line.removeprefix("RED: ") for line in lines if line.startswith("RED: "))
        return done.returncode, red, [line for line in lines if not line.startswith("RED: ")]

    def finds(self, files):
        """files is a dict: a path, and a pair of its text and of the names that have to be found in it. All go into one commit.

        Exactly these places are red, whatever their line is."""
        self.commit({path: text for path, (text, _) in files.items()})
        _, red, _ = self.start()
        wanted = {(path, UNKNOWN.format(name)) for path, (_, names) in files.items() for name in names}
        self.assertEqual({(line.split(":")[0], line.partition(" ")[2]) for line in red}, wanted)


class Names(Repository):
    ALL = {"P-256", "P-384", "P-521", "secp256r1", "secp384r1",
           "secp521r1", "secp256k1", "prime256v1", "Curve25519", "X25519",
           "X448", "Ed25519", "Ed448", "ES256", "ES384", "ES512", "RS256",
           "RS384", "RS512", "PS256", "PS384", "PS512", "RSA", "DSA",
           "ECDSA", "EdDSA", "ECDH", "ECDHE", "Diffie-Hellman"}

    def test_all_names_once(self):
        self.finds({"all.json": (" ".join(sorted(self.ALL)), self.ALL)})

    def test_all_names_in_small_letters(self):
        text = " ".join(name.lower() for name in sorted(self.ALL))
        self.finds({"lower.json": (text, self.ALL)})

    def test_hyphen_variants(self):
        self.finds({"one.json": ("p256 P_384 diffie_hellman", {"P-256", "P-384", "Diffie-Hellman"}),
                    "two.json": ("DiffieHellman", {"Diffie-Hellman"})})

    def test_whole_words_count(self):
        self.finds({"w1.json": ("ECDSA_P256_SHA256 id_rsa ssh-ed25519", {"ECDSA", "P-256", "RSA", "Ed25519"}),
                    "w2.json": ("rsa:2048 ECDSACurve::SECP256R1", {"RSA", "ECDSA", "secp256r1"}),
                    "w3.json": ("newX25519Key EcdsaP256Signer Ed25519KeyPair RSAPublicKey",
                               {"X25519", "ECDSA", "P-256", "Ed25519", "RSA"})})

    def test_whole_words_do_not_count(self):
        self.finds({"n.json": ("traversal MP256 P2560 isDSAllowed 0x448 universal", [])})

    def test_safe_names_do_not_count(self):
        self.finds({"s1.json": ("X25519MLKEM768 mlkem768x25519-sha256 ML-DSA-65", []),
                    "s2.json": ("X25519MLKEM768:X25519", {"X25519"}),
                    "s3.json": ("X25519, MLKEM768", {"X25519"}),
                    "s4.json": ("ml_dsa MlDsa65 SLH-DSA SecP256r1MLKEM768", []),
                    "s5.json": ("sntrup761x25519-sha512@openssh.com", [])})


class Files(Repository):
    def test_which_files(self):
        ignored = {"docs/B.TXT": ("RSA", []), "notice-more": ("DSA", []), "LICENSE.md": ("ECDSA", []),
                   "x/package-lock.json": ("ES256", []), "Cargo.lock": ("P-256", []), "pyproject.toml": ("X25519", []),
                   "src/tests.rs": ("Ed25519", []), "a.test.ts": ("RSA", []), "KeyTests.swift": ("DSA", []),
                   "a/Tests/b.swift": ("ECDH", [])}
        looked = {"src/latest.rs": ("RS256", {"RS256"}), "contest/a.py": ("ES384", {"ES384"}), "attest.py": ("PS512", {"PS512"}),
                  "docs/conf.py": ("secp256k1", {"secp256k1"}), "Caddyfile": ("Curve25519", {"Curve25519"}),
                  "a.unknown": ("prime256v1", {"prime256v1"})}
        self.finds({**ignored, **looked})

    def test_only_committed_files_count(self):
        self.commit({"ok.rs": "nothing", "zero.c": "RSA\x00"})
        (self.repo / "ok.rs").write_text("RSA uncommitted")
        (self.repo / "new.rs").write_text("DSA uncommitted")
        code, red, lines = self.start()
        self.assertEqual((code, red), (0, []))
        self.assertEqual(lines[-1], "Looked at 1 files. 0 of them name such a kind of key")


class Comments(Repository):
    def test_hash_comments(self):
        py = "# ES256\na = RSA  # ES384\ns = '# DSA'\nt = \" # ECDSA\"\nu=1#P-256"
        self.finds({"a.py": (py, {"RSA", "DSA", "ECDSA", "P-256"}),
                    "b.yml": ("k: RSA # ES512\ns: '# X25519'", {"RSA", "X25519"}),
                    "Dockerfile": ("FROM scratch # RSA\nRUN echo DSA", {"DSA"}),
                    "c.json": ('{"k": "#X448"}', {"X448"})})

    def test_slash_comments(self):
        text = "\n".join(["int a = DSA; // RSA", "/// ECDSA", "b;//ES256",
                           'const char *u = "https://x/ES256";',
                           'const char *s = "x // RSA";',
                           "/*", "ES384", "*/ int c = ECDH;", "/* ES512"])
        self.finds({"x.c": (text, {"DSA", "ES256", "RSA", "ECDH", "ES512"})})

    def test_html_comments(self):
        text = "\n".join(["<!--", "ES256", "--> RSA", "<!-- ECDSA"])
        self.finds({"a.html": (text, {"RSA", "ECDSA"})})

    def test_python_texts(self):
        good = '"""ES256"""\n\ndef f():\n    """ES384"""\n    return "RSA"\n'
        self.finds({"good.py": (good, {"RSA"}), "bad.py": ('"""ECDSA"""\ndef broken(:\n', {"ECDSA"})})

    def test_rust_test_modules(self):
        text = "\n".join(["#[cfg(test)]", "mod tests {", "    fn a() { let _ = ES256; }", "}",
                         "fn b() { let _ = RSA; }", "", "#[cfg(test)]", "#[allow(dead_code)]",
                         "pub mod tests {", "    let _ = ES384;", "}", "let _ = DSA;", "",
                         "#[cfg(test)]", "use p256::ecdsa;", "let _ = ECDH;"])
        want = {"RSA", "DSA", "P-256", "ECDSA", "ECDH"}
        self.finds({"t.rs": (text, want)})
