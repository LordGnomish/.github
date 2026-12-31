"""A fact for a later card: can the check look at C itself? It only takes the language into SCANNED."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "code-scan"))
import code_scan  # noqa: E402

code_scan.SCANNED = code_scan.SCANNED | {"cpp"}
code_scan.LANGUAGES = {ending: "cpp" if language == "c-cpp" else language for ending, language in code_scan.LANGUAGES.items()}
event = Path(tempfile.mkdtemp(), "event.json")
event.write_text(json.dumps({"repository": {"private": False}}))
os.environ |= {"GITHUB_EVENT_PATH": str(event), "GITHUB_REF": "refs/heads/main"}
os.chdir(HERE.parent / "copy")
sys.argv = ["code_scan.py"]
print("ended with", int(code_scan.main()))
