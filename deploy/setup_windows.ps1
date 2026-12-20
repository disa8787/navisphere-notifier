# Установщик 109 Bot на этот компьютер: скачать и поставить, чего не хватает, сделать ярлык,
# запустить. Права администратора не нужны.
#
#   «Установить и запустить.cmd»                                   как обычно
#   powershell -ExecutionPolicy Bypass -File deploy\setup_windows.ps1 -Python   из исходников, без exe
#   ... -NoStart                                                   поставить, но не запускать
#   ... -LinkDir папка                                             куда класть ярлык (по умолчанию —
#                                                                  рабочий стол)
#
# Скачивает только с сайтов производителей и запускает только файлы с их подписью:
# WebView2 — Microsoft, Python — Python Software Foundation, cloudflared — Cloudflare.
param([switch]$Python, [switch]$NoStart, [string]$LinkDir = '', [string]$Autostart = 'ask')

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'      # без полоски Invoke-WebRequest качает в разы быстрее
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor
    [Net.SecurityProtocolType]::Tls12

$dir = Split-Path -Parent $PSScriptRoot
$downloads = Join-Path $env:TEMP '109bot-setup'
New-Item -ItemType Directory -Force -Path $downloads | Out-Null

$WebView2Url = 'https://go.microsoft.com/fwlink/p/?LinkId=2124703'
$WebView2Id = '{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}'
$PythonUrl = 'https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe'
$CloudflaredUrl = 'https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe'

function Step([string]$text) { Write-Host ''; Write-Host "== $text" -ForegroundColor Cyan }
function Say([string]$text) { Write-Host "   $text" }

function Get-Signed([string]$url, [string]$file, [string]$signer) {
    Say "скачиваю $url"
    Invoke-WebRequest -Uri $url -OutFile $file -UseBasicParsing
    $signature = Get-AuthenticodeSignature -FilePath $file
    if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notlike "*$signer*") {
        Remove-Item $file -Force -ErrorAction SilentlyContinue
        throw "скачанный файл не подписан «$signer» — не запускаю его: $url"
    }
}

function Test-WebView2 {
    $places = @("HKLM:\SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\$WebView2Id",
                "HKLM:\SOFTWARE\Microsoft\EdgeUpdate\Clients\$WebView2Id",
                "HKCU:\Software\Microsoft\EdgeUpdate\Clients\$WebView2Id")
    foreach ($place in $places) {
        $version = (Get-ItemProperty -Path $place -Name pv -ErrorAction SilentlyContinue).pv
        if ($version -and $version -ne '0.0.0.0') { return $true }
    }
    return $false
}

function Install-WebView2 {
    Step 'WebView2 — движок окна программы'
    if (Test-WebView2) { Say 'уже есть'; return }
    $file = Join-Path $downloads 'MicrosoftEdgeWebview2Setup.exe'
    Get-Signed $WebView2Url $file 'Microsoft Corporation'
    Say 'ставлю (минута-две)…'
    Start-Process -FilePath $file -ArgumentList '/silent', '/install' -Wait
    if (-not (Test-WebView2)) {
        throw 'WebView2 не встал. Поставьте «Microsoft Edge WebView2 Runtime» с сайта Microsoft и запустите установщик снова'
    }
    Say 'готово'
}

function Install-Cloudflared {
    Step 'cloudflared — чтобы меню бота открывалось из Telegram'
    $file = Join-Path $dir 'cloudflared.exe'
    if ((Test-Path $file) -or (Get-Command cloudflared -ErrorAction SilentlyContinue)) { Say 'уже есть'; return }
    try {
        Get-Signed $CloudflaredUrl $file 'Cloudflare'
        Say 'готово'
    } catch {
        Say "не скачался ($($_.Exception.Message)) — бот работает и без него, только меню"
        Say 'откроется не из Telegram, а на этом компьютере'
    }
}

function Find-Python {
    try {
        $found = & py -3.11 -c 'import sys; print(sys.executable)' 2>$null
        if ($LASTEXITCODE -eq 0 -and $found) { return ([string]($found | Select-Object -First 1)).Trim() }
    } catch { }
    $guess = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python311\python.exe'
    if (Test-Path $guess) { return $guess }
    return $null
}

