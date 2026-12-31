"""Look for private values in the public demo before it is published.

Compares the demo's source, export and Git history with the real profile and the
real database. The lists stay on this Mac: findings name the kind of value and
the place, never the value.

Run from backend/: uv run python ../scripts/check_demo.py
"""

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402

from app.db import SessionLocal  # noqa: E402
from app.models import DiscoveredJob, Job  # noqa: E402
from app.services.profile import load_profile  # noqa: E402

DEMO = Path(os.environ.get("CAREERPILOT_DEMO", ROOT.parent / "careerpilot-demo")).resolve()
PORTFOLIO = "https://hithesh54.github.io/"  # the only personal link the demo may hold
SKIP = {"node_modules", ".next", ".git"}
EXPECTED = re.compile(
    r"^(src/.+\.(tsx?|css)|scripts/[\w-]+\.mjs|\.github/workflows/pages\.yml|README\.md|LICENSE|\.gitignore"
    r"|package(-lock)?\.json|tsconfig\.json|next\.config\.ts|eslint\.config\.mjs|out/.+|next-env\.d\.ts)$"
)


def private_values() -> dict[str, set[str]]:
    profile = load_profile()
    digits = re.sub(r"\D", "", profile.phone or "")
    values = {
        "profile name": {profile.name},
        "profile contact": {profile.email, profile.phone, digits[-10:], *profile.links},
        "profile school": {profile.education.school},
        "profile fact": {f.id for f in profile.facts if re.search(r"[-_\d]", f.id)} | {f.text for f in profile.facts},
        "profile project or employer": {f.title for f in profile.facts if f.kind in ("project", "employment")},
        # A one-word id such as "resume" says nothing private.
        "profile source": {s.id for s in profile.sources if re.search(r"[-_\d]", s.id)} | {s.description for s in profile.sources},
    }
    with SessionLocal() as session:
        jobs = session.execute(select(Job.employer, Job.job_url, Job.apply_url)).all()
        found = session.execute(select(DiscoveredJob.employer, DiscoveredJob.url)).all()
    values["real employer"] = {row[0] for row in (*jobs, *found)}
    values["real posting link"] = {link for row in jobs for link in row[1:]} | {row[1] for row in found}
    return {kind: {v.strip() for v in group if v and len(v.strip()) > 3} for kind, group in values.items()}


def texts():
    for path in sorted(DEMO.rglob("*")):
        name = path.relative_to(DEMO)
        if path.is_file() and not SKIP & set(name.parts):
            yield str(name), path.read_bytes().decode("utf-8", "ignore")
    if (DEMO / ".git").exists():
        git = ["git", "-C", str(DEMO)]
        yield "Git history", subprocess.run(
            [*git, "log", "--all", "-p", "--format=%B"], capture_output=True, check=True
        ).stdout.decode("utf-8", "ignore")
        emails = subprocess.run(
            [*git, "log", "--all", "--format=%ae%n%ce"], capture_output=True, check=True, text=True
        ).stdout.split()
        if any(not e.endswith("noreply.github.com") for e in emails):
            yield "Git author", "PUBLIC-EMAIL"


def main() -> None:
    patterns = {
        kind: re.compile("|".join(rf"(?<!\w){re.escape(v)}(?!\w)" for v in sorted(group, key=len, reverse=True)))
        for kind, group in private_values().items()
        if group
    }
    patterns["local address"] = re.compile(r"/Volumes/|/Users/\w|:8000\b|:11434\b|postgres(ql)?://")
    patterns["personal email in a commit"] = re.compile("^PUBLIC-EMAIL$")
    # The demo's own check holds search patterns that look like local addresses.
    checker = DEMO / "scripts/check-export.mjs"
    rules = re.findall(r'^  "[a-z ]+": (/.+/i?),$', checker.read_text(), re.M) if checker.exists() else []
    problems, count = [], 0
    for name, text in texts():
        count += 1
        if not name.startswith("Git ") and not EXPECTED.match(name):
            problems.append(f"{name}: unexpected file")
        text = text.replace(PORTFOLIO, "")
        for rule in rules:
            text = text.replace(rule, "")
        for kind, pattern in patterns.items():
            if hit := pattern.search(text):
                problems.append(f"{name}, line {text.count(chr(10), 0, hit.start()) + 1}: {kind}")
    print("\n".join(problems) or f"Checked {count} places. No private values found.")
    sys.exit(bool(problems))


if __name__ == "__main__":
    main()
