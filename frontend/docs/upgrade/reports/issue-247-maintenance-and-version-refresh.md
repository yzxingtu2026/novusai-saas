# Issue #247：维护提示与版本刷新契约

## 复用方式

- `apps/web-antd/src/store/shared/public-config.ts` 统一记录平台域名和企业域名公开配置的检测结果，`router/guard.ts` 在 admin、tenant、user 三个入口共用同一套分流逻辑。
- API 或网络短暂不可用时进入共享维护页，页面每 30 秒重试一次，也可以由用户点击刷新；恢复后重新执行原始入口跳转。
- `packages/effects/layouts/src/widgets/check-updates/check-updates.vue` 由三端共享布局挂载。它以当前站点入口的 `HEAD` 响应标识检查版本，只弹窗提醒，用户确认前不会刷新页面。
- 项目覆盖配置在 `apps/web-antd/src/preferences.ts` 开启更新检查；ERP、Design 接入同一布局时沿用 `enableCheckUpdates` 和 `checkUpdatesInterval` 契约即可。

## 未覆盖入口

- 独立部署、没有使用 `@vben/layouts` 共享布局的前端入口不会自动获得版本提示，需要自行挂载 `CheckUpdates`。
- 服务端完全不可达时无法读取品牌配置，维护页使用内置站点名和 5–10 分钟提示；域名返回 404/业务码 4040 时仍展示域名诊断页。
- 本次未启动本地数据库，也未打开浏览器执行 Issue 要求的真实构建浏览器验收。

## 兼容风险

- 版本探测依赖部署入口对 `HEAD` 请求返回 `ETag` 或 `Last-Modified`。若反向代理移除这两个响应头，提示将保持静默，需要在部署层保留响应标识。
- 更新弹窗由用户主动确认刷新，编辑中的页面状态由业务页面自行保存；自动保存尚未由此契约提供。
