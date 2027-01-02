"""Check tracked Arch packages concurrently, then validate updates in isolation."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import html
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import tomllib


def run(directory, *args, timeout=60):
    result = subprocess.run(args, cwd=directory, capture_output=True, text=True,
                            errors="replace", timeout=timeout)
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()
        lines = detail.splitlines()
        reason = next((line for line in lines if "ERROR:" in line or "curl:" in line),
                      lines[-1] if lines else "no diagnostic")
        if args[0] == "nvchecker" and lines:
            try:
                reason = json.loads(lines[-1])["event"]
            except (ValueError, KeyError, TypeError):
                pass
        command = args[1] if args[0] == "bash" else args[0]
        raise ValueError(f"{command} exited {result.returncode} — {reason[:240]}\n{detail}")
    return result.stdout


def check(package, channel):
    if channel not in ("stable", "prerelease"):
        raise ValueError(f"Unknown channel {channel!r}")
    config = package / ".nvchecker.toml"
    text = config.read_text()
    settings = tomllib.loads(text)[package.name]
    if settings.get("use_max_release") or settings["source"] == "github_asset":
        text += f"\ninclude_prereleases = {str(channel == 'prerelease').lower()}\n"
    if channel == "stable" and not settings.get("use_commit"):
        # Apply before sorting so a newer beta cannot hide the stable version.
        prefix = re.escape(settings.get("prefix", ""))
        text += f"\nexclude_regex = '(?!{prefix}[0-9]+(?:[.][0-9]+)*$).*'\n"
    with tempfile.NamedTemporaryFile("w", suffix=".toml") as runtime:
        runtime.write(text)
        runtime.flush()
        output = run(package, "nvchecker", "--failures", "--tries", "3",
                     "--logger", "json", "-c", runtime.name, timeout=120)
    events = [json.loads(line) for line in output.splitlines() if line.strip()]
    results = [e for e in events if e.get("name") == package.name and e.get("version")]
    if len(results) != 1:
        raise ValueError(f"Expected one upstream version, found {len(results)}\n{output}")
    event = results[0]
    version = event["version"]
    if settings["source"] == "aur":
        version = version.rsplit("-", 1)[0]
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.+_~-]*", version):
        raise ValueError(f"Invalid upstream version {version!r}")
    return version, event.get("url") or "", settings.get("use_commit", False)


def current_version(recipe):
    match = re.search(r"""^pkgver=['"]?([A-Za-z0-9.+_~]+)['"]?$""", recipe, re.M)
    if not match:
        raise ValueError("Expected a literal pkgver assignment")
    return match[1]


def validate_downloads(work, originals):
    for path in work.iterdir():
        if path.name in originals or not path.is_file():
            continue
        mime = run(work, "file", "-b", "--mime-type", path.name).strip()
        binary = path.name.lower().endswith((".deb", ".rpm", ".appimage", ".7z", ".zip",
                                             ".tgz", ".tar.gz", ".tar.xz", ".tar.bz2", ".tar.zst"))
        if (mime in {"text/html", "application/json", "application/xml", "inode/x-empty"}
                or binary and mime.startswith("text/")):
            raise ValueError(f"Unexpected download {path.name} ({mime})")


def source_urls(info):
    sources = re.findall(r"^\s*source(?:_\w+)? = (.+)$", info, re.M)
    return [source.split("::", 1)[-1] for source in sources if "://" in source]


def update(package, files, candidate, dry_run):
    upstream, url, vcs = candidate
    recipe = (package / "PKGBUILD").read_text()
    old = current_version(recipe)
    # pacman sorts 1.0beta1 before 1.0, but 1.0_beta1 after it.
    new = re.sub(r"(?<=\d)[-._](?=[a-zA-Z])", "", upstream).replace("-", "_")
    if vcs:
        if not re.fullmatch("[0-9a-f]{40}", upstream):
            raise ValueError("Expected a commit hash")
        if upstream.startswith(old.split(".")[-1]):
            return "Current", old
    elif old == new:
        return "Current", old
    elif int(run(package, "vercmp", new, old)) <= 0:
        return "Held", f"{old} → {new} (not newer in pacman)"
    if dry_run:
        return "Available", f"{old} → {new}"

    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for path in files:
            target = work / path.relative_to(package)
            target.parent.mkdir(exist_ok=True, parents=True)
            shutil.copy2(path, target, follow_symlinks=False)
        build = work / "PKGBUILD"
        if vcs:
            run(work, "makepkg", "--nobuild", "--nodeps", "--noprepare", timeout=600)
            new = current_version(build.read_text())
            if not re.fullmatch(r"r\d+\.[a-f0-9]{7,40}", new) or not upstream.startswith(new.split(".")[-1]):
                raise ValueError(f"pkgver() returned {new}, expected commit {upstream}")
            if int(run(work, "vercmp", new, old)) <= 0:
                return "Held", f"{old} → {new} (not newer in pacman)"
        else:
            recipe = re.sub("^pkgver=.*$", f"pkgver={new}", recipe, flags=re.M)
            if re.search("^_pkgver=", recipe, re.M):
                recipe = re.sub("^_pkgver=.*$", f"_pkgver={upstream}", recipe, flags=re.M)
            elif upstream != new:
                # Preserve the upstream spelling in URLs and extraction paths.
                recipe = recipe.replace("${pkgver}", "${_pkgver}")
                recipe = re.sub(r"\$pkgver\b", "$_pkgver", recipe)
                recipe = recipe.replace(f"pkgver={new}\n", f"pkgver={new}\n_pkgver={upstream}\n", 1)
            build.write_text(re.sub("^pkgrel=.*$", "pkgrel=1", recipe, flags=re.M))
            if (work / "update.sh").exists():
                run(work, "bash", "update.sh", upstream, url, timeout=120)

        run(work, "updpkgsums", timeout=900)
        validate_downloads(work, {p.name for p in files})
        info = run(work, "makepkg", "--printsrcinfo")
        if f"\tpkgver = {new}\n" not in info or "\tpkgrel = 1\n" not in info:
            raise ValueError("Generated .SRCINFO has unexpected pkgver or pkgrel")
        if not vcs:
            previous = source_urls((package / ".SRCINFO").read_text())
            updated = source_urls(info)
            if not updated or (previous and previous[0] == updated[0]):
                raise ValueError("Version changed but the primary download URL stayed pinned")
        return "Updated", f"{old} → {new}", build.read_text(), info


