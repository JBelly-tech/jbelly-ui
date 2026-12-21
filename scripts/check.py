#!/usr/bin/env python3
"""Every check of this repository, in one command, on your own machine. There is no CI service.

Run it before every push. It runs all the checks even after one failed, prints a table, and says
SKIP, never pass, for a check this machine cannot run. It leaves the working tree as it found it,
except for the two generated outputs, `dist/` and `assets/tokens.json`, which it rebuilds in order
to compare them.

Needs Python 3.9+, and for the pages: `pip install "playwright>=1.44" pyyaml`, then
`python -m playwright install chromium`. An older Playwright brings a Chromium without the form of
`startViewTransition` the demos call, and the smoke test then fails on a console error.

Usage: python scripts/check.py [--offline] [--external]
  --offline   leave out the check of this project's published links, which reads the live site
  --external  also report dead links to other people's sites; never a failure
Exit 1 if any check failed, 2 if one was skipped and none failed.
"""
import argparse
import importlib.metadata
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import traceback

ROOT = pathlib.Path(__file__).resolve().parent.parent
SKILL = "skills/jbelly-ui"
TOOLS = SKILL + "/scripts/"
SKIPPED = "skipped"
SITE_VARIANTS = ",#dark=1,#theme=theme-editorial,#theme=theme-clinic&dark=1,#lang=ar,#lang=ar&dark=1"


def capture(*command):
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run(command, cwd=ROOT, env=env, text=True, encoding="utf-8", errors="replace",
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


def sh(*command, quiet=False):
    """Run one command from the root. True when it exits with 0; its output is shown when it does not."""
    done = capture(*command)
    if done.returncode != 0 or not quiet:
        print(done.stdout.rstrip())
    if done.returncode != 0:
        print("    exit %d: %s" % (done.returncode, " ".join(command)))
    return done.returncode == 0


def py(script, *arguments, quiet=False):
    return sh(sys.executable, script, *arguments, quiet=quiet)


def every(results):
    """All of them run, then the verdict: a generator inside all() would stop at the first failure."""
    return all(list(results))


def shells():
    return sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / SKILL / "assets").glob("*-shell.html"))


def tree():
    return subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, text=True,
                          stdout=subprocess.PIPE, check=True).stdout


def frontmatter():
    text = (ROOT / SKILL / "SKILL.md").read_text(encoding="utf-8")
    block = re.search(r"^---\n(.*?)\n---", text, re.S).group(1)
    name = re.search(r"^name:\s*(.+)$", block, re.M).group(1).strip()
    description = re.search(r"^description:\s*(.+)$", block, re.M).group(1).strip()
    problems = []
    if name != "jbelly-ui":
        problems.append("the name is " + name)
    if "license:" not in block:
        problems.append("license missing in the frontmatter")
    if len(description) > 1024:
        problems.append("the description is over 1,024 characters")
    if text.count("\n") >= 500:
        problems.append("SKILL.md is over 500 lines")
    if len(text) // 4 >= 5000:
        problems.append("SKILL.md is over about 5,000 tokens")
    for problem in problems:
        print("    " + problem)
    return not problems


def help_screens():
    before = tree()
    scripts = sorted(list((ROOT / TOOLS).glob("*.py")) + list((ROOT / "scripts").glob("*.py")))
    ok = every(py(p.relative_to(ROOT).as_posix(), "--help", quiet=True) for p in scripts)
    if tree() != before:
        print("    a --help changed the working tree:\n" + tree())
        ok = False
    return ok


def lint_and_preflight():
    pages = shells() + ["index.html", SKILL + "/references/tokens.css"]
    return every([py(TOOLS + "lint_tokens.py", SKILL, quiet=True),
                  py(TOOLS + "lint_tokens.py", "index.html", quiet=True)]
                 + [py(TOOLS + "preflight.py", page, quiet=True) for page in pages])


def state():
    """What was checked: the commit, and how many files differ from it."""
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True,
                            stdout=subprocess.PIPE, check=True).stdout.strip()
    return "commit %s, %d uncommitted file(s)" % (commit, len(tree().splitlines()))


def generated():
    paths = ["dist", SKILL + "/assets/tokens.json"]
    if not every([py(TOOLS + "build_dist.py", quiet=True), py(TOOLS + "export_tokens.py", quiet=True)]):
        return False
    # `git diff` says nothing of a file git does not know, such as a new one in dist/ nobody committed.
    new = subprocess.run(["git", "ls-files", "--others", "--exclude-standard", "--", *paths], cwd=ROOT,
                         text=True, stdout=subprocess.PIPE, check=True).stdout.split()
    for path in new:
        print("    generated and not committed: " + path)
    return sh("git", "diff", "--exit-code", "--stat", "--", *paths, quiet=True) and not new


