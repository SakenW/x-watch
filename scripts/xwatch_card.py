#!/usr/bin/env python3
"""x-watch 飞书卡片告警：组 presentation JSON，经 openclaw message send 发飞书交互卡片。

用法（判定器 LLM 调用）：
  python3 xwatch_card.py --title "🚨 标题一句话" \
    --line "事件：..." --line "生效：北京时间周一上午9点" --line "原文：https://..." \
    --context "@thsottiaux · x-watch 监控" --url "https://x.com/..."

- 每个要点一个 --line（可重复）；「标签：内容」渲染成对：标签行加粗独行、内容行整行不设限（GFM 表格在手机端会截断长内容，弃用）；无标签行回退普通文本
- 时间一律由调用方换算成北京时间再传入；context 尾部自动补当前北京时间
- @ 推送由本脚本发独立文本消息（默认开，--no-ping 关）：卡片文本块会被渲染器转义 < >，at 标记进不了卡片，只能走外层 ping 文本（无引号 <at id=...></at> 语法）
- 卡片只吃纯 markdown（粗体/链接/列表/emoji），<font>、<text_tag> 等 HTML 式语法被渲染器转义不可用（官方规范支持但 OpenClaw 契约不透传）
- 成功输出含 Sent 且退出码 0（ping 失败不阻断卡片）
"""
import argparse
import json
import re
import subprocess
import sys
from datetime import datetime

OPENCLAW = "/opt/homebrew/bin/openclaw"
DEFAULT_TARGET = "oc_8f8a4ddc2ec1cc9da86207d4f4f67d53"
DEFAULT_MENTION = "ou_395367be47fd272e856f7903f1fc6ac0"


LABEL_RE = re.compile(r"^([^\s*：:｜|]{1,8})\s*[：:]\s*(.*)$")


def split_fields(lines):
    """把「标签：内容」行拆成（标签，内容）对；不适配的行回普通文本。"""
    fields, plain = [], []
    for ln in lines:
        s = ln.strip()
        m = LABEL_RE.match(s)
        if m and m.group(2).strip():
            fields.append((m.group(1), m.group(2).strip()))
        else:
            plain.append(s)
    return fields, plain


def main() -> int:
    p = argparse.ArgumentParser(description="x-watch feishu card alert")
    p.add_argument("--title", required=True, help="卡片标题（首行，含🚨/结论）")
    p.add_argument("--tone", default="danger",
                   choices=["neutral", "info", "success", "warning", "danger"])
    p.add_argument("--line", action="append", default=[], help="要点行，可重复")
    p.add_argument("--context", default="", help="底部小字说明")
    p.add_argument("--url", default="", help="原文链接（生成查看原文按钮）")
    p.add_argument("--button-label", default="查看原文")
    p.add_argument("--mention", default=DEFAULT_MENTION, help="飞书 ou_ ID，ping 文本内 @ 触发推送；传 none 关闭")
    p.add_argument("--no-ping", action="store_true", help="不发独立 @ 文本（默认发，触发推送）")
    p.add_argument("--target", default=DEFAULT_TARGET, help="飞书群 ID")
    a = p.parse_args()

    fields, plain = split_fields(a.line)
    text_blocks = []
    if fields:
        # 标签独行加粗、内容整行（表格在手机端截断长内容，已弃）
        pairs = "\n\n".join("**%s**\n%s" % (k, v) for k, v in fields)
        text_blocks.append({"type": "text", "text": pairs})
    if plain:
        text_blocks.append({"type": "text", "text": "\n\n".join(plain)})
    if not text_blocks:
        print("ERROR: no --line given", file=sys.stderr)
        return 2

    blocks = text_blocks
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M") + " 北京时间"
    context = (a.context + " · " + stamp) if a.context else stamp
    if context:
        blocks.append({"type": "divider"})
        blocks.append({"type": "context", "text": context})
    if a.url:
        blocks.append({"type": "buttons", "buttons": [
            {"label": a.button_label, "url": a.url, "style": "primary"}
        ]})

    presentation = {"title": a.title, "tone": a.tone, "blocks": blocks}

    # @ 推送走独立文本消息（无引号 at 语法；卡片文本块会被转义，at 进不了卡片）
    if not a.no_ping and a.mention != "none":
        ping = [
            OPENCLAW, "message", "send",
            "--channel", "feishu", "--target", a.target,
            "-m", "<at id=%s></at> %s" % (a.mention, a.title),
        ]
        pr = subprocess.run(ping, capture_output=True, text=True)
        pout = (pr.stdout or "") + (pr.stderr or "")
        if pr.returncode != 0 or "Sent" not in pout:
            print("PING_FAILED (continue with card)", file=sys.stderr)

    cmd = [
        OPENCLAW, "message", "send",
        "--channel", "feishu", "--target", a.target,
        "--presentation", json.dumps(presentation, ensure_ascii=False),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True)
    out = (r.stdout or "") + (r.stderr or "")
    sys.stdout.write(out)
    if r.returncode != 0 or "Sent" not in out:
        print("CARD_SEND_FAILED", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
