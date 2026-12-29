# Run in a separate Windows PowerShell 5.1 process. No AWS or browser calls.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
. (Join-Path $root 'infra\desktop\Open-CS2Dashboard.ps1')

function Assert-Launcher([bool]$Condition, [string]$Message) {
    if (-not $Condition) { throw $Message }
}
if ($PSVersionTable.PSEdition -eq 'Desktop') {
    $manifest = (Get-Command Get-AuthenticodeSignature).Module.Path
    $expected = Join-Path $PSHOME 'Modules\Microsoft.PowerShell.Security\Microsoft.PowerShell.Security.psd1'
    Assert-Launcher ($manifest -eq $expected) 'Wrong security module'
}
foreach ($boundary in @('13:59:59','14:00:00','01:59:59','02:00:00')) {
    $at = [DateTimeOffset]::Parse("2026-12-29T${boundary}Z")
    Assert-Launcher ((Test-DashboardWindow $at) -eq ($boundary -in @('14:00:00','01:59:59'))) $boundary
}

$script:events = @()
$script:loginExit = 0
$script:targetAccount = '000000000000'
$script:state = 'Tunnel'
$script:openHours = $true
function Get-Content { '{"instance":"i-00000000000000000","account":"000000000000"}' }
function Set-Content {}
function Get-ChildItem {}
function Test-AmazonBinary { $true }
function Get-DashboardListener { $script:state }
function Test-DashboardHealth { $true }
function Test-DashboardWindow { $script:openHours }
function Get-MockAccount { $script:targetAccount }
function Start-Process {
    param($FilePath, $ArgumentList, $WindowStyle, [switch]$PassThru, [switch]$Wait)
    if ($FilePath -eq 'http://127.0.0.1:8501/') {
        $script:events += 'page'
        return
    }
    Assert-Launcher ($WindowStyle -eq 'Hidden') 'Unexpected console'
    $script:events += $ArgumentList[0]
    if ($ArgumentList[0] -eq 'ssm') {
        Assert-Launcher ($ArgumentList -contains 'AWS-StartPortForwardingSession') 'Wrong document'
        Assert-Launcher ($ArgumentList -contains 'portNumber=8501,localPortNumber=8501') 'Wrong ports'
        $script:state = 'Tunnel'
    }
    [pscustomobject]@{ ExitCode = if ($ArgumentList[0] -eq 'login') { $script:loginExit } else { 0 }; HasExited = $false }
}
$cli = 'Get-MockAccount'
$global:LASTEXITCODE = 0
function Confirm-Launch([string]$Mode, [bool]$ShouldFail, [string]$Expected) {
    $script:events = @()
    $script:state = $Mode
    $failed = $false
    try { Open-Dashboard } catch { $failed = $true }
    Assert-Launcher ($failed -eq $ShouldFail) "Unexpected result for $Mode"
    Assert-Launcher (($script:events -join ',') -eq $Expected) "Unexpected actions for $Mode"
}
Confirm-Launch 'Tunnel' $false 'page'
Confirm-Launch 'Occupied' $true ''
Confirm-Launch 'Free' $false 'login,ssm,logout,page'
$script:targetAccount = '111111111111'
Confirm-Launch 'Free' $true 'login,logout'
$script:loginExit = 1
Confirm-Launch 'Free' $true 'login,logout'
$script:openHours = $false
Confirm-Launch 'Free' $true ''
Write-Output 'PASS schedule boundaries, reuse, occupied port, reconnect, wrong account, login cancellation and closed hours'
