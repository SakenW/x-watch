// x-watch trigger · @thsottiaux（重置意向监控·飞书镜像）v2.8.1-feishu
// v2.8.1：at 改无引号 id= 语法；@ 推送改脚本内独立 ping 文本（卡片文本块被渲染器转义 < >，at 进不了卡片）
// v2.8：命中改卡片推送（xwatch_card.py 直发飞书交互卡片，成功回 NO_REPLY；脚本失败才文本兑底 announce）
// v2.7：水位线自愈落盘（缺失时登记基线写文件）+ 水位线只认纯数字（exec 错误文本不得当水位线）+ 时间换算北京时间
// 与主判定（thsottiaux.trigger.js）的区别：
//   1. 水位线文件独立（.seen.feishu），避免与主判定的水位线互踩——两边各自 fire
//   2. fire 消息以飞书 @提及 开头（触发推送），直投告警群（oc_8f8a4ddc2ec1cc9da86207d4f4f67d53）
//   3. 降级告警 6h 冷却（v2.6 防刷屏：故障持续时不再每 15min 重复告警）
// ⚠️ 红线：trigger 模板串内禁双引号字面量——飞书 at 标记的双引号用 String.fromCharCode(34) 拼接
const CACHE = '/Users/saken/.openclaw/workspace/main/skills/x-watch/cache/thsottiaux.json';
const WM = '/Users/saken/.openclaw/workspace/main/skills/x-watch/cache/thsottiaux.seen.feishu';
const STALE_MS = 75 * 60 * 1000;
const MAX_FAIL_ALERT = 3;
const DEGRADE_COOLDOWN_MS = 6 * 60 * 60 * 1000;
const OWNER_OU = 'ou_395367be47fd272e856f7903f1fc6ac0';

async function readCache() {
  const res = await tools.call('exec', { command: `cat '${CACHE}' 2>/dev/null` });
  const out = String(res?.result?.details?.aggregated ?? res?.result?.stdout ?? '').trim();
  if (!out) return null;
  try {
    return JSON.parse(out);
  } catch (e) {
    return null;
  }
}

async function trace(text) {
  await tools.call('exec', { command: `echo "[${Date.now()}] [feishu] ${text}" >> /tmp/xwatch_trace.log` });
}

const cache = await readCache();
const cacheOk = Boolean(cache && cache.ok === true && cache.fetched_at && Date.now() - cache.fetched_at <= STALE_MS);

if (!cacheOk) {
  const fails = ((trigger.state && trigger.state.fail_count) || 0) + 1;
  await trace('stale fails=' + fails);
  if (fails >= MAX_FAIL_ALERT) {
    const now = Date.now();
    const lastDeg = (trigger.state && trigger.state.last_degrade_ms) || 0;
    if (now - lastDeg < DEGRADE_COOLDOWN_MS) {
      return { fire: false, state: { fail_count: fails, last_degrade_ms: lastDeg } };
    }
    return {
      fire: true,
      message: `⚠️ x-watch 降级告警：@thsottiaux 抓取连续 ${fails} 个周期无新鲜缓存，请检查本机 Chrome/opencli。（6h 内不重复）`,
      state: { fail_count: 0, last_degrade_ms: now }
    };
  }
  return { fire: false, state: { fail_count: fails } };
}

const wmRes = await tools.call('exec', { command: `cat '${WM}' 2>/dev/null` });
const rawOut = String(wmRes?.result?.details?.aggregated ?? wmRes?.result?.stdout ?? '').trim();
// 水位线只认纯数字：文件缺失时 exec 错误文本（Command exited with code 1）伪装成非空水位线 → gtId 永假 → 永久死锁（v2.7 漏报事故根因）
const wmRaw = /^[0-9]+$/.test(rawOut) ? rawOut : '';
const tweets = Array.isArray(cache.new) ? cache.new : [];
const maxId = String(cache.max_id || '0');
// 雪花 ID 19 位超出 double 安全整数（精度步长 512），必须字符串比较（定长无前导零，字典序=数值序）
const gtId = function (a, b) {
  const s1 = String(a);
  const s2 = String(b);
  if (s1.length !== s2.length) return s1.length > s2.length;
  return s1 > s2;
};
await trace('cached wm=' + (wmRaw || '(none)') + ' max=' + maxId + ' n=' + tweets.length);

// 首轮/水位线缺失或脏值：落盘当前基线（自愈），不告警——基线只进 state 不落盘 = 永久死锁（v2.7 飞书镜像漏报事故教训）
if (!wmRaw) {
  await tools.call('exec', { command: `echo ${maxId} > '${WM}'` });
  await trace('baseline seeded=' + maxId);
  return { fire: false, state: { fail_count: 0, baseline: maxId } };
}

const fresh = tweets
  .filter(function (t) {
    return gtId(t.id, wmRaw);
  })
  .sort(function (a, b) {
    return a.id.length === b.id.length ? (a.id > b.id ? 1 : -1) : a.id.length - b.id.length;
  });

if (fresh.length === 0) {
  return { fire: false, state: { fail_count: 0 } };
}

await tools.call('exec', { command: `echo ${maxId} > '${WM}'` });

const lines = fresh
  .map(function (t) {
    const prefix = t.is_retweet ? '(转推) ' : '';
    return `【${t.created_at}】${prefix}${t.text}\n${t.url}`;
  })
  .join('\n\n');

// 飞书 at 标记：无引号 id= 语法（v2.8.1：user_id= 带引号旧语法在卡片 markdown 里按字面渲染，废弃 fromCharCode 拼法）
const AT = '<at id=' + OWNER_OU + '></at> ';

return {
  fire: true,
  message: `${AT}🚨 @thsottiaux 新推文 ${fresh.length} 条，逐条判断是否含「重置/reset/推倒重来/重写/重建/rebuild/rewrite/from scratch/usage reset」等意向、预告或宣布（营销式悬念也算命中，拿不准一律算命中）。\n有命中：用卡片推送，不要直接输出告警文本——用 exec 执行 /opt/homebrew/bin/python3 /Users/saken/.openclaw/workspace/main/skills/x-watch/scripts/xwatch_card.py，参数用法可先 read 该脚本头部注释：--title 传🚨加一句话结论；每个要点一个 --line 参数（事件/生效时间/原文链接分行）；--context 传来源说明；--url 传原文链接。时间一律先换算成北京时间（GMT+8）再传入，格式如「北京时间周一上午9点」。多条推文命中时每条单独调一次脚本（一卡一条）。\n语言硬规：卡片标题/要点/context 一律写成中文——推文里的英文表述必须译成中文（如 hit 25M active users 译成活跃用户达 2500 万），只允许产品名、公司名等专有名词保留英文，禁止中英夹杂。\n时间硬规：任何时间戳（含 context 里的原推发布时间）一律换算成北京时间，用「YYYY-MM-DD HH:MM 北京时间」格式，禁止把 Mon Aug 31 02:29:25 +0000 这类原始英文时间戳写进卡片。
脚本输出含 Sent → 最终回复必须精确为 NO_REPLY（卡片已直发告警群，禁止再重复输出任何文字）。
脚本失败（报 CARD_SEND_FAILED 或退出码非零）→ 文本兑底：回复以 🚨 开头并保留上述 @标记的分行要点式告警（每条推文一块：首行结论，随后每行一个要点），走 announce 直投告警群。\n全部无关：回复必须精确为 NO_REPLY，不输出任何其他文字。绝不编造推文内容。\n\n${lines}`,
  state: { fail_count: 0 }
};
