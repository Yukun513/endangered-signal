# 濒危企业信号 · 每日自动备份
# 目标：单机故障时可恢复——代码历史 + 运行时状态全量留底，GitHub 知识库同步。
# 由 Windows 计划任务 SignalPool Daily Backup 每天 21:00 调用（见 ops/install-backup-task.ps1）。
#
# 产物（D:\qcc-work\backups\）：
#   endangered-signal-YYYYMMDD.bundle   完整 git 历史（含所有分支）
#   runtime-state-YYYYMMDD.zip          state/ + weekly/state/ + query/runs/ 最近 14 天
# 保留最近 14 份，滚动覆盖。

$ErrorActionPreference = "Stop"
$repo = "D:\qcc-work\signal-automation"
$dest = "D:\qcc-work\backups"
$keep = 14

New-Item -ItemType Directory -Force -Path $dest | Out-Null
$stamp = Get-Date -Format "yyyyMMdd"

# 1. 完整 git 历史
$bundle = Join-Path $dest "endangered-signal-$stamp.bundle"
git -C $repo bundle create $bundle --all 2>$null
if (-not (Test-Path $bundle)) { throw "bundle 创建失败" }

# 2. 运行时状态（state 很小；runs 只取最近 14 天的批次目录）
$tmp = Join-Path $env:TEMP "signal-backup-$stamp"
if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
New-Item -ItemType Directory -Force -Path $tmp | Out-Null
foreach ($d in @("state", "weekly\state")) {
    $src = Join-Path $repo $d
    if (Test-Path $src) { Copy-Item -Recurse $src (Join-Path $tmp $d) }
}
$runsSrc = Join-Path $repo "query\runs"
if (Test-Path $runsSrc) {
    $cutoff = (Get-Date).AddDays(-14)
    Get-ChildItem $runsSrc -Directory | Where-Object { $_.LastWriteTime -gt $cutoff } |
        ForEach-Object { Copy-Item -Recurse $_.FullName (Join-Path $tmp ("runs\" + $_.Name)) }
}
$zip = Join-Path $dest "runtime-state-$stamp.zip"
Compress-Archive -Path (Join-Path $tmp "*") -DestinationPath $zip -Force
Remove-Item -Recurse -Force $tmp

# 3. GitHub 知识库同步（AI 审查用；失败不阻塞备份）
$ErrorActionPreference = "Continue"
git -C $repo push github main 2>&1 | Out-Null
$ErrorActionPreference = "Stop"

# 4. 滚动清理
Get-ChildItem $dest -File | Sort-Object LastWriteTime -Descending |
    Select-Object -Skip $keep | Remove-Item -Force

Write-Output "backup ok: $bundle / $zip"
