# Start the tutor and open it in the browser.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$python = ".\.venv\Scripts\python.exe"
$new = -not (Test-Path $python)
if ($new) {
    if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
        throw "Python isn't installed, or this window can't find it. Get Python 3.13 from python.org, then run this again."
    }
    python -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw "Python couldn't make its folder (.venv) here: see the message above." }
}
# The packages the app needs: installed the first time, and again whenever requirements.txt has changed. Which ones are
# there is noted only once pip is done, so an install that was cut short is tried again the next time.
$note = ".\.venv\installed.txt"
$needed = (Get-FileHash requirements.txt).Hash
if ($new -or -not (Test-Path $note) -or (Get-Content $note -TotalCount 1) -ne $needed) {
    Write-Host "Installing the packages the app needs..."
    & $python -m pip install --quiet --disable-pip-version-check -r requirements.txt
    if ($LASTEXITCODE -eq 0) {
        Set-Content $note $needed
    } elseif ($new) {
        throw "The packages the app needs couldn't be installed: see the message above. Is this computer online?"
    } else {
        Write-Warning "The app's packages couldn't be brought up to date (see above). Starting with the ones from before."
    }
}
# The port comes from the app's own settings, so one set in the .env file counts here too.
$port = (& $python -c "from tutor import config; print(config.PORT)") | Select-Object -Last 1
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
            # Chrome turns what you say into text on this computer. Edge can't yet. Without Chrome: the usual browser.
            try { Start-Process "chrome" $url -ErrorAction Stop } catch { Start-Process $url }
            return
        } catch { Start-Sleep -Milliseconds 250 }
    }
}
try {
    & $python -m tutor.server
} finally {
    Remove-Job $opener -Force -ErrorAction SilentlyContinue
}
