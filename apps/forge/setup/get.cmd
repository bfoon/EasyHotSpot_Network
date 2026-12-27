<# : EasyHotSpot - get @@NAME@@ and build it. Double-click it, or run it in a terminal; run it again to update.
@echo off
setlocal
set "EHS_SELF=%~f0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "& ([ScriptBlock]::Create([IO.File]::ReadAllText($env:EHS_SELF)))"
set "EHS_RC=%ERRORLEVEL%"
echo.
pause
exit /b %EHS_RC%
#>
# Windows PowerShell 5.1 and newer. Only plain ASCII in this file.
$Name = '@@NAME@@'
$Url = '@@URL@@'
$Trust = @(@@TRUST_PS@@)
$script:Failed = @()
$script:Runs = @()
$script:Notes = @()
$Win = ($env:OS -eq 'Windows_NT')

function Say($t) { Write-Host ''; Write-Host "== $t" -ForegroundColor Cyan }
function Note($t) { $script:Notes += $t; Write-Host "   $t" -ForegroundColor Yellow }
function Have($c) { return [bool](Get-Command $c -ErrorAction SilentlyContinue) }
function Step($what, $cmd, $rest) {
    Write-Host "   > $what" -ForegroundColor DarkGray
    try { & $cmd @rest | Out-Host; $rc = $LASTEXITCODE } catch { Write-Host "   $_" -ForegroundColor Red; $rc = 1 }
    if ($rc -ne 0) { $script:Failed += $what; Write-Host "   This step failed: $what" -ForegroundColor Red; return $false }
    return $true
}
function Has($d, $f) { return Test-Path -LiteralPath (Join-Path $d $f) }
function Text($p) { return [IO.File]::ReadAllText($p) }

function New-Secret {
    $b = New-Object byte[] 36
    $r = [Security.Cryptography.RandomNumberGenerator]::Create(); $r.GetBytes($b); $r.Dispose()
    return ([Convert]::ToBase64String($b) -replace '[+/=]', 'x')
}
# .env from the project's example, made to fit one computer: a secret of its own, debug on, and what only exists
# between Docker containers (db, redis ...) switched off
function Set-Env($d) {
    if (Has $d '.env') { return }
    $from = @('.env.example', '.env.sample', 'env.example', '.env.dist') | Where-Object { Has $d $_ } | Select-Object -First 1
    if (-not $from) { return }
    $lines = (Text (Join-Path $d $from)) -split "`r?`n"
    $inside = '(^|@|//)(db|database|postgres|postgresql|mysql|mariadb|redis|rabbitmq|mongo|mongodb|memcached|minio)(:\d+)?(/|$)'
    $service = '^(DB|DATABASE|POSTGRES|POSTGRESQL|PG|SQL|MYSQL|MARIADB|REDIS|CELERY|CACHE|CHANNEL|CHANNELS|BROKER|RABBITMQ|MONGO|MONGODB|MEMCACHED|MINIO)$'   # their other lines go off with them
    $off = @{}
    foreach ($l in $lines) { if ($l -match '^\s*([A-Za-z]+)[A-Za-z0-9_]*\s*=\s*["'']?(.*?)["'']?\s*$') { $k = $Matches[1]; $v = $Matches[2]; if ($k -match $service -and $v -match $inside) { $off[$k] = 1 } } }
    $out = foreach ($l in $lines) {
        if ($l -match '^\s*([A-Za-z]+)([A-Za-z0-9_]*)\s*=\s*(.*?)\s*$') {
            $group = $Matches[1]; $key = $Matches[1] + $Matches[2]; $v = $Matches[3]
            if ($off.ContainsKey($group) -or $v.Trim('"', "'") -match $inside) { "# (only between Docker containers) $l" }
            elseif ($key -match 'SECRET_KEY$|^APP_SECRET$' -and ($v -eq '' -or $v -match 'replace|change|your|example|secret|insecure|xxx')) { "$key=$(New-Secret)" }
            elseif ($key -match '(^|_)DEBUG$' -and $v -match '^["'']?(0|false|no|off)["'']?$') { "$key=1" }
            else { $l }
        } else { $l }
    }
    [IO.File]::WriteAllText((Join-Path $d '.env'), (($out -join "`n") + "`n"))
    Note "Settings: .env is made from $from. Look through it for passwords and keys the project needs."
}

