# Автозапуск при входе в Windows. Включает только тот, кто запускает этот скрипт:
# сама программа автозагрузку не трогает.
#
#   powershell -ExecutionPolicy Bypass -File deploy\autostart.ps1             программа «109 Bot.exe» (браузер + бот)
#   powershell -ExecutionPolicy Bypass -File deploy\autostart.ps1 -Settings   окно настроек: бот в фоне, без окна
#   powershell -ExecutionPolicy Bypass -File deploy\autostart.ps1 -OldBot     бот в консоли (NavisphereBot.cmd)
#   powershell -ExecutionPolicy Bypass -File deploy\autostart.ps1 -Remove     убрать
#
# Ярлык пользовательский, прав администратора не требует. Ярлык всегда один:
# два бота на одном токене мешали бы друг другу в Telegram.
#   powershell -ExecutionPolicy Bypass -File deploy\autostart.ps1 -Python     программа из исходников
#                                                                              (.venv от setup_windows.ps1)
param([switch]$Settings, [switch]$OldBot, [switch]$Remove, [switch]$Python)

$ErrorActionPreference = 'Stop'

$projectDir = Split-Path -Parent $PSScriptRoot
$startupDir = [Environment]::GetFolderPath('Startup')
$appLink = Join-Path $startupDir 'Navisphere.lnk'
$oldLink = Join-Path $startupDir 'NavisphereBot.lnk'
$icon = Join-Path $projectDir 'assets\navisphere.ico'
$arguments = ''

if ($Remove) {
    Remove-Item $appLink, $oldLink -Force -ErrorAction SilentlyContinue
    Write-Output 'Автозапуск убран'
    return
}

if ($OldBot) {
    $linkPath = $oldLink
    $otherLink = $appLink
    # Консольный бот из исходников; старый exe — только если .cmd нет.
    $target = Join-Path $projectDir 'NavisphereBot.cmd'
    if (-not (Test-Path $target)) { $target = Join-Path $projectDir 'NavisphereBot.exe' }
} elseif ($Settings) {
    $linkPath = $appLink
    $otherLink = $oldLink
    # Окно настроек с --background: только бот, окно не выскакивает.
    $launcher = Join-Path $projectDir 'Navisphere Настройки.pyw'
    if (-not (Test-Path $launcher)) { throw "Не найден $launcher" }
    # Пакеты программы стоят в Python 3.11: тот же выбор, что и в первой строке .pyw.
    $python = (& py -3.11 -c 'import sys; print(sys.executable)').Trim()
    $target = Join-Path (Split-Path -Parent $python) 'pythonw.exe'
    $arguments = '"' + $launcher + '" --background'
} else {
    $linkPath = $appLink
    $otherLink = $oldLink
    # Программа со встроенным браузером: биржи, бот и меню — одним запуском. Это один файл
    # «109 Bot.exe»: рядом с исходниками (архив для другого ПК) или на рабочем столе; прежняя
    # сборка папкой — Navisphere.exe.
    $desktop = [Environment]::GetFolderPath('Desktop')
    $target = @((Join-Path $projectDir '109 Bot.exe'), (Join-Path $desktop '109 Bot.exe'),
                (Join-Path $projectDir 'Navisphere.exe')) |
              Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $target) { $target = Join-Path $desktop '109 Bot.exe' }
    $venvPython = Join-Path $projectDir '.venv\Scripts\pythonw.exe'
    if ($Python -or (-not (Test-Path $target) -and (Test-Path $venvPython))) {
        # Та же программа из исходников: её ставит setup_windows.ps1, если exe не пустили.
        $target = $venvPython
        $arguments = '"' + (Join-Path $projectDir 'Navisphere.pyw') + '"'
    }
}
if (-not (Test-Path $target)) { throw "Не найден $target" }

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($linkPath)
$shortcut.TargetPath = $target
$shortcut.Arguments = $arguments
# Рабочая папка важна: здесь лежат .env, search.json и seen_loads.json.
$shortcut.WorkingDirectory = $projectDir
$shortcut.IconLocation = $icon
$shortcut.Description = 'Navisphere Carrier -> Telegram'
$shortcut.Save()
Remove-Item $otherLink -Force -ErrorAction SilentlyContinue

Write-Output "Автозапуск настроен: $linkPath"
Write-Output 'Убрать: powershell -ExecutionPolicy Bypass -File deploy\autostart.ps1 -Remove'
