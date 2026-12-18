"""the script-style suites (one process each, as `python -X utf8 -I <file>` runs them): a FAIL line or a non-zero exit fails the test"""
import os
import subprocess
import sys

import pytest

from conftest import HERE, SCRIPTS


@pytest.mark.parametrize("script", SCRIPTS)
def test_script_suite(script):
    env = {k: v for k, v in os.environ.items() if k != "NO_COLOR"}
    r = subprocess.run([sys.executable, "-X", "utf8", "-I", os.path.join(HERE, script)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=600, env=env)
    fails = [line for line in r.stdout.splitlines() if line.startswith("FAIL")]
    assert r.returncode == 0 and not fails, "\n".join(fails) + "\n" + r.stdout[-3000:] + r.stderr[-3000:]
