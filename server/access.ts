import { getConnInfo } from '@hono/node-server/conninfo';
import type { Context, Next } from 'hono';
import { config } from './config.ts';
import { ipToInt } from './enrich/geoip.ts';

/**
 * The site has no login. Anyone on the LAN may look; only devices in EDIT_NETS (and the machine it
 * runs on) may change things: expectations, case status, device names, retention, probes, refreshes.
 */

const nets = config.editNets.map((s) => {
  const [ip, bits = '32'] = s.split('/');
  const b = Number(bits);
  const mask = b === 0 ? 0 : (0xffffffff << (32 - b)) >>> 0;
  return { base: (ipToInt(ip) & mask) >>> 0, mask };
});

/** 默认 false = 任何网段都能编辑；设 EDIT_NETS_STRICT=1 才按 EDIT_NETS 白名单收紧 */
const STRICT = ['1', 'true', 'yes', 'on'].includes(
  (process.env.EDIT_NETS_STRICT ?? '').trim().toLowerCase(),
);

/**
 * 真实客户端 IP。
 *
 * 直接取 socket 的 remote.address 在懒猫里是错的：应用容器前面有一层反向代理
 * （`<服务名>-app-1` 那台），所有请求的 remote.address 都是代理容器 IP（如 172.28.8.2），
 * 于是 canEdit() 永远判 false，界面顶部会一直挂一条红字
 * "当前设备（172.28.8.x）只能查看"。
 *
 * 所以优先读代理头，再退回 socket 地址。
 */
function normalizeIp(raw: string): string {
  let v = (raw ?? '').trim();
  if (!v) return '';
  // 去 IPv4-mapped 前缀
  v = v.replace(/^::ffff:/i, '');
  // 只有 IPv4 才可能有 ":端口" 后缀；IPv6 里冒号是地址的一部分，绝不能切
  // （否则 fc03:1136:38c2:8463:5719:5b1:2d55 会被截成 fc03:1136:38c2:8463:5719:5b1）
  if (/^\d+\.\d+\.\d+\.\d+:\d+$/.test(v)) v = v.replace(/:\d+$/, '');
  return v;
}

export function clientIp(c: Context): string {
  // X-Forwarded-For 可能是 "真实IP, 代理1, 代理2"，取第一个
  const xff = c.req.header('x-forwarded-for');
  if (xff) {
    const first = normalizeIp(xff.split(',')[0]);
    if (first) return first;
  }
  for (const h of ['x-real-ip', 'x-client-ip', 'cf-connecting-ip'] as const) {
    const v = normalizeIp(c.req.header(h) ?? '');
    if (v) return v;
  }
  return normalizeIp(getConnInfo(c).remote.address ?? '');
}

export function canEdit(ip: string): boolean {
  // 懒猫部署下不再按来源 IP 限制写权限：用户能访问到这个应用就已经过了微服登录鉴权，
  // 再按网段拦一层只会误伤——实测客户端经反向代理/IPv6 进来时拿到的是
  // fc03:... 这类 IPv6 地址，IPv4 网段匹配永远失败，界面一直弹"保存失败/只能查看"。
  // 需要按网段收紧时（例如原生跑在路由器上），设 EDIT_NETS_STRICT=1 恢复旧行为。
  if (!STRICT) return true;
  if (ip === '::1' || ip.startsWith('127.') || ip.toLowerCase().startsWith('::ffff:127.')) return true;
  const n = ipToInt(ip);
  return n >= 0 && nets.some((x) => ((n & x.mask) >>> 0) === x.base);
}

/** POSTs that only compute and change nothing */
const READ_POSTS = new Set(['/api/expand']);

export async function guardWrites(c: Context, next: Next) {
  const m = c.req.method;
  if (m === 'GET' || m === 'HEAD' || m === 'OPTIONS' || READ_POSTS.has(c.req.path)) return next();
  const ip = clientIp(c);
  if (canEdit(ip)) return next();
  return c.json({ error: `这台设备（${ip}）只能查看；只有 ${config.editNets.join('、')} 里的设备能修改`, code: 'readonly' }, 403);
}
