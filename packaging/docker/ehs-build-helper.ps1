<#
  EasyHotSpot Windows build helper  (version __EHS_VERSION__)

  Builds the pipeline steps that say "runs_on: windows" (Flutter for Windows, Visual Studio / MSBuild, .NET …) for
  the box at __EHS_BOX__. It only ever talks to the box: it asks for a step, runs it in a fresh folder, and sends
  back the log and the files the step made.

  Try it:     powershell -ExecutionPolicy Bypass -File ehs-build-helper.ps1
  Keep it:    powershell -ExecutionPolicy Bypass -File ehs-build-helper.ps1 -Install    (as Administrator: starts with Windows)
  Remove it:  powershell -ExecutionPolicy Bypass -File ehs-build-helper.ps1 -Uninstall
#>
param([switch]$Install, [switch]$Uninstall, [switch]$Once)

$ErrorActionPreference = 'Stop'
$Box = '__EHS_BOX__'
$Token = '__EHS_TOKEN__'
$Name = '__EHS_NAME__'
$Version = '__EHS_VERSION__'
$TaskName = 'EasyHotSpot build helper'
$Home2 = Join-Path $env:ProgramData 'EasyHotSpot\build-helper'
$Work = Join-Path $Home2 'work'

if ($Uninstall) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Removed the scheduled task. The folder $Home2 can be deleted."
    exit 0
}
if ($Install) {
    New-Item -ItemType Directory -Force -Path $Home2 | Out-Null
    $me = Join-Path $Home2 'ehs-build-helper.ps1'
    Copy-Item -Force -Path $PSCommandPath -Destination $me
    $action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$me`""
    $trigger = New-ScheduledTaskTrigger -AtStartup
    $settings = New-ScheduledTaskSettingsSet -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit (New-TimeSpan -Days 3650)
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -User 'SYSTEM' -RunLevel Highest -Force | Out-Null
    Start-ScheduledTask -TaskName $TaskName
    Write-Host "The build helper runs now and starts with Windows. The box shows this PC as online in a few seconds."
    exit 0
}

# a box with its own (self-signed) certificate
if ($Box.StartsWith('https')) {
    if ($PSVersionTable.PSVersion.Major -lt 6) {
        Add-Type @"
using System.Net; using System.Security.Cryptography.X509Certificates;
public class EhsTrust : ICertificatePolicy { public bool CheckValidationResult(ServicePoint s, X509Certificate c, WebRequest r, int p) { return true; } }
"@
        [System.Net.ServicePointManager]::CertificatePolicy = New-Object EhsTrust
    }
}
[System.Net.ServicePointManager]::SecurityProtocol = [System.Net.SecurityProtocolType]::Tls12
$Headers = @{ Authorization = "Bearer $Token" }
$Skip = @{}
if ($PSVersionTable.PSVersion.Major -ge 6 -and $Box.StartsWith('https')) { $Skip = @{ SkipCertificateCheck = $true } }

function Say($text) { Write-Host ("[{0}] {1}" -f (Get-Date -Format 'HH:mm:ss'), $text) }

function Ask($path, $body) {
    $json = $body | ConvertTo-Json -Depth 6 -Compress
    return Invoke-RestMethod -Method Post -Uri "$Box/api/v1/docker/helper/$path" -Headers $Headers -Body $json `
        -ContentType 'application/json; charset=utf-8' -TimeoutSec 60 @Skip
}

function First-Line($cmd, $arg) {
    try {
        $out = & $cmd $arg 2>&1 | Select-Object -First 1
        if ($LASTEXITCODE -eq 0 -or $out) { return ("$out").Trim() }
    } catch { }
    return ''
}

function Tools {
    $t = @{}
    if (Get-Command flutter -ErrorAction SilentlyContinue) { $t.flutter = (First-Line 'flutter' '--version') -replace '^Flutter\s+', '' -replace '\s.*$', '' }
    if (Get-Command dotnet -ErrorAction SilentlyContinue) { $t.dotnet = First-Line 'dotnet' '--version' }
    $vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
    if (Test-Path $vswhere) {
        $vs = & $vswhere -latest -requires Microsoft.Component.MSBuild -property installationVersion 2>$null
        if ($vs) { $t.msbuild = "$vs".Trim() }
    }
    if (Get-Command node -ErrorAction SilentlyContinue) { $t.node = First-Line 'node' '--version' }
    if (Get-Command python -ErrorAction SilentlyContinue) { $t.python = (First-Line 'python' '--version') -replace '^Python\s+', '' }
    if (Get-Command git -ErrorAction SilentlyContinue) { $t.git = (First-Line 'git' '--version') -replace '^git version\s+', '' }
    if (Get-Command cmake -ErrorAction SilentlyContinue) { $t.cmake = (First-Line 'cmake' '--version') -replace '^cmake version\s+', '' }
    if (Get-Command go -ErrorAction SilentlyContinue) { $t.go = (First-Line 'go' 'version') -replace '^go version\s+', '' }
    if (Get-Command cargo -ErrorAction SilentlyContinue) { $t.cargo = (First-Line 'cargo' '--version') -replace '^cargo\s+', '' }
    $iscc = Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe'
    if (Test-Path $iscc) { $t.iscc = '6' }
    return $t
}

