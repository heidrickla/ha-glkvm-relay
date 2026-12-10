"""Exercise the image script against synthetic Docker responses."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCKER_STUB = r"""#!/usr/bin/env python3
import os
import sys
from pathlib import Path

command, *args = sys.argv[1:]
learned = Path(os.environ["RELAY_TEST_STATE"])
mode = os.environ["RELAY_TEST_LOG_MODE"]
if command == "logs":
    if mode == "unreadable":
        print("synthetic private log text", file=sys.stderr)
        sys.exit(1)
    if mode == "leak":
        print("test-token-1")
    if learned.exists():
        print("TURN peers learned from registered KVMs: 192.0.2.20")
    sys.stdout.flush()
    for _ in range(1024):
        sys.stdout.write("x" * 1024 + "\n")
elif command == "inspect":
    print("192.0.2.20" if args[-1].endswith("-peer") else "192.0.2.21")
elif command == "exec":
    if args[0] == "-i":
        sys.exit(0)
    cmd = args[1]
    if cmd == "cat":
        print("synthetic-turn-value")
    elif cmd == "sqlite3":
        learned.touch()
    elif cmd == "sh":
        print("Total lost packets 0 " if learned.exists() else "no relay")
    else:
        sys.exit(2)
elif command not in {"run", "create", "cp", "start", "rm"}:
    sys.exit(2)
"""


class ImageLogsTests(unittest.TestCase):
    def run_image(self, mode: str) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory() as directory:
            tools = Path(directory)
            for name, content in (("docker", DOCKER_STUB), ("sleep", "#!/bin/sh\nexit 0\n")):
                executable = tools / name
                executable.write_text(content, encoding="utf-8")
                executable.chmod(0o700)
            env = {
                "PATH": f"{tools}{os.pathsep}{os.defpath}",
                "TMPDIR": directory,
                "RELAY_TEST_LOG_MODE": mode,
                "RELAY_TEST_STATE": str(tools / "peer-learned"),
            }
            return subprocess.run(
                ["bash", "tests/run_image.sh", "synthetic-image:ci"],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )

    def test_peer_match_at_the_start_of_a_long_log_is_seen(self) -> None:
        result = self.run_image("clean")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("TURN relays to 192.0.2.20 once a KVM has registered", result.stdout)

    def test_early_marker_in_long_log_fails_without_echoing_it(self) -> None:
        result = self.run_image("leak")
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("FAIL: a credential reached the log", output)
        self.assertNotIn("test-token-1", output)

    def test_unavailable_log_fails_without_echoing_output(self) -> None:
        result = self.run_image("unreadable")
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("FAIL: could not read the relay log", output)
        self.assertNotIn("synthetic private log text", output)
