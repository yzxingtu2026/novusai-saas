# 离线镜像差异计划与发布复核

本规范用于发布前准备以及预拉完成、长连接断开后的恢复。规划器只核对调用方提供的离线清单与观测，输出待补传层计划；它不联网、不访问 Docker、不执行发布，也不代替正式发布器、发布锁、独立验收或回滚规则。没有明确发布授权时，只做离线检查。

## 输入与输出

使用 Python 3.11+ 标准库运行 `scripts/release_image_plan.py`。输入 JSON 包含：

- `targets`：目标数组。每项含唯一 `role`、完整镜像 `ref`（仓库路径加 `@sha256:` 和 64 位小写摘要；不接受标签）、`config`（SHA-256 摘要）以及有序 `layers` 数组。层项含 `digest` 和非负整数 `size`（字节）。
- `observations`：按 role 索引的对象，必须为每个目标提供明确观测。`status: "present"` 时还必须提供实测 `ref`、`config` 和同序 `layers`，且与目标完全一致；`status: "missing"` 表示该目标需要补齐。未知、超时、异常、缺失、额外角色或不完整观测都会整体失败。
- 可选 `verified_blobs`：已独立核验可复用的压缩层，格式同层项。相同摘要的大小冲突会整体失败。

至少列出一个目标。角色名限 1 至 128 个 ASCII 字母、数字、点、横线或下划线，以字母或数字开头。镜像引用使用小写主机名、可选端口和仓库路径。同一完整引用在不同角色下的配置、层和观测状态必须一致。输入不能有重复的 JSON 键。

所有输入必须来自调用方已独立核实的发布清单和本次主机盘点。镜像标签和本地缓存不能证明主机上存在镜像或层。输出包含 `ready_roles`、`missing_roles`、按摘要全局去重并扣除已核验层的 `transfer_layers`，以及仅表示待传压缩层总字节数的 `transfer_bytes`。该字节数不包含 manifest 和 config，也不能据此跳过它们。

合成示例（可直接运行）：

```sh
tmp="$(mktemp)"
python3 - <<'PY' > "$tmp"
import json

d = lambda c: "sha256:" + c * 64
roles = ["api", "worker", "scheduler", "web"]
targets = [{"role": role, "ref": f"registry.example/{role}@{d('a')}",
            "config": d('b'), "layers": [{"digest": d('c'), "size": 128}]}
           for role in roles]
observations = {target["role"]: {"status": "present", "ref": target["ref"],
                                 "config": target["config"], "layers": target["layers"]}
                for target in targets}
print(json.dumps({"targets": targets, "observations": observations}))
PY
python3 scripts/release_image_plan.py --input "$tmp"
rm -f "$tmp"
```

四个角色均经核验已到位时输出 `missing_roles: []`、`transfer_layers: []` 和 `transfer_bytes: 0`。错误输入只输出通用错误到 stderr、返回非零状态，不输出部分计划、命令、凭证、输入或原始异常。

## 发布与断线恢复顺序

1. **回执丢失**：先查原发布任务的状态和持久化回执，确认它是否已完成；然后再对目标主机做一次新的、独立核验。不能因客户端超时直接重放。
2. **锁外准备**：锁外准备不可变发布清单、镜像摘要、manifest/config/layer 清单和离线计划。清单必须绑定目标环境与发布版本。
3. **锁内复核**：取得既有发布锁后，重新检查目标身份、当前版本、镜像摘要和计划前提；任何变化都停止并重新准备。离线计划不能代替这次复核，也不更改正式发布器。
4. **不可重放步骤**：迁移和流量/版本切换必须用可核验的任务状态与回执证明是否执行。状态不明时先检查原任务和主机状态，不能重复执行迁移或切换。
5. **验收与回滚**：独立验收通过后才报告发布成功。回滚先核验回滚目标、数据兼容性和当前锁/版本；不确定时停止，不覆盖或删除现有状态。
6. **清理复核**：只清理已确认不再被当前版本、回滚目标或其他部署引用的对象。清理前重新盘点并核对引用；不确定时保留。

任何异常、超时、权限失败、身份冲突或观测不完整都应停止该计划。记录不含凭证的错误、当前阶段和核验结果，并由有权限人员处理。此工具不得生成发布命令，也不得被视为发布授权。
