import path from 'node:path';

function env(name: string, fallback = ''): string {
  const v = (process.env[name] ?? fallback).trim();
  // Go 模板在字段未填时会渲染出字面量 "<no value>"，直接当配置值会让 new URL() 抛
  // TypeError: Invalid URL 使进程启动即崩。这里统一归一化掉。
  if (v === '<no value>' || v === '<nil>') return fallback;
  return v;
}

/** 安全解析 URL，非法值退回 fallback，绝不抛异常 */
function safeUrl(raw: string, fallback: string): URL {
  try {
    return new URL(raw);
  } catch {
    try {
      return new URL(fallback);
    } catch {
      return new URL('http://127.0.0.1:9090');
    }
  }
}

const list = (s: string) =>
  s
    .split(',')
    .map((x) => x.trim())
    .filter(Boolean);

/**
 * 归一化用户填的地址：
 * - Go 模板未填 -> 字面量 "<no value>"/"<nil>" -> 当空处理
 * - 用户常直接填 "192.168.3.1:9991"（不带协议头）-> 补 http://
 *   否则 fetch('192.168.3.1:9991/version') 会抛
 *   "TypeError: Failed to parse URL"，new WebSocket() 更是直接抛死进程。
 */
function normalizeBaseUrl(raw: string, fallback: string): string {
  let v = (raw ?? '').trim();
  if (!v || v === '<no value>' || v === '<nil>') v = fallback;
  if (!/^[a-zA-Z][a-zA-Z0-9+.-]*:\/\//.test(v)) {
    // 没写协议：localhost/127.* 视为 http，其余也按 http（mihomo 默认明文）
    v = `http://${v}`;
  }
  return v.replace(/\/+$/, '');
}

const clashApi = normalizeBaseUrl(env('CLASH_API', ''), 'http://127.0.0.1:9090');
const apiHost = safeUrl(clashApi, 'http://127.0.0.1:9090').hostname;
const isLoopback = (h: string) => h === 'localhost' || h.startsWith('127.') || h === '::1' || h === '[::1]';

/** the router's own LAN addresses; defaults to the API host when that is a LAN address */
const routerIps = list(env('ROUTER_IPS', isLoopback(apiHost) ? '' : apiHost));
/** "a.b.c.d" -> "a.b.c.0/24" */
const lan24 = (ip: string) => (/^\d+\.\d+\.\d+\.\d+$/.test(ip) ? `${ip.split('.').slice(0, 3).join('.')}.0/24` : '');

export const config = {
  clashApi,
  clashSecret: env('CLASH_SECRET'),
  /** http://host:port of the mihomo mixed port (HTTP + SOCKS5) */
  mixedProxy: env('MIXED_PROXY') || `http://${apiHost}:7893`,
  hostFiles: env('HOST_FILES', '/host'),
  routerIps,
  port: Number(env('PORT', '8686')),
  /**
   * Networks whose devices may change things (expectations, cases, names, settings); everyone else
   * only looks. Defaults to the router's /24. The machine running the site can always edit.
   *
   * 懒猫里额外放通 Docker 默认网段 172.16/12：应用容器前面有一层反向代理，若反向代理没有
   * 透传 X-Forwarded-For，clientIp 就只剩代理 IP（172.28.x.x），不放通的话界面会一直红字
   * 提示"只能查看"。用户访问懒猫应用本身已经过了微服登录，再按 IP 拦一层没有意义。
   */
  editNets: list(env('EDIT_NETS', [routerIps[0] ? lan24(routerIps[0]) : '', '172.16.0.0/12'].filter(Boolean).join(','))),
  /** fake-ip ranges besides the one read from the config (mihomo's default is 198.18.0.0/15) */
  fakeIpRanges: list(env('FAKE_IP_RANGE', '198.18.0.0/15')),
  /** node name fragment -> exit region, for nodes whose names carry no flag or place ("Tunnel-A=US,Box=JP") */
  nodeRegions: Object.fromEntries(
    list(env('NODE_REGIONS'))
      .map((p) => p.split('=').map((s) => s.trim()))
      .filter(([k, v]) => k && v)
      .map(([k, v]) => [k, v.toUpperCase()]),
  ) as Record<string, string>,
  /** ask LAN devices their names over mDNS / SSDP (off in the demo, which must not list real devices) */
  discovery: env('DISCOVERY', '1') !== '0',
  /** Optional LAN interface address for multicast. Empty lets the OS choose the interface. */
  mdnsInterface: env('MDNS_INTERFACE'),
  dataDir: path.resolve(env('DATA_DIR', './data/cache')),
  /** bundled static data (services.json) */
  staticDataDir: path.resolve(env('STATIC_DATA_DIR', './data')),
  webDir: path.resolve(env('WEB_DIR', './dist/web')),
};

export const mixedProxyUrl = safeUrl(config.mixedProxy, `http://${apiHost}:7893`);
