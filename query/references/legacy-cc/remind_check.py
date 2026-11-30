# -*- coding: utf-8 -*-
"""Scheduled reminder: nudge user to do QCC checks, but only if today's check batch not yet started.
Runs via Windows Task Scheduler every 3 days 09:30. Uses lark-cli --as bot only."""
import json, subprocess, datetime, sys

BASE_TOKEN = 'NtirbnCCTamOyusWDUJcfR3cnVc'
TABLE_ID = 'tblKTZrkVd89qgd6'
USER_ID = 'ou_7ab581ba002c795220978c2b5e37f5c1'

LARK = r'C:\Users\ljadmin\AppData\Roaming\npm\lark-cli.cmd'

def run(args):
    r = subprocess.run([LARK] + args, capture_output=True, text=True,
                       encoding='utf-8', errors='replace', timeout=120,
                       shell=False)
    return r.stdout

def main():
    today = datetime.date.today().strftime('%m-%d')
    # 1) already checked today?
    f = '{"logic":"and","conditions":[["查核日期","==","%s"]]}' % today
    out = run(['base', '+record-list', '--base-token', BASE_TOKEN, '--table-id', TABLE_ID,
               '--limit', '5', '--filter-json', f, '--json', '--as', 'bot'])
    try:
        n_today = len(json.loads(out)['data']['data'])
    except Exception:
        sys.exit(1)  # query failed -> stay silent rather than false-alarm
    if n_today > 0:
        return  # already working today, skip reminder
    # 2) remaining estimate: full pull
    total, checked = 0, 0
    for off in (0, 200):
        out = run(['base', '+record-list', '--base-token', BASE_TOKEN, '--table-id', TABLE_ID,
                   '--limit', '200', '--offset', str(off), '--json', '--as', 'bot'])
        try:
            d = json.loads(out)['data']
        except Exception:
            return
        total += len(d['data'])
        checked += sum(1 for r in d['data'] if r[14])  # col14 = 查核日期
        if not d.get('has_more'):
            break
    remaining = total - checked
    msg = (f'【灯泡提醒】今天该查数了（每3天节奏）。信号池已查核 {checked}/{total}，'
           f'无数据段剩余约 {remaining} 家。Base: https://vzyjg03bu3.feishu.cn/base/{BASE_TOKEN}?table={TABLE_ID}')
    run(['im', '+messages-send', '--user-id', USER_ID, '--text', msg, '--as', 'bot'])
    print('reminder sent')

if __name__ == '__main__':
    main()
