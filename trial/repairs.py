"""Which findings go away with a small repair: repairs.py REPOSITORY. It changes the copy, commits it, and starts the check."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
COPY = HERE.parent / "copy"
LOWEST = "minimum_version = ssl.TLSVersion.TLSv1_3"
CHANGES = {
    "cave-smart-home": [
        ("deploy/check/then_answers.py", "            TLS = ssl.create_default_context(cafile=certificate)\n", f"            context = ssl.create_default_context(cafile=certificate)\n            context.{LOWEST}\n            TLS = context\n"),
        ("deploy/check/then_answers.py", "            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)\n", f"            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)\n            context.{LOWEST}\n"),
        ("deploy/check/then_lamps.py", '    TLS = ssl.create_default_context(cafile="/etc/caddy/home.crt")\n', f'    context = ssl.create_default_context(cafile="/etc/caddy/home.crt")\n    context.{LOWEST}\n    TLS = context\n'),
        ("deploy/check/then_settled.py", 'os.O_RDWR | os.O_CREAT, 0o644)', 'os.O_RDWR | os.O_CREAT, 0o600)'),
        ("house/tests/link.rs", '''    for secret in [m1.as_str(), p1.as_str(), "mira", "key-", "123456"] {
        assert!(!d.contains(secret), "no {secret} in the debug: {d}");
''', '''    for word in [m1.as_str(), p1.as_str(), "mira", "key-", "123456"] {
        assert!(!d.contains(word), "no {word} in the debug: {d}");
'''),
        ("house/tests/ticket.rs", '''    for secret in [tix(0), tix(1), "secret-address".to_owned(), "secret-session".to_owned()] {
        want(!two.contains(&secret), format!("debug leaks '{secret}': '{two}'"))?;
''', '''    for word in [tix(0), tix(1), "secret-address".to_owned(), "secret-session".to_owned()] {
        want(!two.contains(&word), format!("debug leaks '{word}': '{two}'"))?;
'''),
    ],
    "cave-smart-home-blood": [("research/hue-runtime-api/test_native_api.py", '    client_ctx=ssl.create_default_context(cafile=str(d/"api.pem"))\n', '    client_ctx=ssl.create_default_context(cafile=str(d/"api.pem"));client_ctx.minimum_version=ssl.TLSVersion.TLSv1_3\n')],
}
for path, old, new in CHANGES[sys.argv[1]]:
    text = (COPY / path).read_text()
    print(path, "fits" if text.count(old) == 1 else f"does not fit: {text.count(old)}", flush=True)
    (COPY / path).write_text(text.replace(old, new))
git = ["git", "-C", COPY, "-c", "user.name=x", "-c", "user.email=x@example.com"]
subprocess.run([*git, "commit", "-q", "-a", "-m", "x"], check=True)
event = Path(tempfile.mkdtemp(), "event.json")
event.write_text(json.dumps({"repository": {"private": False}}))
environment = os.environ | {"GITHUB_EVENT_PATH": str(event), "GITHUB_REF": "refs/heads/main"}
done = subprocess.run([sys.executable, "-I", HERE.parent / "code-scan" / "code_scan.py"], cwd=COPY, env=environment, check=False)
print("ended with", done.returncode)
