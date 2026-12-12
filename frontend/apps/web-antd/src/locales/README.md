# locale

每个app使用的国际化可能不同，这里用于扩展国际化的功能，例如扩展 dayjs、antd组件库的多语言切换，以及app本身的国际化文件。

应用文案按 `base`、`public`、`admin`、`tenant`、`user` 分组懒加载。登录页只加载当前端的 `*-auth` 文案组，认证成功后加载当前端完整文案。公开的用户认证路由使用 `user-auth` 文案组，企业代登页只加载 `tenant/auth.json` 和 `tenant/impersonate.json`。路由守卫完成域名归属判断后设置当前文案组，租户根域名的用户首页按 `user` 组加载。语言切换会重新加载基础文案、当前文案组及该语言已加载的其他文案组。
