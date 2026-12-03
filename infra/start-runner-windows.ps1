# Maintient Ubuntu actif pendant la session Windows ; systemd supervise le runner.
# Docker Desktop doit démarrer à l'ouverture de session.
$ErrorActionPreference = 'Stop'
$process = Start-Process -FilePath "$env:SystemRoot\System32\wsl.exe" `
    -ArgumentList @('-d', 'Ubuntu-24.04', '-u', 'gazette', '--', 'sleep', 'infinity') `
    -WindowStyle Hidden -PassThru -Wait
exit $process.ExitCode
