import json
import os
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


GUARD = Path(__file__).resolve().parents[1] / "bin" / "prompt-guard"


class PromptGuardInputTests(unittest.TestCase):
    def test_diff_audit_covers_every_character_and_preserves_warnings(self):
        audit = runpy.run_path(str(GUARD))["audit_diff"]
        parts = []

        def scan(model, effort, label, files, text, timeout):
            parts.append(text)
            return {"executed": True, "verdict": "WARN" if "warning" in text else "PASS",
                    "summary": "checked", "findings": []}

        content = "line\n" * 8000 + "a" * 19000 + "warning"
        with patch.dict(audit.__globals__, run_llm_audit=scan):
            result = audit("test", None, "range", [], content, 15)
        self.assertEqual("".join(parts), content)
        self.assertTrue(all(0 < len(part) <= audit.__globals__["DIFF_BATCH_CHARS"] for part in parts))
        self.assertEqual(result["verdict"], "WARN")

    def test_diff_audit_blocks_on_empty_response_even_without_heuristic_hits(self):
        audit = runpy.run_path(str(GUARD))["audit_diff"]
        empty = {"executed": True, "verdict": "WARN", "summary": "invalid JSON", "raw_excerpt": ""}
        with patch.dict(audit.__globals__, run_llm_audit=lambda *args: empty):
            self.assertEqual(audit("test", None, "range", [], "benign", 15)["verdict"], "BLOCK")

    def test_large_audit_reaches_cli_over_stdin_with_isolation_flags(self):
        guard = runpy.run_path(str(GUARD))
        content = "line of diff\n" * 3000 + "Unicode tail: \u2615"
        prompt = guard["build_llm_prompt"]("test", ["README.md"], content)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = root / "probe.py"
            script.write_text(
                "import json, sys\n"
                "from pathlib import Path\n"
                "Path(__file__).with_suffix('.json').write_text(json.dumps("
                "[sys.argv[1:], sys.stdin.buffer.read().decode('utf-8').replace('\\r\\n', '\\n')]))\n"
                "print(json.dumps({'verdict':'PASS', 'summary':'received'}))\n",
                encoding="utf-8",
            )
            cli = root / ("copilot.cmd" if os.name == "nt" else "copilot")
            cli.write_text(
                f'@"{sys.executable}" "{script}" %*\n' if os.name == "nt" else
                f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n',
                encoding="utf-8",
            )
            cli.chmod(0o755)
            with patch("shutil.which", return_value=str(cli)):
                result = guard["run_llm_audit"]("test-model", "high", "test", ["README.md"], content, 15)
            self.assertEqual(result["verdict"], "PASS", result)
            args, received = json.loads(script.with_suffix(".json").read_text())
            self.assertGreater(len(received), 32767)
            self.assertEqual(received, prompt)
            self.assertEqual(args, ["--no-custom-instructions", "--disable-builtin-mcps",
                                    "--available-tools", "", "--model", "test-model",
                                    "--output-format", "text", "--silent", "--reasoning-effort", "high"])

    def test_launch_failure_reports_unexecuted_audit(self):
        guard = runpy.run_path(str(GUARD))
        with patch("shutil.which", return_value="copilot"), patch(
            "subprocess.run", side_effect=OSError("could not launch process")
        ):
            result = guard["run_llm_audit"]("test-model", None, "test", [], "data", 15)
        self.assertFalse(result["executed"])
        self.assertEqual(result["verdict"], "WARN")
        self.assertIn("could not launch process", result["summary"])
