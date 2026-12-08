# 后台读取器参考

## 兼容性

当前内置支持 Windows 微信 `3.9.12.51`、4096 字节页的微信加密库，要求模块版本与页认证都通过。Python 3.10+，依赖 psutil、pycryptodome；不自动联网或安装依赖。查询/读取内存权限受拒绝时停止，不提权、不绕过。

版本映射参考 PyPI `pywxdump==3.1.45` 的 WX_OFFS.json；wheel SHA-256：`3a91b9c6519b916fbe59f6ca3eb1051b99c964eab930380e65d27300be60c184`。只保存已验证映射，不依赖或执行旧工具包。旧项目已停止支持。

## 参数

全部命令可加 `--pid PID`、`--data-root WeChatFiles目录`、`--account-dir 具体账号目录`、`--state-dir 本机状态目录`。多进程需选择一个，不合并多个账号。

- `probe`：检查环境，不输出密钥、联系人或正文。
- `conversations --search 名称 --kind group|person|any`：查询元数据候选，不保证每个候选有本地消息。
- `members --chat 群名 --search 昵称`：查询群昵称、联系人昵称、备注和实际标识。
- `export --chat 名称或标识 --kind group|person|any [--sender 昵称 | --sender-id 标识或self] --start 时间 --end 时间 --out-prefix 路径前缀`：输出 JSON 与 TXT。
- `--keyword 关键词`：筛选解析后的正文和引用，不能证明未分析媒体没有关键词。
- `--limit N`：只导出最后 N 条，标记截断；默认全量匹配。
- `--timezone Asia/Shanghai`：默认北京时间；其他 IANA 时区需系统时区数据。

时间支持 today / now、YYYY-MM-DD、YYYY-MM-DD HH:MM:SS、带偏移 ISO。开始包含该时刻；日期形式结束包含整日（内部用次日零点排他上界），带时刻结束为排他上界。默认今天零点到现在。

输出前缀必须新建，不覆盖已有 JSON/TXT。终端标准输出为 JSON 摘要，进度写标准错误，不含密钥和正文。不要把私人导出放进技能目录或远程平台。

## 数据与验证

Contact/ChatRoom 和 RoomData 用于消歧；元数据同样应用已提交 WAL。私聊默认双方，self 为本人。群消息按 BytesExtra 实际作者筛选，不按 @昵称匹配；已退群成员可指定明确 sender-id，昵称可能无法从当前成员表恢复。

源库/WAL 读取前后检查大小和纳秒修改时间；校验 WAL 头与帧校验和，应用已提交事务，披露未提交尾部。非零页逐页验证 HMAC；保留预分配零页，副本 quick_check，使用 mode=ro、immutable=1 SQLite 连接。

扫描全部 Msg/Multi/MSG数字.db，按服务端 ID 去重；零 ID 按分库和本地 ID 区分。摘要保留扫描分库、请求区间内目标会话时间、匹配数、未知作者、解析失败与截断。每条消息保留来源。latest_conversation_message_in_requested_range 仅是请求区间内已保存会话消息的末条时间，不能证明服务器/手机全部同步。wal_present=false 时 wal_checksum_verified=null 表示无日志、不适用；有日志且校验通过才为 true。

Type=49 的 CompressContent 用受限 LZ4 原始块解压并解析 XML title、引用。引用媒体只写占位符，不输出视频 AES 密钥等内部字段。媒体不自动下载、播放或转写。

## 错误恢复

- AMBIGUOUS_CHAT / AMBIGUOUS_SENDER：展示候选，不能任取第一个。
- WECHAT_NOT_RUNNING / NOT_LOGGED_IN：请用户登录后重试，不代登录。
- DEPENDENCY_MISSING：优先检查已有 Python，仅补必要依赖。
- SOURCE_BUSY：有限重试仍繁忙时稍后重试，不杀进程或关闭微信。
- PAGE_AUTH_FAILED / WAL_CHECKSUM_FAILED / DATABASE_CHECK_FAILED：停止该批分析，不跳过校验。
- ACCESS_DENIED / 安全软件拒绝：说明原因，不关闭保护或换绕过方法。
- UNSUPPORTED_VERSION：不套用旧偏移。微信 4.x 可评估 [WeFlow CLI](https://github.com/334456777/WeFlow/blob/main/README.zh-CN.md)，先读实际帮助与文档并验证；首次密钥流程可能需用户退出/重登，不擅自中断微信。
