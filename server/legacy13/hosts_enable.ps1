# Redirects the oac-global.cn domains to the local private server (needs administrator).
$hosts = "$env:WINDIR\System32\drivers\etc\hosts"
$names = 'oac-global.cn','www.oac-global.cn','gllive.oac-global.cn','confirmation.oac-global.cn',
         'download.oac-global.cn','cdn.oac-global.cn','iap.oac-global.cn','ets.oac-global.cn'
$content = Get-Content $hosts | Where-Object { $_ -notmatch '# OAC-PRIVAT' }
$content += $names | ForEach-Object { "127.0.0.1 $_ # OAC-PRIVATE" }
Set-Content -Path $hosts -Value $content -Encoding ASCII
ipconfig /flushdns | Out-Null
Write-Host "Done: domains oac-global.cn -> 127.0.0.1"