def page_from_spec():
    with tempfile.TemporaryDirectory() as folder:
        page = str(pathlib.Path(folder) / "page.html")
        return (py(TOOLS + "build-screen.py", SKILL + "/assets/spec.example.json", page, quiet=True)
                and every([py(TOOLS + "lint_tokens.py", page, quiet=True),
                           py(TOOLS + "preflight.py", page, quiet=True),
                           py(TOOLS + "lint_motion.py", page, "--quiet", quiet=True)]))


def installer():
    with tempfile.TemporaryDirectory() as folder:
        target = str(pathlib.Path(folder) / "skills")
        if os.name == "nt":
            shell = shutil.which("pwsh") or shutil.which("powershell")
            command = [shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "install.ps1",
                       "-Agent", "custom", "-Dest", target]
        else:
            command = ["./install.sh", "custom", target]
        return sh(*command, quiet=True) and (pathlib.Path(target) / "jbelly-ui" / "SKILL.md").is_file()


def rendered(check):
    """A check that opens pages: without a browser it is skipped, which is not a pass."""
    def run():
        try:
            import playwright.sync_api  # noqa: F401
            import yaml  # noqa: F401
        except ImportError as missing:
            print("    needs " + str(missing.name))
            return SKIPPED
        version = importlib.metadata.version("playwright")
        if tuple(int(n) for n in version.split(".")[:2]) < (1, 44):
            print("    needs playwright 1.44 or newer, this machine has " + version)
            return SKIPPED
        return check()
    return run


def themes():
    return every(py(TOOLS + "verify_theme.py", page, quiet=True) for page in shells() + ["index.html"])


def own_site():
    return every([py(TOOLS + "verify_page.py", "index.html", "--variants", SITE_VARIANTS, quiet=True),
                  py(TOOLS + "check_controls.py", "index.html", quiet=True)])


def controls():
    return every(py(TOOLS + "check_controls.py", page, quiet=True) for page in shells())


def smoke():
    """A step the smoke test left out makes the whole of it a skip: it passes over them in silence."""
    done = capture(sys.executable, "tests/smoke.py")
    left_out = [line for line in done.stdout.splitlines() if line.startswith("[SKIP]")]
    print("\n".join(left_out) if done.returncode == 0 else done.stdout.rstrip())
    return False if done.returncode != 0 else SKIPPED if left_out else True


def guarded(check):
    """A check that breaks is a failed check, and the ones after it still run."""
    try:
        return check()
    except Exception:
        traceback.print_exc(file=sys.stdout)
        return False


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--offline", action="store_true", help="leave out this project's published links")
    ap.add_argument("--external", action="store_true", help="also report dead links to other sites")
    args = ap.parse_args()

    checks = [
        ("skill frontmatter and size limits", frontmatter),
        ("every script answers --help and does nothing else", help_screens),
        ("token lint and pre-flight on every shipped page", lint_and_preflight),
        ("dist/ and tokens.json match the sources", generated),
        ("a page builds from a spec and passes the same checks", page_from_spec),
        ("the installer copies the skill", installer),
        ("every shipped demo reads in every personality, light and dark", rendered(themes)),
        ("the project's own site passes the project's own checks", rendered(own_site)),
        ("every control in every shipped demo does something", rendered(controls)),
        ("smoke test: build, render, verify", rendered(smoke)),
        ("every link this project publishes resolves",
         lambda: SKIPPED if args.offline else py("scripts/check_links.py", quiet=True)),
    ]
    results = []
    print(state())
    for name, check in checks:
        print("--- " + name, flush=True)
        outcome = guarded(check)
        results.append((name, "SKIP" if outcome == SKIPPED else "pass" if outcome else "FAIL"))
    if args.external:
        print("--- links to other people's sites (reported, never a failure)")
        py("scripts/check_links.py", "--external")

    print("\n" + state())
    for name, verdict in results:
        print(verdict + "  " + name)
    verdicts = [verdict for _, verdict in results]
    return 1 if "FAIL" in verdicts else 2 if "SKIP" in verdicts else 0


if __name__ == "__main__":
    sys.exit(main())
