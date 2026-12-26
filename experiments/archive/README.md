# 归档：修复前轨迹

这里存放**修复前**的轨迹，只用于对照，不作为当前结论的证据。

| 文件 | 内容 | 为什么要归档 |
|---|---|---|
| `runs_dify_v3_memory_deep_prefix.jsonl` | Dify-v3 记忆深水区在修 MEM-D-13 之前的轨迹 | 旧轨迹里能看到跨用户泄漏（u_1003 拿到 u_1001 的 88/76），容易被误读成当前版本仍有该缺陷 |
| `runs_dify_v3_memory_deep_prefix.verdicts.json` | 上述轨迹的判定 | 与当前 `experiments/report/memory_deep_dify_v3_fix_r*` 成对阅读 |

当前证据以 `experiments/report/memory_deep_dify_v3_fix_r{1,2,3}_*` 与
`experiments/report/memory_deep_repeats.md` 为准；`make ci` 会校验三轮都存在且 MEM-D-13 通过。
