[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8
$PROJECT_ROOT = $PSScriptRoot
$BACKEND_PORT = 8082
$RAG_PORT = 8000
$FRONTEND_PORT = 5173
$BACKEND_DIR = Join-Path $PROJECT_ROOT "stellar-server"
$RAG_DIR = Join-Path $PROJECT_ROOT "rag-backend"
$FRONTEND_DIR = Join-Path $PROJECT_ROOT "frontend"

# ---------- 输出辅助 ----------
function Write-Info { param([string]$Message) Write-Host $Message -ForegroundColor Gray }
function Write-Ok { param([string]$Message) Write-Host $Message -ForegroundColor Green }
function Write-Warn { param([string]$Message) Write-Host $Message -ForegroundColor Yellow }
function Write-Err { param([string]$Message) Write-Host $Message -ForegroundColor Red }

# 失败退出前暂停，避免双击/Run with PowerShell 运行时窗口一闪而过、看不到报错
function Exit-WithPause {
    try { Read-Host "Press Enter to exit (按回车退出)" | Out-Null } catch { Start-Sleep -Seconds 30 }
    exit 1
}

# ---------- 端口占用检测（安全版本） ----------
function Stop-ProcessByPort {
    param([int]$Port, [string[]]$AllowedPatterns)
    $conn = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $conn) { return }

    $proc = Get-Process -Id $conn.OwningProcess -ErrorAction SilentlyContinue
    if (-not $proc) {
        Write-Warn "Port $Port is occupied but process not found, skipping"
        return
    }

    try {
        $cmdLine = (Get-CimInstance Win32_Process -Filter "ProcessId=$($proc.Id)").CommandLine
    } catch {
        $cmdLine = ""
    }

    $isAllowed = $false
    foreach ($pat in $AllowedPatterns) {
        if ($cmdLine -like "*$pat*") { $isAllowed = $true; break }
    }

    if (-not $isAllowed) {
        Write-Err "Port $Port is occupied by an unknown process (PID=$($proc.Id)): $cmdLine"
        Write-Err "Please free port $Port manually, or confirm this process can be terminated."
        Exit-WithPause
    }

    Write-Warn "Port $Port is used by PID=$($proc.Id), killing allowed process..."
    Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 2
    if (-not (Get-NetTCPConnection -LocalPort $Port -ErrorAction SilentlyContinue)) {
        Write-Ok "Port $Port released"
    } else {
        Write-Warn "Port $Port still occupied after kill attempt"
    }
}

function Test-Port {
    param([string]$Address = "127.0.0.1", [int]$Port)
    try {
        $tcp = New-Object System.Net.Sockets.TCPClient
        $tcp.Connect($Address, $Port)
        $tcp.Close()
        return $true
    } catch {
        return $false
    }
}

function Wait-ForPort {
    param([int]$Port, [string]$Name, [int]$MaxSeconds = 120)
    Write-Host "Waiting for $Name (port $Port)..." -ForegroundColor Gray -NoNewline
    for ($i = 0; $i -lt $MaxSeconds; $i++) {
        if (Test-Port -Port $Port) {
            Write-Host " started!" -ForegroundColor Green
            return $true
        }
        Start-Sleep -Seconds 1
        Write-Host "." -ForegroundColor Gray -NoNewline
    }
    Write-Host " timeout!" -ForegroundColor Red
    return $false
}

# ---------- 配置一致性校验 ----------
function Strip-InlineComment {
    param([string]$Line)
    $inSingle = $false
    $inDouble = $false
    for ($i = 0; $i -lt $Line.Length; $i++) {
        $c = $Line[$i]
        if ($c -eq "'" -and -not $inDouble) { $inSingle = -not $inSingle; continue }
        if ($c -eq '"' -and -not $inSingle) { $inDouble = -not $inDouble; continue }
        if ($c -eq '#' -and -not $inSingle -and -not $inDouble) {
            if ($i -eq 0 -or [char]::IsWhiteSpace($Line[$i - 1])) {
                return $Line.Substring(0, $i).TrimEnd()
            }
        }
    }
    return $Line
}

