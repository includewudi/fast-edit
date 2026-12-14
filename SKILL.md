---
name: fast-edit
description: 大文件和多处编辑、行号及版本校验、粘贴剪贴板或 stdin、提取 OpenCode 已提交的粘贴记录、恢复历史写入、备份和回滚。支持 OpenCode v2 SQLite 及旧存储。
---

# Fast Edit

优先使用本机 Rust `fe`。用 `fe save-pasted --help` 检查是否包含 `--list` 和 `--raw`。
若缺少新版程序，改用本技能目录的 `python3 fast_edit.py` 加相同参数。
不要在写入失败后自动切换实现重试。先检查错误、目标文件和备份。

## 保存粘贴内容

- 当前系统剪贴板用 `fe paste FILE`，已有输入流用 `fe paste FILE --stdin`。
- 已发送到 OpenCode 的内容用 `save-pasted`。先确认消息来源，再保存。
- 未发送、已清空的剪贴板内容无法从会话历史提取。避免把历史中其他消息当作这次输入。

```bash
fe save-pasted --list --min-lines 1
fe save-pasted output.txt --msg-id MSG_ID --min-lines 1 --raw
fe save-pasted snippet.py --session SESSION_ID --nth 2 --extract
```

列表仅显示消息和会话 ID、时间、原始行数。默认门槛 20 行，最多显示 20 条。
`--raw` 保留完整已提交正文，含围栏和换行。默认启用内容识别，可能只选最大的代码块。
指定 `--extract` 提取代码，不能同时使用 `--raw`。短片段请按需降低行数门槛。

优先传 `--session`，也可用 `OPENCODE_SESSION_ID`。未指定时按当前工作目录匹配。
存在多个会话时用 `--list` 再按 `--msg-id` 选定，不猜测用户要哪条记录。
历史读取使用 Python 3 标准库 sqlite3，兼容旧 JSON 存储。见 [恢复指南](skills/recover.md)。

## 编辑已有文件

1. 先 `fe show FILE START END`，检查首尾和相邻行，记下返回的全文件 `sha256`。
2. 把预览时的摘要传给写入命令。摘要冲突时重新预览、判断范围，不直接换成新摘要重试。
3. 核对返回的 warnings 和 diff，按变更运行项目测试。需要时用 `fe verify-syntax FILE`。

```bash
fe show src/main.rs 9 14
fe replace src/main.rs 10 12 'new content\n' --expect-sha256 SHA256
fe verify src/main.rs
```

行号从 1 开始，首尾均包含。插入用 `insert FILE LINE CONTENT`，LINE 为 0 表示文件开头。
删除用 `delete FILE START END`。两者也支持 `--expect-sha256`，省略时无法识别预览后发生的变化。

### 多处编辑或特殊字符

使用带引号的 heredoc 发送 JSON，避免 shell 展开。每个文件使用其预览摘要。
所有编辑按原始行号定位；用 `action` 字段，范围不能重叠。

```bash
fe batch --stdin <<'JSON'
{"files":[{"file":"example.py","expect_sha256":"SHA256","edits":[
  {"action":"replace-lines","start":3,"end":4,"content":"value = 1\n"},
  {"action":"insert-after","line":8,"content":"# note\n"},
  {"action":"delete-lines","start":12,"end":13}
]}]}
JSON
```

`batch` 先预检全部文件，写入失败时尝试回退已改文件。进程被终止或并发改写时可能需要手工恢复。
`write` 是独立的多文件写入命令，不提供上述批量编辑回退保证。
收到 DUPLICATE_LINE 或 BRACKET_BALANCE 时检查边界和括号，确认实际结果后再修改。

## 验证与恢复

- 查看最近一次备份的差异用 `fe verify FILE`，查备份用 `fe backups FILE`。
- 确认要撤销时用 `fe restore FILE`。多人协作先检查是否有其他人的新修改。
- 从 OpenCode 查历史工具写入用 `fe recover FILE --session SESSION_ID --list`。
- 恢复到单独文件用 `fe recover FILE --session SESSION_ID --nth 1 -o OTHER_FILE`。

## 按需阅读

- [大文件生成](skills/large-file.md) 与 [Shell 转义](skills/shell-safety.md)
- [Python 符号编辑](skills/outline-apply.md) 与 [命令参考](skills/api.md)
- [开发与验证](skills/development.md)