def render_report(rows, check_only=False, links=None):
    change = "Available" if check_only else "Updated"
    groups = {status: [] for status in (change, "Failed", "Held", "Current")}
    for package, channel, status, detail in rows:
        # Keep diagnostics from upstream inside a single literal table cell.
        safe = html.escape(detail).replace("|", "&#124;").replace("`", "&#96;")
        row = f"| `{package}` | {channel} | <code>{safe}</code> |"
        if status == "Updated" and links is not None:
            sha, url = links[str(package)]
            row += f" [`{sha[:7]}`]({url}) |"
        groups[status].append(row)

    counts = " · ".join(f"{len(items)} {status.lower()}" for status, items in groups.items())
    lines = [f"## {len(rows)} packages checked", "", counts, ""]
    for status, items in groups.items():
        if not items:
            continue
        if status == "Current":
            lines.extend([f"<details><summary>Already current ({len(items)})</summary>", ""])
        else:
            lines.extend([f"### {status}", ""])
        column = {change: "Previous → New", "Current": "Version"}.get(status, "Reason")
        commits = status == "Updated" and links is not None
        header = f"| Package | Channel | {column} |" + (" Commit |" if commits else "")
        lines.extend([header, "|---|---|---|" + ("---|" if commits else ""), *items, ""])
        if status == "Current":
            lines.extend(["</details>", ""])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", choices=("configured", "stable", "prerelease"), default="configured")
    parser.add_argument("--check-only", action="store_true")
    parser.add_argument("--summary", type=Path)
    parser.add_argument("--results", type=Path)
    args = parser.parse_args()
    root = Path.cwd()
    scripts = Path(__file__).resolve().parent
    os.environ["PYTHONPATH"] = str(scripts)
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    policy = tomllib.loads((scripts.parent / "updates.toml").read_text())

    def channel(pkg):
        if args.channel != "configured":
            return args.channel
        return policy.get("packages", {}).get(pkg.name, policy["channel"])

    paths = run(root, "git", "-c", f"safe.directory={root}", "ls-files", "-z")
    files = [Path(p) for p in paths.split("\0") if p]
    packages = sorted(p.parent for p in files if p.match("*/PKGBUILD"))
    if not packages:
        raise SystemExit("No tracked PKGBUILDs found")
    unknown = set(policy.get("packages", {})) - {p.name for p in packages}
    if unknown:
        raise SystemExit(f"Unknown packages in updates.toml: {sorted(unknown)}")
    rows = []
    failed = 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        checks = {pkg: pool.submit(check, pkg, channel(pkg)) for pkg in packages}
        for pkg, future in checks.items():
            stage = "version check"
            try:
                candidate = future.result()
                stage = f"update to {candidate[0]}"
                inputs = [p for p in files if pkg in p.parents]
                hook = pkg / "update.sh"
                if hook.exists() and hook not in inputs:
                    inputs.append(hook)
                status, detail, *outputs = update(pkg, inputs, candidate, args.check_only)
            except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
                failed += 1
                status = "Failed"
                detail = f"{stage} — {str(error).splitlines()[0]}"
                file = ".nvchecker.toml" if stage == "version check" else "PKGBUILD"
                print(f"::error file={pkg}/{file}::{detail.replace('%', '%25')}")
                for line in str(error).splitlines()[1:]:
                    print(f"  {line}")
            else:
                # A write failure is fatal. Never propose a partially written pair.
                if outputs:
                    (pkg / "PKGBUILD").write_text(outputs[0])
                    (pkg / ".SRCINFO").write_text(outputs[1])
            print(f"{pkg} ({channel(pkg)}) — {status} — {detail}", flush=True)
            rows.append((str(pkg), channel(pkg), status, detail))
    if args.results:
        args.results.write_text(json.dumps(rows))
    if args.summary:
        args.summary.write_text(render_report(rows, args.check_only))
    return 3 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
