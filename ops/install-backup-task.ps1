# 安装每日 21:00 自动备份计划任务（需管理员权限运行一次）
# 卸载：schtasks /delete /tn "SignalPool Daily Backup" /f

$script = "D:\qcc-work\signal-automation\ops\daily-backup.ps1"
schtasks /create /tn "SignalPool Daily Backup" /tr "powershell -NoProfile -ExecutionPolicy Bypass -File `"$script`"" /sc daily /st 21:00 /f
schtasks /query /tn "SignalPool Daily Backup"
