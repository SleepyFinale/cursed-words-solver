# Fast dev rebuild of cws_native: incremental CMake + Ninja build in native\build\<Name>,
# module copied to native\build\<Name>\pkg.  Load that build by putting the pkg folder first
# on PYTHONPATH (it then wins over any cws_native in site-packages):
#   powershell -ExecutionPolicy Bypass -File native\build.ps1 -Name b3          # incremental
#   powershell -ExecutionPolicy Bypass -File native\build.ps1 -Name b3 -Clean   # fresh configure
#   $env:PYTHONPATH = "$PWD\native\build\b3\pkg"; .venv\Scripts\python.exe -m pytest ...
# -Install also copies the module into the venv's site-packages (the shared default every
# session loads; only do this for a build that passes the full native test suite).
# Full wheel install instead (from the repo root):
#   .venv\Scripts\python.exe -m pip install --no-build-isolation .\native
param([string]$Name = "dev", [switch]$Clean, [switch]$Install)
$ErrorActionPreference = "Stop"
if ($Name -notmatch '^[A-Za-z0-9_.-]+$') { throw "bad -Name '$Name'" }
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$repo = Split-Path -Parent $root
$py = Join-Path $repo ".venv\Scripts\python.exe"
$bdir = Join-Path $root "build\$Name"
$pkg = Join-Path $bdir "pkg"
if ($Clean -and (Test-Path $bdir)) { Remove-Item -Recurse -Force $bdir }
$vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
$vs = & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (-not $vs) { throw "MSVC build tools not found" }
$vcvars = Join-Path $vs "VC\Auxiliary\Build\vcvars64.bat"
$cmake = Join-Path $repo ".venv\Scripts\cmake.exe"
$ninja = Join-Path $repo ".venv\Scripts\ninja.exe"
$cfg = "`"$cmake`" -S `"$root`" -B `"$bdir`" -G Ninja -DCMAKE_MAKE_PROGRAM=`"$ninja`" -DCMAKE_BUILD_TYPE=Release -DPython_EXECUTABLE=`"$py`""
$bld = "`"$cmake`" --build `"$bdir`""
cmd /c "`"$vcvars`" >nul && $cfg >nul && $bld"
if ($LASTEXITCODE -ne 0) { throw "build failed" }
$pyd = Get-ChildItem $bdir -Filter "cws_native*.pyd" | Select-Object -First 1
New-Item -ItemType Directory -Force $pkg | Out-Null
Copy-Item $pyd.FullName $pkg -Force
Write-Host "built $($pyd.Name) -> $pkg"
Write-Host "use it:  `$env:PYTHONPATH = `"$pkg`""
if ($Install) {
    $site = & $py -c "import sysconfig; print(sysconfig.get_paths()['platlib'])"
    Copy-Item $pyd.FullName $site -Force
    Write-Host "installed $($pyd.Name) -> $site"
}
