# 两阶段回收站

平台和企业模块的软删除记录先进入各自模块回收站（`recycle_stage=module`）。默认保留 30 天；到期任务推进到管理端总回收站（`recycle_stage=global`），再保留 30 天后永久删除。企业端只查询本企业的模块阶段记录。管理端总回收站按模块汇总所有来源的第二阶段记录，恢复和删除仍通过原模块服务执行。

平台组织节点与企业组织节点均已纳入目录和定时任务；企业组织节点只由企业范围的清理任务处理。管理端总回收站中的企业组织节点由记录的 `tenant_id` 选定企业树服务，服务写操作继续受企业范围约束。手动恢复或永久删除须经管理端总回收站的 RBAC 权限；企业端模块回收站的操作沿用组织模块权限。

清理任务按阶段时间和 ID 逐批前进。模块阶段使用 `deleted_at`，总回收站使用 `promoted_to_global_at`。任务在 `FOR UPDATE SKIP LOCKED` 查询中核对删除状态、归属、阶段和对应的截止时间，被其他事务锁定的记录留到下次处理。单条失败时回滚该条事务，继续处理其余记录，并在 `promotion_failures` 或 `deletion_failures` 中按模块记录失败数。

技能包的数据库永久删除提交后才清理磁盘目录。整笔事务或相关保存点回滚时保留文件。

## 升级与部署

组织节点表在 `20260325_org_authority_rebuild` 迁移中已有 `recycle_stage` 和 `promoted_to_global_at` 字段；旧组织角色迁入组织节点时保留这些字段。此次目录接入无新数据库迁移，也不重写已有删除记录：已处于 `global` 阶段的组织记录升级后直接出现在总回收站并可恢复；仍在 `module` 阶段的记录按原删除时间等待任务推进。没有阶段或缺少对应时间的历史异常行不会被自动清理，须由部署者核对来源后处理。

升级按现有部署方式执行 `novusai db upgrade head`，并确认计划任务 `task.cleanup_recycle_bin.09fba947`、Celery worker 与定时调度器在运行。默认保留期来自 `RECYCLE_BIN_MODULE_RETENTION_DAYS` 和 `RECYCLE_BIN_GLOBAL_RETENTION_DAYS`，均为 30 天。
