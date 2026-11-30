# 离线测试

测试不访问网络：Python 的 Base/IM 由 `FakeLark` 内存实现，Node 的 QCC `fetch` 和 DOM 均为 mock。临时 run 目录只建在 `tests/.tmp/` 并在每个用例后删除。

```powershell
python -X utf8 -m unittest discover -s C:\Users\ljadmin\.agents\skills\signal-pool-ops\tests -p test_offline.py -v
node --test C:\Users\ljadmin\.agents\skills\signal-pool-ops\tests\test_qcc_scripts.js
```

覆盖：r21/r86/r145、万/亿换算、T1~T5/待评阈值、999+下限、9999+亿封顶、null/数组、司法缺失、同名多候选/非精确/更名/无结果、注销、未渲染横幅、20/21家边界、完整分页、203/241复核优先与257起运行时重算、dry-run中央禁写和实际argv、profile/bot/ok检查、payload同源hash、dry1形状、test_one非输入、单条失败后停止、20条串行写回、逐rid回读封存、续点、banner rid+keyNo绑定、私聊dry-run无发送。
