"""Create per-package commits and render their links for the automated PR."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from update import render_report


def commit_updates(rows, repo_url):
    links = {}
    for package, _, status, detail in rows:
        if status != "Updated":
            continue
        version = detail.split(" → ")[1]
        subject = f"upg({package}): update to {version}"
        subprocess.run(["git", "commit", "--only", "-m", subject, "--",
                        f"{package}/PKGBUILD", f"{package}/.SRCINFO"], check=True)
        sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
        links[package] = (sha, f"{repo_url}/commit/{sha}")
    return links


def published_links(rows, commits):
    # Repeat runs can reuse the existing PR branch with different commit IDs.
    links = {}
    for commit in commits:
        match = re.match(r"upg\(([^)]+)\): update to (\S+)", commit["commit"]["message"])
        if match:
            links[match.groups()] = (commit["sha"], commit["html_url"])
    return {pkg: links[pkg, detail.split(" → ")[1]]
            for pkg, _, status, detail in rows if status == "Updated"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["commit", "published"])
    parser.add_argument("results", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    rows = json.loads(args.results.read_text())
    repo = f"{os.environ['GITHUB_SERVER_URL']}/{os.environ['GITHUB_REPOSITORY']}"
    if args.mode == "commit":
        links = commit_updates(rows, repo)
    else:
        links = published_links(rows, (commit for page in json.load(sys.stdin) for commit in page))
    logs = f"{repo}/actions/runs/{os.environ['GITHUB_RUN_ID']}/attempts/{os.environ['GITHUB_RUN_ATTEMPT']}"
    args.report.write_text(render_report(rows, links=links) + f"\n[View workflow logs]({logs})\n")
