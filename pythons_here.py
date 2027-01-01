import glob, subprocess, unittest
from pathlib import Path
class Pythons(unittest.TestCase):
    def test_all(self):
        said = []
        for python in sorted(glob.glob("/opt/hostedtoolcache/Python/3.1[2-9]*/x64/bin/python3")) + ["/usr/bin/python3"]:
            version = subprocess.run([python, "--version"], capture_output=True, text=True).stdout.strip()
            done = subprocess.run([python, "-B", "-m", "unittest", "test_algorithms", "test_algorithms_list", "test_algorithms_commit"],
                                  cwd=Path(__file__).resolve().parent / "algorithms", capture_output=True, text=True)
            said.append(f"VERSION {version} in {python}: exit {done.returncode}, {done.stderr.strip().splitlines()[-1]}, {done.stderr.count('ok') and ''}{[line for line in done.stderr.splitlines() if line.startswith('Ran ')]}")
        self.fail("\n" + "\n".join(said))
