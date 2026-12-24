# Starts the game and enters the world by itself (first screen -> Login -> PLAY), then captures the screen.
# Coordinates for a 1765x993 client area. The login uses the account saved by the client: no password is typed.
# Usage: enter.ps1 [-debug "addr ..."] [-late]
#   -debug also starts tools\dbg.py (output in logs\dbg_out.log); with -late it is attached only after entering the world
param([string]$debug = "", [switch]$late)
$g = Join-Path $PSScriptRoot "game.ps1"
& (Join-Path $PSScriptRoot "..\restart_game.ps1")
for ($i = 0; $i -lt 50; $i++) { if (Get-Process OrderAndChaos -ErrorAction SilentlyContinue) { break }; Start-Sleep -Milliseconds 100 }
function Start-Dbg {
  Start-Sleep -Milliseconds 500
  $dbgArgs = @("-u", ('"' + (Join-Path $PSScriptRoot "dbg.py") + '"')) + ($debug -split " ")
  Start-Process python -ArgumentList $dbgArgs -WindowStyle Hidden -RedirectStandardOutput (Join-Path $PSScriptRoot "..\logs\dbg_out.log")
}
if ($debug -and -not $late) { Start-Dbg }
Start-Sleep 9
& $g click 880 500        # "Touch the screen to continue"
Start-Sleep 7
& $g click 928 574        # Login
Start-Sleep 6
& $g click 1622 888       # PLAY
Start-Sleep 15
if ($debug -and $late) { Start-Dbg; Start-Sleep 3 }
& $g shot
