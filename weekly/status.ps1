# W 系列濒危周报 · 运行状态速查
# 用法：powershell -NoProfile -File D:\qcc-work\signal-automation\weekly\status.ps1 [条数]
# 只读脚本：不改账本、不发消息、不访问网络。

param([int]$Recent = 5)

$ErrorActionPreference = 'Stop'
$stateRoot = Join-Path $PSScriptRoot 'state'
$ledgerDir = Join-Path $stateRoot 'ledger'

if (-not (Test-Path $ledgerDir)) {
    Write-Host '还没有任何账本：本期周报尚未执行。' -ForegroundColor Yellow
    exit 0
}

$ledgers = Get-ChildItem $ledgerDir -Filter '*.json' |
    Sort-Object LastWriteTime -Descending |
    Select-Object -First $Recent

if (-not $ledgers) {
    Write-Host '账本目录为空：本期周报尚未执行。' -ForegroundColor Yellow
    exit 0
}

foreach ($file in $ledgers) {
    try {
        $j = Get-Content $file.FullName -Raw -Encoding UTF8 | ConvertFrom-Json
    } catch {
        Write-Host ("{0}  账本损坏：{1}" -f $file.Name, $_.Exception.Message) -ForegroundColor Red
        continue
    }

    $stages = ($j.history | ForEach-Object { $_.stage }) -join ' -> '
    $status = $j.status
    $color = switch ($status) {
        'dm_sent' { 'Green' }
        default { 'Yellow' }
    }

    Write-Host ''
    Write-Host ("[{0}] {1}" -f $status, $file.Name) -ForegroundColor $color
    Write-Host ("  改写时间 : {0}" -f $file.LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss'))
    Write-Host ("  期号      : W{0} / {1}" -f $j.week, $j.issue_date)
    Write-Host ("  类型      : {0}" -f $j.report_kind)
    Write-Host ("  阶段      : {0}" -f $stages)
    Write-Host ("  授权      : {0}" -f $j.permission_grant.status)
    if ($j.document_url) { Write-Host ("  文档      : {0}" -f $j.document_url) }
    if ($j.message_id)   { Write-Host ("  私聊消息  : {0}" -f $j.message_id) }
    if ($j.list_keys)    { Write-Host ("  在榜行    : {0}" -f (($j.list_keys) -join '、')) }
}

# 当周历史是否已提交（决定下周「名单变动 / 只说新事」的比较基准）
$listHistory = Join-Path $stateRoot 'list_history.json'
if (Test-Path $listHistory) {
    $h = Get-Content $listHistory -Raw -Encoding UTF8 | ConvertFrom-Json
    $weeks = ($h.PSObject.Properties.Name | Sort-Object) -join '、'
    Write-Host ''
    Write-Host ("历史已提交周：{0}" -f $weeks) -ForegroundColor Cyan
} else {
    Write-Host ''
    Write-Host '历史尚未提交（本周还没有成功发出正式稿）。' -ForegroundColor Yellow
}
