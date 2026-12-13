# 前端语言资源作用域

认证后的企业路由加载 `base` 和 `tenant` 语言资源。`base` 包含根级 JSON 和 `shared/` 下的共享资源；`admin/` 下的资源只在平台管理端加载。企业端共享组件引用翻译键时，应核对键所在文件属于企业路由实际加载的作用域。

FilePicker 上传规则不可用时的重试按钮使用 `shared.common.retry`；组织页面节点类型缺省值使用 `shared.common.unknown`；全局 AI 聊天滚动按钮的无障碍名称使用 `common.globalAiChat.scrollToBottom`。这三个键均由简体中文和英文的 `base` 资源提供，企业端无需加载 `admin` 字典。

平台附件、插件、技能市场、任务与代码生成页面使用 `admin` 字典；企业成员表单与状态使用 `base` 中的 `shared.memberPanel` 字典。页面静态翻译键回归测试以实际路由作用域加载中英文语言包，逐端验证键能解析，并保持按需加载。新增页面文案时应优先复用当前作用域已有的语义键；跨端共享文案放在 `base` 的根级或 `shared/` 文件中。

平台 AI 智能体详情的知识库分块策略使用 `admin.ai.agent.detail.kbChunkStrategyOptions.*`，避免平台端依赖企业端的 `tenant.knowledgeBase.*`。企业 AI 监控通话日志与会话列表的操作列使用 `shared.common.operation`；跨平台、企业共用的 CRUD 启用与禁用操作使用根级 `common.enable` 和 `common.disable`。

用户端 `/auth/` 下的注册、登录、找回密码与协议页，无论是否已有令牌，都加载 `base` 和 `user-auth` 资源。页面刷新和中英文切换仍沿用该作用域，`user.auth.*` 文案从 `user/auth.json` 解析，不加载平台、企业和用户业务页的完整字典。新增认证页文案时，应补齐中英文 `user/auth.json`，并运行认证路由语言包回归。
