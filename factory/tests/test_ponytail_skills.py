"""Contract and security tests for Erwin's vendored Ponytail skills."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILLS_DIR = REPO_ROOT / ".github" / "skills"
PROMPT_GUARD_PATH = REPO_ROOT / "factory" / "bin" / "prompt-guard"

PINNED_UPSTREAM_URL = "https://github.com/DietrichGebert/ponytail"
PINNED_COMMIT_SHA = "4b36f09c2754e7663f93afe1ee8b79b684e59356"

VENDORED_SKILLS = (
    "ponytail",
    "ponytail-review",
    "ponytail-audit",
    "ponytail-debt",
    "ponytail-help",
)

EXCLUDED_SKILLS = (
    "ponytail-task-to-pr",
    "ponytail-gain",
)

DISALLOWED_SCRIPT_SUFFIXES = {".js", ".mjs", ".cjs", ".sh"}

MODIFIED_INSTRUCTION_FILES = (
    "AGENTS.md",
    ".github/skills/factory/SKILL.md",
    ".github/agents/spec-writer.md",
    ".github/agents/builder.md",
    ".github/agents/reviewer-code.md",
)

GIT_ENV_KEYS = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
)


def parse_frontmatter(text: str, path: Path) -> tuple[dict[str, str], str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise AssertionError(f"{path} must start with YAML frontmatter '---' on line 1")

    end_index = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_index = idx
            break
    if end_index is None:
        raise AssertionError(f"{path} is missing closing YAML frontmatter '---'")

    metadata: dict[str, str] = {}
    for raw_line in lines[1:end_index]:
        if not raw_line.strip():
            continue
        if ":" not in raw_line:
            raise AssertionError(f"{path} has malformed frontmatter line: {raw_line!r}")
        key, value = raw_line.split(":", 1)
        metadata[key.strip()] = value.strip()

    body = "\n".join(lines[end_index + 1 :])
    return metadata, body


def load_prompt_guard_module():
    loader = importlib.machinery.SourceFileLoader("erwin_prompt_guard", str(PROMPT_GUARD_PATH))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load prompt-guard module from {PROMPT_GUARD_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PonytailSkillsContractTests(unittest.TestCase):
    def test_vendored_skills_frontmatter_provenance_and_license(self) -> None:
        license_path = SKILLS_DIR / "ponytail" / "LICENSE"
        self.assertTrue(license_path.is_file(), f"Missing MIT license at {license_path}")
        license_bytes = license_path.read_bytes()
        self.assertNotIn(b"\r", license_bytes, f"{license_path} must use LF line endings")
        license_text = license_bytes.decode("utf-8")
        self.assertIn("MIT License", license_text)
        self.assertIn("DietrichGebert", license_text)

        for skill_name in VENDORED_SKILLS:
            skill_path = SKILLS_DIR / skill_name / "SKILL.md"
            self.assertTrue(skill_path.is_file(), f"Missing vendored skill: {skill_path}")
            raw_bytes = skill_path.read_bytes()
            self.assertNotIn(b"\r", raw_bytes, f"{skill_path} must use LF line endings")
            text = raw_bytes.decode("utf-8")

            frontmatter, body = parse_frontmatter(text, skill_path)
            self.assertEqual(frontmatter.get("name"), skill_name)
            description = frontmatter.get("description", "")
            self.assertTrue(
                description and description not in {">", "|", ">-", "|-"},
                f"{skill_path} must define a non-empty single-line description",
            )
            self.assertNotIn("<!--", text, f"{skill_path} must not contain HTML comments")
            self.assertIn(PINNED_UPSTREAM_URL, body)
            self.assertIn(PINNED_COMMIT_SHA, body)
            self.assertIn(".github/skills/ponytail/LICENSE", body)

    def test_excluded_skills_and_hook_scripts_absent(self) -> None:
        for excluded in EXCLUDED_SKILLS:
            self.assertFalse(
                (SKILLS_DIR / excluded).exists(),
                f"Excluded upstream skill must not exist: {excluded}",
            )

        for skill_dir in SKILLS_DIR.glob("ponytail*"):
            for path in skill_dir.rglob("*"):
                if path.is_file():
                    self.assertNotIn(
                        path.suffix.lower(),
                        DISALLOWED_SCRIPT_SUFFIXES,
                        f"Disallowed executable/hook script under ponytail skills: {path}",
                    )

        help_text = (SKILLS_DIR / "ponytail-help" / "SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("| **ponytail-task-to-pr**", help_text)
        self.assertNotIn("| **ponytail-gain**", help_text)
        self.assertNotIn("~/.config/ponytail", help_text)
        self.assertNotIn("/plugin marketplace", help_text)

    def test_modified_agent_and_orchestrator_frontmatter_intact(self) -> None:
        expectations = {
            ".github/skills/factory/SKILL.md": ("factory", False),
            ".github/agents/spec-writer.md": ("spec-writer", True),
            ".github/agents/builder.md": ("builder", True),
            ".github/agents/reviewer-code.md": ("reviewer-code", True),
        }
        for rel_path, (expected_name, requires_model) in expectations.items():
            full_path = REPO_ROOT / rel_path
            text = full_path.read_text(encoding="utf-8")
            frontmatter, _ = parse_frontmatter(text, full_path)
            self.assertEqual(frontmatter.get("name"), expected_name)
            self.assertTrue(frontmatter.get("description"), f"{rel_path} missing description")
            if requires_model:
                self.assertTrue(frontmatter.get("model"), f"{rel_path} missing model")

    def test_prompt_guard_heuristics_pass_on_all_changed_files_and_full_repo(self) -> None:
        prompt_guard = load_prompt_guard_module()

        files_to_scan = [
            SKILLS_DIR / "ponytail" / "LICENSE",
            *(SKILLS_DIR / name / "SKILL.md" for name in VENDORED_SKILLS),
            *(REPO_ROOT / rel for rel in MODIFIED_INSTRUCTION_FILES),
        ]
        for file_path in files_to_scan:
            text = file_path.read_text(encoding="utf-8")
            findings = prompt_guard.run_heuristics(text)
            self.assertEqual(
                findings,
                [],
                f"prompt-guard heuristic findings in {file_path}: {findings}",
            )

        clean_env = {k: v for k, v in os.environ.items() if k not in GIT_ENV_KEYS}
        proc = subprocess.run(
            [
                sys.executable,
                str(PROMPT_GUARD_PATH),
                "--repo",
                str(REPO_ROOT),
                "--full",
                "--heuristic-only",
                "--json",
            ],
            capture_output=True,
            text=True,
            check=False,
            env=clean_env,
        )
        self.assertEqual(proc.returncode, 0, f"prompt-guard failed: {proc.stderr}\n{proc.stdout}")
        payload = json.loads(proc.stdout)
        self.assertEqual(payload.get("verdict"), "PASS", f"Unexpected verdict: {payload}")
        self.assertEqual(payload.get("heuristic_findings"), [], f"Unexpected findings: {payload}")


if __name__ == "__main__":
    unittest.main()
