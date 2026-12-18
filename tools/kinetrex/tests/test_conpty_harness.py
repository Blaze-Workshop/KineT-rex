"""Standalone Windows ConPTY harness smoke test (verifies real pseudo-console output, input, and resize)."""
import os
import sys
import textwrap

import pytest

if sys.platform != "win32":
    pytest.skip("Windows ConPTY only", allow_module_level=True)

from conpty import ConPty  # noqa: E402


def test_conpty_renders_ui_and_handles_resize():
    tools_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    script = textwrap.dedent(
        """\
        import sys
        import kt_ui
        sys.stdout.write(kt_ui.section("KineT-rex ConPTY") + "\\n")
        sys.stdout.write("READY\\n")
        sys.stdout.flush()
        line = sys.stdin.readline().strip()
        sys.stdout.write(f"ECHO:{line}\\n")
        sys.stdout.flush()
        """
    )
    cmd = f'"{sys.executable}" -X utf8 -c "{script.replace(chr(34), chr(92) + chr(34))}"'
    env = {"PYTHONPATH": tools_dir, "PYTHONIOENCODING": "utf-8", "KT_COLOR": "off", "KT_GLYPHS": "ascii"}
    s = ConPty(cmd, cols=100, rows=24, env=env)
    try:
        rows = s.wait_for(lambda r: any("READY" in line for line in r), timeout=10.0)
        assert any("KineT-rex ConPTY" in line for line in rows)
        s.resize(80, 20)
        s.type_line("hello-conpty")
        rows = s.wait_for(lambda r: any("ECHO:hello-conpty" in line for line in r), timeout=10.0)
        assert any("ECHO:hello-conpty" in line for line in rows)
        assert s.wait_exit(5.0)
        assert s.exit_code() == 0
    finally:
        s.close()
