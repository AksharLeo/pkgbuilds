"""nvchecker source for GitHub projects with incomplete or platform-only releases."""

import re

from nvchecker.api import GetVersionError, RichResult


async def get_version(name, conf, *, cache, **kwargs):
    repo = conf["github"]
    releases = await cache.get_json(f"https://api.github.com/repos/{repo}/releases?per_page=100")
    results = []
    for release in releases:
        if release["draft"] or (release["prerelease"] and not conf.get("include_prereleases")):
            continue
        tag = release["tag_name"]
        version = tag.removeprefix(conf.get("prefix", ""))
        pattern = conf["asset_regex"].replace("{version}", re.escape(version))
        matches = [a for a in release["assets"] if re.fullmatch(pattern, a["name"])]
        if len(matches) > 1:
            raise GetVersionError(f"Ambiguous assets for {tag}")
        if matches:
            results.append(RichResult(version=tag, url=matches[0]["browser_download_url"]))
    if not results:
        raise GetVersionError("No eligible GitHub release with a matching asset")
    return results