function Find-Python {
    foreach ($c in @(@('py', '-3'), @('python'), @('python3'))) {
        if (Have $c[0]) {
            $extra = @($c | Select-Object -Skip 1)
            try { $v = & $c[0] @extra -c 'import sys; print(sys.version_info[0])' } catch { continue }
            if ($LASTEXITCODE -eq 0 -and "$v".Trim() -eq '3') { return ,$c }        # (not the Microsoft Store stand-in)
        }
    }
    return $null
}
function Build-Python($d) {
    Say "Python: $d"
    $bin = 'bin/python'; if ($Win) { $bin = 'Scripts\python.exe' }
    $py = Join-Path (Join-Path $d '.venv') $bin
    if (-not (Test-Path -LiteralPath $py)) {
        $c = Find-Python
        if (-not $c) { $script:Failed += 'Python'; Note 'Python is missing: install it from python.org (tick "Add to PATH"), then run this again.'; return }
        $extra = @($c | Select-Object -Skip 1)
        if (-not (Step 'make .venv' $c[0] ($extra + @('-m', 'venv', (Join-Path $d '.venv'))))) { return }
    }
    $ok = $true
    if (Has $d 'requirements.txt') { $ok = Step 'install requirements.txt' $py @('-m', 'pip', 'install', '--disable-pip-version-check', '-q', '-r', (Join-Path $d 'requirements.txt')) }
    elseif ((Has $d 'pyproject.toml') -or (Has $d 'setup.py')) { $ok = Step 'install the project' $py @('-m', 'pip', 'install', '--disable-pip-version-check', '-q', '-e', $d) }
    if (Has $d 'manage.py') {
        if ($ok -and -not (Step 'prepare the database (migrate)' $py @('manage.py', 'migrate', '--noinput'))) { Note 'The database could not be prepared: check the database settings in .env.' }
        $script:Runs += ,@($d, "$py", 'manage.py', 'runserver')
        Note "A first administrator: cd `"$d`"; & `"$py`" manage.py createsuperuser"
    } elseif ($ok) { foreach ($f in 'main.py', 'app.py') { if (Has $d $f) { $script:Runs += ,@($d, "$py", $f); break } } }
}
function Build-Node($d) {
    Say "Node.js: $d"
    if (-not (Have 'npm')) { $script:Failed += 'Node.js'; Note 'Node.js is missing: install it from nodejs.org, then run this again.'; return }
    $npm = 'npm'; $npx = 'npx'; if ($Win) { $npm = 'npm.cmd'; $npx = 'npx.cmd' }
    $j = Text (Join-Path $d 'package.json') | ConvertFrom-Json
    if (Has $d 'pnpm-lock.yaml') { $ok = Step 'pnpm install' $npx @('--yes', 'pnpm', 'install') }
    elseif (Has $d 'yarn.lock') { $ok = Step 'yarn install' $npx @('--yes', 'yarn', 'install') }
    elseif (Has $d 'package-lock.json') { $ok = Step 'npm ci' $npm @('ci', '--no-fund', '--no-audit') }
    else { $ok = Step 'npm install' $npm @('install', '--no-fund', '--no-audit') }
    if (-not $ok) { return }
    $s = @(); if ($j.scripts) { $s = @($j.scripts.PSObject.Properties | ForEach-Object { $_.Name }) }
    if ($s -contains 'build') { [void](Step 'npm run build' $npm @('run', 'build')) }
    foreach ($r in 'dev', 'start', 'serve') { if ($s -contains $r) { $script:Runs += ,@($d, $npm, 'run', $r); break } }
}
function Simple($d, $title, $tool, $where, $rest, $run) {
    Say "${title}: $d"
    if (-not (Have $tool)) { $script:Failed += $title; Note "$title is missing ($tool): $where"; return }
    if ((Step "$tool $($rest -join ' ')" $tool $rest) -and $run) { $script:Runs += ,(@($d) + $run) }
}
function Build-Dir($d) {
    $found = $false
    Push-Location -LiteralPath $d
    try {
        if ((Has $d 'manage.py') -or (Has $d 'requirements.txt') -or (Has $d 'pyproject.toml') -or (Has $d 'setup.py')) { Set-Env $d; Build-Python $d; $found = $true }
        if (Has $d 'package.json') { Set-Env $d; Build-Node $d; $found = $true }
        if (Has $d 'composer.json') { Set-Env $d; Simple $d 'PHP' 'composer' 'get it from getcomposer.org' @('install', '--no-interaction') $null; $found = $true
            if ((Has $d 'artisan') -and (Have 'php')) { [void](Step 'php artisan key:generate' 'php' @('artisan', 'key:generate')); $script:Runs += ,@($d, 'php', 'artisan', 'serve') } }
        if (Has $d 'pubspec.yaml') { Simple $d 'Flutter' 'flutter' 'get it from flutter.dev' @('pub', 'get') @('flutter', 'run'); $found = $true }
        elseif ((Has $d 'gradlew.bat') -or (Has $d 'gradlew')) { $g = Join-Path $d 'gradlew'; if ($Win) { $g += '.bat' }; Say "Gradle: $d"; [void](Step 'gradlew assemble' $g @('assemble')); $found = $true }
        elseif (Has $d 'pom.xml') { Simple $d 'Maven' 'mvn' 'get it from maven.apache.org' @('-q', 'package', '-DskipTests') $null; $found = $true }
        if (Get-ChildItem -LiteralPath $d -File | Where-Object { $_.Extension -in '.sln', '.csproj', '.fsproj' }) { Simple $d '.NET' 'dotnet' 'get it from dot.net' @('build') @('dotnet', 'run'); $found = $true }
        if (Has $d 'go.mod') { Simple $d 'Go' 'go' 'get it from go.dev' @('build', './...') @('go', 'run', '.'); $found = $true }
        if (Has $d 'Cargo.toml') { Simple $d 'Rust' 'cargo' 'get it from rustup.rs' @('build') @('cargo', 'run'); $found = $true }
    } finally { Pop-Location }
    return $found
}

