# Start the tutor and open it in the browser. ("Start Voice Tutor.bat" runs this when it is double-clicked.)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

# The first time, and whenever requirements.txt has changed (a newer copy of the app), what the app needs is
# installed into a folder of its own here (.venv), which touches nothing else on the computer.
if (-not (Test-Path ".venv\Scripts\python.exe")) {
    # Python 3.10 or newer: "py" is the launcher python.org's installer adds, "python" is there if its
    # "Add python.exe to PATH" box was ticked. (Without Python, Windows answers "python" with a pointer to the
    # Microsoft Store, which is not a Python.)
    $python = $null
    foreach ($try in @(@("py", "-3"), @("python"), @("python3"))) {
        try {
            $rest = @($try | Select-Object -Skip 1)
            $new = & $try[0] @rest -c "import sys; print(sys.version_info >= (3, 10))" 2>$null
            if ("$new".Trim() -eq "True") { $python = $try; break }
        } catch { }
    }
    if (-not $python) {
        Write-Host ""
        Write-Host "Voice Tutor needs Python (3.10 or newer), and didn't find it on this computer." -ForegroundColor Yellow
        Write-Host "  1. Download it from https://www.python.org/downloads/ and run the installer."
        Write-Host "  2. On the installer's first screen, tick 'Add python.exe to PATH', then press Install Now."
        Write-Host "  3. Start Voice Tutor again."
        exit 1
    }
    Write-Host "Setting up Voice Tutor (once): this takes a minute or two."
    $rest = @($python | Select-Object -Skip 1)
    & $python[0] @rest -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw "Python couldn't make the app's folder (.venv). The reason is above." }
}
$installed = ".venv\requirements.installed"
if (-not (Test-Path $installed) -or (Get-Content requirements.txt -Raw) -ne (Get-Content $installed -Raw)) {
    & .\.venv\Scripts\python.exe -m pip install --disable-pip-version-check -q -r requirements.txt
    if ($LASTEXITCODE -ne 0) {
        throw "What the app needs couldn't be installed (see above). Check the internet connection, then start it again."
    }
    Copy-Item requirements.txt $installed -Force
}

# The port comes from the app's own settings, so one set in the .env file counts here too.
$port = (& .\.venv\Scripts\python -c "from tutor import config; print(config.PORT)") | Select-Object -Last 1
if (-not $port) { $port = "8765" }
$url = "http://127.0.0.1:$port"

# Open the browser once the server answers, not before: opened at once, it showed "can't reach this page"
# until the server was up. If the server never comes up (a setting it refuses, say), no browser is opened
# and the reason is in this window.
$opener = Start-Job -ArgumentList $url -ScriptBlock {
    param($url)
    for ($i = 0; $i -lt 120; $i++) {
        try {
            Invoke-WebRequest $url -UseBasicParsing -TimeoutSec 2 | Out-Null
            try { Start-Process "msedge" $url -ErrorAction Stop } catch { Start-Process $url }
            return
        } catch { Start-Sleep -Milliseconds 250 }
    }
}
Write-Host "Voice Tutor is running. Keep this window open while you use it; close it to stop."
try {
    .\.venv\Scripts\python -m tutor.server
} finally {
    Remove-Job $opener -Force -ErrorAction SilentlyContinue
}
