# 写入大文件

按内容大小、输出预算和可验证性选择写法。行数仅供估算。

- 已有完整文件或输入流，直接用 `fe paste FILE --stdin`。
- 已发送至 OpenCode 的正文，先用 `fe save-pasted --list`，按消息 ID 加 `--raw` 保存。
- 重复结构可用 `fe generate --stdin -o FILE`。只执行自己编写并审阅过的生成器。
- 手写内容超过一次输出预算时，分段写到唯一临时文件，校验后再写目标。

```bash
stage=$(mktemp)
cat > "$stage" <<'PART_ONE'
第一段
PART_ONE
cat >> "$stage" <<'PART_TWO'
第二段
PART_TWO
wc -lc "$stage"
# 检查首尾、内容和格式后再执行
fe paste output.txt --stdin < "$stage"
```

使用引号包围 heredoc 标记，确保结束标记不与正文行相同。
分段中断时先核对临时文件，保留原目标。写入后运行相应解析器、编译检查或测试。
