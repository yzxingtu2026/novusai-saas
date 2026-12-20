## 仓库信息

- **GitHub 仓库**：https://github.com/yzxingtu2026/novusai-saas.git
- **默认分支**：`main`（受保护，仅接受 PR 合入）
- **Issue/PR 规范/开发规范**：参见 .agents/rules/main.md


## 启动规范
- 检查远端新动态：`gh pr list`、`gh issue list --state open`，关注未读评论
- 同步本地代码：`git switch main && git pull`，确保工作在最新基线上
- **任务前置调查**：收到缺陷或需求时，先 `gh issue list --search "<关键词>"` 查重；已有 Issue 则查看进度，避免重复工作

## 发布与断线恢复

- 发布前以及长连接断开后的恢复操作，必须先阅读 [离线镜像差异计划与发布复核规范](docs/deployment/release-image-recovery.md)。
- 没有明确发布授权时，只能执行离线清单核对和计划生成，不得执行推送、切换、迁移或清理。
