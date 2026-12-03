# =============================================================================
# Ixora — local install for Windows
# =============================================================================
#
# Starts one Ixora instance on this machine with Docker Desktop or Podman
# Desktop, installs the `ixora` CLI and signs it in as admin. It installs the
# latest stable release, or the release named with -Version. Each release
# attaches this file.
#
#   irm https://github.com/ixora-ai/ixora/releases/latest/download/install.ps1 | iex
#
# `irm | iex` takes no flags. Set an environment variable first:
#
#   $env:IXORA_API_PORT = '28000'; irm <url> | iex
#
# or download the file and pass flags:
#
#   .\install.ps1 -Dir C:\ixora -ApiPort 28000
#
# The script never asks for administrator rights, never installs Docker or
# Podman, and never overwrites an existing .env. It is the Windows form of
# install.sh and follows the same steps.
#
# Every statement lives in a function, and the last line calls it. A download
# that is cut off partway runs nothing.
# =============================================================================

function Install-Ixora {
    [CmdletBinding()]
    param(
        # Folder for compose.yaml and .env.
        [string]$Dir = $env:IXORA_DIR,
        # Release to install. Default: the latest stable release.
        [string]$Version = $env:IXORA_VERSION,
        [ValidateSet('', 'docker', 'podman')]
        [string]$Runtime = $env:IXORA_RUNTIME,
        [string]$ApiPort = $env:IXORA_API_PORT,
        [string]$UiPort = $env:IXORA_UI_PORT,
        [string]$DbPort = $env:IXORA_DB_PORT,
        # Do not install the ixora CLI.
        [switch]$NoCli,
        # Do not create the admin or sign the CLI in.
        [switch]$NoRegister,
        # Read the admin password from standard input.
        [switch]$PasswordStdin,
        # Answer yes to every question.
        [switch]$Yes,
        # Move an existing install to the latest stable release, or to -Version.
        [switch]$Upgrade,
        # Stop and remove the containers. Keeps the data.
        [switch]$Uninstall,
        # With -Uninstall: also delete the data volumes.
        [switch]$Purge
    )

    $ErrorActionPreference = 'Stop'

    $repoUrl = 'https://github.com/ixora-ai/ixora'
    $docsUrl = 'https://github.com/ixora-ai/ixora/blob/main/docs/config.md#release-compose'
    # Every 1.x CLI, prereleases of 1.0.0 included. npm.cmd is a batch file, so
    # the range must hold no character that cmd.exe reads as a redirection
    # ('>' or '^'). This hyphen range means >=1.0.0-0 <2.0.0-0.
    $cliPackage = '@ibm/ixora@1.0.0-0 - 1'
    $instanceId = 'local'

    function Test-Truthy([string]$Value) { return $Value -match '^(1|true|yes|y)$' }
    function Write-Step([string]$Text) { Write-Host "`n==> $Text" }
    function Stop-Install([string]$Text) { throw $Text }
    function Test-Command([string]$Name) { return [bool](Get-Command $Name -ErrorAction SilentlyContinue) }

    if (Test-Truthy $env:IXORA_NO_CLI) { $NoCli = $true }
    if (Test-Truthy $env:IXORA_NO_REGISTER) { $NoRegister = $true }
    if (Test-Truthy $env:IXORA_PASSWORD_STDIN) { $PasswordStdin = $true }
    if (Test-Truthy $env:IXORA_YES) { $Yes = $true }
    $downloadUrl = $env:IXORA_DOWNLOAD_URL
    # Nested functions share results through this table.
    $state = @{ Runtime = $Runtime; IxoraBin = ''; Registered = $false }

    # Compose reads these names too, and the process environment wins over
    # .env. The script owns them from here, so compose sees only what .env holds.
    foreach ($name in 'IXORA_VERSION', 'IXORA_API_PORT', 'IXORA_UI_PORT', 'IXORA_DB_PORT') {
        Remove-Item "Env:$name" -ErrorAction SilentlyContinue
    }

    if (-not $Dir) { $Dir = Join-Path $HOME 'ixora' }
    if ($Purge -and -not $Uninstall) { Stop-Install '-Purge works only with -Uninstall.' }
    foreach ($port in $ApiPort, $UiPort, $DbPort) {
        if ($port -and $port -notmatch '^\d+$') { Stop-Install "A port is a number, not '$port'." }
    }
    $versionChosen = $Version
    if ($Version -and $Version -notmatch '^v\d[A-Za-z0-9._-]*$') {
        Stop-Install "'$Version' is not a release tag. A tag looks like v1.0.0."
    }
    if (-not $Version -and $downloadUrl -and -not $Uninstall) {
        Stop-Install 'IXORA_DOWNLOAD_URL needs a release tag. Pass -Version <tag>.'
    }

    # With no -Version, asks GitHub which release is the latest:
    # /releases/latest redirects to /releases/tag/<tag>. GitHub never names a
    # prerelease there.
    function Get-LatestVersion {
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
        $latest = ''
        try {
            $response = Invoke-WebRequest -Uri "$repoUrl/releases/latest" -Method Head -UseBasicParsing
            # Windows PowerShell 5.1 and PowerShell 7 keep the final address in different places.
            if ($response.BaseResponse.ResponseUri) { $latest = $response.BaseResponse.ResponseUri.AbsoluteUri }
            else { $latest = $response.BaseResponse.RequestMessage.RequestUri.AbsoluteUri }
        }
        catch { $latest = '' }
        if ($latest -notmatch '/releases/tag/(v\d[A-Za-z0-9._-]*)$') {
            Stop-Install "Could not find the latest release at $repoUrl/releases/latest. Check your network, or pass -Version <tag>."
        }
        $tag = $Matches[1]
        if ($tag -like 'v0.*') {
            Stop-Install @"
The latest stable release is $tag, and this script installs v1.0.0 or later.
  To install a prerelease, pass its tag with -Version. The tags are listed at $repoUrl/releases
"@
        }
        return $tag
    }

    # Read the password before anything else can touch standard input.
    $adminPassword = ''
    if ($PasswordStdin) {
        $adminPassword = [Console]::In.ReadLine()
        if (-not $adminPassword) { Stop-Install '-PasswordStdin found no password on standard input.' }
        if ($adminPassword.Length -lt 12) { Stop-Install 'The admin password needs at least 12 characters.' }
    }

    # Runs a native command. Windows PowerShell 5.1 turns redirected error
    # output into terminating errors under 'Stop', so the preference is relaxed
    # for the call. Returns the exit code; -Quiet hides the output, -Capture
    # returns standard output instead.
    function Invoke-Native {
        param([string]$File, [string[]]$Arguments, [switch]$Quiet, [switch]$Capture)
        $saved = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        try {
            if ($Capture) {
                $out = & $File @Arguments 2>$null
                return $out
            }
            if ($Quiet) { & $File @Arguments *> $null } else { & $File @Arguments | Out-Host }
            return $LASTEXITCODE
        }
        finally { $ErrorActionPreference = $saved }
    }

    # Runs compose in the install folder.
    function Invoke-Compose {
        param([string[]]$Arguments, [switch]$Quiet, [switch]$Capture)
        Push-Location $Dir
        try { return Invoke-Native -File $state.Runtime -Arguments (@('compose') + $Arguments) -Quiet:$Quiet -Capture:$Capture }
        finally { Pop-Location }
    }

    function Confirm-Step([string]$Question) {
        if ($Yes) { return $true }
        if (-not [Environment]::UserInteractive -or [Console]::IsInputRedirected) { return $false }
        return (Read-Host "$Question [y/N]") -match '^(y|yes)$'
    }

    # --- Step 1: check the machine -------------------------------------------

    function Test-DockerReady {
        return (Test-Command docker) -and
            ((Invoke-Native docker @('compose', 'version') -Quiet) -eq 0) -and
            ((Invoke-Native docker @('info') -Quiet) -eq 0)
    }

    function Find-Runtime {
        if (-not $state.Runtime) {
            if (Test-DockerReady) { $state.Runtime = 'docker' }
            elseif (Test-Command podman) { $state.Runtime = 'podman' }
            elseif (Test-Command docker) { $state.Runtime = 'docker' }
            else {
                Stop-Install @'
Docker or Podman is required, and neither is installed.
  Docker Desktop: https://docs.docker.com/desktop/setup/install/windows-install/
  Podman Desktop: https://podman-desktop.io/downloads
'@
            }
        }
        if (-not (Test-Command $state.Runtime)) { Stop-Install "'$($state.Runtime)' is not installed." }

        if ($state.Runtime -eq 'docker') {
            if ((Invoke-Native docker @('compose', 'version') -Quiet) -ne 0) {
                Stop-Install 'Docker has no compose plugin. Install Docker Desktop, which includes it.'
            }
            if ((Invoke-Native docker @('info') -Quiet) -ne 0) {
                Stop-Install 'Docker is installed but not running. Start Docker Desktop, then run this script again.'
            }
        }
        else {
            if ((Invoke-Native podman @('info') -Quiet) -ne 0) {
                if (-not (Confirm-Step 'The Podman machine is not running. Start it now?')) {
                    Stop-Install "Start the Podman machine with 'podman machine start', then run this script again."
                }
                if ((Invoke-Native podman @('machine', 'start')) -ne 0) {
                    Stop-Install "Podman could not start its machine. If none exists, create it with 'podman machine init'."
                }
            }
            if ((Invoke-Native podman @('compose', 'version') -Quiet) -ne 0) {
                Stop-Install 'Podman has no compose provider. In Podman Desktop, open Settings > Resources and set up Compose.'
            }
        }

        # Readiness comes from 'compose up --wait' only. The script never polls a port.
        $help = (Invoke-Native $state.Runtime @('compose', 'up', '--help') -Capture) -join "`n"
        if ($help -notmatch '--wait') {
            Stop-Install "'$($state.Runtime) compose up' has no --wait flag. Update to Docker Compose 2.1.1 or later."
        }
        Write-Host "Container tool: $($state.Runtime) compose"
    }

    # Lists listening sockets. Never connects to a port.
    function Test-Ports([string[]]$Ports) {
        $listening = [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners() |
            ForEach-Object { $_.Port }
        $busy = @($Ports | Where-Object { $listening -contains [int]$_ })
        if ($busy.Count -gt 0) {
            Stop-Install "These ports are in use: $($busy -join ' '). Stop what holds them, or choose others with -ApiPort, -UiPort and -DbPort."
        }
    }

    function Test-Disk {
        try {
            $drive = Get-PSDrive -Name ([IO.Path]::GetPathRoot($Dir).Substring(0, 1)) -ErrorAction Stop
            if ($drive.Free -and $drive.Free -lt 5GB) {
                Write-Warning "Less than 5 GB is free on drive $($drive.Name). The images need about 4 GB."
            }
        }
        catch { Write-Verbose "Could not read the free disk space: $_" }
    }

    function Test-StackRunning {
        if (-not ((Test-Path (Join-Path $Dir 'compose.yaml')) -and (Test-Path (Join-Path $Dir '.env')))) { return $false }
        return [bool](Invoke-Compose @('ps', '-q') -Capture | Where-Object { $_ })
    }

    # --- Step 2: install the CLI ----------------------------------------------

    function Get-CliMajor([string]$File) {
        $text = (Invoke-Native $File @('--cli-version') -Capture | Select-Object -First 1)
        if ("$text" -match '^(\d+)\.') { return [int]$Matches[1] }
        return 0
    }

    function Install-Cli {
        $state.IxoraBin = ''
        $existing = Get-Command ixora.cmd -ErrorAction SilentlyContinue
        if ($existing -and (Get-CliMajor $existing.Source) -ge 1) {
            $state.IxoraBin = $existing.Source
            Write-Host "The ixora CLI is already installed: $($state.IxoraBin)"
            return
        }
        if ($NoCli) { Write-Host 'Skipping the ixora CLI (-NoCli).'; return }

        $nodeMajor = 0
        if (Test-Command node) {
            $nodeText = (Invoke-Native node @('-v') -Capture | Select-Object -First 1)
            if ("$nodeText" -match '^v(\d+)\.') { $nodeMajor = [int]$Matches[1] }
        }
        if ($nodeMajor -lt 22 -or -not (Test-Command npm)) {
            Write-Warning "The ixora CLI needs Node.js 22 or later with npm. Install it from https://nodejs.org/en/download, then run: npm install -g `"$cliPackage`""
            return
        }
        # On Windows the global npm folder is under the user's AppData, so no
        # administrator rights are needed.
        if ((Invoke-Native npm.cmd @('install', '-g', $cliPackage)) -ne 0) { Stop-Install "npm could not install $cliPackage." }
        $prefix = (Invoke-Native npm.cmd @('prefix', '-g') -Capture | Select-Object -First 1)
        $candidate = Join-Path "$prefix" 'ixora.cmd'
        if (-not (Test-Path $candidate)) { Stop-Install "npm finished, but $candidate is missing." }
        if ((Get-CliMajor $candidate) -lt 1) { Stop-Install "npm installed an ixora CLI older than 1.0 at $candidate." }
        $state.IxoraBin = $candidate
        Write-Host "Installed the ixora CLI: $candidate"
    }

    # --- Step 3: get the release ----------------------------------------------

    function Get-ReleaseFiles([string[]]$Files) {
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
        $tmp = Join-Path ([IO.Path]::GetTempPath()) ("ixora-" + [Guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path $tmp | Out-Null
        try {
            foreach ($file in @('SHA256SUMS') + $Files) {
                try { Invoke-WebRequest -UseBasicParsing -Uri "$downloadUrl/$file" -OutFile (Join-Path $tmp $file) }
                catch { Stop-Install "Could not download $downloadUrl/$file. Check the release tag and your network. $_" }
            }
            $sums = Get-Content (Join-Path $tmp 'SHA256SUMS')
            foreach ($file in $Files) {
                $line = $sums | Where-Object { ($_ -split '\s+', 2)[1] -in @($file, "*$file") } | Select-Object -First 1
                if (-not $line) { Stop-Install "SHA256SUMS of $Version does not list $file." }
                $expected = ($line -split '\s+')[0]
                $actual = (Get-FileHash -Algorithm SHA256 (Join-Path $tmp $file)).Hash
                if ($expected -ne $actual) { Stop-Install "The checksum of $file does not match SHA256SUMS. Nothing was installed." }
            }
            foreach ($file in $Files) { Move-Item -Force (Join-Path $tmp $file) (Join-Path $Dir $file) }
            Write-Host "Downloaded $($Files -join ' ') ($Version) to $Dir"
        }
        finally { Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue }
    }

    function Get-InstalledVersion {
        $compose = Join-Path $Dir 'compose.yaml'
        if (-not (Test-Path $compose)) { return '' }
        $match = Select-String -Path $compose -Pattern 'ixora-api:\$\{IXORA_VERSION:-([^}]*)\}' | Select-Object -First 1
        if ($match) { return $match.Matches[0].Groups[1].Value }
        return ''
    }

    # --- Step 4: write settings -----------------------------------------------

    function Get-EnvValue([string]$Name) {
        $envFile = Join-Path $Dir '.env'
        if (-not (Test-Path $envFile)) { return '' }
        $line = Get-Content $envFile | Where-Object { $_ -match "^$Name=" } | Select-Object -Last 1
        if ($line) { return ($line -split '=', 2)[1] }
        return ''
    }

    # The ports of an existing .env, or of the flags before one exists.
    function Read-Ports {
        $api = $ApiPort; $ui = $UiPort; $db = $DbPort
        if (Test-Path (Join-Path $Dir '.env')) {
            $api = Get-EnvValue 'IXORA_API_PORT'; $ui = Get-EnvValue 'IXORA_UI_PORT'; $db = Get-EnvValue 'IXORA_DB_PORT'
        }
        $state.EffApi = if ($api) { $api } else { '18000' }
        $state.EffUi = if ($ui) { $ui } else { '13000' }
        $state.EffDb = if ($db) { $db } else { '15432' }
        $state.ApiUrl = "http://127.0.0.1:$($state.EffApi)"
        $state.UiUrl = "http://localhost:$($state.EffUi)"
    }

    function Write-EnvFile {
        $bytes = New-Object byte[] 24
        $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
        try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
        $dbPass = -join ($bytes | ForEach-Object { $_.ToString('x2') })

        $lines = @(Get-Content (Join-Path $Dir 'example.env'))
        if (-not ($lines -contains 'DB_PASS=')) { Stop-Install "example.env of $Version has no empty DB_PASS line." }
        $lines = $lines | ForEach-Object { if ($_ -eq 'DB_PASS=') { "DB_PASS=$dbPass" } else { $_ } }
        if ($ApiPort) { $lines += "IXORA_API_PORT=$ApiPort" }
        if ($UiPort) { $lines += "IXORA_UI_PORT=$UiPort" }
        if ($DbPort) { $lines += "IXORA_DB_PORT=$DbPort" }
        # Line feeds and no byte-order mark: compose and the API read this file.
        [IO.File]::WriteAllText((Join-Path $Dir '.env'), (($lines -join "`n") + "`n"), (New-Object Text.UTF8Encoding $false))
        Write-Host "Wrote $(Join-Path $Dir '.env') with a random database password."
    }

    # --- Step 5: start --------------------------------------------------------

    function Start-Stack([switch]$Pull) {
        if ($Pull) {
            Write-Host 'Pulling the images. The first pull can take several minutes.'
            if ((Invoke-Compose @('pull')) -ne 0) {
                Stop-Install "Could not pull the images of $(Get-InstalledVersion). Check your network. If the registry asks for a sign-in, run '$($state.Runtime) login ghcr.io' first."
            }
        }
        Write-Host 'Starting the instance and waiting until it is healthy.'
        if ((Invoke-Compose @('up', '-d', '--wait')) -ne 0) {
            Write-Host "`nThe instance did not become healthy. Container status:"
            Invoke-Compose @('ps') | Out-Null
            Write-Host "`nLast lines of the API log:"
            Invoke-Compose @('logs', '--tail', '40', 'api') | Out-Null
            Write-Host @"

Likely causes:
  - A port is in use. Choose others in $Dir\.env (IXORA_API_PORT, IXORA_UI_PORT, IXORA_DB_PORT).
  - Docker Desktop or the Podman machine is stopped or out of memory.
  - Podman: the compose provider is missing. Check 'podman compose version'.
  - The database volume holds another password. This happens when .env was deleted and made again.
"@
            Stop-Install 'Fix the cause, then run this script again. It keeps your .env and your data.'
        }
    }

    # --- Step 6: create the admin and sign the CLI in -------------------------

    function Write-ManualRegister {
        Write-Host @"
To create the admin and sign the CLI in, run:
  cd $Dir
  $($state.Runtime) compose exec api python -m auth invite admin --role admin
  ixora instances add --id $instanceId --agentos-url $($state.ApiUrl) --invite
"@
    }

    function Register-Instance {
        $state.Registered = $false
        if ($NoRegister) { Write-Host 'Skipping the admin and the CLI sign-in (-NoRegister).'; return }
        if (-not $state.IxoraBin) { Write-Host 'The ixora CLI is not installed, so the instance is not registered.'; return }

        # An invite for an existing admin resets its password, so a CLI whose
        # sign-in works is left alone. A sign-in that no longer works (the data
        # was deleted and made again) gets a new code.
        $action = 'add'
        $knownUrl = ''
        try {
            $list = (Invoke-Native $state.IxoraBin @('instances', 'list', '--json') -Capture) -join "`n"
            $knownUrl = (ConvertFrom-Json $list | Where-Object { $_.id -eq $instanceId } | Select-Object -First 1).url
        }
        catch { Write-Verbose "Could not read the CLI's instances: $_" }
        if ($knownUrl -and $knownUrl -ne $state.ApiUrl) {
            Write-Warning "The CLI already has an instance '$instanceId' at $knownUrl, not $($state.ApiUrl). It was left as it is. To replace it, run 'ixora instances remove $instanceId', then this script again."
            return
        }
        if ($knownUrl) {
            if ((Invoke-Native $state.IxoraBin @('status', '-i', $instanceId) -Quiet) -eq 0) {
                Write-Host "The CLI is already signed in to '$instanceId'. The admin was left as it is."
                $state.Registered = $true
                return
            }
            Write-Host "The CLI knows '$instanceId', but its sign-in no longer works. Signing in again with a new admin password."
            $action = 'login'
        }
        if (-not $PasswordStdin -and [Console]::IsInputRedirected) {
            Write-Host 'No terminal to ask for the admin password, and no -PasswordStdin.'
            return
        }

        $code = Invoke-Compose @('exec', '-T', 'api', 'python', '-m', 'auth', 'invite', 'admin', '--role', 'admin') -Capture |
            ForEach-Object { "$_".Trim() } | Where-Object { $_ -like 'ixc_*' } | Select-Object -First 1
        if (-not $code) { Write-Warning 'The API did not return an invite code.'; return }

        if ($action -eq 'add') {
            $cliArgs = @('instances', 'add', '--id', $instanceId, '--name', 'Local', '--agentos-url', $state.ApiUrl)
        }
        else { $cliArgs = @('login', '-i', $instanceId) }

        $saved = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        try {
            if ($PasswordStdin) {
                $OutputEncoding = New-Object Text.UTF8Encoding $false
                "$code`n$adminPassword" | & $state.IxoraBin @cliArgs --invite-stdin --password-stdin
            }
            else {
                Write-Host 'Choose the password of the admin user. It needs at least 12 characters.'
                & $state.IxoraBin @cliArgs --invite $code
            }
            $state.Registered = ($LASTEXITCODE -eq 0)
        }
        finally { $ErrorActionPreference = $saved }
        if (-not $state.Registered) { Write-Warning 'The CLI did not finish the sign-in.' }
    }

    # --- Step 7: hand over ----------------------------------------------------

    function Write-HandOver {
        Write-Step "Ixora $(Get-InstalledVersion) is running"
        Write-Host "  API:     $($state.ApiUrl)"
        Write-Host "  Web UI:  $($state.UiUrl)"
        Write-Host "  Folder:  $Dir`n"
        if (-not $state.Registered) { Write-ManualRegister; Write-Host "`nThen:" }
        else { Write-Host "The CLI is signed in to '$instanceId' as admin. Next:" }
        Write-Host @"
  ixora models providers add anthropic      # add a model provider; prompts for the key
  ixora models default <provider:model>     # choose the default model
  ixora connections add                     # store an IBM i connection
  ixora skills install                      # optional: skills for coding agents
  ixora ui                                  # open the web UI, signed in

Stop, start and upgrade: $docsUrl
"@
    }

    # --- Modes ----------------------------------------------------------------

    $project = if ($env:COMPOSE_PROJECT_NAME) { $env:COMPOSE_PROJECT_NAME } else { 'ixora' }

    if ($Uninstall) {
        Find-Runtime
        if (-not (Test-Path (Join-Path $Dir 'compose.yaml'))) { Stop-Install "No install found in $Dir. Pass its folder with -Dir." }
        if ($Purge) {
            Write-Host 'This deletes the Ixora containers AND the data volumes: the database, stored passwords, keys, agents and sessions.'
            Write-Host 'It cannot be undone.'
            if (-not (Confirm-Step "Delete all Ixora data in the install at ${Dir}?")) {
                Stop-Install 'Nothing was deleted. Pass -Yes to delete without a question.'
            }
            Write-Step 'Removing the containers and the data'
            if ((Invoke-Compose @('down', '-v')) -ne 0) { Stop-Install "'$($state.Runtime) compose down -v' failed." }
            foreach ($file in 'compose.yaml', '.env', 'example.env') {
                Remove-Item -Force (Join-Path $Dir $file) -ErrorAction SilentlyContinue
            }
            if (-not (Get-ChildItem -Force $Dir)) { Remove-Item $Dir }
            Write-Host 'Ixora and its data are removed.'
        }
        else {
            Write-Step 'Removing the containers'
            if ((Invoke-Compose @('down')) -ne 0) { Stop-Install "'$($state.Runtime) compose down' failed." }
            Write-Host "The containers are removed. The data volumes and $Dir are kept."
            Write-Host 'Start again by running this script, or delete the data with -Uninstall -Purge.'
        }
        Write-Host "The ixora CLI is still installed. To remove it:`n  ixora instances remove $instanceId`n  npm uninstall -g @ibm/ixora"
        return
    }

    if ($Upgrade) {
        Write-Step 'Checking this machine'
        Find-Runtime
        if (-not ((Test-Path (Join-Path $Dir '.env')) -and (Test-Path (Join-Path $Dir 'compose.yaml')))) {
            Stop-Install "No install found in $Dir. Pass its folder with -Dir, or run without -Upgrade to install."
        }
        if (-not $Version) { $Version = Get-LatestVersion }
        if (-not $downloadUrl) { $downloadUrl = "$repoUrl/releases/download/$Version" }
        $current = Get-InstalledVersion
        if ($current -eq $Version) { Write-Host "This install already runs $Version." }
        else {
            Write-Host "This install runs $current. The upgrade moves it to $Version."
            Write-Host 'The API migrates the database when it starts, and an older release may not read a migrated database.'
            Write-Host "Back up both volumes first: $docsUrl"
            if (-not (Confirm-Step "Upgrade to $Version now?")) {
                Stop-Install 'Upgrade cancelled. Nothing changed. Pass -Yes to upgrade without a question.'
            }
        }
        Write-Step "Getting release $Version"
        Get-ReleaseFiles @('compose.yaml')
        Read-Ports
        Write-Step "Starting Ixora $Version"
        Start-Stack -Pull
        Write-Host "`nIxora $Version is running at $($state.ApiUrl). To update the CLI: npm install -g `"$cliPackage`""
        return
    }

    Write-Step 'Checking this machine'
    Find-Runtime
    New-Item -ItemType Directory -Force -Path $Dir | Out-Null
    $Dir = (Resolve-Path $Dir).Path
    Test-Disk

    $fresh = -not (Test-Path (Join-Path $Dir '.env'))
    if (-not $fresh) {
        Write-Host "Found an install in $Dir. Its .env and data are kept."
        if ($ApiPort -or $UiPort -or $DbPort) {
            Write-Warning "$Dir\.env already exists, so the port flags were not applied. Edit the ports in .env, then run this script again."
        }
        $current = Get-InstalledVersion
        if ($versionChosen -and $current -and $versionChosen -ne $current) {
            Write-Warning "This install runs $current. To move it to $versionChosen, run this script with -Upgrade."
        }
    }
    elseif ((Invoke-Native $state.Runtime @('volume', 'inspect', "${project}_db-data") -Quiet) -eq 0) {
        Stop-Install @"
The data volume '${project}_db-data' of an earlier install exists, but $Dir has no .env with its database password.
  Restore that .env, or run this script with -Dir set to the folder of the earlier install.
  To delete the old data and start again: $($state.Runtime) volume rm ${project}_db-data ${project}_ixora-data
"@
    }
    # Before anything is written, so a busy port leaves no half-made install.
    Read-Ports
    if (-not (Test-StackRunning)) { Test-Ports @($state.EffApi, $state.EffUi, $state.EffDb) }

    # Before the CLI install, so a release that cannot be found stops here.
    if ($fresh -or -not (Test-Path (Join-Path $Dir 'compose.yaml'))) {
        if (-not $Version) { $Version = Get-LatestVersion }
        if (-not $downloadUrl) { $downloadUrl = "$repoUrl/releases/download/$Version" }
    }

    Write-Step 'Installing the ixora CLI'
    Install-Cli

    $pull = $false
    if ($fresh) {
        Write-Step "Getting release $Version"
        Get-ReleaseFiles @('compose.yaml', 'example.env')
        Write-Step 'Writing settings'
        Write-EnvFile
        $pull = $true
    }
    elseif (-not (Test-Path (Join-Path $Dir 'compose.yaml'))) {
        Write-Step "Getting release $Version"
        Get-ReleaseFiles @('compose.yaml')
        $pull = $true
    }

    Write-Step 'Starting Ixora'
    Start-Stack -Pull:$pull

    Write-Step 'Creating the admin'
    Register-Instance
    Write-HandOver
}

Install-Ixora @args
