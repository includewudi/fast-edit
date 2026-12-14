# OpenCode 历史记录

## 找回已提交的用户正文

```bash
fe save-pasted --list --min-lines 1
fe save-pasted saved.txt --msg-id MSG_ID --raw --min-lines 1
```

列表按时间倒序，时间为 Unix 毫秒。每个会话检查最近 50 条用户记录，展示最多 20 条候选。
列表按原文计行，默认保存时按识别后的内容计行。较短代码块可降低门槛。
同一会话选第 N 条符合条件的内容用 `--session SESSION_ID --nth N`，从 1 开始。
OpenCode v2 将用户正文放在消息里，返回的 part_id 可以为空。
系统剪贴板与会话历史相互独立。OpenCode 没有单独记录粘贴边界时，无法精确区分手打说明与粘贴片段。

## 找回工具写入

```bash
fe recover ./src/example.py --session SESSION_ID --list
fe recover ./src/example.py --session SESSION_ID --nth 1 -o recovered.py
```

优先传完整路径或带目录的相对路径。只传文件名可能匹配其他目录下的同名文件。
`recover --list` 可能包含内容预览，请勿公开输出。省略 `-o` 时完整内容会写到请求的文件。
工具部分仅解析已完成的调用。write 可恢复完整内容，edit 只返回修改信息。
shell 的 heredoc 属于文本推断，可能无法复现原命令产生的全部字节。不要自动执行历史命令。

## 存储与排错

- 数据目录为 `$XDG_DATA_HOME/opencode`，默认 `~/.local/share/opencode`。
- 只读打开 opencode.db，支持 session_message/session_part 和 message/part，兼容 storage/message 与 storage/part 目录。
- Rust 版内嵌读取脚本，读取 OpenCode 历史需要可用的 Python 3 和 sqlite3 标准库。
- 目录无法唯一匹配时指定会话或消息 ID。环境变量 OPENCODE_SESSION_ID 也会约束消息查询。
- 只复制未提交的文本使用 `fe paste FILE` 读取当前剪贴板。不要拿更早的会话内容代替。