function About {
    $os = (Get-CimInstance Win32_OperatingSystem)
    return @{ name = $Name; version = $Version; os = "$($os.Caption) $($os.Version)"; tools = (Tools);
              cpus = [Environment]::ProcessorCount; memory_mb = [int]($os.TotalVisibleMemorySize / 1024) }
}

function Send-Log($id, $lines) {
    if ($lines.Count -eq 0) { return }
    try { Ask "job/$id/log" @{ text = (($lines -join "`n") + "`n") } | Out-Null } catch { }
}

function Zip-Artifacts($folder, $patterns, $zipPath) {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    if (Test-Path $zipPath) { Remove-Item -Force $zipPath }
    $zip = [System.IO.Compression.ZipFile]::Open($zipPath, 'Create')
    $count = 0
    try {
        foreach ($p in $patterns) {
            $full = Join-Path $folder ($p.TrimEnd('/', '\'))
            $items = @(Get-Item -Path $full -ErrorAction SilentlyContinue)
            foreach ($it in $items) {
                $files = if ($it.PSIsContainer) { Get-ChildItem -Path $it.FullName -Recurse -File } else { @($it) }
                foreach ($f in $files) {
                    $rel = $f.FullName.Substring($folder.Length).TrimStart('\').Replace('\', '/')
                    [System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, $f.FullName, $rel) | Out-Null
                    $count++
                }
            }
        }
    } finally { $zip.Dispose() }
    return $count
}

function Run-Job($job) {
    $id = $job.id
    $dir = Join-Path $Work $id
    if (Test-Path $dir) { Remove-Item -Recurse -Force $dir }
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    $src = Join-Path $Work "$id-source.zip"
    Invoke-WebRequest -Uri "$Box/api/v1/docker/helper/job/$id/source" -Headers $Headers -OutFile $src -UseBasicParsing -TimeoutSec 600 @Skip
    Expand-Archive -Path $src -DestinationPath $dir -Force
    Remove-Item -Force $src
    foreach ($k in $job.env.PSObject.Properties) { [Environment]::SetEnvironmentVariable($k.Name, "$($k.Value)", 'Process') }
    $code = 0
    $started = Get-Date
    Push-Location $dir
    try {
        foreach ($line in $job.script) {
            Send-Log $id @("$ $line")
            $buf = New-Object System.Collections.Generic.List[string]
            $last = Get-Date
            & cmd.exe /c "$line 2>&1" | ForEach-Object {
                $buf.Add("$_")
                if (((Get-Date) - $last).TotalSeconds -ge 3) { Send-Log $id $buf; $buf.Clear(); $last = Get-Date }
            }
            $code = $LASTEXITCODE
            Send-Log $id $buf
            if ($code -ne 0) { break }
            if (((Get-Date) - $started).TotalSeconds -gt $job.timeout) { $code = 124; Send-Log $id @("Stopped after $($job.timeout) s"); break }
        }
    } finally { Pop-Location }
    $zipPath = Join-Path $Work "$id-out.zip"
    $n = 0
    if ($code -eq 0 -and $job.artifacts) { $n = Zip-Artifacts $dir $job.artifacts $zipPath }
    $uri = "$Box/api/v1/docker/helper/job/$id/done?code=$code"
    if ($n -gt 0) {
        Invoke-RestMethod -Method Post -Uri $uri -Headers $Headers -InFile $zipPath -ContentType 'application/zip' -TimeoutSec 1800 @Skip | Out-Null
        Remove-Item -Force $zipPath
    } else {
        Invoke-RestMethod -Method Post -Uri $uri -Headers $Headers -Body '' -ContentType 'application/zip' -TimeoutSec 120 @Skip | Out-Null
    }
    Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue
    Say "Step $($job.name) of $($job.repo): exit $code, $n file(s) sent"
}

New-Item -ItemType Directory -Force -Path $Work | Out-Null
Say "EasyHotSpot build helper $Version for $Box"
$about = About
$toolsAt = Get-Date
while ($true) {
    try {
        if (((Get-Date) - $toolsAt).TotalMinutes -gt 30) { $about = About; $toolsAt = Get-Date }
        $r = Ask 'poll' $about
        if ($r.job) { Run-Job $r.job; continue }
        if ($Once) { break }
        Start-Sleep -Seconds ([Math]::Max(3, [int]$r.wait))
    } catch {
        Say "The box did not answer: $($_.Exception.Message)"
        if ($Once) { exit 1 }
        Start-Sleep -Seconds 15
    }
}
