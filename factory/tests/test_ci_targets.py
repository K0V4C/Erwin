"""Exercise the platform selector embedded in the actual workflow."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest

from test_factory import clean_git_env


class PlatformSelectionTests(unittest.TestCase):
    def test_factory_only_and_mixed_changes(self):
        workflow = Path(__file__).resolve().parents[2] / ".github/workflows/erwin-builds.yml"
        block = workflow.read_text(encoding="utf-8").split("id: select\n", 1)[1]
        code = textwrap.dedent(block.split("run: |\n", 1)[1].split("\n      - name:", 1)[0])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output = root / "outputs"
            env = clean_git_env({"GITHUB_OUTPUT": str(output), "GITHUB_EVENT_NAME": "pull_request"})

            def git(*args):
                return subprocess.check_output(
                    ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", *args],
                    cwd=root, env=env, text=True,
                ).strip()

            def select():
                output.write_text("")
                subprocess.run([sys.executable, "-c", code], cwd=root, env=env, check=True, capture_output=True)
                values = dict(line.split("=", 1) for line in output.read_text().splitlines())
                return values["factory_only"], {row["target"] for row in json.loads(values["matrix"])["include"]}

            git("init", "-q")
            (root / "app").mkdir()
            (root / "app/input").write_text("original")
            git("add", "app")
            git("commit", "-qm", "base")
            env["BASE_SHA"] = git("rev-parse", "HEAD")
            for path in ("factory/operator/cli.py", ".github/skills/pr-monitor/SKILL.md",
                         "docs/decisions.md", ".github/workflows/erwin-builds.yml"):
                (root / path).parent.mkdir(parents=True, exist_ok=True)
                (root / path).write_text("changed")
                git("add", path)
            git("commit", "-qm", "factory")
            common = {"android", "linux", "web", "windows"}
            self.assertEqual(select(), ("true", common))
            env["GITHUB_EVENT_NAME"] = "workflow_dispatch"
            self.assertEqual(select(), ("false", common | {"ios", "macos"}))
            env["GITHUB_EVENT_NAME"] = "pull_request"
            git("mv", "app/input", "factory/input")
            git("commit", "-qm", "also remove an app input")
            self.assertEqual(select(), ("false", common | {"ios", "macos"}))
            env["BASE_SHA"] = "0" * 40
            with self.assertRaises(subprocess.CalledProcessError):
                select()
            self.assertEqual(output.read_text(), "")
