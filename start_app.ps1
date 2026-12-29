# Starts the ProctorAI Flask + SocketIO server
$base = Split-Path -Parent $MyInvocation.MyCommand.Path
$env:TEMP = "$base\.tmp"
$env:TMP = "$base\.tmp"
& "$base\.venv\Scripts\python.exe" "$base\app.py"
