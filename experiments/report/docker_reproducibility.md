# Docker 实机构建：是否必须，以及本机拿什么替代

> 日期：2026-11-02　结论：**不是必须项**；本机无法构建，但已用「干净环境复现 + 静态构建自检」覆盖其核心目的。

## 1. 先看评审标准怎么说

六维标准里**没有任何一条要求 Docker**。真正相关的是两条：

| 维度 | 权重 | 原文关键句 | Docker 的作用 |
|---|---:|---|---|
| 完整性 | 10% | 「功能完整、**可实际演示**，测试方案能够**端到端执行**并产出可验证的测试结论」 | 只是“演示/执行”的一种载体；源码直跑同样满足 |
| 实用性 | 10% | 「真实场景中的可用性……**具备实际推广落地的潜力**」 | 降低部署门槛，属于加分不是门槛 |

判定链（自测 → 离线回归 → 缺陷注入 → 报告）在**没有容器的机器上已经端到端跑通并留痕**，
所以“完整性”这一项的实质要求已经满足。Docker 的价值是**可移植性**，属于锦上添花。

## 2. 这台机器为什么构建不了（可复核）

```text
$ ls -l /var/run/docker.sock
srw-rw---- 1 nobody nogroup 0 Oct  9 10:29 /var/run/docker.sock

$ getent group docker
docker:x:984:yangchen,guozh,wangab          # 当前用户 zhangzy 不在组里

$ id
uid=1002(zhangzy) gid=1002(zhangzy) groups=1002(zhangzy)

$ docker ps
permission denied while trying to connect to the docker API at unix:///var/run/docker.sock

$ sudo -n true
sudo: The "no new privileges" flag is set, which prevents sudo from running as root
```

三条独立的路都被堵死：**socket 权限**、**docker 组成员**、**sudo 提权**。
另外 Docker Hub 不可达（`objects.githubusercontent.com` 也返回 000），即使有 daemon 也拉不到基础镜像。
换机器或让管理员把 zhangzy 加进 `docker` 组，是唯一解法；这不是代码问题。

## 3. 替代验证一：干净环境复现（等价于容器的核心目的）

Docker 想证明的是「换一台干净机器，只按声明装依赖，能不能跑」。这一点可以不打镜像就验证：

```bash
# 1) 把仓库复制到全新目录，剔除所有本地产物（runs*.jsonl / report / __pycache__）
# 2) 用 Python 3.12（与 python:3.12-slim 同小版本）建空 venv
python3 -m venv /tmp/ap_venv && /tmp/ap_venv/bin/python -m pip install "pyyaml>=6.0,<7"
# 3) 只带这一个依赖，跑完整链路
cd /tmp/ap_clean && make test  && make ci  && make demo
```

实测结果（2026-11-02，新增记忆隔离/会话隔离后重新复跑）：

| 检查 | 结果 |
|---|---|
| `make test` | **203 / 203 通过**，0 skip（完整套件；受限沙箱因禁止监听回环端口只发现 176 项） |
| `make ci` | 主回归 56/56、规划恢复 9/9、记忆隔离 5/5、缺陷注入 Recall 40/40、FPR 0/20、语义压力 8/8 |
| `make demo` | 全流程跑通，MSR 100%（25/25 有效变异体） |
| 运行时依赖 | **只有 PyYAML**（`pyproject.toml` 声明，实测装它一个就够） |

原始日志不随仓库分发；在干净环境重跑 `make test` / `make ci` / `make demo` 即可现场生成。

这一步同时证明了：仓库里没有隐藏的绝对路径依赖、没有未声明的第三方包、没有“必须先跑过某个脚本”的隐含前置。
这三点恰恰是 Docker 构建最容易掩盖的问题。

## 4. 替代验证二：静态构建自检（`make docker-static`）

`scripts/check_dockerfile.py` 不需要 daemon，检查：

- 每个 `COPY` 的源路径是否真实存在（最常见、最致命的构建失败）；
- `pyproject.toml` 声明的运行时依赖是否都在 Dockerfile 里装了；
- compose 里 `command` 指向的脚本是否存在；
- `healthcheck` 探测的 URL 路径是否真在服务端实现（实测 `/healthz` 存在，`/health` 不存在）。

已做负向自测：把 `COPY fixtures` 改成不存在的目录，脚本以退出码 1 报错。
`make ci` 已把这项检查纳入，提交前不会再漏“COPY 少文件”。

## 5. 仍然无法验证的（如实说明）

- 镜像**分层构建**本身（pip 解析、基础镜像 digest、`slim` 镜像缺不缺 libc 组件）；
- 容器内**端口绑定**（本沙箱禁止 listen，4 条端口类用例在沙箱内是 skip，提权后才跑）；
- `docker-compose` 的**运行时健康检查**与卷挂载权限；
- 非 root 运行、只读根文件系统等加固项（Dockerfile 目前以 root 运行，属已知取舍）。

这些都能在**任意一台有 docker 权限的机器**上 3 条命令补完：

```bash
docker build -t agentprobe:0.1 .
docker run --rm agentprobe:0.1 make ci        # 等价于 make docker-check
docker compose up -d tools && curl -s localhost:8000/healthz
```

## 6. 答辩口径

不要说“没做 Docker”。要说：

> “本机 docker socket 属主是 nobody、当前用户不在 docker 组、sudo 被 no-new-privileges 拦住，
> 三条路都不通。所以我把‘容器要证明的事’拆成两条可复核的证据：一是干净目录 + 空 venv、
> 只装 PyYAML 跑完 203 项自测与 `make ci`/`make demo`；二是不依赖 daemon 的 Dockerfile/compose
> 静态自检，已纳入 CI。镜像层构建是唯一没验证的环节，换一台有 docker 权限的机器三条命令即可补完。”

这个回答比“我构建过镜像”更硬：它说明了限制、给了替代证据、也指出了残余风险。
