"""Create a fresh test document owned by the account running the editor tests."""
import os
from pathlib import Path
import subprocess


def create_document(path, data):
    # Exclusive creation limits any owner change to our new synthetic file.
    with path.open('xb') as output:
        output.write(data)
    if os.name != 'nt':
        return
    # Elevated Windows runners can assign BUILTIN\Administrators by default.
    # Never relax the editor's ownership check or change the containing ACL.
    shell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    script = r"""
$ErrorActionPreference = 'Stop'
$file = $env:HERDR_FIXTURE_PATH
$user = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
# Windows PowerShell can inherit a PowerShell 7 module path on hosted runners.
$owner = [IO.File]::GetAccessControl($file).GetOwner([Security.Principal.SecurityIdentifier]).Value
if ($owner -eq $user) { exit 0 }
if ($owner -ne 'S-1-5-32-544') { throw 'Unexpected owner for a new test file' }
& "$env:SystemRoot\System32\icacls.exe" $file /setowner "*$user" /q | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Could not set fixture owner' }
if ([IO.File]::GetAccessControl($file).GetOwner([Security.Principal.SecurityIdentifier]).Value -ne $user) {
    throw 'Test document is not owned by the current account'
}
"""
    subprocess.run([shell, '-NoProfile', '-NonInteractive', '-Command', script],
                   env=dict(os.environ, HERDR_FIXTURE_PATH=str(path.resolve())), check=True, timeout=30)