# ---- 1. git, and trust in this box
if (-not (Have 'git')) { Write-Host 'Git is missing: install it from git-scm.com, then run this again.' -ForegroundColor Red; exit 1 }
foreach ($t in $Trust) { & git config --global $t[0] $t[1] }
if ($Win) { & git config --global core.longpaths true }

# ---- 2. the project
$Here = (Get-Location).ProviderPath
if ($Win -and $Here -like "$env:windir*") { $Here = $env:USERPROFILE }
$Dir = Join-Path $Here $Name
if ((Split-Path $Here -Leaf) -eq $Name -and (Has $Here '.git')) { $Dir = $Here }           # run inside the project itself: update it
if (Has $Dir '.git') {
    Say "Updating $Dir"
    & git -C $Dir pull --ff-only | Out-Host
    if ($LASTEXITCODE -ne 0) { Note 'Not updated: you have changes of your own there, or the box did not answer. It is built as it is.' }
} elseif ((Test-Path -LiteralPath $Dir) -and (Get-ChildItem -LiteralPath $Dir -Force | Select-Object -First 1)) {
    Write-Host "There is another folder with this name already: $Dir. Rename it, or run this somewhere else." -ForegroundColor Red; exit 1
} else {
    Say "Getting $Name into $Dir"
    Write-Host '   When git asks: your user name and password of the box.'
    & git clone -c core.autocrlf=input $Url $Dir | Out-Host        # Linux line ends stay: a start script with Windows ones cannot run in Docker
    if ($LASTEXITCODE -ne 0) { Write-Host 'It could not be cloned: see what git says above.' -ForegroundColor Red; exit 1 }
}

# ---- 3. build it: the project's own way when it has one, else what its files ask for
$own = Join-Path (Join-Path $Dir '.ehs') 'setup.ps1'
$any = $false
if (Test-Path -LiteralPath $own) {
    Say "The project's own setup (.ehs/setup.ps1)"
    Push-Location -LiteralPath $Dir
    try { $global:LASTEXITCODE = 0; & ([ScriptBlock]::Create((Text $own))) | Out-Host; if ($LASTEXITCODE -ne 0) { $script:Failed += '.ehs/setup.ps1' } } catch { Write-Host $_ -ForegroundColor Red; $script:Failed += '.ehs/setup.ps1' } finally { Pop-Location }
    $any = $true
} else {
    if (Build-Dir $Dir) { $any = $true }
    $skip = 'node_modules', 'vendor', 'venv', 'env', 'build', 'dist', 'target', 'docs', 'static', 'android', 'ios'
    if (-not (Has $Dir 'pubspec.yaml')) {
        foreach ($s in (Get-ChildItem -LiteralPath $Dir -Directory | Where-Object { $_.Name -notlike '.*' -and $skip -notcontains $_.Name } | Select-Object -First 40)) { if (Build-Dir $s.FullName) { $any = $true } }
    }
}

# ---- 4. how it went
Write-Host ''
if ($script:Failed.Count) { Write-Host "Got $Name, but not everything worked: $($script:Failed -join ', ')." -ForegroundColor Red }
elseif ($any) { Write-Host "$Name is ready in $Dir" -ForegroundColor Green }
else { Write-Host "$Name is in $Dir. There is nothing to build in it." -ForegroundColor Green }
foreach ($n in $script:Notes) { Write-Host "  - $n" }
if ((Has $Dir 'docker-compose.yml') -or (Has $Dir 'compose.yaml') -or (Has $Dir 'docker-compose.yaml') -or (Has $Dir 'compose.yml')) {
    Write-Host '  - It also runs whole, with its database, in Docker:'
    Write-Host "      cd `"$Dir`""
    if ((Has $Dir '.env') -and (Text (Join-Path $Dir '.env')) -match '(?m)^# \(only between Docker containers\) ') {
        Write-Host "      (Get-Content .env) -replace '^# \(only between Docker containers\) ', '' | Set-Content .env      (switches the Docker settings on)"
    }
    Write-Host '      docker compose up -d --build'
}
if ($script:Runs.Count) {
    Write-Host 'To start it:'
    foreach ($r in $script:Runs) { $c = @($r | Select-Object -Skip 1 | ForEach-Object { if ($_ -match '\s') { "`"$_`"" } else { $_ } }) -join ' '; Write-Host "  cd `"$($r[0])`"; & $c" }
    if (-not $script:Failed.Count -and -not $env:EHS_NO_ASK) {
        $a = Read-Host 'Start it now? (y/N)'
        if ($a -match '^\s*y') { $r = $script:Runs[0]; Set-Location -LiteralPath $r[0]; $rest = @($r | Select-Object -Skip 2); Write-Host 'Ctrl+C stops it.'; & $r[1] @rest }
    }
}
if ($script:Failed.Count) { exit 1 }
exit 0
