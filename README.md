# PKGBUILDS

This repository contains PKGBUILDs for some Arch Linux packages I use, and I will be adding more of my own custom PKGBUILDs over time.

> [!NOTE]
> This repository setup and its automated workflows were generated with the help of AI.

## Automatic updates

[Update PKGBUILDs](.github/workflows/update.yml) checks tracked packages every four hours. It runs up to four upstream checks at once. Each update gets a temporary directory for downloads, checksum generation and metadata checks. Only validated changes to `PKGBUILD` and `.SRCINFO` go into the `auto-updates` pull request.

Each updated package gets a separate commit containing its `PKGBUILD` and `.SRCINFO`. The **Commit** column links to that package’s diff on GitHub.

The automated PR description and job summary show version changes, failures, held packages and a collapsible list of current packages. Both link to the run logs. If nothing updates, the report stays in the job summary. **Held** means pacman would treat the candidate as the same version or a downgrade. **Failed** means a check or update could not be validated. The workflow proposes successful updates first, then marks the run as failed so errors remain visible. Checksums verify the downloaded files. CI does not build or launch each application.

### Choosing a release channel

For a single run, open **Actions → Update PKGBUILDs → Run workflow** and choose a channel.

| Choice | Behavior |
| --- | --- |
| `configured` | Use the same defaults and package overrides as scheduled runs. |
| `stable` | Accept numeric releases only and exclude GitHub prereleases. |
| `prerelease` | Allow both stable releases and prereleases. |

To change scheduled runs, edit [`.github/updates.toml`](.github/updates.toml). For example, allow prereleases for one package while keeping the rest on stable.

```toml
channel = "stable"

[packages]
hydralauncher-gameonedev-bin = "prerelease"
```

Explicit manual choices override all package settings for that run. Switching to stable leaves an existing prerelease in place until a newer stable version is available. Git packages continue tracking commits in every channel. Version constraints such as JDK 21 still apply.

### Running locally on Arch

Install `base-devel`, `git`, `nvchecker` and `pacman-contrib`. Run these commands as a regular user from the repository root.

```bash
# Preview available versions without changing recipes
python .github/scripts/update.py --check-only
python .github/scripts/update.py --check-only --channel prerelease

# Apply the configured updates locally and review the result
python .github/scripts/update.py
git diff

# Run the offline regression tests
python -B -m unittest discover -s .github/scripts
```

Each tracked package needs a `.nvchecker.toml` entry named after its directory. For releases that sometimes omit Linux binaries, the repository's `github_asset` source matches `asset_regex` against published filenames. Use `{version}` for the tag without its prefix. The updater loads this source automatically.

An optional package-local `update.sh` runs in the temporary directory after the version bump and before `updpkgsums`. It receives the original upstream version as `$1` and the reported URL as `$2` (possibly empty). Exit nonzero if required metadata is missing. See [Hydra](hydra-launcher-bin/update.sh) and [Antigravity](antigravity/update.sh).

## Installation via Paru

You can configure `paru` (the AUR helper) to pull packages directly from this repository! Paru will automatically download the `PKGBUILD`s, compile them, and manage them just like native AUR packages.

To set this up, add the following block to your `paru` configuration file (usually located at `/etc/paru.conf` or `~/.config/paru/paru.conf`):

```ini
[archleo-repo]
Url = https://github.com/AksharLeo/pkgbuilds
```

After saving the configuration file, synchronize the databases:
```bash
paru -Sy
```

You can now seamlessly install any package from this repository! For example:
```bash
paru -S archleo-repo/hydralauncher-gameonedev-bin
```
