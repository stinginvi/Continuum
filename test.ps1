param([string]$Python = 'python')
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$runtime = Join-Path $PSScriptRoot '.build\runtime'
if (!(Test-Path -LiteralPath "$runtime\pytest")) {
    & $Python -B -m pip install --only-binary=:all: --target $runtime -r requirements-m1.lock
    if ($LASTEXITCODE) { throw 'Dependency installation failed' }
}
$env:PYTHONPATH = "$runtime;$runtime\win32;$runtime\win32\lib;$runtime\pywin32_system32"
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'
$env:PYTHONUTF8='1'
$env:M4_VISIBLE='1'
$env:CT_R4_TIMING='1'
& $Python -B main.py --smoke-test
if ($LASTEXITCODE) {throw 'Smoke test failed'}
& $Python -B -m pytest -q -s -p pytestqt.plugin -p no:cacheprovider --tb=short tests
if ($LASTEXITCODE) { throw 'Tests failed' }
