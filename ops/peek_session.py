import zstandard, json, io, sys
p = r"C:\Users\ljadmin\.miantuan\sessions\--C-Users-ljadmin-Documents-miantuan-harness-default-workspace--\im~003Afeishu_a68cd8291767~003Adm~003A1795578968159~003Aoc_46131d6afa75429b3c4b4b842bfc7c1e\session.v4.jsonl.zstd"
d = zstandard.ZstdDecompressor()
with open(p,'rb') as f:
    data = d.stream_reader(f).read(4000)
txt = data.decode('utf-8', 'replace')
for line in txt.split('\n')[:6]:
    if line.strip():
        try:
            o = json.loads(line)
            print(json.dumps(o, ensure_ascii=False)[:600])
        except Exception as e:
            print("RAW:", line[:300])
