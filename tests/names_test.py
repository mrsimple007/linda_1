"""No undefined names anywhere in Linda (pyflakes). A function lost in an edit (like /inbox once) fails here, before
any user finds it. Run: python tests/names_test.py"""
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
files = [str(p) for p in (ROOT / "linda").rglob("*.py")] + [str(p) for p in ROOT.glob("*.py")]
out = subprocess.run([sys.executable, "-m", "pyflakes", *files], capture_output=True, text=True).stdout
bad = [l for l in out.splitlines() if re.search(r"undefined name '", l)]
assert not bad, "\n".join(bad)
print(f"no undefined names in {len(files)} files")
