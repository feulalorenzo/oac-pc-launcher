# Removes the redirection (needs administrator).
$hosts = "$env:WINDIR\System32\drivers\etc\hosts"
$content = Get-Content $hosts | Where-Object { $_ -notmatch '# OAC-PRIVAT' }
Set-Content -Path $hosts -Value $content -Encoding ASCII
ipconfig /flushdns | Out-Null
Write-Host "Done: redirection removed"
