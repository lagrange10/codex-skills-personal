# Unity / P4 Client 搜索规则

- 如果 `rg --version` 可用，所有文本/文件搜索必须使用 `rg` 或 `rg --files`；不得先做无范围的 Client 根目录搜索再缩小范围。
- Unity/P4 Client 中的文本搜索默认使用以下基线参数，并将 `<scope>` 替换为最小可判断目录（优先 `Assets/<feature>`、`Packages/<package>` 或明确文件；仅在确有必要时使用 `.`）：
  ```powershell
  rg -n --glob '!Library/**' --glob '!Temp/**' --glob '!Logs/**' --glob '!obj/**' --glob '!Build/**' --glob '!Builds/**' --glob '!HybridCLRData/**' --glob '!il2cpp_build/**' --glob '!.vs/**' --glob '!.idea/**' --glob '!*.meta' '<pattern>' <scope>
  ```
- 按文件名定位时使用 `rg --files` 配合相同的 `--glob` 排除项；先以 `rg --files -g '<name-or-extension>' <scope>` 限定候选文件，再读取或搜索内容。
- 默认加上与任务匹配的 `-g` 文件类型过滤（如 C# 用 `-g '*.cs'`、Prefab 用 `-g '*.prefab'`、配置用 `-g '*.json' -g '*.csv'`），不把二进制或不相关文件纳入搜索。
- 正常搜索直接使用上述受限 `rg` 命令，不得预先触发搜索诊断 skill。只有受限搜索卡住、超时或异常缓慢时，才使用诊断工具定位原因；诊断后将结论转化为更小的 `<scope>` 或额外 `--glob`，不得重试无界搜索。
- 禁止使用 `Get-ChildItem -Recurse | Select-String` 做 Client 全目录搜索。
- 若必须使用 PowerShell 搜索，仅允许限定在小目录（例如 `Assets/Scripts/<module>`）。
- 查询 P4 workspace 配置时不得扫描 Client 根目录；应根据目标文件绝对路径和 P4 自身的 workspace/client 信息完成映射。
