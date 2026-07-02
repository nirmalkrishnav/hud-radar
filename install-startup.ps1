# Registers HUD Radar to launch automatically at Windows sign-in.
# Run once in PowerShell:  powershell -ExecutionPolicy Bypass -File .\install-startup.ps1
# To remove: delete the shortcut it prints below.

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Definition
$target = Join-Path $here "run.bat"

$startup = [Environment]::GetFolderPath("Startup")
$shortcut = Join-Path $startup "HUD Radar.lnk"

$wsh = New-Object -ComObject WScript.Shell
$lnk = $wsh.CreateShortcut($shortcut)
$lnk.TargetPath = $target
$lnk.WorkingDirectory = $here
$lnk.WindowStyle = 7   # minimized
$lnk.Description = "HUD Radar flight overlay"
$lnk.Save()

Write-Host "Installed startup shortcut:" -ForegroundColor Green
Write-Host "  $shortcut"
Write-Host "HUD Radar will now launch automatically at sign-in."
Write-Host "To disable, delete that .lnk file."
