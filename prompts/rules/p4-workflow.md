# P4 操作规范

## 工具路由与 Workspace 校验

- 项目使用 P4，所有 P4 操作（包括 diff、checkout、changelist 等）默认且优先使用 P4 MCP；仅当对应 MCP 操作失败或不可用时，才使用等价本地 `p4` 命令，不要求用户手动切换工作区。
- 一个本地 workspace 目录只允许对应一个 P4 workspace/client。执行任何 P4 MCP 或本地 `p4` 命令前，必须先根据目标文件绝对路径校验 P4 workspace/client，确认其 `Root` 包含目标路径；不得复用当前目录、默认 CL 或 MCP 当前绑定来推断。
- 如果 P4 MCP 绑定的 workspace/client 与目标路径不匹配，禁止使用该 MCP 执行操作，直接回退到本地 `p4` 命令。
- 回退到本地 `p4` 命令时，Agent 必须以当前 `cwd` 为基准枚举所有候选 client，根据目标文件绝对路径自动匹配所属 P4 workspace/client，并在单次命令中显式指定 `P4PORT`、`P4USER`、`P4CLIENT`。
- 查询 P4 workspace 配置时不得扫描 Client 根目录；应根据目标文件绝对路径和 P4 自身的 workspace/client 信息完成映射。

## CL 管理与回退

- 新建的 CL 必须与当前工作区对应的 P4 workspace/client 一致（若 `p4` 命令受阻需先检查原因）；操作不得影响用户默认 CL。
- 文档中写了 CL 时，须把未注册（未加入 CL）的相关文件全部移入该 CL；对于 Prefab，须一并把引用的新图集加入该 CL（避免漏加依赖资源，且不得擅自 `p4 submit`）；已注册到其他 CL 的文件不得移动。
- 禁止执行 `reconcile`、`reset`，默认禁止 `revert`（`revert if unchanged` 除外）。
- 需要撤销已提交的 CL 时，使用 `p4 undo` 回退整个 CL（用户明确指定部分文件时按指定范围回退）；是否 `p4 submit` 单独按审批流程确认。
- 处理完成后，自动删除无打开文件且无 shelved 文件的空 CL（此项为删除审批红线的明确例外，无需另行批准）。

## 高风险操作审批

- 执行任何删除操作（包括文件、目录、P4 文件或资源删除，上述空 CL 自动清理除外）、`p4 revert`（不含 `revert if unchanged`）以及 `p4 submit` 前，必须先向用户说明精确目标和影响，并获得明确批准。未获批准时不得执行，也不得以等价命令、脚本或其他方式绕过此审核。
