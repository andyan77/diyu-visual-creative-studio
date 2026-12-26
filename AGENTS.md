# 构建方入口

先读 [README](README.md) 和 [工程实施方案](CIE渐进式构建与集成交付验收方案.md)（唯一施工入口），再按需读 [架构设计稿](CIE架构设计稿.md)。

## 检查命令

本地与 GitHub Actions 相同，任一必要项失败返回非零：

```bash
uv run --no-cache --offline --no-project --python 3.12 tools/check.py
```

## 代码位置

| 目录 | 内容 |
|---|---|
| `src/contracts/` | 共用数据契约，只放当前增量用到的字段 |
| `src/cie/` | 创意搜索，纯计算，入口 `plan` |
| `src/harness/` | 执行保障，入口 `submit`、`query`、`resume`、`revoke`，另有可控的模拟执行端 |
| `src/studio/` | 应用入口与轻量专业适配，指挥循环 |
| `tests/cases/` | 可直接运行的委托、矩阵和授权样例 |

## 当前进度

- 增量 I1（计划与派发），分支 `i1`：进行中。底座已建，下一步打通“两次机会”。

## 规矩

- 只在提交之后换人接手，同一时间只有一方写代码。构建方与审查方不能是同一方。停下前先提交、推送并更新“当前进度”。
- 仓库公开。密钥、个人邮箱、本机路径、客户素材、运行数据和评测答案不入库。运行数据目录必须在仓库外。
- 不调用真实模型、不出图、不产生费用，除非用户另行授权。

## 沙箱写法

1. `git push`、`git pull`、`git fetch` 每条单独执行，不加 `cd`、`git -C`、重定向，也不与其他命令拼接。
2. 检查命令按上文原样执行。GitHub Actions 先装好 Python 3.12。
3. 按文件名暂存，不用 `git add -A`。目录里的 `.bashrc`、`.mcp.json`、`.vscode` 等空文件是沙箱占位，不提交、不删除，也不写进 `.gitignore`。
4. 不改 `.git/config`。确需修改时说明原因，单独在沙箱外执行那一条。
5. `peer-review review` 单独执行，不加 `cd`、重定向，也不拼接。
