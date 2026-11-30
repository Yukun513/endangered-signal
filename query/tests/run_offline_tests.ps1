$ErrorActionPreference = 'Stop'
$env:PYTHONDONTWRITEBYTECODE = '1'
$root = Split-Path -Parent $PSScriptRoot
python -X utf8 -m unittest discover -s "$PSScriptRoot" -p 'test_offline.py' -v
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
node --test "$PSScriptRoot\test_qcc_scripts.js"
exit $LASTEXITCODE
