# Internal use: reopens the client and attaches tools/dbg.py to it at once with the given arguments.
& "$PSScriptRoot\..\restart_game.ps1"
for ($i = 0; $i -lt 50; $i++) { if (Get-Process OrderAndChaos -ErrorAction SilentlyContinue) { break }; Start-Sleep -Milliseconds 100 }
Start-Sleep -Milliseconds 500
python -u "$PSScriptRoot\dbg.py" @args
