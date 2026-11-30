# Run on the admin PC (PowerShell). Writes \\nas-host\docker\studio-figma-sync\.env for the NAS container.
# Reads KITSU_HOST / KITSUTOKEN / FIGMA_TOKEN from your Windows user environment and asks you to paste the
# Claude token printed by `claude setup-token`. Nothing is printed back.
$dest = "\\nas-host\docker\studio-figma-sync\.env"
function Get-UserEnv($name) { [Environment]::GetEnvironmentVariable($name, "User") }
$kitsuHost = Get-UserEnv "KITSU_HOST"; $kitsuToken = Get-UserEnv "KITSUTOKEN"; $figma = Get-UserEnv "FIGMA_TOKEN"; $board = Get-UserEnv "FIGMA_BOARD_KEY"
foreach ($pair in @(@("KITSU_HOST", $kitsuHost), @("KITSUTOKEN", $kitsuToken), @("FIGMA_TOKEN", $figma), @("FIGMA_BOARD_KEY", $board))) {
    if (-not $pair[1]) { Write-Host "Missing user environment variable $($pair[0])"; exit 1 }
}
$secure = Read-Host "Paste the token from 'claude setup-token'" -AsSecureString
$claudeToken = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure))
if (-not $claudeToken) { Write-Host "No Claude token given"; exit 1 }
$lines = @(
    "KITSU_HOST=$($kitsuHost.Trim())",
    "KITSUTOKEN=$($kitsuToken.Trim())",
    "FIGMA_TOKEN=$($figma.Trim())",
    "FIGMA_BOARD_KEY=$($board.Trim())",
    "CLAUDE_CODE_OAUTH_TOKEN=$($claudeToken.Trim())",
    "CHECK_SECONDS=20"
)
[IO.File]::WriteAllText($dest, ($lines -join "`n") + "`n", (New-Object Text.UTF8Encoding $false))
Write-Host "Written: $dest"