function Get-YamlPathValue {
    param([string]$Path, [string]$KeyPath)
    if (-not (Test-Path $Path)) { return $null }
    $stack = New-Object System.Collections.ArrayList
    foreach ($raw in Get-Content -LiteralPath $Path -Encoding UTF8) {
        $line = Strip-InlineComment $raw
        if ($line.Trim() -eq '' -or $line -match '^\s*#') { continue }
        $m = [regex]::Match($line, '^(\s*)([^:]+):\s*(.*)$')
        if (-not $m.Success) { continue }
        $indent = $m.Groups[1].Value.Length
        $key = $m.Groups[2].Value.Trim()
        $value = $m.Groups[3].Value.Trim()
        # 按真实缩进维护父级栈（不假设 2 空格）；文件必须按 UTF-8 读取，否则中文注释会吞行
        while ($stack.Count -gt 0 -and $indent -le $stack[$stack.Count - 1].Indent) {
            $stack.RemoveAt($stack.Count - 1)
        }
        $parents = @($stack | ForEach-Object { $_.Key })
        $candidate = (@($parents) + $key) -join '.'
        if ($value -ne '') {
            if ($candidate -eq $KeyPath) {
                return ($value -replace '^["'']', '' -replace '["'']$', '')
            }
        } else {
            $stack.Add([pscustomobject]@{ Indent = $indent; Key = $key }) | Out-Null
        }
    }
    return $null
}

function Get-DotEnvValue {
    param([string]$Path, [string]$Key)
    if (-not (Test-Path $Path)) { return $null }
    $lines = Get-Content -LiteralPath $Path -Encoding UTF8
    $regex = "^\s*$([regex]::Escape($Key))\s*=\s*(.+?)\s*$"
    foreach ($line in $lines) {
        if ($line -match $regex) {
            $val = Strip-InlineComment $Matches[1] -replace '^["'']', '' -replace '["'']$', ''
            return $val
        }
    }
    return $null
}

function Test-ConfigConsistency {
    $javaConfig = Join-Path $BACKEND_DIR "src\main\resources\application-dev.yml"
    $ragEnv = Join-Path $RAG_DIR ".env"

    Write-Info "Checking configuration files..."

    if (-not (Test-Path $javaConfig)) {
        Write-Err "Java config not found: $javaConfig"
        Write-Err "Please copy from application-dev.yml.example and fill in correct values."
        Exit-WithPause
    }
    if (-not (Test-Path $ragEnv)) {
        Write-Err "RAG backend .env not found: $ragEnv"
        Write-Err "Please copy from .env.example and fill in correct values."
        Exit-WithPause
    }

    # 读取关键密钥
    $javaAdminKey = Get-YamlPathValue $javaConfig "stellar.jwt.admin-secret-key"
    $javaUserKey  = Get-YamlPathValue $javaConfig "stellar.jwt.user-secret-key"
    $javaSyncSec  = Get-YamlPathValue $javaConfig "stellar.rag.internal-sync-secret"
    $ragAdminKey  = Get-DotEnvValue $ragEnv "STELLAR_ADMIN_SECRET_KEY"
    $ragUserKey   = Get-DotEnvValue $ragEnv "STELLAR_USER_SECRET_KEY"
    $ragSyncSec   = Get-DotEnvValue $ragEnv "STELLAR_RAG_INTERNAL_SYNC_SECRET"
    $ragMallUrl   = Get-DotEnvValue $ragEnv "MALL_API_BASE_URL"

    $errors = 0
    if ($javaAdminKey -ne $ragAdminKey) {
        Write-Err "JWT admin secret mismatch: Java vs RAG .env STELLAR_ADMIN_SECRET_KEY"
        $errors++
    }
    if ($javaUserKey -ne $ragUserKey) {
        Write-Err "JWT user secret mismatch: Java vs RAG .env STELLAR_USER_SECRET_KEY"
        $errors++
    }
    if ($javaSyncSec -ne $ragSyncSec) {
        Write-Err "Internal sync secret mismatch: Java vs RAG .env STELLAR_RAG_INTERNAL_SYNC_SECRET"
        $errors++
    }

    $expectedMallUrl = "http://127.0.0.1:$BACKEND_PORT"
    if ($ragMallUrl -and $ragMallUrl -ne $expectedMallUrl) {
        Write-Warn "MALL_API_BASE_URL=$ragMallUrl, but Java backend port is $BACKEND_PORT"
        Write-Warn "Expected: $expectedMallUrl"
    }

    # 弱密钥提示
    @($javaAdminKey, $javaUserKey, $ragAdminKey, $ragUserKey) | ForEach-Object {
        if ($_ -and $_.Length -lt 32) {
            Write-Warn "JWT secret is too short (< 32 chars), please use a stronger key in production"
        }
    }

    if ($errors -gt 0) {
        Write-Err "Configuration consistency check failed. RAG backend will return 401/500 if keys mismatch."
        Exit-WithPause
    }

    Write-Ok "Configuration consistency check passed"
}

