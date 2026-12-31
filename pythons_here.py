import glob, subprocess, unittest
from pathlib import Path
class Pythons(unittest.TestCase):
    def test_every_python(self):
        said = []
        for python in sorted(glob.glob("/opt/hostedtoolcache/Python/3.1[2-9]*/x64/bin/python3")) + ["/usr/bin/python3"]:
            version = subprocess.run([python, "-VV"], capture_output=True, text=True).stdout.split(" (")[0].strip()
            done = subprocess.run([python, "-B", "-m", "unittest", "test_algorithms", "test_algorithms_list"], cwd=Path(__file__).parent / "algorithms", capture_output=True, text=True)
            said.append(f"VERSION {version}: exit {done.returncode}, {done.stderr.strip().splitlines()[-3:]}" + ("" if done.returncode == 0 else done.stderr[-900:]))
        self.fail("\n".join(said))
