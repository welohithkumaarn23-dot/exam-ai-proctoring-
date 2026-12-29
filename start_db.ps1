# Starts the portable MariaDB server storing all data & temp files on D:\ (port 3307)
$base = Split-Path -Parent $MyInvocation.MyCommand.Path
& "C:\xampp\mysql\bin\mysqld.exe" `
  --datadir="$base\mysql_data" `
  --tmpdir="$base\.tmp" `
  --port=3307 `
  --bind-address=127.0.0.1 `
  --console