# ---------- 依赖服务检测 ----------
function Test-DependencyServices {
    $javaConfig = Join-Path $BACKEND_DIR "src\main\resources\application-dev.yml"

    # 默认端口，尝试从配置读取
    $mysqlHost = "127.0.0.1"
    $mysqlPort = 3306
    $redisHost = "127.0.0.1"
    $redisPort = 6380

    $mysqlHostVal = Get-YamlPathValue $javaConfig "stellar.datasource.host"
    $mysqlPortVal = Get-YamlPathValue $javaConfig "stellar.datasource.port"
    $redisHostVal = Get-YamlPathValue $javaConfig "stellar.redis.host"
    $redisPortVal = Get-YamlPathValue $javaConfig "stellar.redis.port"
    if ($mysqlHostVal) { $mysqlHost = $mysqlHostVal }
    if ($mysqlPortVal) { $mysqlPort = [int]$mysqlPortVal }
    if ($redisHostVal) { $redisHost = $redisHostVal }
    if ($redisPortVal) { $redisPort = [int]$redisPortVal }

    Write-Info "Checking MySQL at ${mysqlHost}:${mysqlPort}..."
    if (-not (Test-Port -Address $mysqlHost -Port $mysqlPort)) {
        Write-Err "MySQL is not reachable at ${mysqlHost}:${mysqlPort}"
        Write-Err "Please start MySQL and create database 'stellar_mall' before running this script."
        Exit-WithPause
    }
    Write-Ok "MySQL is reachable"

    Write-Info "Checking Redis at ${redisHost}:${redisPort}..."
    if (-not (Test-Port -Address $redisHost -Port $redisPort)) {
        Write-Warn "Redis is not reachable at ${redisHost}:${redisPort}"
        Write-Warn "Java backend will auto-degrade to local cache, but RAG/session features may be limited."
    } else {
        Write-Ok "Redis is reachable"
    }
}

