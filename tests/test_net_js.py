"""frontend/js/net.js: hidden tabs must not keep the server polling."""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")
def test_websocket_lifecycle_of_hidden_tabs():
    result = subprocess.run(
        ["node", str(ROOT / "tests" / "net_test.mjs")], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stdout + result.stderr
