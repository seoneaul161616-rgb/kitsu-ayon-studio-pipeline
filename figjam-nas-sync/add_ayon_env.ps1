# Run on the admin PC (PowerShell), once. Adds the AYON key to the existing NAS container .env so the
# container can make the FigJam workfile rows + concept versions in AYON (ayon_concept_sync.py).
# Key = the sync-bot AYON key from your Windows user environment (AYON_BOT_API_KEY). Nothing is printed back.
# Then rerun the DSM task "studio-figma-sync".
$dest = "\\nas-host\docker\studio-figma-sync\.env"
$key = [Environment]::GetEnvironmentVariable("AYON_BOT_API_KEY", "User")
if (-not $key) { Write-Host "Missing user environment variable AYON_BOT_API_KEY"; exit 1 }
if (-not (Test-Path $dest)) { Write-Host "Missing $dest - run setup_env.ps1 first"; exit 1 }
$lines = @(Get-Content $dest -Encoding UTF8 | Where-Object { $_ -notmatch '^AYON_API_KEY=' })
$lines += "AYON_API_KEY=$($key.Trim())"
[IO.File]::WriteAllText($dest, ($lines -join "`n") + "`n", (New-Object Text.UTF8Encoding $false))
Write-Host "AYON key added to $dest - now rerun the DSM task studio-figma-sync"
