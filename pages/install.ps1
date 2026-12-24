# Install familiekilder-mcp into .\familiekilder-mcp and open the local setup wizard.
# Usage: irm https://familiekilder.github.io/familiekilder-mcp/install.ps1 | iex

$script:familiekilderExitCode = 0

function Invoke-FamiliekilderInstall {
    param(
        [string[]]$SetupArgs = @()
    )

    # Pure ASCII source avoids mojibake when Windows PowerShell 5.1 reads UTF-8 without BOM.
    $ae = [char]0x00E6
    $oe = [char]0x00F8
    $aa = [char]0x00E5

    # Function scope: under iex these must not change the caller's preferences.
    $ErrorActionPreference = 'Stop'
    $ProgressPreference = 'SilentlyContinue'
    $targetName = 'familiekilder-mcp'
    # The exact source to install. scripts/pin-installer sets these three together; the
    # checksum covers the name and content of every file, so it also fits install.sh.
    $repository = 'andreasbjornsund-hub/familiekilder-mcp'
    $sourceCommit = '47ff8308bd20b5d7ee0890c425ca21892232eb60'
    $sourceSha256 = 'dbfd9928a81b3905a7ded74055f4bc3e0e97d139ab20e493cd76d22df681aa75'
    $baseDir = (Get-Location).Path
    $targetDir = Join-Path $baseDir $targetName

    function Set-ExitAndFail([string]$Message) {
        [Console]::Error.WriteLine("familiekilder-mcp-oppsett: $Message")
        $script:familiekilderExitCode = 1
    }

    function Test-IsReparsePoint([string]$Path) {
        if (-not (Test-Path -LiteralPath $Path)) {
            return $false
        }
        $item = Get-Item -LiteralPath $Path -Force
        return [bool]($item.Attributes -band [IO.FileAttributes]::ReparsePoint)
    }

    function Test-Python311([string]$Executable) {
        if (-not $Executable) {
            return $false
        }
        if ($Executable -like '*\WindowsApps\python*.exe') {
            return $false
        }
        if (-not (Test-Path -LiteralPath $Executable -PathType Leaf)) {
            return $false
        }
        try {
            $global:LASTEXITCODE = $null
            & $Executable -I -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' *> $null
            return ($LASTEXITCODE -eq 0)
        } catch {
            return $false
        }
    }

    function Find-PyLauncherCandidates {
        $candidates = New-Object System.Collections.Generic.List[string]
        $pyCmd = Get-Command py -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if (-not $pyCmd) {
            return @()
        }
        try {
            # `py -0p` only lists installed runtimes and never triggers Python Install Manager auto-install.
            $global:LASTEXITCODE = $null
            $lines = & $pyCmd.Source -0p 2>$null
            if ($LASTEXITCODE -ne 0 -or -not $lines) {
                return @()
            }
            $defaultCandidates = New-Object System.Collections.Generic.List[string]
            $otherCandidates = New-Object System.Collections.Generic.List[string]
            foreach ($line in $lines) {
                $text = [string]$line
                if ($text -match '^\s*-(?:V:)?3\.(\d+)\b[^\s]*\s+(\*\s+)?(.+?)\s*$') {
                    $minor = [int]$Matches[1]
                    $isDefault = [bool]$Matches[2]
                    $exePath = $Matches[3].Trim().Trim('"')
                    if ($minor -ge 11 -and (Test-Path -LiteralPath $exePath -PathType Leaf)) {
                        if ($isDefault) {
                            $defaultCandidates.Add($exePath)
                        } else {
                            $otherCandidates.Add($exePath)
                        }
                    }
                }
            }
            foreach ($item in $defaultCandidates) { $candidates.Add($item) }
            foreach ($item in $otherCandidates) { $candidates.Add($item) }
        } catch {
            return @()
        }
        return $candidates.ToArray()
    }

    function Find-Python {
        if ($env:FAMILIEKILDER_PYTHON) {
            if (Test-Python311 $env:FAMILIEKILDER_PYTHON) {
                return $env:FAMILIEKILDER_PYTHON
            }
            return $null
        }

        # The first Python 3.11+ that can create a venv wins. One without venv support is
        # returned only when no other is found, so the caller can say what is missing.
        $candidates = New-Object System.Collections.Generic.List[string]
        foreach ($exePath in (Find-PyLauncherCandidates)) {
            $candidates.Add($exePath)
        }
        foreach ($name in @('python3', 'python')) {
            $cmds = Get-Command $name -CommandType Application -All -ErrorAction SilentlyContinue
            foreach ($cmd in $cmds) {
                $candidates.Add($cmd.Source)
            }
        }

        $firstWithoutVenv = $null
        foreach ($candidate in $candidates) {
            if (Test-Python311 $candidate) {
                if (Test-VenvSupport $candidate) {
                    return $candidate
                }
                if (-not $firstWithoutVenv) {
                    $firstWithoutVenv = $candidate
                }
            }
        }
        return $firstWithoutVenv
    }

    function Write-MissingPython {
        [Console]::Error.WriteLine('familiekilder-mcp krever Python 3.11 eller nyere.')
        [Console]::Error.WriteLine("Installer Python 3.11+ fra https://www.python.org/downloads/windows/ og kj${oe}r kommandoen p${aa} nytt.")
        $script:familiekilderExitCode = 1
    }

    function Test-VenvSupport([string]$PythonExe) {
        try {
            $global:LASTEXITCODE = $null
            & $PythonExe -I -c 'import venv, ensurepip' *> $null
            return ($LASTEXITCODE -eq 0)
        } catch {
            return $false
        }
    }

    function Test-ExistingInstall([string]$PythonExe, [string]$Directory) {
        $scriptsDir = Join-Path $Directory 'scripts'
        $setupPy = Join-Path $scriptsDir 'setup.py'
        $pyproject = Join-Path $Directory 'pyproject.toml'
        if ((Test-IsReparsePoint $Directory) -or (Test-IsReparsePoint $scriptsDir) -or (Test-IsReparsePoint $setupPy) -or (Test-IsReparsePoint $pyproject)) {
            return $false
        }
        if (-not (Test-Path -LiteralPath $setupPy -PathType Leaf) -or -not (Test-Path -LiteralPath $pyproject -PathType Leaf)) {
            return $false
        }
        try {
            $global:LASTEXITCODE = $null
            # Single quotes inside Python avoid PowerShell 5.1 double-quote stripping.
            & $PythonExe -I -c "import pathlib, sys, tomllib; d = tomllib.loads(pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')); raise SystemExit(0 if d.get('project', {}).get('name') == 'familiekilder-mcp' else 1)" $pyproject *> $null
            return ($LASTEXITCODE -eq 0)
        } catch {
            return $false
        }
    }

    function Invoke-InstallProvenance([string]$PythonExe, [string]$Action, [string]$Directory) {
        $provenanceCode = @'
from pathlib import Path
import hmac
import json
import os
import secrets
import stat
import sys

action = sys.argv[1]
target = Path(sys.argv[2])
reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)

def is_real_dir(path: Path) -> bool:
    try:
        meta = path.lstat()
    except OSError:
        return False
    attrs = getattr(meta, "st_file_attributes", 0)
    return (not stat.S_ISLNK(meta.st_mode)) and ((attrs & reparse_flag) == 0) and stat.S_ISDIR(meta.st_mode)

def is_real_file(path: Path) -> bool:
    try:
        meta = path.lstat()
    except OSError:
        return False
    attrs = getattr(meta, "st_file_attributes", 0)
    return (not stat.S_ISLNK(meta.st_mode)) and ((attrs & reparse_flag) == 0) and stat.S_ISREG(meta.st_mode)

def state_dir_path() -> Path:
    local = os.environ.get("LOCALAPPDATA", "").strip()
    base = Path(local) if local and Path(local).is_absolute() else Path.home() / "AppData" / "Local"
    return base / "familiekilder-mcp"

def write_atomic(path: Path, text: str) -> None:
    if path.exists() and not is_real_file(path):
        raise SystemExit(1)
    tmp = path.parent / f".{path.name}.{os.getpid()}.{secrets.token_hex(6)}.tmp"
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise

try:
    if not (
        is_real_dir(target)
        and is_real_dir(target / "scripts")
        and is_real_file(target / "scripts" / "setup.py")
        and is_real_file(target / "pyproject.toml")
    ):
        raise SystemExit(1)

    canonical = os.path.normcase(str(target.resolve()))
    state_dir = state_dir_path()
    state_file = state_dir / "installer-state.json"
    private_dir = target / ".private"
    id_file = private_dir / "install-id"

    if action == "verify":
        if not (
            is_real_dir(private_dir)
            and is_real_file(id_file)
            and is_real_dir(state_dir)
            and is_real_file(state_file)
        ):
            raise SystemExit(1)
        actual_id = id_file.read_text(encoding="utf-8").strip()
        payload = json.loads(state_file.read_text(encoding="utf-8"))
        installs = payload.get("installs") if isinstance(payload, dict) else None
        expected_id = installs.get(canonical) if isinstance(installs, dict) else None
        if (
            not isinstance(expected_id, str)
            or len(expected_id) != 64
            or any(ch not in "0123456789abcdef" for ch in expected_id)
            or not hmac.compare_digest(expected_id, actual_id)
        ):
            raise SystemExit(1)
        raise SystemExit(0)

    if action == "record":
        if not private_dir.exists():
            private_dir.mkdir()
        if not is_real_dir(private_dir):
            raise SystemExit(1)

        state_dir.mkdir(parents=True, exist_ok=True)
        if not is_real_dir(state_dir):
            raise SystemExit(1)

        installs = {}
        if state_file.exists():
            if not is_real_file(state_file):
                raise SystemExit(1)
            try:
                existing = json.loads(state_file.read_text(encoding="utf-8"))
                if isinstance(existing, dict) and isinstance(existing.get("installs"), dict):
                    installs = {
                        k: v
                        for k, v in existing["installs"].items()
                        if isinstance(k, str) and isinstance(v, str)
                    }
            except Exception:
                installs = {}

        install_id = secrets.token_hex(32)
        write_atomic(id_file, install_id + "\n")
        installs[canonical] = install_id
        write_atomic(
            state_file,
            json.dumps({"version": 1, "installs": installs}, indent=2, sort_keys=True) + "\n",
        )
        raise SystemExit(0)
except SystemExit:
    raise
except Exception:
    raise SystemExit(1) from None
raise SystemExit(1)
'@
        try {
            $global:LASTEXITCODE = $null
            $provenanceCode | & $PythonExe -I - $Action $Directory *> $null
            return ($LASTEXITCODE -eq 0)
        } catch {
            return $false
        }
    }

    function Confirm-ExistingInstall([string]$Directory) {
        if ($env:FAMILIEKILDER_REUSE_EXISTING -eq '1') {
            return $true
        }
        try {
            if ([Console]::IsInputRedirected) {
                return $false
            }
            $answer = Read-Host "Mappen $Directory finnes allerede. Starte oppsettet derfra? Svar j bare hvis du installerte den selv. [j/N]"
        } catch {
            return $false
        }
        return ([string]$answer).Trim() -match '^(j|ja)$'
    }

    if (Test-Path -LiteralPath $targetDir) {
        if (Test-IsReparsePoint $targetDir) {
            Set-ExitAndFail "$targetName kan ikke v${ae}re en symbolsk lenke."
            return
        }
        if (-not (Test-Path -LiteralPath $targetDir -PathType Container)) {
            Set-ExitAndFail "$targetName finnes allerede og er ikke en mappe. Kj${oe}r kommandoen fra en annen mappe."
            return
        }

        $scriptsDir = Join-Path $targetDir 'scripts'
        $setupScript = Join-Path $scriptsDir 'setup.py'
        $pyprojectFile = Join-Path $targetDir 'pyproject.toml'
        if ((Test-IsReparsePoint $scriptsDir) -or (Test-IsReparsePoint $setupScript) -or (Test-IsReparsePoint $pyprojectFile)) {
            Set-ExitAndFail "Mappen $targetName inneholder symbolske lenker og kan ikke brukes."
            return
        }
        if (-not (Test-Path -LiteralPath $setupScript -PathType Leaf) -or -not (Test-Path -LiteralPath $pyprojectFile -PathType Leaf)) {
            Set-ExitAndFail "Mappen $targetName finnes allerede, men ser ikke ut som en familiekilder-mcp-installasjon. Kj${oe}r kommandoen fra en annen mappe."
            return
        }

        # Validate the folder with a Python from the system before running anything inside it.
        $pythonExe = Find-Python
        if (-not $pythonExe) {
            Write-MissingPython
            return
        }
        if (-not (Test-ExistingInstall $pythonExe $targetDir)) {
            Set-ExitAndFail "Mappen $targetName finnes allerede, men ser ikke ut som en familiekilder-mcp-installasjon. Kj${oe}r kommandoen fra en annen mappe."
            return
        }
        if (-not (Invoke-InstallProvenance $pythonExe 'verify' $targetDir)) {
            if (-not (Confirm-ExistingInstall $targetDir)) {
                Set-ExitAndFail "Bruker ikke den eksisterende mappen $targetName. Svar j for ${aa} starte den, eller kj${oe}r kommandoen fra en annen mappe for en ny installasjon. Uten terminal: sett FAMILIEKILDER_REUSE_EXISTING=1."
                return
            }
            Invoke-InstallProvenance $pythonExe 'record' $targetDir | Out-Null
        }

        $privateDir = Join-Path $targetDir '.private'
        $venvDir = Join-Path $privateDir 'venv'
        $venvScripts = Join-Path $venvDir 'Scripts'
        $venvPython = Join-Path $venvScripts 'python.exe'
        if ((-not (Test-IsReparsePoint $privateDir)) -and (-not (Test-IsReparsePoint $venvDir)) -and (-not (Test-IsReparsePoint $venvScripts)) -and (-not (Test-IsReparsePoint $venvPython)) -and (Test-Path -LiteralPath $venvPython -PathType Leaf)) {
            $global:LASTEXITCODE = $null
            & $venvPython -I -c 'import familiekilder.source_cli' *> $null
            if ($LASTEXITCODE -eq 0) {
                Write-Host "Starter eksisterende oppsett i $targetDir ..."
                $global:LASTEXITCODE = $null
                & $venvPython -I -m familiekilder setup @SetupArgs
                $script:familiekilderExitCode = if ($null -eq $LASTEXITCODE) { 0 } else { [int]$LASTEXITCODE }
                return
            }
        }

        if (-not (Test-VenvSupport $pythonExe)) {
            Set-ExitAndFail "Python mangler st${oe}tte for virtuelle milj${oe}er (venv/ensurepip)."
            return
        }

        Write-Host "Fullf${oe}rer oppsett i $targetDir ..."
        $global:LASTEXITCODE = $null
        & $pythonExe -I $setupScript @SetupArgs
        $script:familiekilderExitCode = if ($null -eq $LASTEXITCODE) { 0 } else { [int]$LASTEXITCODE }
        return
    }

    $pythonExe = Find-Python
    if (-not $pythonExe) {
        Write-MissingPython
        return
    }
    if (-not (Test-VenvSupport $pythonExe)) {
        Set-ExitAndFail "Python mangler st${oe}tte for virtuelle milj${oe}er (venv/ensurepip)."
        return
    }

    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    } catch {
        # PowerShell Core manages TLS protocols automatically.
    }

    if ($env:FAMILIEKILDER_ARCHIVE_URL) {
        $archiveUrl = $env:FAMILIEKILDER_ARCHIVE_URL
        $expectedSha256 = [string]$env:FAMILIEKILDER_ARCHIVE_SHA256
        if (-not $expectedSha256) {
            [Console]::Error.WriteLine('Advarsel: FAMILIEKILDER_ARCHIVE_URL er satt uten FAMILIEKILDER_ARCHIVE_SHA256. Kildekoden blir ikke kontrollert.')
        }
    } else {
        if (-not $sourceCommit -or -not $sourceSha256) {
            Set-ExitAndFail 'Skriptet er ikke knyttet til en kontrollert versjon. Ingenting er installert.'
            return
        }
        $archiveUrl = "https://github.com/$repository/archive/$sourceCommit.zip"
        $expectedSha256 = $sourceSha256
    }
    # Windows PowerShell 5.1 drops an empty argument, so "none" means no checksum.
    if (-not $expectedSha256) { $expectedSha256 = 'none' }
    $stageName = ".familiekilder-install-$([guid]::NewGuid().ToString('N'))"
    $stageDir = Join-Path $baseDir $stageName
    $zipFile = Join-Path $stageDir 'source.zip'
    $extractedRoot = Join-Path $stageDir 'root'

    try {
        New-Item -ItemType Directory -Path $stageDir | Out-Null
        Write-Host "Laster ned familiekilder-mcp til $targetDir ..."
        try {
            Invoke-WebRequest -UseBasicParsing -Uri $archiveUrl -OutFile $zipFile
        } catch {
            Set-ExitAndFail 'Kunne ikke laste ned kildekoden.'
            return
        }

        $extractCode = @'
from pathlib import Path, PurePosixPath
import hashlib
import os
import sys
import zipfile

archive_path = Path(sys.argv[1])
root_dir = Path(sys.argv[2]).resolve()
target_dir = Path(sys.argv[3])
expected_sha256 = sys.argv[4]
root_dir.mkdir(parents=True, exist_ok=True)

top_levels = set()
entries = []
files = {}
with zipfile.ZipFile(archive_path, "r") as archive:
    for info in archive.infolist():
        if info.filename.startswith("/") or "\\" in info.filename:
            raise SystemExit(f"Ugyldig sti i arkivet: {info.filename}")
        raw_name = info.filename
        while raw_name.startswith("./"):
            raw_name = raw_name[2:]
        if not raw_name or raw_name == ".":
            continue
        posix_path = PurePosixPath(raw_name)
        if posix_path.is_absolute() or ".." in posix_path.parts or not posix_path.parts or "\n" in raw_name:
            raise SystemExit(f"Ugyldig sti i arkivet: {info.filename}")
        mode = (info.external_attr >> 16) & 0o170000
        if mode == 0o120000:
            raise SystemExit(f"Symbolske lenker i arkivet stottes ikke: {info.filename}")
        top_levels.add(posix_path.parts[0])
        entries.append((info, posix_path.parts[1:]))

    if len(top_levels) != 1:
        raise SystemExit("Arkivet har ikke en samlet rotmappe.")

    for info, relative_parts in entries:
        if not relative_parts:
            continue
        target = (root_dir / Path(*relative_parts)).resolve()
        if not target.is_relative_to(root_dir):
            raise SystemExit(f"Sti utenfor malmappen: {info.filename}")
        if info.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            name = "/".join(relative_parts)
            if name in files:
                raise SystemExit(f"Samme fil finnes flere ganger i arkivet: {info.filename}")
            content_hash = hashlib.sha256()
            with archive.open(info, "r") as source, target.open("wb") as handle:
                while True:
                    chunk = source.read(65536)
                    if not chunk:
                        break
                    content_hash.update(chunk)
                    handle.write(chunk)
            files[name] = content_hash.hexdigest()

listing = "".join(f"{files[name]}  {name}\n" for name in sorted(files))
actual_sha256 = hashlib.sha256(listing.encode("utf-8")).hexdigest()
if expected_sha256 != "none" and actual_sha256 != expected_sha256:
    raise SystemExit("Kildekoden har feil kontrollsum og er ikke installert.")
if not (root_dir / "scripts" / "setup.py").is_file():
    raise SystemExit("Arkivet mangler scripts/setup.py.")

try:
    # On Windows os.rename uses MoveFileExW without MOVEFILE_REPLACE_EXISTING,
    # so it fails atomically if target_dir already exists in any form.
    os.rename(root_dir, target_dir)
except FileExistsError:
    raise SystemExit("Malmappen familiekilder-mcp ble opprettet underveis. Prov igjen.")
except OSError as exc:
    raise SystemExit(f"Kunne ikke flytte filene til {target_dir}: {exc.strerror or exc}")
'@
        $extractScript = Join-Path $stageDir 'extract.py'
        [IO.File]::WriteAllText($extractScript, $extractCode, [Text.UTF8Encoding]::new($false))
        $global:LASTEXITCODE = $null
        & $pythonExe -I $extractScript $zipFile $extractedRoot $targetDir $expectedSha256
        if ($LASTEXITCODE -ne 0) {
            Set-ExitAndFail 'Kunne ikke pakke ut eller plassere kildekoden.'
            return
        }
    } finally {
        if (Test-Path -LiteralPath $stageDir) {
            Remove-Item -LiteralPath $stageDir -Recurse -Force -ErrorAction SilentlyContinue
        }
    }

    Invoke-InstallProvenance $pythonExe 'record' $targetDir | Out-Null

    $setupScript = Join-Path $targetDir 'scripts\setup.py'
    $global:LASTEXITCODE = $null
    & $pythonExe -I $setupScript @SetupArgs
    $script:familiekilderExitCode = if ($null -eq $LASTEXITCODE) { 0 } else { [int]$LASTEXITCODE }
}

Invoke-FamiliekilderInstall -SetupArgs $args
if ($MyInvocation.MyCommand.Path) {
    exit $script:familiekilderExitCode
}
if ($script:familiekilderExitCode -ne 0) {
    # Under iex, exit would close the caller's window. A thrown error leaves the window
    # open, sets $? to false and stops a chain such as `irm ... | iex; next-command`.
    $global:LASTEXITCODE = $script:familiekilderExitCode
    throw "familiekilder-mcp-oppsett avsluttet med kode $($script:familiekilderExitCode)."
}
