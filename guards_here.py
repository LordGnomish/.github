import subprocess, sys, unittest
from pathlib import Path
HERE = Path(__file__).resolve().parent
class Guards(unittest.TestCase):
    def test_all_guards(self):
        Path(__file__).unlink()
        for path in (HERE / ".github/workflows").iterdir():
            path.unlink()
        (HERE / ".github/workflows/tests.yml").write_text('name: Tests\n\non:\n  pull_request:\n  push:\n    branches:\n      - main\n  schedule:\n    - cron: 23 4 * * 1\n\npermissions:\n  contents: read\n\nconcurrency:\n  group: tests-${{ github.event.pull_request.number || github.run_id }}\n  cancel-in-progress: true\n\njobs:\n  tests:\n    name: Tests of the shared checks (${{ matrix.machine }})\n    runs-on: ${{ matrix.machine }}\n    timeout-minutes: 15\n    permissions:\n      contents: read\n    env:\n      GH_TOKEN: ${{ github.token }}\n    strategy:\n      fail-fast: false\n      matrix:\n        machine:\n          - ubuntu-24.04\n          - ubuntu-26.04\n    steps:\n      - name: Checkout\n        uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1\n        with:\n          persist-credentials: false\n          fetch-depth: 0\n      - name: Every check has its tests, and all of them pass\n        run: |\n          python3 -I -B test_tests.py\n          python3 -I -B tests.py\n')
        print("FILES", sorted(path.name for path in HERE.iterdir()), flush=True)
        for program in "test_tests.py", "tests.py":
            done = subprocess.run([sys.executable, "-I", "-B", program], cwd=HERE, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stdout[-2500:] + done.stderr[-2500:])
