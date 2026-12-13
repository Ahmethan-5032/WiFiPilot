$ErrorActionPreference = 'Stop'
$dest = Join-Path $env:LOCALAPPDATA 'Programs\WiFiPilot'
$data = Join-Path $env:LOCALAPPDATA 'WiFiPilot'
if (!(Test-Path -LiteralPath (Join-Path $dest 'WiFiPilot.exe'))) {
    Write-Host 'Installed WiFiPilot was not found.'
    exit 1
}
if ((Read-Host 'Remove WiFiPilot program (settings and history retained)? [y/N]') -notin @('y','e')) { exit 0 }
if (Get-Process -Name 'WiFiPilot' -ErrorAction SilentlyContinue) {
    throw 'Close WiFiPilot from the tray menu, then retry.'
}
$lock = $null
$locked = $false
try {
    $lockPath = Join-Path $data 'instance.lock'
    if (Test-Path -LiteralPath $lockPath) {
        $lock = [IO.File]::Open($lockPath, 'Open', 'ReadWrite', 'ReadWrite')
        try { $lock.Lock(0,1); $locked = $true }
        catch { throw 'WiFiPilot is running. Close it first.' }
    }
    $runKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
    Remove-ItemProperty -LiteralPath $runKey -Name WiFiPilot -ErrorAction SilentlyContinue
    $shell = New-Object -ComObject WScript.Shell
    foreach ($folder in @('DesktopDirectory','Programs')) {
        $path = [Environment]::GetFolderPath($folder)
        if (!$path) { continue }
        $link = Join-Path $path 'WiFiPilot.lnk'
        if (Test-Path -LiteralPath $link) {
            if ($shell.CreateShortcut($link).TargetPath -eq (Join-Path $dest 'WiFiPilot.exe')) {
                Remove-Item -LiteralPath $link
            }
        }
    }
    # Remove only known installed files. Never recursively delete the settings folder.
    Set-Location -LiteralPath $env:LOCALAPPDATA
    foreach ($name in @('WiFiPilot.exe','Kaldir.cmd','OKU_BENI.txt','Kaldir.ps1')) {
        $path = Join-Path $dest $name
        if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path }
    }
    if (!(Get-ChildItem -LiteralPath $dest -Force | Select-Object -First 1)) {
        Remove-Item -LiteralPath $dest
    }
    Remove-Item -LiteralPath 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\WiFiPilot' -ErrorAction SilentlyContinue
    Write-Host "Removed. Settings and history retained at $data"
} finally {
    if ($null -ne $lock) {
        if ($locked) { $lock.Unlock(0,1) }
        $lock.Dispose()
    }
}
