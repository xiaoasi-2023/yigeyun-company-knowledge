$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    $pythonPath = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $pythonPath)) {
        uv venv --python 3.12 .venv
        if ($LASTEXITCODE -ne 0) { throw 'Unable to create the project Python environment.' }
    }
    uv pip install --python $pythonPath -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'Unable to install the Python dependencies.' }

    $vendor = Join-Path $PSScriptRoot 'state\workbench\vendor\WeKnora-0.9.0'
    if (-not (Test-Path -LiteralPath (Join-Path $vendor 'go.mod'))) {
        & $pythonPath -B -m workbench.install weknora
        if ($LASTEXITCODE -ne 0) { throw 'Unable to install WeKnora source.' }
    }
    if (-not (Test-Path -LiteralPath 'state\workbench\tools\duckdb-v1.5.2\duckdb.dll')) {
        & $pythonPath -B -m workbench.install duckdb
        if ($LASTEXITCODE -ne 0) { throw 'Unable to install the DuckDB runtime.' }
    }
    if (-not (Test-Path -LiteralPath 'state\workbench\toolchain\ziglang\zig.exe')) {
        uv pip install --python $pythonPath --target state\workbench\toolchain 'ziglang==0.15.2'
        if ($LASTEXITCODE -ne 0) { throw 'Unable to install the Zig compiler.' }
    }
    Push-Location -LiteralPath $vendor
    try {
        go mod download github.com/mattn/go-sqlite3
        if ($LASTEXITCODE -ne 0) { throw 'Unable to prepare the SQLite headers.' }
        Set-Location -LiteralPath 'frontend'
        npm.cmd ci --no-audit --no-fund
        if ($LASTEXITCODE -ne 0) { throw 'Unable to install the frontend dependencies.' }
        npm.cmd install --save-exact --no-audit --no-fund 'three@0.180.0'
        if ($LASTEXITCODE -ne 0) { throw 'Unable to install the 3D renderer.' }
        npm.cmd install --save-dev --save-exact --no-audit --no-fund '@types/three@0.180.0'
        if ($LASTEXITCODE -ne 0) { throw 'Unable to install the renderer type definitions.' }
    } finally {
        Pop-Location
    }
    $nodePath = (Get-Command node.exe -ErrorAction Stop).Source
    & $pythonPath -B -m workbench.native_portal --node $nodePath
    if ($LASTEXITCODE -ne 0) { throw 'Unable to build the company website.' }
    & $pythonPath -B -m workbench.build
    if ($LASTEXITCODE -ne 0) { throw 'Unable to build the native service.' }
} finally {
    Pop-Location
}