function Install-FromSources {
    Step 'Python 3.11'
    $python = Find-Python
    if ($python) {
        Say "уже есть: $python"
    } else {
        $file = Join-Path $downloads 'python-3.11.9-amd64.exe'
        Get-Signed $PythonUrl $file 'Python Software Foundation'
        Say 'ставлю для этого пользователя (минута-две)…'
        Start-Process -FilePath $file -Wait -ArgumentList '/quiet', 'InstallAllUsers=0', 'Include_launcher=1',
            'InstallLauncherAllUsers=0', 'PrependPath=0', 'Include_test=0', 'Include_doc=0', 'Shortcuts=0'
        $python = Find-Python
        if (-not $python) { throw 'Python 3.11 не встал. Поставьте его с python.org и запустите установщик снова' }
        Say 'готово'
    }
    Step 'Пакеты программы (пара минут)'
    $venv = Join-Path $dir '.venv'
    $venvPython = Join-Path $venv 'Scripts\python.exe'
    if (-not (Test-Path $venvPython)) {
        & $python -m venv $venv
        if ($LASTEXITCODE) { throw 'не создалась папка .venv для пакетов' }
    }
    & $venvPython -m pip install --disable-pip-version-check -q --upgrade pip
    & $venvPython -m pip install --disable-pip-version-check -q -r (Join-Path $dir 'requirements.txt')
    if ($LASTEXITCODE) { throw 'пакеты не поставились — проверьте интернет и запустите установщик ещё раз' }
    Say 'готово'
    return @{ Name = 'python'; Target = (Join-Path $venv 'Scripts\pythonw.exe');
              Arguments = '"' + (Join-Path $dir 'Navisphere.pyw') + '"' }
}

function New-Link($program) {
    $place = if ($LinkDir) { $LinkDir } else { [Environment]::GetFolderPath('Desktop') }
    $shell = New-Object -ComObject WScript.Shell
    $link = $shell.CreateShortcut((Join-Path $place '109 Bot.lnk'))
    $link.TargetPath = $program.Target
    $link.Arguments = $program.Arguments
    $link.WorkingDirectory = $dir             # здесь лежат .env, search.json и память о грузах
    $link.IconLocation = Join-Path $dir 'assets\navisphere.ico'
    $link.Description = '109 Bot — новые грузы с бирж'
    $link.Save()
    Say "ярлык «109 Bot»: $place"
}

function Start-Program($program) {
    if ($program.Arguments) {
        Start-Process -FilePath $program.Target -ArgumentList $program.Arguments -WorkingDirectory $dir
    } else {
        Start-Process -FilePath $program.Target -WorkingDirectory $dir
    }
}

try {
    Write-Host '109 Bot — установка на этот компьютер' -ForegroundColor Green
    Write-Host "Папка: $dir"
    if (-not [Environment]::Is64BitOperatingSystem) { throw 'нужна 64-битная Windows 10 или 11' }
    Install-WebView2
    Install-Cloudflared

    # Программа — один файл «109 Bot.exe»; прежняя сборка папкой — Navisphere.exe + _internal.
    $exe = Join-Path $dir '109 Bot.exe'
    if (-not (Test-Path $exe) -and (Test-Path (Join-Path $dir '_internal'))) {
        $exe = Join-Path $dir 'Navisphere.exe'
    }
    if ((-not $Python) -and (Test-Path $exe)) {
        Step 'Готовая программа'
        Say "$(Split-Path -Leaf $exe) на месте — Python не нужен"
        $program = @{ Name = 'exe'; Target = $exe; Arguments = '' }
    } else {
        $program = Install-FromSources
    }

    Step 'Ярлык'
    New-Link $program

    if (-not $NoStart) {
        Step 'Запуск'
        try {
            Start-Program $program
        } catch {
            if ($program.Name -ne 'exe') { throw }
            Say "готовая программа не запустилась ($($_.Exception.Message))"
            Say 'похоже, её не пустил антивирус — ставлю из исходников'
            $program = Install-FromSources
            New-Link $program
            Start-Program $program
        }
        Say 'окно программы откроется через несколько секунд'
    }

    Step 'Автозапуск при входе в Windows'
    $answer = if ($Autostart -eq 'ask') { Read-Host '   Запускать 109 Bot при входе в Windows? [д/Н]' } else { $Autostart }
    if (([string]$answer).Trim().ToLower() -in @('д', 'да', 'y', 'yes')) {
        $script = Join-Path $PSScriptRoot 'autostart.ps1'
        if ($program.Name -eq 'exe') { & $script } else { & $script -Python }
    } else {
        Say 'не включаю. Включить потом — «Включить автозапуск.cmd»'
    }

    Write-Host ''
    Write-Host 'Готово.' -ForegroundColor Green
    Write-Host 'Первый запуск спросит токен Telegram-бота (его выдаёт @BotFather) и попросит'
    Write-Host 'написать боту /start. Потом во вкладке «Браузер» войдите на каждую биржу.'
} catch {
    Write-Host ''
    Write-Host "Не получилось: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
