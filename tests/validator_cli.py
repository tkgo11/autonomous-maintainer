import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def assert_validator(
    script: Path,
    *args: str | Path,
    exit_code: int = 0,
    stdout: str = "",
    stderr: str = "",
) -> None:
    result = subprocess.run(
        [sys.executable, str(script), *map(str, args)],
        cwd=script.parent.parent,
        capture_output=True,
        encoding="utf-8",
        timeout=5,
    )
    assert (result.returncode, result.stdout, result.stderr) == (exit_code, stdout, stderr)
