from __future__ import annotations

import hashlib
import subprocess

import pytest

from riskguard.config import LIVE_REQUIRED_KEYS, REPO_ROOT

# User-owned files. A change here must be deliberate.
PROTECTED = {
    "scripts/test_foundry.py": "8eb6c878b600be08e291c88d3cd5ff2f342ecbd9ad030733061de1e6c113e6a2",
    "scripts/test_langfuse.py": "ab4cdd7989e9126c9fb4b403510433d5204a2ce336a0276cb7b8c9b660a2ddb9",
    "docs/PRD.docx": "46e30f4384ed474bcdd00b04c564a7e078f39b79df5ebab7aa6a000b8043d56e",
}


@pytest.mark.parametrize("path", PROTECTED)
def test_protected_files_are_unchanged(path):
    assert hashlib.sha256((REPO_ROOT / path).read_bytes()).hexdigest() == PROTECTED[path]


def test_env_and_runtime_state_are_ignored():
    for path in (".env", "data/private/spend.db"):
        assert subprocess.run(["git", "check-ignore", "-q", path], cwd=REPO_ROOT).returncode == 0
    tracked = subprocess.run(
        ["git", "ls-files"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    ).stdout.splitlines()
    assert ".env" not in tracked


def test_env_example_lists_every_live_key():
    names = {
        line.split("=")[0] for line in (REPO_ROOT / ".env.example").read_text().splitlines()
        if "=" in line and not line.startswith("#")
    }  # fmt: skip
    assert set(LIVE_REQUIRED_KEYS) <= names


def test_no_leftover_compliance_domain_terms():
    terms = ("complianceguard", "800-171", "cmmc", "control_owner", "cg-0")
    for path in (REPO_ROOT / "riskguard").rglob("*.py"):
        text = path.read_text().lower()
        assert not [t for t in terms if t in text], path
