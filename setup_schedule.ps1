param(
    [string]$TaskPrefix = "ThailandFlightTracker",
    [ValidateSet("DailyFast", "Midweek2x", "TueWed3x")]
    [string]$Mode = "DailyFast",
    [ValidateSet("fast", "serpapi", "both")]
    [string]$Source = "fast"
)

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$TrackerPath = Join-Path $ScriptDir "tracker.py"
$PythonExe = (Get-Command python -ErrorAction Stop).Source

$Action = New-ScheduledTaskAction -Execute $PythonExe -Argument "`"$TrackerPath`" --source $Source" -WorkingDirectory $ScriptDir
$Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

# Eski gorevleri temizle (varsa)
Get-ScheduledTask -TaskName "${TaskPrefix}*" -ErrorAction SilentlyContinue | Unregister-ScheduledTask -Confirm:$false

if ($Mode -eq "DailyFast") {
    # Her gun 3 kez kotasiz fast-flights taramasi
    $Days = @("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
    $Times = @("08:00", "14:00", "21:00")
} elseif ($Mode -eq "Midweek2x") {
    # Sali, Carsamba, Persembe gunde 2 kez (6 calistirma/hafta -> ~208 arama/ay, 250 ucretsiz kotaya sigar)
    $Days = @("Tuesday", "Wednesday", "Thursday")
    $Times = @("05:15", "15:30")
} else {
    # Sali ve Carsamba gunde 3 kez (6 calistirma/hafta -> ~208 arama/ay)
    $Days = @("Tuesday", "Wednesday")
    $Times = @("05:15", "15:30", "22:30")
}

foreach ($Time in $Times) {
    $SafeTime = $Time.Replace(":", "")
    $TaskName = "${TaskPrefix}_${SafeTime}"
    $Trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $Days -At $Time
    Register-ScheduledTask `
        -TaskName $TaskName `
        -Action $Action `
        -Trigger $Trigger `
        -Settings $Settings `
        -Description "Tayland 2027 Mart ucus takibi ($Mode - $Time)" `
        -Force | Out-Null
    Write-Host "Eklendi: $TaskName -> $($Days -join ', ') saat $Time"
}

Write-Host "Gorevler kuruldu (Mod: $Mode, Kaynak: $Source)."
