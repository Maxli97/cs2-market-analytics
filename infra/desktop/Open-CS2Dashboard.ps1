# Windows PowerShell 5.1. Keep this file UTF-8 with BOM for localized messages.
[CmdletBinding()]
param([switch]$CheckOnly)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
# A .lnk started from PowerShell 7 can inherit its incompatible modules.
# Resolve built-ins exclusively from this Windows PowerShell process.
if ($PSVersionTable.PSEdition -eq 'Desktop') {
    $env:PSModulePath = [IO.Path]::Combine($PSHOME, 'Modules')
    Import-Module -Name ([IO.Path]::Combine($env:PSModulePath, 'Microsoft.PowerShell.Security',
        'Microsoft.PowerShell.Security.psd1')) -ErrorAction Stop
}
$baseUrl = 'http://127.0.0.1:8501'
$profileName = 'cs2-private'
$region = 'us-east-1'
$cli = Join-Path $PSScriptRoot 'tools\cli\aws.exe'
$plugin = Join-Path $PSScriptRoot 'tools\session-manager-plugin.exe'

function Test-DashboardWindow([DateTimeOffset]$Now) {
    $localTime = $Now.ToOffset([TimeSpan]::FromHours(-7))
    return $localTime.Hour -ge 7 -and $localTime.Hour -lt 19
}

function Test-AmazonBinary([string]$File) {
    if (-not (Test-Path -LiteralPath $File -PathType Leaf)) { return $false }
    $signature = Get-AuthenticodeSignature -LiteralPath $File
    return $signature.Status -eq 'Valid' -and
        $signature.SignerCertificate.Subject -match 'Amazon Web Services, Inc\.'
}

function Get-DashboardListener([string]$Target) {
    $listeners = @(Get-NetTCPConnection -State Listen -ErrorAction Stop |
        Where-Object { $_.LocalPort -eq 8501 })
    if ($listeners.Count -eq 0) { return 'Free' }
    if ($listeners.Count -ne 1 -or $listeners[0].LocalAddress -ne '127.0.0.1') { return 'Occupied' }
    # Only the parent CLI's non-secret forwarding parameters identify our tunnel.
    $ownerId = $listeners[0].OwningProcess
    $owner = Get-CimInstance Win32_Process -Filter "ProcessId=$ownerId" -Property Name,ParentProcessId,ExecutablePath
    if (-not $owner -or $owner.Name -ne 'session-manager-plugin.exe') { return 'Occupied' }
    $parent = Get-CimInstance Win32_Process -Filter "ProcessId=$($owner.ParentProcessId)" -Property Name,CommandLine,ExecutablePath
    if (-not $parent -or $parent.Name -ne 'aws.exe' -or
        $parent.CommandLine -notmatch "(?:^|\s)--target\s+$Target(?:\s|$)" -or
        $parent.CommandLine -notmatch '(?:^|\s)--document-name\s+AWS-StartPortForwardingSession(?:\s|$)' -or
        $parent.CommandLine -notmatch '(?:^|\s)--parameters\s+portNumber=8501,localPortNumber=8501(?:\s|$)' -or
        -not (Test-AmazonBinary $owner.ExecutablePath) -or
        -not (Test-AmazonBinary $parent.ExecutablePath)) { return 'Occupied' }
    return 'Tunnel'
}

function Test-DashboardHealth {
    $response = $null
    try {
        $request = [System.Net.WebRequest]::Create("$baseUrl/_stcore/health")
        $request.Proxy = $null
        $request.AllowAutoRedirect = $false
        $request.Timeout = 3500
        $request.ReadWriteTimeout = 3500
        $response = $request.GetResponse()
        if ([int]$response.StatusCode -ne 200) { return $false }
        $reader = New-Object System.IO.StreamReader($response.GetResponseStream())
        try { return $reader.ReadToEnd().Trim() -eq 'ok' }
        finally { $reader.Dispose() }
    } catch { return $false }
    finally { if ($null -ne $response) { $response.Dispose() } }
}

