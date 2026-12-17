---
name: build-this
description: Build StashRemote's cross-platform Python installer, Windows x64 Setup and SHA-256 files from this checkout.
---

# Build This

From the repository root, run `mise run build`. The underlying command is `uv run --locked python packaging/build.py`. Windows builds use the per-user Inno Setup 6 compiler at `%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe`. Other platforms build the Python installer only.

For a Windows release, verify both outputs in PowerShell.

```powershell
$version = uv version --short
$setup = "dist/installer/StashRemote-Windows-x64-Setup-$version.exe"
$pythonSetup = "dist/installer/StashRemote-Setup-$version.pyz"
(Get-Item -LiteralPath $setup).VersionInfo.ProductVersion
foreach ($file in $setup, $pythonSetup) {
    Get-FileHash -LiteralPath $file -Algorithm SHA256
    Get-Content -LiteralPath "$file.sha256"
}
```

Compare the version and hashes. Return links to the exact builds and sidecars. Building does not publish a release.