# ---------- 主流程 ----------
try {
    Set-Location -LiteralPath $PROJECT_ROOT
    Write-Host "=========================================" -ForegroundColor Cyan
    Write-Host "     Stellar Mall Quick Start" -ForegroundColor Cyan
    Write-Host "=========================================" -ForegroundColor Cyan
    Write-Host ""
    Write-Info "Checking environment..."

    if (-not (Test-Path $BACKEND_DIR)) {
        Write-Err "Backend dir not found: $BACKEND_DIR"
        Exit-WithPause
    }
    if (-not (Test-Path $FRONTEND_DIR)) {
        Write-Err "Frontend dir not found: $FRONTEND_DIR"
        Exit-WithPause
    }

    Test-ConfigConsistency
    Test-DependencyServices

    Stop-ProcessByPort -Port $BACKEND_PORT -AllowedPatterns @("java", "maven", "mvnw")
    Stop-ProcessByPort -Port $RAG_PORT -AllowedPatterns @("python", "uvicorn")
    Stop-ProcessByPort -Port $FRONTEND_PORT -AllowedPatterns @("node", "npm", "vite")

    Write-Host ""
    Write-Host "===== Installing Java dependencies =====" -ForegroundColor Cyan
    $env:MAVEN_OPTS = "-Xms512m -Xmx1024m"
    & "$PROJECT_ROOT\mvnw.cmd" install -pl stellar-pojo,stellar-common -DskipTests -q
    if ($LASTEXITCODE -ne 0) {
        Write-Err "Java dependency install failed!"
        Exit-WithPause
    }
    Write-Ok "Java dependencies installed"

    Write-Host ""
    Write-Host "===== Starting Java Backend (Port: $BACKEND_PORT) =====" -ForegroundColor Cyan
    # 子窗口带明确标题并保持可见（不最小化），方便辨认和查看日志；外部设过的 OSS 凭据自动继承
    $backendCmd = "`$host.ui.RawUI.WindowTitle = 'Stellar-Java-8082'; Set-Location `"$BACKEND_DIR`"; & `"$PROJECT_ROOT\mvnw.cmd`" spring-boot:run"
    $backendProc = Start-Process -FilePath powershell.exe `
        -ArgumentList "-NoExit", "-Command", $backendCmd `
        -WindowStyle Normal -PassThru

    if (-not (Wait-ForPort -Port $BACKEND_PORT -Name "Java Backend" -MaxSeconds 180)) {
        Write-Err "Java backend startup timeout, check the backend PowerShell window for errors"
        Exit-WithPause
    }
    Write-Ok "API: http://localhost:$BACKEND_PORT"
    Write-Ok "Swagger: http://localhost:$BACKEND_PORT/doc.html"

    Write-Host ""
    Write-Host "===== Starting RAG Backend (Port: $RAG_PORT) =====" -ForegroundColor Cyan
    if (Test-Path $RAG_DIR) {
        # 固定使用系统 Python314（依赖都装在这里），避免 PATH 指向缺少 uvicorn 的其它 Python
        $pythonExe = "C:\Users\Yuki\AppData\Local\Programs\Python\Python314\python.exe"
        if (-not (Test-Path $pythonExe)) { $pythonExe = "python" }
        $ragCmd = "`$host.ui.RawUI.WindowTitle = 'Stellar-RAG-8000'; Set-Location `"$RAG_DIR`"; & `"$pythonExe`" -m uvicorn app.main:app --host 0.0.0.0 --port $RAG_PORT"
        $ragProc = Start-Process -FilePath powershell.exe `
            -ArgumentList "-NoExit", "-Command", $ragCmd `
            -WindowStyle Normal -PassThru

        if (-not (Wait-ForPort -Port $RAG_PORT -Name "RAG Backend" -MaxSeconds 60)) {
            Write-Err "RAG backend startup timeout, check the RAG PowerShell window for errors"
            if ($backendProc) { Stop-Process -Id $backendProc.Id -Force -ErrorAction SilentlyContinue }
            if ($ragProc)     { Stop-Process -Id $ragProc.Id -Force -ErrorAction SilentlyContinue }
            Stop-ProcessByPort -Port $BACKEND_PORT -AllowedPatterns @("java", "maven", "mvnw")
            Stop-ProcessByPort -Port $RAG_PORT -AllowedPatterns @("python", "uvicorn")
            Exit-WithPause
        }
        Write-Ok "RAG Backend: http://localhost:$RAG_PORT"
        Write-Ok "Docs: http://localhost:$RAG_PORT/docs"
    } else {
        Write-Warn "Skipping RAG backend (directory not found)"
    }

    Write-Host ""
    Write-Host "===== Starting Frontend (Port: $FRONTEND_PORT) =====" -ForegroundColor Cyan
    # 本机路径级执行策略禁止在 D:\AIProjects\... 下直接运行 .exe，Vite 的 esbuild 子进程会被静默终止
    # 将 esbuild.exe 复制到用户目录并显式指定，可避免 "The service was stopped: write EPIPE"
    $esbuildSrc = Join-Path $FRONTEND_DIR "node_modules\@esbuild\win32-x64\esbuild.exe"
    $esbuildBinDir = Join-Path $env:LOCALAPPDATA "Programs\esbuild-bin"
    $esbuildDst = Join-Path $esbuildBinDir "esbuild.exe"
    if (Test-Path $esbuildSrc) {
        if (-not (Test-Path $esbuildBinDir)) { New-Item -ItemType Directory -Path $esbuildBinDir -Force | Out-Null }
        Copy-Item -LiteralPath $esbuildSrc -Destination $esbuildDst -Force -ErrorAction Stop
        $env:ESBUILD_BINARY_PATH = $esbuildDst
        Write-Info "ESBUILD_BINARY_PATH=$esbuildDst"
    }
    $frontendCmd = "`$host.ui.RawUI.WindowTitle = 'Stellar-Frontend-5173'; Set-Location `"$FRONTEND_DIR`"; npm run dev"
    $frontendProc = Start-Process -FilePath powershell.exe `
        -ArgumentList "-NoExit", "-Command", $frontendCmd `
        -WindowStyle Normal -PassThru

    if (-not (Wait-ForPort -Port $FRONTEND_PORT -Name "Frontend" -MaxSeconds 60)) {
        Write-Err "Frontend startup timeout, check the frontend PowerShell window for errors"
        if ($backendProc) { Stop-Process -Id $backendProc.Id -Force -ErrorAction SilentlyContinue }
        if ($ragProc)     { Stop-Process -Id $ragProc.Id -Force -ErrorAction SilentlyContinue }
        Stop-ProcessByPort -Port $BACKEND_PORT -AllowedPatterns @("java", "maven", "mvnw")
        Stop-ProcessByPort -Port $RAG_PORT -AllowedPatterns @("python", "uvicorn")
        Exit-WithPause
    }

    Write-Host ""
    Write-Host "=========================================" -ForegroundColor Cyan
    Write-Host "     All Services Started" -ForegroundColor Cyan
    Write-Host "=========================================" -ForegroundColor Cyan
    Write-Host ""
    Write-Ok "Java Backend: http://localhost:$BACKEND_PORT"
    Write-Ok "RAG Backend:  http://localhost:$RAG_PORT"
    Write-Ok "Frontend:     http://localhost:$FRONTEND_PORT"
    Write-Ok "Admin:        http://localhost:$FRONTEND_PORT/admin/login"
    Write-Host ""
    Write-Info "Opening browser..."
    Start-Process "http://localhost:$FRONTEND_PORT"

    Write-Host ""
    Write-Ok "Keep this window open while services run."
    Write-Info "输入 q 并回车才会停止全部服务（误触单键不会退出）；直接关窗口只关闭本窗口，服务继续运行。"

    # 先清掉启动阶段（UAC 确认、双击回车等）积压在控制台缓冲区里的按键，防止误触发停止
    try {
        while ([Console]::KeyAvailable) { [void][Console]::ReadKey($true) }
    } catch { }

    # 用显式确认替代“按任意键退出”：缓冲空行/单字符一律忽略并重新提示；非交互宿主自动转入守护循环不自杀
    while ($true) {
        try {
            $answer = Read-Host "Type q + Enter to stop all services (输入 q 回车停止)"
            if ($null -eq $answer) { Start-Sleep -Seconds 5; continue }
            if ($answer.Trim().ToLower() -in @('q', 'quit', 'stop', 'exit')) { break }
            if ($answer.Trim() -ne '') { Write-Warn "Ignored '$answer' — type q and press Enter to stop services." }
        } catch {
            Start-Sleep -Seconds 10
        }
    }

    Write-Host ""
    Write-Info "Stopping services..."
    if ($backendProc) { Stop-Process -Id $backendProc.Id -Force -ErrorAction SilentlyContinue }
    if ($ragProc)      { Stop-Process -Id $ragProc.Id -Force -ErrorAction SilentlyContinue }
    if ($frontendProc){ Stop-Process -Id $frontendProc.Id -Force -ErrorAction SilentlyContinue }

    Start-Sleep -Seconds 1
    Stop-ProcessByPort -Port $BACKEND_PORT -AllowedPatterns @("java", "maven", "mvnw")
    Stop-ProcessByPort -Port $RAG_PORT -AllowedPatterns @("python", "uvicorn")
    Stop-ProcessByPort -Port $FRONTEND_PORT -AllowedPatterns @("node", "npm", "vite")

    Write-Ok "All services stopped"
} catch {
    Write-Err "ERROR: $_"
    Write-Host $_.ScriptStackTrace -ForegroundColor DarkGray
    Exit-WithPause
}
