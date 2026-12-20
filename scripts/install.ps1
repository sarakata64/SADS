<#
.SYNOPSIS
    Install SADS from this source tree on Windows.

.DESCRIPTION
    Checks the prerequisites, installs the `sads` command with uv (as an editable uv
    tool, so this directory stays the installation), builds the dashboard when Node is
    available, then initialises SADS_HOME (database, API token, shared knowledge).

    It never installs prerequisites for you, never changes global git settings and
    never writes a secret. Running it again is safe: it upgrades in place.

.PARAMETER NoDashboard
    Skip the dashboard build (the API and the CLI still work).

.PARAMETER Service
    Also start SADS automatically at each logon ('sads service install': a scheduled
    task for the current user, without administrator rights). Remove it with
    'sads service uninstall'.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\install.ps1
#>
[CmdletBinding()]
param(
    [switch]$NoDashboard,
    [switch]$Service
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot

function Write-Step([string]$Text) { Write-Host "==> $Text" }
function Stop-Install([string]$Text) { Write-Host "error: $Text" -ForegroundColor Red; exit 1 }

function Test-Command([string]$Name) {
    return $null -ne (Get-Command $Name -ErrorAction SilentlyContinue)
}

function Get-Version([string]$Text) {
    if ($Text -match '(\d+)\.(\d+)(\.(\d+))?') {
        $patch = 0
        if ($Matches[4]) { $patch = [int]$Matches[4] }
        return [version]::new([int]$Matches[1], [int]$Matches[2], $patch)
    }
    return $null
}

Write-Step "Checking prerequisites"
if (-not (Test-Command 'git')) { Stop-Install "git 2.40+ is required: https://git-scm.com/download/win" }
$gitVersion = Get-Version (git --version)
if ($gitVersion -lt [version]'2.40.0') { Stop-Install "git 2.40+ is required (found $gitVersion)" }
if (-not (Test-Command 'uv')) {
    Stop-Install "uv is required: https://docs.astral.sh/uv/getting-started/installation/"
}
Write-Host "    git $gitVersion, $(uv --version)"

$buildDashboard = -not $NoDashboard
if ($buildDashboard) {
    if (-not (Test-Command 'npm')) {
        Write-Host "    Node.js not found: the dashboard is skipped (install Node 22+ and run again)"
        $buildDashboard = $false
    } else {
        $nodeVersion = Get-Version (node --version)
        if ($nodeVersion -lt [version]'22.0.0') {
            Write-Host "    Node $nodeVersion is too old for the dashboard (22+ needed): skipped"
            $buildDashboard = $false
        }
    }
}

Write-Step "Installing the sads command (uv tool, Python 3.12)"
uv tool install --force --python 3.12 --editable $Root
if ($LASTEXITCODE -ne 0) { Stop-Install "uv tool install failed" }

$binDir = (uv tool dir --bin).Trim()
$sads = Join-Path $binDir 'sads.exe'
if (-not (Test-Path $sads)) { Stop-Install "sads was not installed in $binDir" }

if ($buildDashboard) {
    Write-Step "Building the dashboard"
    Push-Location (Join-Path $Root 'dashboard')
    try {
        npm ci --no-audit --no-fund
        if ($LASTEXITCODE -ne 0) { Stop-Install "npm ci failed" }
        npm run build
        if ($LASTEXITCODE -ne 0) { Stop-Install "dashboard build failed" }
    } finally {
        Pop-Location
    }
}

Write-Step "Initialising SADS_HOME"
& $sads init
if ($LASTEXITCODE -ne 0) { Stop-Install "sads init failed" }
& $sads health
if ($LASTEXITCODE -ne 0) { Stop-Install "sads health failed" }
if ($Service) {
    Write-Step "Starting SADS at each logon"
    & $sads service install
    if ($LASTEXITCODE -ne 0) { Stop-Install "sads service install failed" }
}

$onPath = ($env:PATH -split ';') -contains $binDir
Write-Host ""
Write-Host "SADS is installed."
if (-not $onPath) {
    Write-Host "Add $binDir to your PATH (or run: uv tool update-shell), then open a new terminal."
}
Write-Host "Next steps:"
Write-Host "  1. Declare your LLM providers: sads provider init-claude   (Claude Code), or copy"
Write-Host "     configs\providers.example.yaml to <SADS_HOME>\config\providers.yaml and edit it."
Write-Host "  2. Check one: sads provider test <id> --model <model>"
Write-Host "  3. Start a project: sads project init <path> --template static-web"
Write-Host "     (or register an existing repository: sads project add <path>)"
Write-Host "  4. Start everything and open the dashboard: sads up"
Write-Host "  If something does not progress: sads doctor"
