"""Offline regression tests for the updater. Run with python -B -m unittest discover -s .github/scripts."""

from contextlib import chdir, redirect_stdout
import io
import json
import shutil
from pathlib import Path
import subprocess
import tempfile
import tomllib
import unittest
from unittest.mock import patch

import update
import package_commits


class UpdateTests(unittest.TestCase):
    def setUp(self):
        work = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(chdir(work))
        self.pkg = Path("demo")
        self.pkg.mkdir()
        (self.pkg / "PKGBUILD").write_text("pkgver=1.0\npkgrel=4\nsource=(https://example.org/$pkgver.deb)\n")
        (self.pkg / ".SRCINFO").write_text("source = https://example.org/1.0.deb\n")
        (self.pkg / ".nvchecker.toml").write_text('[demo]\nsource="github"\nprefix="v"\nuse_max_release=true\n')

    def test_channels_filter_before_selecting(self):
        def checker(directory, *args, **kwargs):
            settings = tomllib.loads(Path(args[-1]).read_text())["demo"]
            if not settings["include_prereleases"]:
                self.assertRegex("v2.0-beta.1", settings["exclude_regex"])
                self.assertNotRegex("v1.2", "^" + settings["exclude_regex"])
                version = "1.2"
            else:
                version = "2.0-beta.1"
            return json.dumps({"name": "demo", "version": version})

        with patch.object(update, "run", checker):
            self.assertEqual(update.check(self.pkg, "stable")[0], "1.2")
            self.assertEqual(update.check(self.pkg, "prerelease")[0], "2.0-beta.1")

    def test_no_result_or_untrusted_version(self):
        for output in ("", "bad json", '{"name":"demo","version":"$(false)"}'):
            with patch.object(update, "run", return_value=output), self.assertRaises(ValueError):
                update.check(self.pkg, "stable")

    def test_prerelease_to_final_and_no_downgrade(self):
        (self.pkg / "PKGBUILD").write_text("pkgver=2.0beta.1\n")
        for version, expected in [("1.9", "Held"), ("2.0-beta.1", "Current"), ("2.0", "Available")]:
            result = update.update(self.pkg, [], (version, "", False), True)
            self.assertEqual(result[0], expected)

    def test_reject_html_download(self):
        (self.pkg / "asset.deb").write_text("<html>not a binary</html>")
        with self.assertRaisesRegex(ValueError, "Unexpected download"):
            update.validate_downloads(self.pkg, {"PKGBUILD", ".SRCINFO", ".nvchecker.toml"})

    def test_report_groups_results_and_escapes_errors(self):
        report = update.render_report([
            ("same", "stable", "Current", "1.0"),
            ("older", "stable", "Held", "2.0 → 1.0 (not newer in pacman)"),
            ("bad", "stable", "Failed", "404 | <html>"),
            ("demo", "prerelease", "Updated", "1.0 → 2.0rc1"),
        ])
        self.assertIn("1 updated · 1 failed · 1 held · 1 current", report)
        self.assertIn("`demo` | prerelease | <code>1.0 → 2.0rc1", report)
        self.assertIn("404 &#124; &lt;html&gt;", report)
        self.assertIn("not newer in pacman", report)
        self.assertLess(report.index("### Failed"), report.index("<details>"))
        self.assertIn("`same`", report.split("<details>")[1].split("</details>")[0])

    def test_preview_does_not_claim_updates_were_applied(self):
        report = update.render_report([("demo", "stable", "Available", "1 → 2")], True)
        self.assertIn("1 available · 0 failed", report)
        self.assertNotIn("### Failed", report)
        self.assertNotIn("Updated", report)

    def test_package_commits_and_reused_branch_links(self):
        for name in ("second", "broken"):
            shutil.copytree(self.pkg, name)
        git = lambda *args: update.run(Path.cwd(), "git", *args).strip()
        git("init", "-q")
        git("config", "user.name", "Test")
        git("config", "user.email", "test@example.org")
        git("config", "commit.gpgsign", "false")
        git("add", ".")
        git("commit", "-qm", "baseline")
        base = git("rev-parse", "HEAD")
        rows = [("demo", "stable", "Updated", "1.0 → 2.0"),
                ("broken", "stable", "Failed", "checksum failure"),
                ("second", "prerelease", "Updated", "1.0 → 3.0rc1")]
        for name, _, _, _ in rows:
            for file in ["PKGBUILD", ".SRCINFO"]:
                Path(name, file).write_text("changed")
        links = package_commits.commit_updates(rows, "https://github.com/test/repo")
        self.assertEqual(git("rev-list", "--count", f"{base}..HEAD"), "2")
        self.assertEqual(set(links), {"demo", "second"})
        report = update.render_report(rows, links=links)
        self.assertIn("Previous → New | Commit |", report)
        for name, (sha, url) in links.items():
            paths = git("show", "--format=", "--name-only", sha).splitlines()
            self.assertEqual(paths, [f"{name}/.SRCINFO", f"{name}/PKGBUILD"])
            self.assertIn(f"[`{sha[:7]}`]({url})", report)
        self.assertIn("checksum failure", report)
        published = [{"sha": "123456789", "html_url": "https://example.org/" + name,
                      "commit": {"message": git("show", "-s", "--format=%s", sha)}}
                     for name, (sha, _) in reversed(links.items())]
        refreshed = package_commits.published_links(rows, published)
        for name in links:
            self.assertEqual(refreshed[name], ("123456789", "https://example.org/" + name))
        self.assertEqual(package_commits.commit_updates(rows[1:2], "unused"), {})

    def test_partial_failure_keeps_only_valid_pair(self):
        for pkg in ("broken", "pinned", "missing"):
            shutil.copytree(self.pkg, pkg)
        subprocess.run(["git", "init", "-q"], check=True)
        original = update.run

        def check(pkg, channel):
            if pkg.name == "missing":
                raise ValueError("No version")
            return "2.0-rc1", "", False

        def run(work, *args, **kwargs):
            if args[0] == "updpkgsums":
                if (work / "broken").exists():
                    raise ValueError("checksum failure")
                (work / "extra.deb").write_bytes(bytes(range(256)) * 8)
                return ""
            if args[0] == "makepkg":
                ver = "1.0" if (work / "pinned").exists() else "2.0-rc1"
                return f"\tpkgver = 2.0rc1\n\tpkgrel = 1\n\tsource = https://example.org/{ver}.deb\n"
            return original(work, *args, **kwargs)

        for name in ("broken", "pinned"):
            Path(name, name).touch()
        subprocess.run(["git", "add", "."], check=True)
        self.enterContext(patch.object(update.tomllib, "loads", return_value={"channel": "stable"}))
        with patch.object(update, "check", check), patch.object(update, "run", run), \
                patch("sys.argv", ["update", "--summary", "summary"]), redirect_stdout(io.StringIO()):
            self.assertEqual(update.main(), 3)
        report = Path("summary").read_text()
        self.assertIn("1 updated · 3 failed", report)
        self.assertIn("checksum failure", report)
        self.assertIn("version check — No version", report)
        self.assertIn("primary download URL stayed pinned", report)
        self.assertIn("_pkgver=2.0-rc1", (self.pkg / "PKGBUILD").read_text())
        self.assertIn("pkgver = 2.0rc1", (self.pkg / ".SRCINFO").read_text())
        self.assertFalse(list(Path(".").glob("*/*.deb")))
        changed = original(Path.cwd(), "git", "diff", "--name-only").splitlines()
        self.assertEqual(sorted(changed), ["demo/.SRCINFO", "demo/PKGBUILD"])
