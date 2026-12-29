<#
.SYNOPSIS
    Developer tasks for Windows PowerShell (same tasks as the Makefile).
.EXAMPLE
    .\scripts\dev.ps1 setup
    .\scripts\dev.ps1 check
    .\scripts\dev.ps1 test
#>
param(
    [Parameter(Position = 0)]
    [ValidateSet("help", "setup", "lint", "format", "sql-lint", "security", "check", "test", "test-unit",
                 "test-integration", "test-e2e", "coverage", "up", "down", "data", "run", "serve", "validate")]
    [string]$Task = "help"
)

$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
$Bin = ".venv\Scripts"

function Invoke-Step([string]$Exe, [string[]]$Arguments) {
    Write-Host "> $Exe $($Arguments -join ' ')" -ForegroundColor Cyan
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "'$Exe' failed with exit code $LASTEXITCODE" }
}

switch ($Task) {
    "help" {
        Get-Content $PSCommandPath | Select-String '^\s+"([a-z-]+)" \{ *# (.+)$' | ForEach-Object {
            "  {0,-18} {1}" -f $_.Matches[0].Groups[1].Value, $_.Matches[0].Groups[2].Value
        }
    }
    "setup" { # create the venv, install pinned deps and git hooks, create .env
        Invoke-Step "python" @("-m", "venv", ".venv")
        Invoke-Step "$Bin\pip.exe" @("install", "-r", "requirements-dev.txt")
        Invoke-Step "$Bin\pre-commit.exe" @("install")
        if (-not (Test-Path ".env")) { Copy-Item ".env.example" ".env"; Write-Host "created .env - edit POSTGRES_PASSWORD" }
    }
    "lint" { # ruff lint + format check
        Invoke-Step "$Bin\ruff.exe" @("check", ".")
        Invoke-Step "$Bin\ruff.exe" @("format", "--check", ".")
    }
    "format" { # auto-format Python and SQL
        Invoke-Step "$Bin\ruff.exe" @("check", "--fix", ".")
        Invoke-Step "$Bin\ruff.exe" @("format", ".")
        Invoke-Step "$Bin\sqlfluff.exe" @("fix", "sql/")
    }
    "sql-lint" { # lint warehouse SQL (sqlfluff, postgres)
        Invoke-Step "$Bin\sqlfluff.exe" @("lint", "sql/")
    }
    "security" { # bandit + pip-audit
        Invoke-Step "$Bin\bandit.exe" @("-q", "-c", "pyproject.toml", "-r", "sales_etl", "mock_api", "scripts")
        Invoke-Step "$Bin\pip-audit.exe" @("-r", "requirements.txt", "--progress-spinner", "off")
    }
    "check" { # everything CI checks before tests
        & $PSCommandPath lint; & $PSCommandPath sql-lint; & $PSCommandPath security
    }
    "test" { # all tests (integration/e2e need 'up')
        Invoke-Step "$Bin\python.exe" @("-m", "pytest")
    }
    "test-unit" { # unit tests only, no database needed
        Invoke-Step "$Bin\python.exe" @("-m", "pytest", "-m", "not integration and not e2e")
    }
    "test-integration" { # PostgreSQL integration tests
        Invoke-Step "$Bin\python.exe" @("-m", "pytest", "-m", "integration")
    }
    "test-e2e" { # full Prefect flow end to end
        Invoke-Step "$Bin\python.exe" @("-m", "pytest", "-m", "e2e")
    }
    "coverage" { # tests with coverage report (fails under 90%)
        Invoke-Step "$Bin\python.exe" @("-m", "pytest", "--cov", "--cov-report=term-missing", "--cov-fail-under=90")
    }
    "up" { # start PostgreSQL, the mock API and the Prefect server
        Invoke-Step "docker" @("compose", "up", "-d")
    }
    "down" { # stop the containers (data is kept in volumes)
        Invoke-Step "docker" @("compose", "down")
    }
    "data" { # generate 7 days of messy sample data
        Invoke-Step "$Bin\python.exe" @("scripts\generate_data.py", "--days", "7")
    }
    "run" { # run the pipeline once
        Invoke-Step "$Bin\python.exe" @("-m", "sales_etl", "run")
    }
    "serve" { # run the pipeline on its daily schedule
        Invoke-Step "$Bin\python.exe" @("-m", "sales_etl", "serve")
    }
    "validate" { # run the warehouse SQL tests
        Invoke-Step "$Bin\python.exe" @("-m", "sales_etl", "validate")
    }
}
