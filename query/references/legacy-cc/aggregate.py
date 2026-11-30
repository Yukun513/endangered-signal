# -*- coding: utf-8 -*-
"""Signal pool weekly aggregation. Reads full_p*.json + week_*.json pulled via lark-cli,
writes report_data.json + weekly_draft.md (UTF-8). Prints ASCII summary only (GBK console)."""
import json, re, sys, io, os, argparse

BASE = r'D:\qcc-work\signal-weekly'

def load_rows(pattern):
    rows, fields = [], None
    i = 1
    while True:
        p = os.path.join(BASE, pattern.format(i))
        if not os.path.exists(p): break
        d = json.load(open(p, encoding='utf-8'))['data']
        if fields is None:
            fields = d['fields']; idx = {f: j for j, f in enumerate(fields)}
        rows += d['data']
        if not d.get('has_more'): break
        i += 1
    return rows, fields

def get(r, idx, f):
    v = r[idx[f]]
    return v[0] if isinstance(v, list) and v else v

def parse_st(s):
    if not s: return {'执':0,'终':0,'失':0,'限':0}
    m = dict(re.findall(r'(执|终|失|限)x(\d+)', s))
    return {k: int(m.get(k, 0)) for k in '执终失限'}

def fmt_wan(yi):
    if yi is None: return 'N/A'
    return f'{yi:g}亿'

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--week', required=True, help='comma separated MM-DD dates, e.g. 11-24,11-25')
    ap.add_argument('--out', default='weekly_draft.md')
    args = ap.parse_args()
    week_dates = [x.strip() for x in args.week.split(',') if x.strip()]

    allrows, fields = load_rows('full_p{}.json')
    idx = {f: j for j, f in enumerate(fields)}
    weekrows = []
    for di, dt in enumerate(week_dates, start=1):
        p = os.path.join(BASE, f'week_{di}.json')
        # week_N may have pagination files week_N_2 etc.
        k = 1
        while True:
            pp = os.path.join(BASE, f'week_{di}{"_"+str(k) if k>1 else ""}.json')
            if not os.path.exists(pp): break
            d = json.load(open(pp, encoding='utf-8'))['data']
            weekrows += d['data']
            if not d.get('has_more'): break
            k += 1

    def G(r, f): return get(r, idx, f)
    cnt = lambda seq, f: dict(__import__('collections').Counter(G(r, f) for r in seq))

    total = len(allrows)
    window = cnt(allrows, '窗口状态')
    advice = cnt(allrows, 'AI建议')
    checked = [r for r in allrows if G(r, '查核日期')]
    remaining = total - len(checked)

    # weekly batch stats
    vd = cnt(weekrows, '价值档')
    stsum = {'执':0,'终':0,'失':0,'限':0}
    risk = []
    pending = []
    for r in weekrows:
        st = parse_st(G(r, '司法标签'))
        for k in stsum: stsum[k] += st[k]
        if any(st.values()):
            risk.append((G(r,'债务人'), G(r,'司法标签'), G(r,'价值档'), G(r,'集团归属')))
        note = G(r, '跟进记录') or ''
        for tag in ['待复核', '页面未渲染']:
            if tag in note:
                pending.append((G(r,'债务人'), tag, G(r,'查核日期')))
                break
    risk.sort(key=lambda x: -parse_st(x[1])['限']*1000 - parse_st(x[1])['失']*500 - parse_st(x[1])['执']*100 - parse_st(x[1])['终']*10)
    pending = sorted(set(pending))

    grp = dict(__import__('collections').Counter((G(r,'集团归属') or '未归因') for r in weekrows))
    nodata = [G(r,'债务人') for r in weekrows if G(r,'预估价值(亿)') is None or G(r,'财产线索数') is None]

    L = []
    L.append(f'# 濒危企业信号池周报（查核周期 {week_dates[0]} ~ {week_dates[-1]}）\n')
    L.append(f'## 一、池子总览\n- 总条数：{total}\n- 窗口状态：' + '；'.join(f'{k} {v}' for k,v in sorted(window.items(), key=lambda x:-x[1])) )
    L.append('- AI建议：' + '；'.join(f'{k} {v}' for k,v in sorted(advice.items(), key=lambda x:-x[1])) + '\n')
    L.append(f'## 二、本周推进\n- 本周查核：{len(weekrows)} 家（' + '，'.join(f'{d} {sum(1 for r in weekrows if G(r,"查核日期")==d)}家' for d in week_dates) + '）')
    L.append(f'- 无数据段剩余：约 {remaining} 家\n')
    L.append('## 三、本周风险发现（四标签任一>0，共%d家）\n' % len(risk))
    L.append('| 公司 | 司法标签 | 价值档 | 集团归属 |')
    L.append('|---|---|---|---|')
    for n,s,v,g in risk[:15]:
        L.append(f'| {n} | {s} | {v} | {g} |')
    if len(risk) > 15: L.append(f'| …其余{len(risk)-15}家 | | | |')
    L.append(f'\n执/终/失/限 合计：{stsum["执"]}/{stsum["终"]}/{stsum["失"]}/{stsum["限"]}\n')
    L.append('## 四、本周价值档分布\n' + '；'.join(f'{k} {v}' for k,v in sorted(vd.items(), key=lambda x:-x[1])) + '\n')
    L.append(f'## 五、待复核事项（{len(pending)} 条）')
    if pending:
        for n,t,d in pending: L.append(f'- {n}（{t}，查核{d}）')
    else:
        L.append('- 无')
    L.append('\n## 六、集团归因（本周查核）\n' + '；'.join(f'{k} {v}' for k,v in sorted(grp.items(), key=lambda x:-x[1])) + '\n')
    L.append(f'## 七、数据质量提示\n- 预估价值或线索数缺失（页面未渲染）：{len(nodata)} 家' + (f'：{"、".join(nodata)}' if nodata else ''))
    L.append('\n---\n' + f'[信号池 Base](https://vzyjg03bu3.feishu.cn/base/NtirbnCCTamOyusWDUJcfR3cnVc?table=tblKTZrkVd89qgd6)')

    out = os.path.join(BASE, args.out)
    open(out, 'w', encoding='utf-8').write('\n'.join(L))
    json.dump({'total': total, 'window': window, 'advice': advice, 'week_count': len(weekrows),
               'week_dates': week_dates, 'remaining': remaining, 'value_dist': vd,
               'st_sum': stsum, 'risk_n': len(risk), 'pending_n': len(pending), 'nodata': nodata},
              open(os.path.join(BASE, 'report_data.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print(f'OK rows={total} week={len(weekrows)} risk={len(risk)} pending={len(pending)} remaining={remaining}')
    print('written:', out.encode('ascii', 'replace').decode())

if __name__ == '__main__':
    main()
