---
name: release-this
description: Publish a StashRemote GitHub release with both installers and checksums when the user requests a release. Use build-this for local builds.
---

# Release This

Work from the repository root on Windows in PowerShell 7.

1. Check `git status -sb`, `git remote -v`, `git fetch origin --tags` and `gh release list --repo mr-szgz/StashRemote`. Review the changes on main. Use the requested SemVer, or the current project version for the first release. For subsequent releases choose the next version by change scope. Run `uv version --no-sync $version` when changing versions.
2. Use $keepachangelog to move Unreleased entries under the dated version heading and keep Unreleased first. Save just that release's notes to `build/release-notes.md` after creating the build directory.
3. Run `mise run check` and follow [Build This](../build-this/SKILL.md). Keep its PowerShell variables. These exact asset names are used by the updater.
4. Review the release changes, commit and publish on GitHub.

```powershell
$repo = 'mr-szgz/StashRemote'
$tag = "v$version"
git add -- pyproject.toml uv.lock CHANGELOG.md &&
    git commit -m "Release StashRemote $tag" &&
    git tag $tag HEAD &&
    git push --atomic origin HEAD:refs/heads/main "refs/tags/$tag" &&
    gh release create $tag $setup "$setup.sha256" $pythonSetup "$pythonSetup.sha256" --repo $repo --verify-tag --latest --title "StashRemote $tag" --notes-file build/release-notes.md
```

5. Run `gh release view $tag --repo $repo --json url,tagName,isDraft,isPrerelease,assets`. Verify the published tag and all four asset names and sizes. Return the release and installer links.
