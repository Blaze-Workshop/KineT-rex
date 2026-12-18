"""The model server must not outlive kinetrex: a child tied with kt_job.bind() dies when its parent is killed the hard way (TerminateProcess: no atexit, no finally, no
close event: what Task Manager, a crashed terminal or a kill does), and without bind() it would have lived on (the control)."""
import os
import subprocess
import sys
import textwrap
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows job objects")

PARENT = textwrap.dedent("""
    import subprocess, sys, time
    sys.path.insert(0, {tools!r})
    import kt_job
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
    print(child.pid, kt_job.bind(child) if {bind} else "unbound", flush=True)
    time.sleep(600)
""")


def alive(pid):
    import psutil
    return psutil.pid_exists(pid)


def run_parent(bind):
    parent = subprocess.Popen([sys.executable, "-I", "-c", PARENT.format(tools=TOOLS, bind=bind)], stdout=subprocess.PIPE, text=True)
    pid, state = parent.stdout.readline().split()
    return parent, int(pid), state


def kill_tree(parent, child_pid):
    parent.kill()
    parent.wait(10)
    subprocess.run(["taskkill", "/PID", str(child_pid), "/F"], capture_output=True)


def test_a_bound_child_dies_with_its_parent():
    parent, child, state = run_parent(True)
    try:
        assert state == "True" and alive(child)
        parent.kill()
        parent.wait(10)
        for _ in range(80):
            if not alive(child):
                break
            time.sleep(0.1)
        assert not alive(child), "the child outlived its parent"
    finally:
        kill_tree(parent, child)


def test_without_bind_the_child_outlives_its_parent_which_is_the_bug_it_fixes():
    parent, child, state = run_parent(False)
    try:
        assert state == "unbound"
        parent.kill()
        parent.wait(10)
        time.sleep(1.5)
        assert alive(child)
    finally:
        kill_tree(parent, child)
