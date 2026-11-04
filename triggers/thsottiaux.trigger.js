// x-watch trigger · @thsottiaux（重置意向监控）v2.7
// v2.7：水位线自愈落盘 + 只认纯数字（防 exec 错误文本毒化）+ 时间换算北京时间
// 语法保守 + 观测埋点：每次评估把判定分支写入 /tmp/xwatch_trace.log
// v2.6：降级告警 6h 冷却（防故障持续时每 15min 重复告警刷屏）
const CACHE = '/Users/saken/.openclaw/workspace/main/skills/x-watch/cache/thsottiaux.json';
const WM = '/Users/saken/.openclaw/workspace/main/skills/x-watch/cache/thsottiaux.seen';
const STALE_MS = 75 * 60 * 1000;
const MAX_FAIL_ALERT = 3;
const DEGRADE_COOLDOWN_MS = 6 * 60 * 60 * 1000;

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
  await tools.call('exec', { command: `echo "[${Date.now()}] ${text}" >> /tmp/xwatch_trace.log` });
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
// 水位线只认纯数字：exec 错误文本不得当作水位线（v2.7 加固，与飞书镜像同款死锁预防）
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

// 首轮/水位线缺失或脏值：落盘当前基线（自愈），不告警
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

return {
  fire: true,
  message: `@thsottiaux 新推文 ${fresh.length} 条，逐条判断是否含「重置/reset/推倒重来/重写/重建/rebuild/rewrite/from scratch/usage reset」等意向、预告或宣布（营销式悬念也算命中，拿不准一律算命中）。\n有命中：回复 🚨 告警，以 <@695713374100783185> 开头，逐条附原文要点+链接+一句命中理由，此回复将直投 #小爪 作最高级别通知。
版式硬规：分行要点式，禁止整段密集文字——每条推文一个小块：首行🚨+一句话结论，随后每行一个要点（事件/生效时间/原文链接），要点前加「·」或 emoji，多条之间空行分隔。
时间换算：推文时间戳及文内具体时间（如 PST/EST/UTC）一律换算成北京时间（GMT+8）呈现，格式如「YYYY-MM-DD HH:MM 北京时间」，禁止输出 Mon Aug 31 02:29:25 +0000 这类原始英文时间戳。\n语言硬规：告警内容一律中文——推文里的英文表述必须译成中文（如 hit 25M active users 译成活跃用户达 2500 万），只允许产品名、公司名等专有名词保留英文，禁止中英夹杂。\n全部无关：回复必须精确为 NO_REPLY，不输出任何其他文字。绝不编造推文内容。\n\n${lines}`,
  state: { fail_count: 0 }
};
