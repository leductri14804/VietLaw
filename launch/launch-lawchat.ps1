param(
    [switch]$NoMsgBox,
    [switch]$SkipUi,
    [int]$QdrantTimeoutSec = 90,
    [int]$ApiTimeoutSec = 90
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$RepoRoot = Split-Path -Parent $PSScriptRoot
$AppDir = Join-Path $RepoRoot 'app'
$Python = Join-Path $RepoRoot 'venv\Scripts\python.exe'
$QdrantDir = if ($env:VIETLAW_QDRANT_DIR) {
    $env:VIETLAW_QDRANT_DIR
} else {
    Join-Path $RepoRoot 'qdrant'
}
$QdrantExe = Join-Path $QdrantDir 'qdrant.exe'
$QdrantVbs = Join-Path $QdrantDir 'qdrant-headless.vbs'
$NativeExe = Join-Path $RepoRoot 'app\chat-ui\src-tauri\target\release\law-chat.exe'
$NativeIcon = Join-Path $RepoRoot 'app\chat-ui\src-tauri\icons\icon.ico'
$SplashScript = Join-Path $PSScriptRoot 'vietlaw-splash.ps1'

$DataDir = Join-Path $env:LOCALAPPDATA 'VietLaw'
$LogPath = Join-Path $DataDir 'launch.log'
$LastErrorPath = Join-Path $DataDir 'last-error.txt'
$PidPath = Join-Path $DataDir 'api.pid'
$SessionPath = Join-Path $DataDir 'session.json'
$ApiStdout = Join-Path $DataDir 'api.stdout.log'
$ApiStderr = Join-Path $DataDir 'api.stderr.log'
$splashProc = $null

New-Item -ItemType Directory -Force -Path $DataDir | Out-Null

function Write-LaunchLog {
    param([string]$Message)
    $line = '{0:yyyy-MM-dd HH:mm:ss} {1}' -f (Get-Date), $Message
    Add-Content -LiteralPath $LogPath -Value $line -Encoding UTF8
}

function Start-LaunchSplash {
    if ($SkipUi -or -not (Test-Path -LiteralPath $SplashScript)) { return }
    try {
        $script:splashProc = Start-Process -FilePath 'powershell.exe' -ArgumentList @(
            '-NoProfile', '-Sta', '-ExecutionPolicy', 'Bypass',
            '-File', ('"{0}"' -f $SplashScript),
            '-IconPath', ('"{0}"' -f $NativeIcon)
        ) -WindowStyle Hidden -PassThru
        Write-LaunchLog ("startup indicator pid={0}" -f $script:splashProc.Id)
    } catch {
        Write-LaunchLog ("startup indicator unavailable: {0}" -f $_.Exception.Message)
    }
}

function Stop-LaunchSplash {
    if (-not $script:splashProc) { return }
    if (Get-Process -Id $script:splashProc.Id -ErrorAction SilentlyContinue) {
        Stop-Process -Id $script:splashProc.Id -Force -ErrorAction SilentlyContinue
    }
    $script:splashProc = $null
}

function Show-UserError {
    param(
        [string]$Message,
        [int]$ExitCode
    )
    Stop-LaunchSplash
    Set-Content -LiteralPath $LastErrorPath -Value $Message -Encoding UTF8
    Write-LaunchLog ("FAIL exit={0} {1}" -f $ExitCode, $Message)
    if (-not $NoMsgBox) {
        $w = New-Object -ComObject WScript.Shell
        $null = $w.Popup($Message, 0, 'VietLaw', 16)
    }
    exit $ExitCode
}

function Test-HttpOk {
    param(
        [string]$Url,
        [int]$TimeoutSec = 3
    )
    try {
        $resp = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec $TimeoutSec
        return ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 300)
    } catch {
        return $false
    }
}

function Test-PortListening {
    param([int]$Port)
    try {
        $listeners = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue
        if ($listeners) { return $true }
    } catch { }
    try {
        $client = [System.Net.Sockets.TcpClient]::new()
        $iar = $client.BeginConnect('127.0.0.1', $Port, $null, $null)
        $ok = $iar.AsyncWaitHandle.WaitOne(200)
        $connected = $ok -and $client.Connected
        $client.Close()
        return $connected
    } catch {
        return $false
    }
}

