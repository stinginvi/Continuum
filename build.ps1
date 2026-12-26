param([string]$Python = 'python', [switch]$Candidate)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$runtime = Join-Path $PSScriptRoot '.build\runtime'
if (!(Test-Path -LiteralPath "$runtime\PyInstaller")) {
    & $Python -B -m pip install --only-binary=:all: --target $runtime -r requirements-m1.lock
    if ($LASTEXITCODE) { throw 'Dependency installation failed' }
}
$env:PYTHONPATH = "$runtime;$runtime\win32;$runtime\win32\lib;$runtime\pywin32_system32"
$env:PYINSTALLER_CONFIG_DIR = Join-Path $PSScriptRoot '.build\cache'
$env:PYTHONDONTWRITEBYTECODE = '1'
$out = if ($Candidate) { '.build\candidate\dist\v0.2.0' } else { 'dist\v0.2.0' }
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (!(Test-Path -LiteralPath $compiler)) { throw 'Need Windows .NET Framework 4 x64 compiler' }
& $Python -B -m PyInstaller --noconfirm --log-level WARN --workpath .build\work-v020 --distpath $out Continuum.spec
if ($LASTEXITCODE) { throw 'Build failed' }
$guard = Join-Path $out 'Continuum\continuum-watch.exe'
& $compiler /nologo /target:winexe /platform:x64 /optimize+ /out:"$guard" watch\Cycle.cs watch\Clients.cs watch\Watch.cs
if ($LASTEXITCODE) { throw 'Watcher build failed' }
& $Python -B -c "import os,pathlib,subprocess,sys,tempfile; exe=pathlib.Path(sys.argv[1]).resolve();env={k:v for k,v in os.environ.items() if not k.upper().startswith(('QT','PYTHON','PYSIDE'))};env['PATH']=os.path.join(os.environ['SystemRoot'],'System32');sys.exit(subprocess.run([str(exe),'--smoke-test'],cwd=tempfile.gettempdir(),env=env,timeout=45).returncode)" (Join-Path $out 'Continuum\Continuum.exe')
if ($LASTEXITCODE) { throw 'Packaged smoke test failed' }

$bundle = Join-Path $out 'Continuum'
$zip = Join-Path $out 'Continuum-v0.2.0-Windows-x64.zip'
$unexpected = Get-ChildItem -LiteralPath $bundle -Recurse -Force -File | Where-Object {
    $_.Name -match '\.(sqlite.*|db|jsonl|log|v1|pem|key)$|^(hooks|settings)\.json$'
}
if ($unexpected) { throw 'Unexpected data or configuration file in bundle' }
& $Python -B -m zipfile -c $zip $bundle
if ($LASTEXITCODE) { throw 'Archive creation failed' }
& $Python -B -m zipfile -t $zip
if ($LASTEXITCODE) { throw 'Archive verification failed' }
$hash = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash
"$hash  $(Split-Path -Path $zip -Leaf)" | Set-Content -LiteralPath "$zip.sha256" -Encoding ASCII
