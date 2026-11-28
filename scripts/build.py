"""Copy the runnable Python server and its static assets."""
from pathlib import Path
import shutil

root = Path(__file__).resolve().parents[1]
out = root / "dist/server"
out.mkdir(parents=True, exist_ok=True)
for name in ("backend", "drizzle", "frontend"):
    shutil.copytree(root/name, out/name, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
for name in ("server.py", "requirements.txt"):
    shutil.copy2(root/name, out/name)
