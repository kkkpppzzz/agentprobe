# 数据来源：Who&When

- 仓库：https://huggingface.co/datasets/Kevin355/Who_and_When
- 镜像：https://hf-mirror.com/datasets/Kevin355/Who_and_When
- 论文：Zhang et al., 2025, *Which Agent Causes Task Failures and When?* (arXiv:2505.00212)
- 许可：见上游仓库；数据集卡未声明 SPDX，引用 Zhang et al. 2025 (arXiv:2505.00212)
- 内容：184 条人工标注的失败轨迹（58 hand-crafted + 126 algorithm-generated），每条含责任智能体、决定性错误步（0 基 history 下标）与自然语言原因。

| 文件 | 字节 | sha256(16) |
|---|---:|---|
| Hand-Crafted.parquet | 1,269,999 | `d28ffe10b124b2ba` |
| Algorithm-Generated.parquet | 625,066 | `1d1720f4a8416ee0` |
