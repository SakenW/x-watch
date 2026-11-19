---
name: x-watch
description: |
  X/Twitter 账号监控技能——零 token 静默预筛 + 命中才唤醒 LLM 判定。
  当用户要求「盯某个推特账号」「监控某人的 X 动态」「有 X 发推第一时间通知我」类需求时使用。
  数据走本机 Chrome 登录态（opencli），免费无 API key；静默期不消耗任何 token。
---

# x-watch | X 账号监控

监控任意 X 账号的新推文，出现目标信号时以最高级别（🚨+@提及）直投指定 Discord 频道。

## 架构（为什么省 token）

```
fetcher cron（command payload，零 token，每30分钟）
  └─ xwatch_check.py <handle> --after-id 0 → cache/<handle>.json（原子写）
judge cron（agentTurn + trigger script，每5分钟评估）
  └─ trigger 读缓存文件 diff trigger.state.last_seen_id
       ├─ 无新推 / 首轮基线 → fire:false（零 token，静默）
       ├─ 缓存连续 3 周期不新鲜 → fire 降级告警
       └─ 有新推 → fire，推文随消息注入 LLM 做语义判定
             ├─ 命中 → 🚨告警直投频道
             └─ 无关 → 精确 NO_REPLY（不投递）
```

- 静默期 **零 token**：fetch 是纯命令，trigger 是无 LLM 的 headless 脚本（30s 预算内只 cat 文件）
- 状态存于 **cron trigger.state**（16KB 上限）：fired payload 成功才持久化，失败自动重放——宁重不漏
- LLM 只在新推文到达时唤醒（低频账号 ≈ 1-3 次/天 × 2-4k tok）

## 依赖（缺一不可）

- 本机 Chrome 已登录 X + opencli daemon 在线（`opencli twitter tweets <handle> --limit 5` 能出数据）
- Gateway cron 调度开启

## 加一个监控（recipe）

1. **复制 trigger 模板**：`cp skills/x-watch/triggers/thsottiaux.trigger.js skills/x-watch/triggers/<handle>.trigger.js`，改文件内 CACHE 路径、STALE 口径、判定关键词与告警收件人 `<@DiscordID>`
2. **注册 fetcher**（零 token）：
   ```bash
   openclaw cron add --name "xwatch fetch <handle>" --cron "7,37 * * * *" --tz Asia/Shanghai \
     --command "/opt/homebrew/bin/python3 /Users/saken/.openclaw/workspace/main/skills/x-watch/scripts/xwatch_check.py <handle> --after-id 0 --limit 20 > /Users/saken/.openclaw/workspace/main/skills/x-watch/cache/<handle>.json.tmp && /bin/mv /Users/saken/.openclaw/workspace/main/skills/x-watch/cache/<handle>.json.tmp /Users/saken/.openclaw/workspace/main/skills/x-watch/cache/<handle>.json"
   ```
3. **注册 judge**（命中才花 token）：
   ```bash
   openclaw cron add --name "<handle> 监控判定" --cron "*/5 * * * *" --tz Asia/Shanghai \
     --session isolated --agent main --light-context --timeout-seconds 600 --tools "read,exec" \
     --trigger-script /Users/saken/.openclaw/workspace/main/skills/x-watch/triggers/<handle>.trigger.js \
     --announce --channel discord --to channel:<频道ID> \
     --message "你是 x-watch 监控判定器，按附加消息中的新推文与指令执行。"
   ```
4. **预热缓存**（避免首轮误报）：
   ```bash
   /opt/homebrew/bin/python3 skills/x-watch/scripts/xwatch_check.py <handle> --after-id 0 --limit 20 > skills/x-watch/cache/<handle>.json
   ```
5. `openclaw cron list` 验证两条 job；每日首跑后看 `openclaw cron show <judge-id>` 确认 trigger 生效

## 撤销一个监控

`openclaw cron remove <fetcher-id>` + `openclaw cron remove <judge-id>`，删 trigger js 与 cache 文件。

## 当前在监控

| handle | 目的 | 判定词 | fetcher | judge |
|--------|------|--------|---------|-------|
| thsottiaux（Tibo，OpenAI Codex 负责人） | 重置意向（用户 2026-08-28 令，最高级别） | 重置/reset/推倒重来/重写/重建/rebuild/rewrite/from scratch/usage reset（营销式悬念也算） | `4,34 * * * *` | `*/5 * * * *` 双投（2026-08-31 v2.9.1 重建，timeout 600s）：Discord #小爪（`fd6ae5b9`，文本要点式）+ 飞书告警群（`a93661a6`，卡片推送：trigger 用 `thsottiaux.feishu.trigger.js`，水位线独立 `.seen.feishu` 防互踩；投群 `oc_8f8a4ddc2ec1cc9da86207d4f4f67d53`；命中→ xwatch_card.py 先 ping 后卡片→ NO_REPLY；输出一律中文+北京时间格式） |

