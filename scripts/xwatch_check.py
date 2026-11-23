#!/usr/bin/env python3
"""xwatch_check.py — x-watch 无状态检查器

用法:
  xwatch_check.py <handle> --baseline          # 只返回当前最大推文 id（基线登记）
  xwatch_check.py <handle> --after-id <id>     # 返回 id 大于 <id> 的新推文
  xwatch_check.py <handle> --after-id 0        # 返回全部已取推文（供缓存）
  xwatch_check.py <handle> --after-id 0 --include-replies  # 合并 search 通道补抓回复（v3.2）

输出: 单行 JSON
  {ok:true, handle, fetched_at, mode:"baseline"|"diff", max_id, new:[{id,text,created_at,url,is_retweet}], count_new}
失败: {ok:false, error:"..."} 且退出码 1

设计约束: 无本地状态；状态由 cron trigger.state 持有（成功才持久化，失败自动重放）。
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time

OPENCLI = "/opt/homebrew/bin/opencli"

# v3.4（2026-11-01 降级事故修复）：brew node 被 simdjson 5.1.0 升级打断（缺 libsimdjson.34.dylib），
# 且 node formula 被 pin 无法 brew upgrade → opencli 全挂、缓存 09:04 起断更。
# opencli 的 shebang 是 #!/usr/bin/env node（按 PATH 解析），这里把 OpenClaw 网关自带 node
# （v26.12.1，与 opencli 2.0.2 已验证兼容；网关在跑则该目录必在）前置到 PATH，fetch 不再依赖 Homebrew node 健康度。
_RUNTIME_NODE_BIN = "/Volumes/工作盘/.Codex/runtime/openclaw-node/node-v26.12.1-darwin-arm64/bin"
if os.path.isdir(_RUNTIME_NODE_BIN):
    os.environ["PATH"] = _RUNTIME_NODE_BIN + os.pathsep + os.environ.get("PATH", "")
TEXT_CAP = 800  # 单条推文文本截断上限，控 token


def parse_output(raw: str) -> list:
    """解析 opencli twitter tweets 的 YAML 风格输出 → [{...}]"""
    try:
        import yaml  # type: ignore

        data = yaml.safe_load(raw)
        if isinstance(data, list):
            return [t for t in data if isinstance(t, dict)]
        raise ValueError("yaml not list")
    except Exception:
        return _parse_fallback(raw)


def _unquote(val: str) -> str:
    """yaml 标量去引号：fallback 解析不经过 yaml，'@xxx' 这类被引号包裹的值会保留原引号，
    导致 is_reply（text 以 @ 开头）判定失效、推文文本带引号噪声（2026-09-22 实测发现）。"""
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
        inner = val[1:-1]
        if val[0] == "'":
            inner = inner.replace("''", "'")
        return inner
    return val


def _parse_fallback(raw: str) -> list:
    """无 PyYAML 时的行扫描解析：支持块标量（>- / |-）、单行文本、空行"""
    tweets: list = []
    cur: dict | None = None

    def close(t):
        if t and t.get("id"):
            t.setdefault("text", "")
            t.setdefault("created_at", "")
            t.setdefault("url", "")
            t.setdefault("is_retweet", False)
            tweets.append(t)

    lines = raw.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        m = re.match(r"^- id:\s*'?(\d+)'?", line)
        if m:
            close(cur)
            cur = {"id": m.group(1)}
            i += 1
            continue
        if cur is not None:
            fm = re.match(r"^  (\w+):[ \t]*(.*)$", line)
            if fm:
                key, val = fm.group(1), fm.group(2).strip()
                if key == "text":
                    if val in ("", ">", ">-", "|", "|-", ">+", "|+"):
                        i += 1
                        body: list = []
                        while i < len(lines):
                            l2 = lines[i]
                            if l2.strip() == "":
                                body.append("")
                                i += 1
                                continue
                            if re.match(r"^ {2}\S", l2) or not l2.startswith((" ", "\t")):
                                break
                            body.append(l2.strip())
                            i += 1
                        cur["text"] = "\n".join(body).strip()[:TEXT_CAP]
                        continue
                    cur["text"] = _unquote(val)[:TEXT_CAP]
                elif key == "author":
                    cur["author"] = _unquote(val)
                elif key == "created_at":
                    cur["created_at"] = _unquote(val)
                elif key == "url":
                    cur["url"] = _unquote(val)
                elif key == "is_retweet":
                    cur["is_retweet"] = val.lower() == "true"
        i += 1
    close(cur)
    return tweets


MINIMIZE_X_APPLESCRIPT = '''tell application "Google Chrome"
	repeat with w in windows
		try
			if URL of active tab of w starts with "https://x.com" then
				set minimized of w to true
				exit repeat
			end if
		end try
	end repeat
end tell'''


def _minimize_x_window() -> None:
    """v3.1（2026-09-14）：抓完自动最小化 x.com 窗口（用户反馈常驻窗口弹出很烦）。
    只动活动标签是 x.com 的 Chrome 窗口，不碰用户其他窗口；失败静默不影响抓取。"""
    try:
        subprocess.run(["osascript", "-e", MINIMIZE_X_APPLESCRIPT],
                       capture_output=True, timeout=10)
    except Exception:
        pass


def as_int(v):
    try:
        return int(str(v))
    except Exception:
        return 0


def merge_replies(handle: str, tweets: list, limit: int) -> list:
    """v3.2（2026-09-22）：--include-replies 时用 search 通道补抓回复，合并去重。

    根因（2026-09-21 漏报）：主页「帖子」tab（twitter tweets）不含回复，而 Tibo 的重置
    信号常出现在回复里（如 '@My_Ai_Bi 3am on a tuesday' 未被抓到）。search 会附带会话
    上下文父推（他人作者），必须按 author 过滤；回复通道失败时静默降级，主时间线照常。
    """
    try:
        r = subprocess.run(
            [OPENCLI, "twitter", "search", f"from:{handle} -filter:retweets",
             "-f", "yaml", "--limit", str(limit),
             "--window", "background", "--site-session", "persistent"],
            capture_output=True,
            text=True,
            timeout=100,
        )
        raw = (r.stdout or "").strip()
        if raw:
            want = handle.lstrip("@").lower()
            seen = {as_int(t.get("id")) for t in tweets}
            for t in parse_output(raw):
                author = str(t.get("author") or "").lstrip("@").lower()
                if author and author != want:
                    continue
                tid = as_int(t.get("id"))
                if not tid or tid in seen:
                    continue
                seen.add(tid)
                tweets.append(t)
            tweets.sort(key=lambda x: as_int(x.get("id")))
        _minimize_x_window()
    except Exception:
        pass  # 回复通道降级，不影响主时间线结果
    return tweets


def fetch(handle: str, limit: int) -> list:
    # 静默抓取：后台窗口 + persistent 站点会话。
    # v3.0（2026-09-01）：原 --keep-tab false + 默认 ephemeral 会每次新建上下文=每 30min 弹新空白窗（源码 resolveAdapterBrowserSession: ephemeral → site:twitter:<uuid>）。
    # 改用 --site-session persistent 后复用同一命名上下文（site:twitter），只固定一个窗口、tab 就地刷新，不再弹新窗（persistent 强制 keep-tab，桌面上会常驻一个 x.com 窗口，最小化即可）。
    r = subprocess.run(
        [OPENCLI, "twitter", "tweets", handle, "--limit", str(limit),
         "-f", "yaml", "--window", "background", "--site-session", "persistent"],
        capture_output=True,
        text=True,
        timeout=100,
    )
    raw = (r.stdout or "").strip()
    if not raw:
        raise RuntimeError(f"opencli empty output: {(r.stderr or '')[:200]}")
    _minimize_x_window()
    return parse_output(raw)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("handle")
    ap.add_argument("--baseline", action="store_true")
    ap.add_argument("--after-id", dest="after_id", default=None)
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--include-replies", dest="include_replies", action="store_true",
                    help="合并 search 通道补抓回复（v3.2：主页帖子 tab 不含回复）")
    args = ap.parse_args()

    try:
        tweets = fetch(args.handle, args.limit)
        if args.include_replies:
            tweets = merge_replies(args.handle, tweets, args.limit)
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": str(e)[:300]}, ensure_ascii=False))
        return 1

    max_id = max((as_int(t.get("id")) for t in tweets), default=0)
    out = {
        "ok": True,
        "handle": args.handle,
        "fetched_at": int(time.time() * 1000),
        "max_id": str(max_id) if max_id else None,
    }

    if args.baseline:
        out.update({"mode": "baseline", "new": [], "count_new": 0})
    else:
        after = as_int(args.after_id) if args.after_id else 0
        new = [
            {
                "id": str(t.get("id")),
                "text": str(t.get("text") or "")[:TEXT_CAP],
                "created_at": str(t.get("created_at") or ""),
                "url": str(t.get("url") or ""),
                "is_retweet": bool(t.get("is_retweet")),
                "is_reply": str(t.get("text") or "").lstrip().startswith("@"),
            }
            for t in tweets
            if as_int(t.get("id")) > after
        ]
        new.sort(key=lambda x: as_int(x["id"]))
        out.update({"mode": "diff", "new": new, "count_new": len(new)})

    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
