@~/.codex/AGENTS.md

# Skill 链接解析

本机部分 Skill 使用目录 Junction 指向原始 Skill。读取这些 Skill 后，先解析 Junction 指向的真实目录；Skill 内的相对文件和相邻 Skill 引用均相对于真实目录解析。Skill 使用其他 Agent 专属工具时，先检查当前 Claude Code 是否提供等价能力；不可用时说明限制，不伪造执行结果。
