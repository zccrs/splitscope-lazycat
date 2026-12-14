# splitscope-lazycat — LazyCat packaging

LazyCat microserver (懒猫微服) packaging of
[Harrywang0117/splitscope](https://github.com/Harrywang0117/splitscope)（分流镜）.
**Upstream license: MIT** (see `LICENSE`). This repo keeps the full upstream
git history plus explicit LazyCat customization commits on top.
Upstream README: [README.md](README.md).

## LazyCat customizations (explicit commits, never force-overwritten)

1. **Any-network editing** — behind the microserver login, `canEdit()` allows
   any client IP (the platform reverse proxy makes client IPs unreliable);
   `EDIT_NETS_STRICT=1` restores the original whitelist for router-native use.
   Tests updated to assert this behavior (not the old LAN-only restriction).
2. **Robust config parsing** — empty / `<no value>` / protocol-less
   `CLASH_API` / `MIXED_PROXY` values are normalized instead of crashing
   (`new URL` / `new WebSocket` guarded; boot subsystems try/catch).
3. **IPv6 handling** — `normalizeIp()` only strips `:port` from pure
   IPv4:port strings.
4. **mDNS / SSDP discovery** — host networking, `MDNS_INTERFACE` empty by
   default (OS picks the interface), `DISCOVERY` install param toggles it.
5. **Image pre-creates `/app/data/cache`** — the bind mount target must exist
   inside the image or the container fails to start on LazyCat.

## Packaging (proven 0.2.4 minimal-param baseline)

`packaging/` holds the LPK inputs: `manifest.yml`, `package.yml`,
`deploy_params.yml` (only `clash_api` / `clash_secret` / `mixed_proxy` /
`discovery`, all with defaults), `icon.png`.

- LPK format: **tar** (remote image reference, no embedded image)
- data bind: `/lzcapp/var/splitscope/data:/app/data/cache`
- `network_mode: host` lives in `services.splitscope` (NOT `application`)
- route: `/=http://172.18.0.1:8686/`
- version scheme: `v0.2.4-lzc.N` — `0.2.4` is the packaging base version
  (upstream publishes no releases/tags), `lzc.N` the LazyCat revision;
  the upstream commit sha is recorded in `state.json` / `BUILD_INFO.md`.

## ⛔ No store submission

分流镜 was **rejected by the LazyCat store** with reason「代理相关不能上架」
(proxy-related apps are not accepted). This repo therefore **never** submits
to the store — automatically or manually — and does not disguise the app's
proxy nature. GitHub Releases carry the LPK for manual install
(`lzc-cli lpk install` on a machine with the Developer Tools channel).

## Automation

| Workflow | Schedule | What it does |
|---|---|---|
| `upstream-check.yml` | every 6 h + manual | Tracks upstream `main` sha (no releases exist). Records *seen* / *built* separately; API failure is never reported as "no new release". Dispatches build on new sha. |
| `build-release.yml` | on dispatch | Merges upstream sha (conflict ⇒ stop + issue), `npm ci && npm test && npm run build`, docker build, smoke test with **bad-input matrix** (protocol-less / `<no value>` / empty env), pushes tested merge, pushes GHCR image, builds tar LPK, verifies deploy params, publishes Release (LPK + SHA256SUMS + BUILD_INFO), downloads assets back and verifies checksums, then marks state. |
| `health-check.yml` | hourly + manual | Reads Actions API: failed/cancelled/timed-out runs, check stale > 8 h, seen-but-unbuilt upstream ⇒ opens/updates one `automation-health` issue. |

State machine + health logic: `scripts/automation.py`, unit-tested in
`tests/test_automation.py` (same-version no rebuild, new-version build,
failure never advances state, API failure ≠ no-new-release, …).

## Install

Download the LPK from the latest Release, then on a LazyCat client with the
Developer Tools channel: `lzc-cli lpk install <file>.lpk`. Fill in your
router's mihomo external-controller address at install time.