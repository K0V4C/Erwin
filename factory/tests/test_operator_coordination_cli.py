"""CLI contract checks runnable on the read-only base without importing new modules."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from factory.operator.cli import main


class CoordinationCliTests(unittest.TestCase):
    def run_command(self, args, code):
        out = io.StringIO()
        with redirect_stdout(out):
            try:
                actual = main(args)
            except SystemExit as error:
                actual = error.code
        self.assertEqual(actual, code, out.getvalue())
        return json.loads(out.getvalue())

    def test_disabled_coordination_commands_do_not_open_state_or_read_stdin(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "untouched"
            with patch("sys.stdin", None), patch("subprocess.run", side_effect=AssertionError), \
                    patch("socket.socket", side_effect=AssertionError), patch("sqlite3.connect", side_effect=AssertionError):
                for args in (["tick", "--once"], ["complete-handoff"], ["ack-handoff"], ["stop", "--coordination"]):
                    with self.subTest(command=args[0]):
                        result = self.run_command([*args, "--state-dir", str(state)], 0)
                        self.assertEqual(result["mode"], "disabled")
                        self.assertEqual(result["writes"], 0)
                        self.assertFalse(state.exists())

    def test_local_boolean_and_explicit_mode_and_adapter_are_all_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "factory"
            directory.mkdir()
            config = {"escalation": {"owners": ["K0V4C", "TeodorDjelic"]}, "operator": {"enabled": True}}
            (directory / "config.json").write_text(json.dumps(config))
            args = ["tick", "--repo", tmp]
            with patch("subprocess.run", side_effect=AssertionError), patch("socket.socket", side_effect=AssertionError):
                self.assertEqual(self.run_command(args, 0)["mode"], "disabled")
                self.assertIn("local", self.run_command(args + ["--mode", "live"], 2)["reason"])
                for enabled in ("true", 1, True):
                    (directory / "config.local.json").write_text(json.dumps({"operator": {"enabled": enabled}}))
                    result = self.run_command(args + ["--mode", "live"], 2)
                    self.assertIn("monitor_cutover" if enabled is True else "boolean", result["reason"])
                (directory / "config.local.json").write_text('{"operator":{"enabled":true,"monitor_cutover":true}}')
                self.assertIn("adapter", self.run_command(args + ["--mode", "live"], 2)["reason"])
                self.assertEqual(self.run_command(args, 0)["mode"], "disabled")
                self.assertFalse((directory / "jobs").exists())
