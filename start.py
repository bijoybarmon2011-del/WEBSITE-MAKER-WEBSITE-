
import os
import sys
import subprocess

port = os.environ.get("PORT", "5000")

subprocess.run(
    [
        sys.executable,
        "-m",
        "gunicorn",
        "app:app",
        "--bind",
        f"0.0.0.0:{port}",
        "--workers",
        "2",
        "--timeout",
        "120"
    ],
    check=True
)
