# -*- coding: utf-8 -*-
"""Fully-automated weekly report: pull Base -> aggregate -> DM via bot.
Runs via Windows Task Scheduler (Monday 09:30). No Claude needed.
Failure policy: any error writes to log file AND sends failure DM (best effort)."""
import json, subprocess, datetime, sys, os, re, traceback

LARK = r'C:\Users\ljadmin\AppData\Roaming\npm\lark-cli.cmd'
BASE_TOKEN = 'NtirbnCCTamOyusWDUJcfR3cnVc'
TABLE_ID = 'tblKTZrkVd89qgd6'
USER_ID = 'ou_7ab581ba002c795220978c2b5e37f5c1'
BASE = r'D:\qcc-work\signal-weekly'
LOG = os.path.join(BASE, 'send_weekly.log')

def run(args):
    r = subprocess.run([LARK] + args, capture_output=True, text=True,
                       encoding='utf-8', errors='replace', timeout=180)
    return r.stdout

def pull_all():
    rows, fields = [], None
    off, i = 0, 1
    while True:
        out = run(['base', '+record-list', '--base-token', BASE_TOKEN, '--table-id', TABLE_ID,
                   '--limit', '200', '--offset', str(off), '--json', '--as', 'bot'])
        d = json.loads(out)['data']
        if fields is None:
            fields = d['fields']
        rows += d['data']
        if not d.get('has_more'):
            break
        off += 200; i += 1
        if i > 10: break
    return rows, fields

def mmdd_in_last_days(mmdd, days=8):
    """MM-DD string within last `days` calendar days. Handles Dec->Jan wrap."""
    if not mmdd or not re.match(r'^\d{2}-\d{2}$', mmdd):
        return False
    m, d = int(mmdd[:2]), int(mmdd[3:])
    try:
        this_year = datetime.date(datetime.date.today().year, m, d)
        last_year = datetime.date(datetime.date.today().year - 1, m, d)
    except ValueError:
        return False
    today = datetime.date.today()
    for ref in (this_year, last_year):
        if 0 <= (today - ref).days <= days:
            return True
    return False

def send(msg):
    run(['im', '+messages-send', '--user-id', USER_ID, '--text', msg, '--as', 'bot'])

def main():
    try:
        rows, fields = pull_all()
        idx = {f: j for j, f in enumerate(fields)}
        cidx = idx['查核日期']
        def g(r, j):
            v = r[j]
            return v[0] if isinstance(v, list) and v else v
        week_dates = sorted({d for r in rows if (d := g(r, cidx)) and mmdd_in_last_days(d)})
        if not week_dates:
            send('【信号池周报】近7天无查核记录，无周报可发。采集层本周未跑，请检查。')
            return
        # feed aggregate.py with the same files it expects
        for i in range((len(rows) + 199) // 200):
            chunk = rows[i*200:(i+1)*200]
            json.dump({'data': {'data': chunk, 'fields': fields, 'has_more': i < (len(rows)-1)//200}},
                      open(os.path.join(BASE, f'full_p{i+1}.json'), 'w', encoding='utf-8'), ensure_ascii=False)
        for di, dt in enumerate(week_dates, start=1):
            f = json.dumps({'logic': 'and', 'conditions': [['查核日期', '==', dt]]})
            out = run(['base', '+record-list', '--base-token', BASE_TOKEN, '--table-id', TABLE_ID,
                       '--limit', '200', '--filter-json', f, '--json', '--as', 'bot'])
            d = json.loads(out)['data']
            json.dump({'data': d}, open(os.path.join(BASE, f'week_{di}.json'), 'w', encoding='utf-8'), ensure_ascii=False)
        stamp = datetime.date.today().isoformat()
        out_md = f'weekly_{stamp}.md'
        r = subprocess.run([sys.executable, '-X', 'utf8', os.path.join(BASE, 'aggregate.py'),
                            '--week', ','.join(week_dates), '--out', out_md],
                           capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)
        if 'OK' not in r.stdout:
            raise RuntimeError('aggregate failed: ' + r.stdout + r.stderr)
        rd = json.load(open(os.path.join(BASE, 'report_data.json'), encoding='utf-8'))
        risk_top = ''
        # top risk names from draft
        draft = open(os.path.join(BASE, out_md), encoding='utf-8').read()
        names = re.findall(r'^\| ([^|]+) \| 执', draft, re.M)[:3]
        if names:
            risk_top = '风险Top3：' + '；'.join(n.strip() for n in names) + '。'
        msg = (f'【信号池周报 {stamp}】本周查核{rd["week_count"]}家（{",".join(rd["week_dates"])}），'
               f'风险发现{rd["risk_n"]}家，待复核{rd["pending_n"]}条，无数据段剩余约{rd["remaining"]}家。'
               f'{risk_top}完整周报: D:/qcc-work/signal-weekly/{out_md}')
        send(msg)
        open(LOG, 'a', encoding='utf-8').write(f'{stamp} OK week={rd["week_count"]}\n')
    except Exception:
        err = traceback.format_exc()
        open(LOG, 'a', encoding='utf-8').write(f'{datetime.date.today().isoformat()} FAIL\n{err}\n')
        try:
            send('【信号池周报·失败】周报自动生成出错，详见 D:/qcc-work/signal-weekly/send_weekly.log，请人工排查。')
        except Exception:
            pass
        sys.exit(1)

if __name__ == '__main__':
    main()