function Connect-Dashboard([string]$Target, [string]$Account) {
    if (-not (Test-AmazonBinary $cli) -or -not (Test-AmazonBinary $plugin)) {
        throw 'AWS 连接工具缺失或数字签名无效。请重新配置快捷方式。'
    }
    # All environment changes are local to this launcher and its children.
    Get-ChildItem Env:AWS_* | ForEach-Object {
        [Environment]::SetEnvironmentVariable($_.Name, $null, 'Process')
    }
    $env:PATH = "$(Split-Path -Parent $plugin);$env:SystemRoot\System32;$env:SystemRoot"
    $env:AWS_CONFIG_FILE = Join-Path $PSScriptRoot 'connection.config'
    $env:AWS_SHARED_CREDENTIALS_FILE = Join-Path $PSScriptRoot 'unused-credentials'
    $env:AWS_LOGIN_CACHE_DIRECTORY = Join-Path $PSScriptRoot 'login-cache'
    $env:AWS_EC2_METADATA_DISABLED = 'true'
    $env:AWS_PROFILE = $profileName
    $env:AWS_REGION = $region
    $options = @('--profile', $profileName, '--region', $region, '--no-cli-pager')
    Set-Content -LiteralPath $env:AWS_CONFIG_FILE -Encoding ASCII -Value "[profile $profileName]`nregion = $region"
    try {
        $login = Start-Process -FilePath $cli -ArgumentList (@('login') + $options) -WindowStyle Hidden -PassThru -Wait
        if ($login.ExitCode -ne 0) { throw 'AWS 登录未完成。请重新双击，在浏览器中确认临时授权。' }
        $identity = & $cli sts get-caller-identity --query Account --output text @options
        if ($LASTEXITCODE -ne 0 -or "$identity".Trim() -ne $Account) {
            throw '未能确认项目的 AWS 账户，请检查登录时选择的账号。'
        }
        if (-not (Test-DashboardWindow ([DateTimeOffset]::UtcNow))) { throw '已过今日运行时段。' }
        $arguments = @('ssm', 'start-session', '--target', $Target,
            '--document-name', 'AWS-StartPortForwardingSession',
            '--parameters', 'portNumber=8501,localPortNumber=8501') + $options
        $process = Start-Process -FilePath $cli -ArgumentList $arguments -WindowStyle Hidden -PassThru
        $deadline = [DateTime]::UtcNow.AddSeconds(55)
        while ([DateTime]::UtcNow -lt $deadline -and -not $process.HasExited) {
            Start-Sleep -Milliseconds 600
            $state = Get-DashboardListener $Target
            if ($state -eq 'Occupied') { throw '本机 8501 端口被其他服务占用，未打开页面。' }
            if ($state -eq 'Tunnel' -and (Test-DashboardHealth)) { return }
        }
        throw '私有连接尚未就绪。请确认主机已启动且有 Session Manager 权限，稍后再试。'
    } finally {
        $logout = Start-Process -FilePath $cli -ArgumentList (@('logout') + $options) -WindowStyle Hidden -Wait -PassThru
        if ($logout.ExitCode -ne 0 -or @(Get-ChildItem -LiteralPath $env:AWS_LOGIN_CACHE_DIRECTORY -File -ErrorAction SilentlyContinue).Count) {
            throw '临时 AWS 登录缓存未确认清空，请检查 CS2 Dashboard 专用登录配置。'
        }
    }
}

function Open-Dashboard([switch]$VerifyOnly) {
    $targetFile = Join-Path $PSScriptRoot 'target.json'
    $project = Get-Content -LiteralPath $targetFile -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($project.instance -cnotmatch '^i-[0-9a-f]{17}$' -or $project.account -notmatch '^[0-9]{12}$') {
        throw '快捷方式的目标配置无效。'
    }
    if (-not (Test-DashboardWindow ([DateTimeOffset]::UtcNow))) {
        throw '仪表盘每天 07:00–19:00（UTC−7）运行。当前时段不会自动开机。'
    }
    $status = Get-DashboardListener $project.instance
    if ($status -eq 'Occupied') { throw '本机端口 8501 未连接到项目主机，已停止打开。' }
    if ($status -eq 'Tunnel') {
        if (-not (Test-DashboardHealth)) { throw '已有隧道暂时无法访问仪表盘，请稍后重试。' }
    } elseif ($VerifyOnly) {
        throw '尚未建立私有连接。'
    } else {
        Connect-Dashboard $project.instance $project.account
    }
    if ($VerifyOnly) { Write-Output 'Verified CS2 loopback tunnel and Streamlit health.' }
    else { Start-Process -FilePath "$baseUrl/" }
}

if ($MyInvocation.InvocationName -ne '.') {
    $single = New-Object System.Threading.Mutex($false, 'Local\CS2-Dashboard-8501')
    $owned = $false
    try {
        try { $owned = $single.WaitOne(0) } catch [System.Threading.AbandonedMutexException] { $owned = $true }
        if ($owned) { Open-Dashboard -VerifyOnly:$CheckOnly }
    } catch {
        if ($CheckOnly) { throw }
        Add-Type -AssemblyName System.Windows.Forms
        [void][System.Windows.Forms.MessageBox]::Show($_.Exception.Message, 'CS2 Dashboard')
        exit 1
    } finally {
        if ($owned) { $single.ReleaseMutex() }
        $single.Dispose()
    }
}
