"""pytest for the kinetrex CLI:  python -X utf8 -m pytest tools/kinetrex/tests   (needs: pip install -r tools/kinetrex/tests/requirements.txt)

The older test files are scripts (they check as they run and end with sys.exit), so pytest does not import them: test_suites.py runs each one in its own
process and fails when it does."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

SCRIPTS = ["test_chat_code.py", "test_chat_flow.py", "test_chat_markdown.py", "test_chat_pinned.py", "test_chat_smooth.py", "test_chat_think.py",
           "test_chat_width.py", "test_chat_working.py", "test_code_lexers.py", "test_dino.py"]
collect_ignore = list(SCRIPTS)