function Get-ListenerPid {
    param([int]$Port)
    try {
        $row = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue |
            Select-Object -First 1
        if ($row) { return [int]$row.OwningProcess }
    } catch { }
    return $null
}

function Wait-HttpOk {
    param(
        [string]$Url,
        [int]$TimeoutSec,
        [string]$Label
    )
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        if (Test-HttpOk -Url $Url -TimeoutSec 2) {
            Write-LaunchLog ("{0} green: {1}" -f $Label, $Url)
            return $true
        }
        Start-Sleep -Milliseconds 500
    }
    return $false
}

function Stop-OwnedApi {
    param([int]$PidToStop)
    if ($PidToStop -le 0) { return }
    Write-LaunchLog ("stopping owned API pid={0} (process tree)" -f $PidToStop)
    try {
        $null = & taskkill.exe /PID $PidToStop /T /F 2>&1
    } catch {
        Write-LaunchLog ("taskkill failed: {0}" -f $_.Exception.Message)
        Stop-Process -Id $PidToStop -Force -ErrorAction SilentlyContinue
    }
    Start-Sleep -Milliseconds 400
    if (Test-Path -LiteralPath $PidPath) {
        Remove-Item -LiteralPath $PidPath -Force -ErrorAction SilentlyContinue
    }
}

Write-LaunchLog '========== launch start =========='
Write-LaunchLog ("SkipUi={0} NoMsgBox={1}" -f [bool]$SkipUi, [bool]$NoMsgBox)
Start-LaunchSplash

$apiPreexisting = $false
$startedApiPid = 0
$startedQdrant = $false

# --- Qdrant ---
$qdrantReadyUrl = 'http://127.0.0.1:6333/collections/vn_law'
if (Test-HttpOk -Url $qdrantReadyUrl -TimeoutSec 3) {
    Write-LaunchLog 'Qdrant already green'
} else {
    if (-not (Test-Path -LiteralPath $QdrantExe)) {
        Show-UserError -ExitCode 10 -Message ("Không tìm thấy Qdrant. Liên hệ admin.`n{0}" -f $QdrantExe)
    }
    if (Test-PortListening -Port 6333) {
        $occPid = Get-ListenerPid -Port 6333
        Write-LaunchLog ("port 6333 occupied pid={0}" -f $occPid)
        Show-UserError -ExitCode 11 -Message 'Cổng 6333 đang bị chiếm — không thể khởi động cơ sở dữ liệu.'
    }
    if (-not (Test-Path -LiteralPath $QdrantVbs)) {
        Show-UserError -ExitCode 10 -Message ("Không tìm thấy Qdrant. Liên hệ admin.`n{0}" -f $QdrantVbs)
    }
    Write-LaunchLog 'starting Qdrant via qdrant-headless.vbs'
    $wscript = Join-Path $env:SystemRoot 'System32\wscript.exe'
    Start-Process -FilePath $wscript -ArgumentList ('"{0}"' -f $QdrantVbs) -WorkingDirectory $QdrantDir -WindowStyle Hidden | Out-Null
    $startedQdrant = $true
    if (-not (Wait-HttpOk -Url $qdrantReadyUrl -TimeoutSec $QdrantTimeoutSec -Label 'Qdrant')) {
        Show-UserError -ExitCode 12 -Message 'Cơ sở dữ liệu pháp luật chưa sẵn sàng. Thử lại sau khi đăng nhập Windows ~1 phút.'
    }
}

