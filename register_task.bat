@echo off
chcp 65001 >nul
rem 매일 오전 7시에 수집하도록 Windows 작업 스케줄러에 등록합니다. (시간 변경: -At 값 수정)
rem 07:00에 PC가 꺼져 있었다면 켜진 직후 실행(StartWhenAvailable), 실패 시 10분 간격 2회 재시도합니다.
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$d='%~dp0'.TrimEnd('\');" ^
  "$a=New-ScheduledTaskAction -Execute \"$d\run_daily.bat\" -WorkingDirectory $d;" ^
  "$t=New-ScheduledTaskTrigger -Daily -At 7:00AM;" ^
  "$s=New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 30) -RestartCount 2 -RestartInterval (New-TimeSpan -Minutes 10);" ^
  "Register-ScheduledTask -TaskName AlzzaDaily -Action $a -Trigger $t -Settings $s -Force | Out-Null; Get-ScheduledTask AlzzaDaily | Format-List TaskName,State"
echo.
echo 등록 완료. 지금 바로 1회 실행하려면: schtasks /run /tn AlzzaDaily
echo 삭제하려면: schtasks /delete /tn AlzzaDaily /f
pause
