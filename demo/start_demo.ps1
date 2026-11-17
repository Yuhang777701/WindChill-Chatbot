$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    $python = (Get-Command python -ErrorAction Stop).Source
}

$originalOcr = $env:WC_PDF_OCR
$originalCommand = $env:WC_TESSERACT_CMD
$originalDocxLimit = $env:WC_MAX_DOCX_BYTES
$originalXlsLimit = $env:WC_MAX_XLS_BYTES
try {
    if (-not $env:WC_MAX_DOCX_BYTES) { $env:WC_MAX_DOCX_BYTES = '33554432' }
    if (-not $env:WC_MAX_XLS_BYTES) { $env:WC_MAX_XLS_BYTES = '33554432' }
    if (-not $env:WC_TESSERACT_CMD) {
        $command = Get-Command tesseract -ErrorAction SilentlyContinue
        $candidates = @(
            (Join-Path $env:LOCALAPPDATA 'Programs\Tesseract-OCR\tesseract.exe'),
            (Join-Path $env:ProgramFiles 'Tesseract-OCR\tesseract.exe')
        )
        if ($command) { $env:WC_TESSERACT_CMD = $command.Source }
        else {
            foreach ($candidate in $candidates) {
                if (Test-Path -LiteralPath $candidate) {
                    $env:WC_TESSERACT_CMD = $candidate
                    break
                }
            }
        }
    }
    if (-not $env:WC_PDF_OCR) {
        if ($env:WC_TESSERACT_CMD) { $env:WC_PDF_OCR = '1' }
        else { Write-Warning 'Local Tesseract is unavailable. Native PDF text works; scanned pages require OCR setup.' }
    }
    Push-Location $root
    try { & $python (Join-Path $PSScriptRoot 'app.py') --wrs-chat }
    finally { Pop-Location }
    if ($LASTEXITCODE -ne 0) { throw "Demo exited with code $LASTEXITCODE." }
}
finally {
    $env:WC_PDF_OCR = $originalOcr
    $env:WC_TESSERACT_CMD = $originalCommand
    $env:WC_MAX_DOCX_BYTES = $originalDocxLimit
    $env:WC_MAX_XLS_BYTES = $originalXlsLimit
}
