$script = Join-Path $PSScriptRoot 'rtb_ui_update.py'
if (Get-Command py -ErrorAction SilentlyContinue) {
    & py -3 $script @args
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    & python $script @args
} else {
    Write-Error 'Python 3 is required'
    exit 1
}
exit $LASTEXITCODE