# --- API ---
$healthUrl = 'http://127.0.0.1:8000/health'
if (Test-HttpOk -Url $healthUrl -TimeoutSec 3) {
    $apiPreexisting = $true
    $existingPid = Get-ListenerPid -Port 8000
    Write-LaunchLog ("API preexisting pid={0}" -f $existingPid)
} else {
    if (-not (Test-Path -LiteralPath $Python)) {
        Show-UserError -ExitCode 20 -Message 'Không tìm thấy Python backend.'
    }
    if (Test-PortListening -Port 8000) {
        $occPid = Get-ListenerPid -Port 8000
        Write-LaunchLog ("port 8000 occupied pid={0} health=fail" -f $occPid)
        Show-UserError -ExitCode 21 -Message 'Backend đang bị lỗi trên cổng 8000.'
    }
    Write-LaunchLog 'starting headless uvicorn'
    if (Test-Path -LiteralPath $ApiStdout) { Remove-Item -LiteralPath $ApiStdout -Force -ErrorAction SilentlyContinue }
    if (Test-Path -LiteralPath $ApiStderr) { Remove-Item -LiteralPath $ApiStderr -Force -ErrorAction SilentlyContinue }
    New-Item -ItemType File -Force -Path $ApiStdout | Out-Null
    New-Item -ItemType File -Force -Path $ApiStderr | Out-Null
    $apiProc = Start-Process -FilePath $Python -ArgumentList @(
        '-m', 'uvicorn', 'api_server:app',
        '--host', '127.0.0.1', '--port', '8000'
    ) -WorkingDirectory $AppDir -WindowStyle Hidden -PassThru -RedirectStandardOutput $ApiStdout -RedirectStandardError $ApiStderr
    $startedApiPid = [int]$apiProc.Id
    Set-Content -LiteralPath $PidPath -Value $startedApiPid -Encoding ASCII
    Write-LaunchLog ("uvicorn pid={0}" -f $startedApiPid)
    if (-not (Wait-HttpOk -Url $healthUrl -TimeoutSec $ApiTimeoutSec -Label 'API')) {
        Stop-OwnedApi -PidToStop $startedApiPid
        $startedApiPid = 0
        Show-UserError -ExitCode 22 -Message 'Backend chưa phản hồi. Xem launch.log.'
    }
}

$session = @{
    api_preexisting = $apiPreexisting
    api_pid         = $startedApiPid
    started_qdrant  = $startedQdrant
    started_at      = (Get-Date).ToString('o')
} | ConvertTo-Json
Set-Content -LiteralPath $SessionPath -Value $session -Encoding UTF8
if (Test-Path -LiteralPath $LastErrorPath) {
    Remove-Item -LiteralPath $LastErrorPath -Force -ErrorAction SilentlyContinue
}
Write-LaunchLog ("gates green api_preexisting={0} started_api_pid={1}" -f $apiPreexisting, $startedApiPid)

if ($SkipUi) {
    Write-LaunchLog 'SkipUi: leaving processes as-is'
    Write-Output ('OK api_preexisting={0} api_pid={1}' -f $apiPreexisting, $startedApiPid)
    exit 0
}

# --- Native UI ---
if (-not (Test-Path -LiteralPath $NativeExe)) {
    Show-UserError -ExitCode 30 -Message ("Không tìm thấy ứng dụng VietLaw đã biên dịch.`n{0}" -f $NativeExe)
}

Write-LaunchLog ("opening native UI {0}" -f $NativeExe)
$appProc = Start-Process -FilePath $NativeExe -WorkingDirectory (Split-Path -Parent $NativeExe) -PassThru
Write-LaunchLog ("native UI pid={0}" -f $appProc.Id)

$windowDeadline = (Get-Date).AddSeconds(20)
while ((Get-Date) -lt $windowDeadline) {
    $appProc.Refresh()
    if ($appProc.HasExited -or $appProc.MainWindowHandle -ne 0) { break }
    Start-Sleep -Milliseconds 100
}
if ($appProc.HasExited -or $appProc.MainWindowHandle -eq 0) {
    Stop-LaunchSplash
    Show-UserError -ExitCode 30 -Message 'Không mở được cửa sổ VietLaw.'
}
Stop-LaunchSplash
Write-LaunchLog ("native window ready handle={0}" -f $appProc.MainWindowHandle)
$appProc.WaitForExit()
Write-LaunchLog 'native window closed'

if (-not $apiPreexisting -and $startedApiPid -gt 0) {
    Stop-OwnedApi -PidToStop $startedApiPid
} else {
    Write-LaunchLog 'API left running (preexisting or unowned)'
}
Write-LaunchLog '========== launch end =========='
exit 0