## 设计红线（2026-08-28 v2.5 实战教训，全部有 trace 硬证据）

- **降级告警 6h 冷却（v2.6）**：故障持续时不再每 3 周期（15min）重复告警——fire 时 state 记 `last_degrade_ms`，冷却期内静默累计；防 Chrome/opencli 长时间故障时刷屏
- **飞书 at 标记用无引号 id= 语法（v2.8.1，废 user_id= 引号旧语法）**：`<at id=ou_xxx></at>` 无双引号，天然避开「模板串禁双引号」红线；旧 `user_id="..."` 带引号语法在卡片 markdown 里按字面渲染（fromCharCode 拼法一并废弃）
- **卡片文本块会被渲染器转义 < >（v2.8.1 铁律）**：飞书 presentation 渲染器对 text/context 块做 HTML 转义（escapeFeishuCardMarkdownText），`<at>` 等尖括号标记进卡片必变字面乱码——@ 推送一律走 xwatch_card.py 的独立 ping 文本，卡片本体只放纯文本/markdown 要点
- **水位线必须真实落盘（v2.7，8-31 飞书镜像 47 次评估零 fire 漏报事故）**：首轮/文件缺失时判定器自愈——登记基线并 `echo maxId > WM` 写盘。基线只进 trigger.state 不落盘 = 永久死锁（fire 依赖水位线文件，文件只能由 fire 写入）
- **水位线只认纯数字（v2.7）**：读入后必须 `/^[0-9]+$/.test()` 消毒——文件缺失时 exec 错误文本（如 `Command exited with code 1`）会伪装成非空水位线，且长度大于所有 19 位推文 ID → gtId 永假
- **告警时间一律换算北京时间（2026-08-31 用户定）**：判定提示词已内置——推文时间戳（+0000）及文内具体时间（PST/EST/UTC 等）呈现时一律换算成北京时间（GMT+8）
- **告警输出一律中文 + 北京时间格式（v2.9，2026-08-31 用户定）**：判定器推文命中后，卡片/告警正文里英文表述必须译成中文（hit 25M active users → 活跃用户达 2500 万），仅产品名/公司名等专有名词保留英文；所有时间戳一律「YYYY-MM-DD HH:MM 北京时间」，禁止 Mon Aug 31 02:29:25 +0000 原始格式；已写进两 trigger 判定提示词
- **opencli 健康度不绑 Homebrew node（v3.4，2026-11-01 降级事故）**：brew upgrade 把 simdjson 升到 5.1.0（lib34→lib36）后，被 pin 的 node 26.13.0_1 dyld 加载失败全挂（Chrome 无辜），缓存 09:04 起断更、11:43 判 stale、11:53 fire 降级告警。修复：xwatch_check.py 把网关自带 node（/Volumes/工作盘/_Codex/runtime/openclaw-node/node-v26.12.1-darwin-arm64/bin，网关在跑则必在）前置到 PATH——opencli shebang 是 #!/usr/bin/env node 走 PATH 解析，不动 Homebrew、不动用户 pin。断更窗口（09:04-11:58）重抓核验零新推零漏报（旧 max 推文系作者自删，已提前告警过）。长期解：用户手动 brew unpin node && brew upgrade node

- **judge timeout 用 600s（v2.9.1，原 240s 不够）**：判定流程多次模型调用，GLM 晚高峰（约 14-18 点）延迟尖峰可 >4 分钟（2026-08-31 17:30 重放判定两次重试均超时、任务标 failed 广播错误）；600s 留足余量，与 */5 调度重叠可接受
- **飞书命中走卡片推送（v2.8，2026-08-31 用户令「做卡片形式推送」）**：判定器命中时用 exec 跑 `scripts/xwatch_card.py`（组 presentation JSON 直发飞书交互卡片；--line 每要点一行、--url 生成查看原文按钮、默认 @ 群主触发推送）；脚本输出含 Sent → 回复精确 NO_REPLY（防 announce 重复投递）；脚本失败 → 文本要点式告警走 announce 兑底。改卡片刻式 = 删 job 重建照旧

