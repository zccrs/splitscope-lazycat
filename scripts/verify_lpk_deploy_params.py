#!/usr/bin/env python3
"""校验懒猫 LPK 的部署参数模板是否真的可用（纯标准库，zip/tar 都支持）。

背景：`lpk lint` 只查 manifest 结构，不校验 deploy params；
`lzc-cli lpk install` 回「安装成功」也不证明配置页会出现（CLI 装机不弹页）。
两者都不能当验收证据。本脚本补上真正能判定的四条：

  1. 包内是否有 deploy_params.yml（没带 = 部署参数根本没打进去）
  2. 每个参数是否有非空 default_value（空值 → Go 模板渲染成字面量 <no value> → 应用启动崩）
  3. 是否至少有一个 optional: false（全可选 → 平台直接跳过配置界面）
  4. manifest 里 {{.U.x}} / {{ .U.x }} 引用的每个 id 是否都已在 params 里定义
     （引用了未定义 key 同样渲染成 <no value>）

用法:
    python3 verify_lpk_deploy_params.py <x.lpk>
    python3 verify_lpk_deploy_params.py <x.lpk> --expect-optional-false

退出码: 0 = 全部通过; 1 = 有问题（逐条打印）; 2 = 参数/文件错误
"""

import argparse
import re
import sys
import tarfile
import zipfile

MANIFEST_NAMES = ('manifest.yml', 'lzc-manifest.yml')
PARAMS_NAMES = ('deploy_params.yml', 'lzc-deploy-params.yml')


def open_pkg(path):
    """返回 (kind, {成员名: bytes})。只读内存，不改动原包。"""
    files = {}
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                if info.is_dir():
                    continue
                files[info.filename] = z.read(info)
        return 'zip', files

    with tarfile.open(path, 'r:*') as t:
        for m in t.getmembers():
            if not m.isfile():
                continue
            f = t.extractfile(m)
            if f is not None:
                files[m.name] = f.read()
    return 'tar', files


def find(files, wanted):
    """按基名查找，允许包内带一层目录。"""
    for name, data in files.items():
        base = name.rsplit('/', 1)[-1]
        if base in wanted:
            return name, data
    return None, None


def parse_params(text):
    """极简 YAML 扫描，取 params 下每项的 id / optional / default_value。

    不依赖 PyYAML（懒猫构建环境里常常没有）。只认 deploy_params 的固定缩进形状:
        params:
          - id: foo
            type: string
            default_value: "http://..."
            optional: false
    """
    params = []
    cur = None
    for raw in text.splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped or stripped.startswith('#'):
            continue
        m = re.match(r'^\s*-\s*id:\s*(\S+)\s*$', line)
        if m:
            cur = {'id': m.group(1).strip('"\''), 'optional': None, 'default_value': None}
            params.append(cur)
            continue
        if cur is None:
            continue
        m = re.match(r'^\s*(id|optional|default_value)\s*:\s*(.*)$', line)
        if not m:
            continue
        key, val = m.group(1), m.group(2).strip()
        if val.startswith('"') and val.endswith('"') and len(val) >= 2:
            val = val[1:-1]
        elif val.startswith("'") and val.endswith("'") and len(val) >= 2:
            val = val[1:-1]
        if key == 'id':
            cur['id'] = val
        elif key == 'optional':
            cur['optional'] = val.lower() in ('true', 'yes', '1')
        else:
            cur['default_value'] = val
    return params


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('lpk')
    ap.add_argument('--expect-optional-false', action='store_true',
                    help='要求至少一个 optional:false（否则平台会跳过配置界面）')
    ap.add_argument('--allow-empty-default', default='',
                    help='逗号分隔的参数 id 白名单：这些参数允许空 default_value'
                         '（应用侧已对 <no value>/空值做容错并经冒烟测试验证）')
    args = ap.parse_args()
    allow_empty = {s.strip() for s in args.allow_empty_default.split(',') if s.strip()}

    try:
        kind, files = open_pkg(args.lpk)
    except (OSError, tarfile.TarError, zipfile.BadZipFile) as e:
        print('无法读取包: %s' % e)
        return 2

    print('封装格式: %s   成员数: %d' % (kind, len(files)))
    for name in sorted(files):
        print('  %-32s %8d B' % (name, len(files[name])))
    print()

    problems = []

    _, params_raw = find(files, PARAMS_NAMES)
    if params_raw is None:
        problems.append('包内没有 deploy_params.yml —— 部署参数模板没打进去，配置页不会出现。'
                        '（构建输入文件名必须是 lzc-deploy-params.yml，且用 lzc-cli project build 打包）')
        params = []
    else:
        params = parse_params(params_raw.decode('utf-8', 'replace'))

    if params_raw is not None:
        print('参数 %d 个:' % len(params))
        for p in params:
            dv = p['default_value']
            flag = 'ok '
            if dv is None or dv.strip() == '':
                if p['id'] in allow_empty:
                    flag = 'ok*'  # documented exception: app tolerates empty/<no value>
                else:
                    flag = 'BAD'
                    problems.append("参数 '%s' 的 default_value 为空/缺失 —— 用户不填时模板渲染成 "
                                    "<no value>，应用 new URL() 会抛 TypeError: Invalid URL" % p['id'])
            print('  [%s] %-16s optional=%-5s default=%r'
                  % (flag, p['id'], p['optional'], dv))
        print()

        if args.expect_optional_false and not any(p['optional'] is False for p in params):
            problems.append('全部参数都是 optional:true —— 平台会直接跳过配置界面，'
                            '至少要有一个 optional: false')

    # manifest 里的 {{.U.x}} 引用是否都有对应定义
    man_name, man_raw = find(files, MANIFEST_NAMES)
    if man_raw is None:
        problems.append('包内没有 manifest.yml')
    else:
        man = man_raw.decode('utf-8', 'replace')
        refs = set(re.findall(r'\{\{\s*\.U\.([A-Za-z0-9_]+)\s*\}\}', man))
        defined = {p['id'] for p in params}
        if refs:
            print('manifest 引用 %d 个模板变量: %s' % (len(refs), ', '.join(sorted(refs))))
        missing = sorted(refs - defined)
        if missing:
            problems.append('manifest 引用了未在 params 中定义的字段: %s —— '
                            '同样会被渲染成 <no value>' % ', '.join(missing))
        unused = sorted(defined - refs)
        if unused:
            print('提示: 已定义但 manifest 未引用: %s（不算错）' % ', '.join(unused))
        print()

    if problems:
        print('发现 %d 个问题:' % len(problems))
        for p in problems:
            print('  - %s' % p)
        print()
        print('结论: 不可交付。先修以上问题，再谈「安装成功」。')
        return 1

    print('结论: 静态检查通过。')
    print('仍需真机验证: 容器在恶意/缺省环境下能否起 ——')
    print("  timeout 10 env CLASH_API='<no value>' MIXED_PROXY='<no value>' PORT=18997 node dist/server.mjs")
    print("  docker run -d -e CLASH_API='<no value>' -e MIXED_PROXY='<no value>' <img> && curl -w '%{http_code}' localhost:PORT/")
    return 0


if __name__ == '__main__':
    sys.exit(main())
