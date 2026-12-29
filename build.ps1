# Build the portable Aperture folder from source.
#   .\build.ps1
#   .\build.ps1 -Destination dist\Aperture-dev
param([string]$Destination = 'dist\Aperture')
$ErrorActionPreference = 'Stop'

function Assert-Success([string]$Step) {
    if ($LASTEXITCODE) { throw "$Step failed with exit code $LASTEXITCODE." }
}

Push-Location $PSScriptRoot
try {
    if (Test-Path $Destination) { throw "$Destination already exists. Choose a new destination or remove it first." }
    foreach ($tool in 'python', 'dotnet') {
        if (!(Get-Command $tool -ErrorAction SilentlyContinue)) { throw "$tool is required. See README.md." }
    }
    # Keep every cache inside the ignored .work directory.
    $env:DOTNET_CLI_HOME = Join-Path $PSScriptRoot '.work\home'
    $env:NUGET_PACKAGES = Join-Path $PSScriptRoot '.work\packages'
    $env:DOTNET_CLI_TELEMETRY_OPTOUT = '1'
    $env:DOTNET_GENERATE_ASPNET_CERTIFICATE = 'false'

    python -I -X utf8 build/fetch.py
    Assert-Success 'Dependency download'
    & "$PSScriptRoot\build\native.ps1"
    dotnet publish src/desktop/Aperture.csproj -c Release --artifacts-path .work/artifacts -o .work/app --nologo
    Assert-Success 'Desktop build'
    python -I -X utf8 build/package.py $Destination
    Assert-Success 'Packaging'
} finally {
    Pop-Location
}