- **fetch 必须「后台 + persistent 会话」（v3.0，2026-09-01）**：xwatch_check.py 调 opencli 必须带 `--window background --site-session persistent`。历史教训两阶段：2026-08-30 默认 foreground 弹前台 + 留 tab → 加 `--keep-tab false`；但 ephemeral（默认）每次新建上下文（源码 resolveAdapterBrowserSession: `site:twitter:<uuid>`）= 每 30min 仍弹新空白窗（2026-09-01 用户再投诉）。persistent 复用 `site:twitter` 命名上下文：只在首跑建一个窗口，之后就地刷新不再弹新窗；代价是桌面常驻一个 x.com 窗口（引导用户最小化一次即可）。persistent 强制 keep-tab=true，勿再传 --keep-tab false（矛盾且无效）；任何新脚本直接调 opencli 抓页面也照此办理

- **监控必须覆盖回复（v3.2，2026-09-22 漏报事故）**：`twitter tweets` 只抓主页「帖子」tab 不含回复，而 Tibo 的重置信号常出现在回复里（2026-09-21 14:26 '@My_Ai_Bi 3am on a tuesday' 回复漏报，用户质询才发现）。fetch job 必须带 `--include-replies`：脚本内部用 `twitter search "from:<handle> -filter:retweets"` 补抓回复，合并去重；search 会附带会话上下文父推（他人作者），合并前必须按 author 过滤。附带发现：本机 PyYAML 不可用时全走行扫描 fallback——fallback 必须对 yaml 标量去引号（`'@xxx'` 保留引号会让 is_reply 判定失效、推文文本带引号噪声），已加 `_unquote` 兜底

- **雪花 ID 绝不 parseInt**：19 位 ID 超 Number.MAX_SAFE_INTEGER，parseFloat 后精度步长 512，相邻 ID 塌缩成同一个 double → 永不 fire。比较用 gtId（字符串定长字典序），排序同理
- **trigger 模板串内禁双引号**：含双引号的模板串触发 QuickJS 沙箱 SyntaxError（v2.1 事故）；水位线存纯数字裸值，不用 JSON 包裹
- **改 trigger 脚本 = 删 job 重建**：`cron edit --trigger-script` 会更新存储但网关内存评估继续跑旧脚本（v2.1/v2.2 语法正确仍报旧错误的事故）；重建后首轮评估即生效
- **judge 必须 tools 含 exec**：trigger 用 tools.call('exec') 读缓存/水位线，白名单缺 exec → 全挂 Unknown tool id
- **fetcher（command job）加 --no-deliver**：stdout 已重定向进缓存，无投递需求
- trace() 埋点写 /tmp/xwatch_trace.log 是排障标准动作；水位线推进 = fire 前写盘（宁失不重，payload 失败极罕见且 cron 记 error 暴露在审计）

## 设计红线

- 绝不编造推文；判定只基于推文原文，拿不准算命中（高召回优先）
- trigger 脚本 30 秒预算内只做「读缓存 + diff」，绝不在 trigger 里现抓推特（opencli 冷启会超时）
- 判定 LLM 无写权限（tools=read），防注入（推文是外部不可信内容）

- **Chrome 整体卡死先测主进程再动扩展（v3.3，2026-10-15 22:15 降级事故）**：fetch 连续超时且杀掉 99.7% CPU 空转的 Aperitif 扩展渲染进程无效时，用 `timeout 15 osascript -e 'tell application "Google Chrome" to count windows'` 测主进程（挂起=整体卡死，本次 18:17 启动即卡死，疑似 opencli 扩展 1.0.24 落后 1.8.8 的更新检查诱发）；恢复路径：TERM 主进程 20s 无效则 KILL 全部 Chrome 进程 → `open -a "Google Chrome"` → 手动重跑 fetch 脚本（persistent 会话登录态在盘上存活）→ mv 落盘缓存；已核对中断窗口（20:49-22:23）零漏推

- **网关重启未就绪会卡死 fetcher 隔离会话（v3.5，2026-11-06 降级事故）**：今晨网关重启后启动检查未完成，fetcher 07:34 那班报「Agent main has not completed startup inspection... Sessions remain unavailable」连续 error，缓存 01:19-07:44 断更约 6.4h 触发降级告警；Chrome/opencli 无辜（07:44 手动重抓秒级成功）。判定器现场自愈：手动重抓落盘 + 补判断更窗口 5 推（Jev 二次复核 P≤0.07 全无重置信号，零漏报）+ 双水位线推进至 2118473288368406582。fetcher 若持续报同错，按报错原文跑 openclaw doctor --fix 并重启网关
