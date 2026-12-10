# Downloads the latest gitleaks release for Windows x64 into .tools\gitleaks\
# and checks its SHA256 against the release's published checksums file.
# Run from the project root:  powershell -File .githooks\install-gitleaks.ps1
$ErrorActionPreference = 'Stop'
$release = Invoke-RestMethod https://api.github.com/repos/gitleaks/gitleaks/releases/latest
$version = $release.tag_name.TrimStart('v')
$zipName = "gitleaks_${version}_windows_x64.zip"
$sumName = "gitleaks_${version}_checksums.txt"
$zipUrl = ($release.assets | Where-Object name -eq $zipName).browser_download_url
$sumUrl = ($release.assets | Where-Object name -eq $sumName).browser_download_url
if (-not $zipUrl -or -not $sumUrl) { throw "release $version has no $zipName or $sumName" }

$dest = Join-Path (Get-Location) '.tools\gitleaks'
New-Item -ItemType Directory -Force $dest | Out-Null
$zip = Join-Path $dest $zipName
$sums = Join-Path $dest $sumName
Invoke-WebRequest $zipUrl -OutFile $zip
Invoke-WebRequest $sumUrl -OutFile $sums

$expected = (Select-String -Path $sums -Pattern " $([regex]::Escape($zipName))$").Line.Split(' ')[0]
$actual = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower()
if ($expected -ne $actual) { throw "checksum mismatch: expected $expected, got $actual" }

Expand-Archive $zip -DestinationPath $dest -Force
& (Join-Path $dest 'gitleaks.exe') version
Write-Host "gitleaks $version installed in $dest, checksum OK ($actual)"
