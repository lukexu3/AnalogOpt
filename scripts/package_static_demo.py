"""WP5 private static derivatives. No adapter, evaluator, simulator or Git writes.

Build into a NEW directory, then verify the isolated result before installation.
The manifest is an integrity inventory, not a signature or physical validation.
"""
import argparse
import collections
import copy
import hashlib
import html
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

EXPORT = 'outputs/random_workbench_wp4b_final_20261112'
EXPERIMENTS = {
    'phase2a_20261015T182327Z_fq2_t5uj': 16,
    'phase2a_20261015T182352Z_40wol0wx': 16,
    'phase2b_20261016T192835Z_tggxe_t6': 64,
    'part3b_random_live_seed0_20261023T181150Z_8b5cda1a': 2,
    'part3b_random_live_seed2_20261023T181150Z_8b5cda1a': 2,
}
GROUPS = [
    ('phase2b_20261016T192835Z_tggxe_t6', 'candidate_020'),
    ('phase2b_20261016T192835Z_tggxe_t6', 'candidate_052'),
    ('phase2b_20261016T192835Z_tggxe_t6', 'candidate_016'),
    ('phase2b_20261016T192835Z_tggxe_t6', 'candidate_002'),
    ('phase2a_20261015T182327Z_fq2_t5uj', 'rd_002'),
    ('phase2a_20261015T182352Z_40wol0wx', 'rd_002'),
    ('part3b_random_live_seed0_20261023T181150Z_8b5cda1a', 'candidate_001'),
]
DATA = re.compile(r'(<script\b[^>]*type="application/json"[^>]*>)(.*?)(</script>)', re.S)
PRIVATE = re.compile(r'(?<![A-Za-z])[A-Za-z]:[\\/]|file://|\\\\[A-Za-z0-9]|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|-----BEGIN .*PRIVATE KEY|\b(?:api_key|access_token|password)\s*[:=]', re.I)
STATES = {'Packaged', 'Not Packaged', 'Source Missing', 'Unknown'}
SOURCE_UNFROZEN = 'unfrozen-worktree; S not created'
SOURCE_RECORDED = 'source-commit-recorded-not-verified'
LEGACY_SOURCE_UNFROZEN = 'uncommitted accepted export; S/D not authorised'
VERSION_IDENTITY_POLICY = {
    'source': 'S is null until separately authorised; a recorded full commit ID is not proof of matching source',
    'delivery': 'D is recorded externally after commit; delivery_commit_D must remain null',
    'verification': 'This verifier does not establish Git object existence, source-tree correspondence or a Git round trip',
}


def require(test, message):
    if not test:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def version_metadata(manifest):
    """Validate identity claims, without making or verifying any Git commit."""
    require('source_commit_S' in manifest and 'delivery_commit_D' in manifest,
            'Missing S/D identity fields')
    source = manifest['source_commit_S']
    require(source is None or isinstance(source, str)
            and re.fullmatch(r'[0-9a-f]{40}', source) is not None and source != '0' * 40,
            'S must be null or a full lowercase 40-character commit ID')
    require(manifest['delivery_commit_D'] is None,
            'D must remain null; record the delivery commit externally to avoid self-reference')
    state = manifest.get('source_state')
    require(isinstance(state, str) and
            (state in {SOURCE_UNFROZEN, LEGACY_SOURCE_UNFROZEN} if source is None else state == SOURCE_RECORDED),
            'Source state contradicts the recorded S claim')
    if 'version_identity_policy' in manifest:
        require(manifest['version_identity_policy'] == VERSION_IDENTITY_POLICY,
                'Version identity policy contradicts the S/D contract')
    for key in ('fresh_clone_verified', 'visible_edge_offline_verified'):
        require(manifest.get(key) is False, 'Pre-freeze package cannot claim completed clone/browser acceptance')
    return {'source_commit_S': source, 'source_commit_git_verified': False,
            'delivery_commit_record': 'external-only', 'git_round_trip': 'NOT EXECUTED'}


def encode(data):
    return json.dumps(data, ensure_ascii=True, allow_nan=False, separators=(',', ':')).replace('<', '\\u003c')


def json_bytes(data):
    return (json.dumps(data, ensure_ascii=True, allow_nan=False, indent=2) + '\n').encode()


def inside(path, root):
    p, r = Path(path).resolve(), Path(root).resolve()
    require(p.is_relative_to(r), 'Path escapes boundary')
    return p


def portable(value):
    p = Path(value)
    require(not p.anchor and not p.is_absolute() and '..' not in p.parts and '\\' not in value and ':' not in value, 'Unsafe relative path')
    return p


def clean_text(text):
    require(PRIVATE.search(text) is None, 'Unreviewed sensitive/path content: inclusion stopped')
    return text


def page_data(text):
    matches = list(DATA.finditer(text))
    require(len(matches) == 1, 'Expected one embedded display projection')
    return json.loads(matches[0][2])


def owners(data):
    if data.get('view_kind') == 'parameter_exploration':
        return data['experiments']
    return [data]


def load_pages(repo):
    root = inside(repo / EXPORT, repo)
    result = {}
    for p in sorted(root.rglob('*.html')):
        inside(p, root)
        result[p.relative_to(root).as_posix()] = p.read_text(encoding='utf-8')
    require(len(result) == 103, 'Accepted page set changed')
    return result


def inventory(repo, pages):
    """Resolve every evidence identity explicitly; never infer from candidate ID alone."""
    entries = {}
    for relative, text in pages.items():
        for owner in owners(page_data(text)):
            eid = owner['experiment']['experiment_id']
            require(eid in EXPERIMENTS, 'Unapproved experiment')
            for a in owner['evidence']:
                aid = a['artifact_id']
                portable(aid)
                source = inside(repo / 'outputs' / eid / aid, repo / 'outputs' / eid)
                if a['href']:
                    linked = inside((repo / EXPORT / relative).parent / unquote(a['href']), repo)
                    require(linked == source, 'Evidence origin mismatch')
                key = eid + '/' + aid
                status = a['access_status']
                exists = source.is_file()
                require(not (status == 'available' and not exists), 'Previously available source missing: stop inclusion')
                require(not (status == 'missing' and exists), 'Saved missing source now exists: provenance review required')
                b = source.read_bytes() if exists else None
                digest = sha(b) if b is not None else None
                require(a['content_sha256'] is None or a['content_sha256'] == digest, 'Saved source hash mismatch')
                entry = {
                    'experiment_id': eid, 'artifact_id': aid,
                    'source_path': 'outputs/' + key,
                    'source_access_status': status,
                    'source_sha256': digest,
                    'source_bytes': len(b) if b is not None else None,
                    'packaging_status': 'Not Packaged' if exists else 'Source Missing' if status == 'missing' else 'Unknown',
                    'package_path': None, 'derived_sha256': None,
                    'redacted_fields': [],
                }
                if key in entries:
                    require(entries[key] == entry, 'Conflicting evidence projections')
                entries[key] = entry
    require(len(entries) == 1404 and sum(e['source_access_status'] == 'available' for e in entries.values()) == 1152, 'Evidence universe changed')
    return entries


def approved_raw(repo):
    paths = []
    for eid, rid in GROUPS:
        root = inside(repo / 'outputs' / eid / rid, repo / 'outputs' / eid)
        group = sorted(p for p in root.rglob('*') if p.is_file() and p.suffix.lower() in {'.raw', '.log'})
        for p in group:
            inside(p, root)
        paths.extend(p.relative_to(repo).as_posix() for p in group)
    require(len(paths) == 29, 'Approved seven-group file count changed')
    require(sum((repo / p).stat().st_size for p in paths) == 2911407, 'Approved evidence byte count changed')
    return paths


def redact(source_bytes, source_path, repo):
    """Only known RAW/LOG path metadata is rewritten. Numeric bytes stay intact."""
    text = source_bytes.decode('utf-8')
    fields = []
    root = str(repo).replace('/', '\\').rstrip('\\') + '\\'
    suffix = Path(source_path).suffix.lower()
    lines = text.splitlines(keepends=True)
    loaded = False
    for i, line in enumerate(lines):
        label = None
        if line.startswith('Title: ') and suffix == '.raw':
            label = 'Title'
        elif line.startswith('Circuit: ') and suffix == '.log':
            label = 'Circuit'
        elif loaded and line.startswith(root) and suffix == '.log':
            label = 'Files loaded'
        if line.strip() == 'Files loaded:':
            loaded = True
        if label and root in line:
            rewritten = line.replace(root, '').replace('\\', '/')
            # The reference must be exactly this saved circuit, not an arbitrary file.
            ref = rewritten.strip().removeprefix('Title: ').removeprefix('Circuit: ')
            expected = str(Path(source_path).parent / 'circuit.cir').replace('\\', '/')
            require(ref == expected, 'Uncertain metadata source: stop inclusion')
            lines[i] = rewritten
            fields.append({'field': label, 'line': i + 1, 'replacement': ref})
    derived = ''.join(lines).encode('utf-8')
    clean_text(derived.decode('utf-8'))
    if suffix == '.raw':
        require(b'Values:' in source_bytes, 'Only reviewed ASCII RAW is supported')
        require(source_bytes.split(b'Values:', 1)[1] == derived.split(b'Values:', 1)[1], 'RAW numeric payload changed')
    return derived, fields


def project(data, entries, relative):
    projected = copy.deepcopy(data)
    for owner in owners(projected):
        eid = owner['experiment']['experiment_id']
        for a in owner['evidence']:
            e = entries[eid + '/' + a['artifact_id']]
            a['href'] = os.path.relpath(e['package_path'], Path(relative).parent).replace('\\', '/') if e['package_path'] else None
            a['packaging_status'] = e['packaging_status']
            a['source_sha256'] = e['source_sha256']
            a['derived_sha256'] = e['derived_sha256']
    return projected


def patch_ui(text, kind):
    """Modify inline JS in the derived page only, leaving WP1 availability intact."""
    def swap(old, new):
        nonlocal text
        require(text.count(old) == 1, 'Accepted UI packaging slot changed: ' + old[:55])
        text = text.replace(old, new)
    if kind == 'candidate_analysis':
        swap("const available=data.evidence.filter(a=>a.access_status==='available').length,missing=data.evidence.filter(a=>a.access_status==='missing').length;",
             "const packageCounts=Object.fromEntries(['Packaged','Not Packaged','Source Missing','Unknown'].map(s=>[s,data.evidence.filter(a=>a.packaging_status===s).length]));")
        swap("`${available} available / 可用 · ${missing} missing / 缺失 · ${data.evidence.length-available-missing} unknown / 未知`",
             "Object.entries(packageCounts).map(([s,n])=>`${s}: ${n}`).join(' · ')")
        swap("artifact?'Missing / unavailable original · 原件缺失或不可访问':'Unresolved reference / 无法定位引用'",
             "artifact?artifact.packaging_status:'Unknown / 无法定位引用'")
        swap("artifact.access_status==='available'?'Available / 可用':artifact.access_status==='missing'?'Missing / 缺失':'Unknown / 未知'", "artifact.packaging_status")
        swap('Open local original / 查看本地原件 ↗', 'Open packaged derivative / 查看包内派生副本 ↗')
        swap("['Original relative URL',artifact.href===null?'Unavailable / 不可用':artifact.href]", "['Package relative URL',artifact.href===null?artifact.packaging_status:artifact.href],['Source SHA-256',artifact.source_sha256],['Derived SHA-256',artifact.derived_sha256]")
    elif kind in {'saved_grid_results', 'saved_random_results', 'parameter_exploration'}:
        if 'const evidencePresentation=artifact=>' in text:
            # Updated exporters already render the explicit packaging state.
            newline = '\r\n' if '\r\n' in text else '\n'
            require(PUBLIC_EVIDENCE_RENDERERS[kind].replace('\n', newline) in text,
                    'Accepted UI packaging renderer changed')
        elif kind == 'parameter_exploration':
            swap("a.artifact_id+' · Unavailable / 缺失'", "a.artifact_id+' · '+a.packaging_status")
        else:
            swap("artifact.artifact_id+' · Missing / 缺失'", "artifact.artifact_id+' · '+artifact.packaging_status")
    text = text.replace(' · local-only / 仅本地 ↗', ' · Packaged derivative / 包内派生副本 ↗')
    return text


def datasets(pages):
    result = {}
    for relative, text in pages.items():
        d = page_data(text)
        for owner in owners(d):
            eid = owner['experiment']['experiment_id']
            e = result.setdefault(eid, {'experiment_id': eid, 'overview': None, 'details': {}})
            if 'records' in owner:
                require(e['overview'] is None, 'Duplicate overview')
                e['overview'] = owner
            if 'record' in owner:
                rid = owner['record']['identity']['record_id']
                require(rid not in e['details'], 'Duplicate detail identity')
                e['details'][rid] = owner
    require(set(result) == set(EXPERIMENTS), 'Experiment universe changed')
    return result


def totals(data):
    counts, memberships = {}, collections.Counter()
    samples = zeros = details = 0
    for eid, e in data.items():
        rows = e['overview']['records']
        counts[eid] = len(rows)
        require(len({r['identity']['record_id'] for r in rows}) == len(rows), 'Duplicate record')
        for row in rows:
            memberships[str(row['optimisation']['pareto']['membership']).lower()] += 1
        details += len(e['details'])
        for d in e['details'].values():
            ss = (d['response'] or {}).get('samples', [])
            samples += len(ss)
            zeros += sum(s['magnitude_V_per_V'] == 0 for s in ss)
    require(counts == EXPERIMENTS and details == 99 and samples == 50463 and zeros == 1602, 'Saved data totals changed')
    require(dict(memberships) == {'true': 25, 'false': 41, 'none': 34}, 'Saved Pareto membership changed')
    return {'experiments': 5, 'records': 100, 'details': details, 'ac_samples': samples, 'zero_gain_samples': zeros, 'saved_membership': dict(memberships)}


README = '''# AnalogOpt 内部静态 Demo

用 Edge 打开本目录 index.html。仅需浏览器，无需安装 Python、LTspice 或服务器。
文件浏览属于内部私有演示；没有公开发布授权，也没有授予历史数据公开许可证。

五个原实验保留全部 100 条设计记录、99 个分析页和 50,463 个保存 AC 样本。
Grid 保留 64 条记录及 24 个保存前沿成员；两套 Scan 各含 RD/VBIAS 独立扫描；
Random Seed 0/2 保留四条提交，未完成运行的成员身份仍为 unknown。
从首页进入实验，选择记录，查看 Circuit / DC / Bode / Performance / Evidence。

电路是固定教学模型；1 pF 是假设寄生电容，不代表真实工艺。零电容和不可用带宽
保留原始语义。选点不仿真、不评价候选、不重提测量、不重算 Pareto，也不实施 MOBO。

Evidence 显示独立的包装状态：Packaged 为包内派生副本；Not Packaged 表示原件存在但
未纳入；Source Missing 表示核实路径没有文件（可能原本未执行/未生成，不推断历史丢失）；
Unknown 表示来源可用性未确认。
原始 WP1 access_status/content_sha256 保留，不代表派生副本的哈希或包装状态。
除所有必要 .cir 网表外，仅纳入批准的七组、29 个 RAW/LOG（含 AC 偏置 RAW）。
历史 JSON、执行命令及标准输出不复制；处理后展示数据位于 dataset/，属于展示投影，
不是新的 WP1 原始契约或可重新仿真的实验存档。

package_manifest.json 保存逐文件来源、原件/派生 SHA-256、脱敏字段和包装状态。
RAW Title、LOG Circuit/Files loaded 中的本机根路径改为项目相对路径；数值区不改。
所有可点击证据均在包内，浏览时不会回退到原 outputs 目录。

WP4 保持 ACCEPTED WITH LIMITATIONS — CLOSED。现有第一阶段成果保留；本包当前为
WP5 Phase 2 冻结前候选，等待 Codex B 独立审查，不是新的 Fresh Clone 接受。
当前 source_commit_S=null，source_state 为 unfrozen-worktree；没有生成 S 或 D。
未来获准后 S 可记录完整提交 ID，但本验证器不证明该提交存在或对应包内源码。
delivery_commit_D 永远保持 null，实际 D 只在提交后的外部验收记录中登记，避免自引用。
manifest 不记录自身哈希，外部白名单/审查记录负责固定其 SHA-256。
真实 Fresh Clone、普通可见 Edge 离线和窄屏验收未执行，需单独授权。
旧 demo/index.html、打开工作台.cmd 是历史入口；本包使用 static/index.html。
源码/交付候选列表标记 NOT YET APPROVED；Part 3B 未提交差异单独审查，LICENSE 暂缓，
不纳入当前拟冻结范围；软件与数据的公开许可或发布均未获授权。

维护者可运行 scripts/package_static_demo.py verify <包目录> 验证完整性；
这不是浏览器对任意修改后的 JSON 的自动验证，也不是独立物理验证。
'''


def build(repo, destination):
    repo, destination = Path(repo).resolve(), Path(destination).resolve()
    require(not destination.exists(), 'Destination must be new')
    require(not destination.is_relative_to(repo / 'outputs'), 'Never write historical outputs')
    require(not destination.is_relative_to(repo) or destination == repo / 'demo/static', 'Only demo/static may be created in repository')
    pages = load_pages(repo)
    original_data = datasets(pages)
    summary = totals(original_data)
    entries = inventory(repo, pages)
    raw_paths = approved_raw(repo)
    payload = {}
    for key, e in sorted(entries.items()):
        source = repo / e['source_path']
        include = e['source_path'] in raw_paths or source.suffix == '.cir'
        if not include or not source.is_file():
            continue
        b = source.read_bytes()
        require(sha(b) == e['source_sha256'], 'Source changed during packaging')
        b, fields = redact(b, e['source_path'], repo)
        path = 'evidence/' + key
        payload[path] = b
        e.update(packaging_status='Packaged', package_path=path, derived_sha256=sha(b), redacted_fields=fields)
    require({e['source_path'] for e in entries.values() if e['packaging_status'] == 'Packaged' and Path(e['source_path']).suffix in {'.raw', '.log'}} == set(raw_paths), 'Approved RAW/LOG coverage mismatch')
    changed_pages = {}
    for relative, text in pages.items():
        d = project(page_data(text), entries, relative)
        updated = DATA.sub(lambda m: m[1] + encode(d) + m[3], text)
        updated = patch_ui(updated, d['view_kind'])
        banner = '<aside style="padding:12px;background:#fff4ce;color:#302700">Internal private Demo / 内部私有 · WP4 CLOSED · WP5 awaiting Codex B review · Evidence: Packaged / Not Packaged / Source Missing / Unknown · <a href="' + os.path.relpath('README.md', Path(relative).parent).replace('\\', '/') + '">Read me</a></aside>'
        updated, n = re.subn(r'(<body\b[^>]*>)', lambda m: m[1] + banner, updated, count=1)
        require(n == 1, 'Missing body')
        clean_text(updated)
        changed_pages[relative] = updated
        payload[relative] = updated.encode()
    # Dataset projections keep their own evidence hrefs relative to dataset/.
    data_pages = {r: DATA.sub(lambda m: m[1] + encode(project(page_data(t), entries, 'dataset/data.json')) + m[3], t) for r, t in pages.items()}
    dataset_sources = {}
    for eid, d in datasets(data_pages).items():
        d['navigation_context'] = 'overview/detail navigation fields retain their HTML page context; evidence hrefs are relative to dataset/'
        payload['dataset/' + eid + '.json'] = json_bytes(d)
        dataset_sources['dataset/' + eid + '.json'] = [
            {'path': EXPORT + '/' + r, 'sha256': sha((repo / EXPORT / r).read_bytes())}
            for r, t in pages.items() if any(o['experiment']['experiment_id'] == eid for o in owners(page_data(t)))
        ]
    payload['README.md'] = README.encode('utf-8')
    # SHA inventory excludes the manifest itself to avoid a self-hash cycle.
    file_entries = []
    for p, b in sorted(payload.items()):
        source = repo / EXPORT / p
        file_entries.append({'path': p, 'bytes': len(b), 'sha256': sha(b),
                             'source_path': EXPORT + '/' + p if p in pages else None,
                             'source_sha256': sha(source.read_bytes()) if p in pages else None,
                             'source_pages': dataset_sources.get(p, []),
                             'redacted_fields': ['evidence[].href'] if p in pages or p in dataset_sources else [],
                             'transform': 'evidence mapping, package status and inline display labels' if p in pages else 'see evidence provenance or display projection'})
    manifest = {'schema': 'analogopt.private-static-package.v1', 'use': 'internal-private-only',
                'wp4_status': 'ACCEPTED WITH LIMITATIONS — CLOSED', 'status': 'Awaiting Codex B independent review',
                'source_commit_S': None, 'delivery_commit_D': None, 'base_head': 'efa89725d86ac4cfec7d3a572a7afe94bdf35d2f',
                'source_state': SOURCE_UNFROZEN, 'version_identity_policy': dict(VERSION_IDENTITY_POLICY),
                'fresh_clone_verified': False, 'visible_edge_offline_verified': False,
                'totals': summary, 'approved_raw_log': raw_paths,
                'evidence': list(entries.values()), 'files': file_entries,
                'manifest_hash_policy': 'manifest excluded from its own inventory; external review records its SHA-256',
                'dataset_policy': 'saved display projections; not WP1 source datasets; no execution metadata copied'}
    manifest['build_tool_sha256'] = sha(Path(__file__).read_bytes())
    manifest['approved_raw_log_source_bytes'] = 2911407
    manifest['missing_semantics'] = 'Source Missing means no file at the referenced path; skipped/unexecuted analysis may never have produced it; see unchanged saved analyses'
    payload['package_manifest.json'] = json_bytes(manifest)
    for path, b in payload.items():
        clean_text(b.decode('utf-8'))
    destination.mkdir(parents=True, exist_ok=False)
    for path, b in sorted(payload.items()):
        target = destination / portable(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('xb') as f:
            f.write(b)
    return verify(destination, repo)


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        for k, v in attrs:
            if k in {'href', 'src', 'action', 'poster'} and v:
                self.links.append(v)
            require(k not in {'srcset'}, 'Unreviewed resource attribute')


def check_link(value, page, root):
    require(isinstance(value, str), 'Invalid URL')
    if value.startswith('#'):
        return
    url = urlsplit(value)
    require(not url.scheme and not url.netloc and not value.startswith(('/', '\\')), 'Nonlocal link')
    target = inside(page.parent / unquote(url.path), root)
    require(target.is_file(), 'Missing packaged link: ' + url.path)


def walk_links(value, page, root):
    if isinstance(value, dict):
        for k, v in value.items():
            if k in {'href', 'analysis_href'} and v is not None:
                check_link(v, page, root)
            else:
                walk_links(v, page, root)
    elif isinstance(value, list):
        for v in value:
            walk_links(v, page, root)


def strip_packaging(value):
    """Canonicalise only packaging fields; compare every saved display value."""
    v = copy.deepcopy(value)
    for owner in owners(v):
        for a in owner['evidence']:
            a.pop('href')
            for key in ['packaging_status', 'source_sha256', 'derived_sha256']:
                a.pop(key, None)
    return v


def verify(root, repo=None):
    root = Path(root).resolve()
    manifest = json.loads((root / 'package_manifest.json').read_text(encoding='utf-8'))
    identity = version_metadata(manifest)
    actual = {p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file()}
    expected = {e['path'] for e in manifest['files']} | {'package_manifest.json'}
    require(actual == expected and len(expected) == len(manifest['files']) + 1, 'Unexpected/missing/duplicate package files')
    for e in manifest['files']:
        p = inside(root / portable(e['path']), root)
        b = p.read_bytes()
        require(sha(b) == e['sha256'] and len(b) == e['bytes'], 'Payload hash mismatch: ' + e['path'])
        clean_text(b.decode('utf-8'))
    clean_text((root / 'package_manifest.json').read_text(encoding='utf-8'))
    evidence = {}
    for e in manifest['evidence']:
        key = e['experiment_id'] + '/' + e['artifact_id']
        require(key not in evidence and e['packaging_status'] in STATES, 'Invalid evidence manifest')
        evidence[key] = e
        if e['packaging_status'] == 'Packaged':
            p = inside(root / portable(e['package_path']), root)
            require(sha(p.read_bytes()) == e['derived_sha256'], 'Derived evidence hash mismatch')
        else:
            require(e['package_path'] is None and e['derived_sha256'] is None, 'Unpackaged evidence has a payload')
    require(len(evidence) == 1404, 'Invalid evidence count')
    packaged_raw = {e['source_path'] for e in evidence.values() if e['packaging_status'] == 'Packaged' and Path(e['artifact_id']).suffix in {'.raw', '.log'}}
    require(packaged_raw == set(manifest['approved_raw_log']) and len(packaged_raw) == 29, 'RAW/LOG scope mismatch')
    pages = {p.relative_to(root).as_posix(): p.read_text(encoding='utf-8') for p in root.rglob('*.html')}
    require(len(pages) == 103, 'Page count mismatch')
    summary = totals(datasets(pages))
    require(summary == manifest['totals'], 'Manifest totals conflict')
    for relative, text in pages.items():
        p = root / relative
        parser = Links()
        parser.feed(text)
        for link in parser.links:
            check_link(link, p, root)
        require(re.search(r'\b(?:fetch|XMLHttpRequest|WebSocket|sendBeacon)\s*\(', text) is None, 'Network API requires review')
        d = page_data(text)
        walk_links(d, p, root)
        for owner in owners(d):
            for a in owner['evidence']:
                e = evidence[owner['experiment']['experiment_id'] + '/' + a['artifact_id']]
                require(a['packaging_status'] == e['packaging_status'] and a['derived_sha256'] == e['derived_sha256'] and a['source_sha256'] == e['source_sha256'], 'Embedded evidence contradicts manifest')
                require((a['href'] is not None) == (e['packaging_status'] == 'Packaged'), 'Evidence href/status conflict')
                if a['href']:
                    require(inside(p.parent / a['href'], root) == root / e['package_path'], 'Evidence maps to wrong package file')
    for eid, data in datasets(pages).items():
        stored = json.loads((root / 'dataset' / (eid + '.json')).read_text(encoding='utf-8'))
        require(stored['experiment_id'] == eid, 'Dataset identity mismatch')
        for section in ['overview', 'details']:
            if section == 'overview':
                require(strip_packaging(stored[section]) == strip_packaging(data[section]), 'Dataset overview conflict')
            else:
                require(set(stored[section]) == set(data[section]), 'Dataset detail universe conflict')
                for rid in data[section]:
                    require(strip_packaging(stored[section][rid]) == strip_packaging(data[section][rid]), 'Dataset detail conflict')
        # Dataset evidence links are rooted at dataset/, unlike HTML page links.
        for projection in [stored['overview']] + list(stored['details'].values()):
            walk_links({'evidence': projection['evidence']}, root / 'dataset' / (eid + '.json'), root)
    source_checked = False
    if repo is not None:
        repo = Path(repo).resolve()
        original = load_pages(repo)
        require(set(original) == set(pages), 'Accepted page set changed')
        for p in pages:
            require(strip_packaging(page_data(pages[p])) == strip_packaging(page_data(original[p])), 'Saved display data changed: ' + p)
        for entry in manifest['files']:
            sources = entry['source_pages'] + ([{'path': entry['source_path'], 'sha256': entry['source_sha256']}] if entry['source_path'] else [])
            for saved in sources:
                path = inside(repo / portable(saved['path']), repo)
                require(sha(path.read_bytes()) == saved['sha256'], 'Source page provenance mismatch')
        approved = approved_raw(repo)
        require(set(approved) == packaged_raw, 'Source approval mismatch')
        for e in evidence.values():
            source = inside(repo / portable(e['source_path']), repo)
            require((sha(source.read_bytes()) if source.is_file() else None) == e['source_sha256'], 'Original changed: ' + e['source_path'])
            if e['packaging_status'] == 'Packaged':
                b, fields = redact(source.read_bytes(), e['source_path'], repo)
                require(b == (root / e['package_path']).read_bytes() and fields == e['redacted_fields'], 'Derivation mismatch')
        source_checked = True
    return {'result': 'PASS', 'files': len(actual), 'html_pages': len(pages), **summary,
            'evidence_status': dict(collections.Counter(e['packaging_status'] for e in evidence.values())),
            'raw_log_files': len(packaged_raw), 'manifest_sha256': sha((root / 'package_manifest.json').read_bytes()),
            'source_comparison': source_checked, 'fresh_clone': 'NOT EXECUTED',
            'visible_edge_offline': 'NOT EXECUTED', **identity}



# Local showcase contract is separate from the unchanged private WP5 contract.
PUBLIC_SCHEMA = 'analogopt.local-showcase-candidate.v1'
PUBLIC_USE = 'local-review-only-not-published'
PUBLIC_README = '''# AnalogOpt saved-results demo

**Unpublished local candidate.** Open [index.html](index.html) in desktop Microsoft Edge, or use the recommended `public/index.html` launcher in the distribution.

Browse Grid, Scan and Random results; select a candidate to inspect Circuit, DC, Bode, Performance and Evidence. Opening these pages starts no simulation and needs no Python, LTspice, server or internet connection.

## Data and evidence

The project owner has approved the included 100 records, 50,463 AC samples and 162 derived netlists for the intended public version. Actual publication is not authorized, and a software license has not been selected.

The package retains 5 experiments and 99 analysis pages. RAW/LOG files are not included. Evidence counts are 162 Packaged, 990 Not Packaged and 252 Source Missing. Not Packaged does not mean that the historical source was missing. Missing values, rejected candidates and unknown Pareto membership remain distinct.

[package_manifest.json](package_manifest.json) records source and derivative identities. Hashes establish byte integrity, not physical correctness, a complete reconstruction of original experiments or publication permission.

## Validation limits

The circuit is a fixed teaching LEVEL=1 NMOS common-source model with declared external capacitors; it is not a verified real-device or arbitrary-topology model.

Saved broader results record 182 passes and 7 skips in each of CPython 3.14.7 and 3.11.9, plus 16 selected desktop Edge checks. They are not a complete 19-module regression or a new real-simulation validation. The current closeout checks only the affected packaging and desktop Grid entry flow.

This demonstration is desktop-oriented. Mobile adaptation, comprehensive browser/accessibility coverage and real-device performance remain unverified. A known narrow-screen overflow and incomplete narrow-screen interaction check remain.

## Contact

GitHub: [lukexu3](https://github.com/lukexu3)  
Email: [lukexu3@outlook.com](mailto:lukexu3@outlook.com)
'''

PUBLIC_NOTICE_CSS = '/* Local candidate notice: respect the existing fixed navigation rail. */\n.analysis-workbench > .showcase-candidate-notice { margin-left:var(--sidebar-width); padding:10px 32px; display:flex; align-items:center; justify-content:space-between; gap:12px; flex-wrap:wrap; background:var(--accent-soft,#e9f4f7); color:var(--text-primary,#173047); border-bottom:1px solid var(--border,#cddde4); font:13px/1.5 var(--sans,sans-serif); }\n.analysis-workbench > .showcase-candidate-notice a { flex:0 0 auto; color:inherit; text-decoration:underline; text-underline-offset:3px; }\n@media (max-width:680px) { .analysis-workbench > .showcase-candidate-notice { margin-left:0; padding-inline:16px; } }\n'

def public_notice(relative):
    portable(relative)
    readme = os.path.relpath('README.md', Path(relative).parent).replace('\\', '/')
    return ('<aside class="showcase-candidate-notice" aria-label="Candidate status">'
            '<span>Saved results · Local candidate · Not published · No new simulation</span>'
            '<a href="' + readme + '">Read me</a></aside>')


def sync_candidate_notice(text, relative):
    """Update only a saved page's notice and its scoped rail-layout rules."""
    pattern = r'<aside\b[^>]*(?:class="showcase-candidate-notice"|style="padding:12px;background:#fff4ce;color:#302700")[^>]*>.*?</aside>'
    matches = list(re.finditer(pattern, text, re.S))
    require(len(matches) == 1, 'Expected exactly one saved candidate notice')
    text = re.sub(pattern, lambda m: public_notice(relative), text, count=1, flags=re.S)
    require('Internal private Demo' not in text and 'WP5 awaiting Codex B review' not in text,
            'Private banner remains')
    if PUBLIC_NOTICE_CSS not in text:
        require(text.count('</head>') == 1, 'Expected one page head')
        text = text.replace('</head>', '<style data-showcase-notice="rail-aware">' +
                            PUBLIC_NOTICE_CSS + '</style></head>', 1)
    return text



# Public-only presentation refresh. The private measurement/data contract is unchanged.
PUBLIC_EVIDENCE_HELPER = "  const evidencePresentation=artifact=>{\n    const labels={'Packaged':'Packaged / 已打包','Not Packaged':'Not Packaged / 未打包','Source Missing':'Source Missing / 源缺失','Unknown':'Unknown / 未知'};\n    const legacy=!Object.prototype.hasOwnProperty.call(artifact,'packaging_status');\n    const sourceAvailable=artifact.access_status==='available';\n    const label=legacy?(sourceAvailable?'Available / 可用':artifact.access_status==='missing'?labels['Source Missing']:labels.Unknown):(labels[artifact.packaging_status]||labels.Unknown);\n    const href=sourceAvailable&&typeof artifact.href==='string'&&artifact.href.length>0&&(legacy||artifact.packaging_status==='Packaged')?artifact.href:null;\n    return {label,href};\n  };\n"
PUBLIC_EVIDENCE_RENDERERS = {'saved_grid_results': "  for(const artifact of data.evidence){\n    const display=AnalogOptGridDisplay.evidencePresentation(artifact),label=artifact.artifact_id+' · '+display.label;\n    if(display.href!==null){const a=node('a',label+' ↗',$('gridEvidence'));a.href=display.href;a.target='_blank';a.rel='noopener';}\n    else node('span',label,$('gridEvidence'));\n  }", 'saved_random_results': "  for(const artifact of data.evidence){\n    const display=AnalogOptGridDisplay.evidencePresentation(artifact),label=artifact.artifact_id+' · '+display.label;\n    if(display.href!==null){const a=node('a',label+' ↗',$('gridEvidence'));a.href=display.href;a.target='_blank';a.rel='noopener';}\n    else node('span',label,$('gridEvidence'));\n  }", 'parameter_exploration': "  function evidence(e){$('scanEvidence').replaceChildren();for(const a of e.evidence){const display=u.evidencePresentation(a),label=a.artifact_id+' · '+display.label;if(display.href!==null){const link=node('a',label+' ↗',$('scanEvidence'));link.href=display.href;link.target='_blank';link.rel='noopener';}else node('span',label,$('scanEvidence'));}}"}


def sync_public_presentation(text, kind):
    """Refresh labels only; keep saved JSON, measurement values and links intact."""
    text = text.replace('AI-Augmented', 'Evidence-Linked')
    if kind not in PUBLIC_EVIDENCE_RENDERERS:
        return text
    newline = '\r\n' if '\r\n' in text else '\n'
    expected = PUBLIC_EVIDENCE_RENDERERS[kind].replace('\n', newline)
    if kind == 'parameter_exploration':
        pattern = r'  function evidence\(e\)\{[^\r\n]*'
        legacy_labels = ("a.artifact_id+' · Unavailable / 缺失'", "a.artifact_id+' · '+a.packaging_status")
    else:
        pattern = r'  for\(const artifact of data.evidence\)\{\r?\n.*?\r?\n  \}'
        legacy_labels = ("artifact.artifact_id+' · Missing / 缺失'", "artifact.artifact_id+' · '+artifact.packaging_status")
    matches = list(re.finditer(pattern, text, re.S))
    require(len(matches) == 1, 'Public presentation evidence renderer missing')
    existing = matches[0].group()
    require(existing == expected or any(label in existing for label in legacy_labels),
            'Public presentation evidence renderer changed')
    text = text[:matches[0].start()] + expected + text[matches[0].end():]
    helper = PUBLIC_EVIDENCE_HELPER.replace('\n', newline)
    if 'const evidencePresentation=artifact=>' in text:
        require(text.count(helper) == 1, 'Public presentation evidence labels changed')
        require('return Object.freeze({evidencePresentation,' in text,
                'Public presentation evidence helper not exported')
    else:
        slot = '  return Object.freeze({'
        require(text.count(slot) == 1, 'Public presentation helper slot changed')
        text = text.replace(slot, helper + '  return Object.freeze({evidencePresentation,', 1)
    return text

def _projection_digest(pages):
    values = {p: strip_packaging(page_data(text)) for p, text in sorted(pages.items())}
    return sha(json.dumps(values, sort_keys=True, ensure_ascii=True, allow_nan=False,
                          separators=(',', ':')).encode('utf-8'))

def derive_local_candidate(payload, original_manifest, source_commit, source_manifest_sha256):
    """Pure derivation from supplied saved bytes. Never discover original folders."""
    require(original_manifest.get('schema') == 'analogopt.private-static-package.v1',
            'Explicit private-package source identity required')
    retained = {e['path']: e for e in original_manifest['files']
                if Path(e['path']).suffix.lower() not in {'.raw', '.log'}}
    require(set(payload) == set(retained) and len(retained) == 271, 'Source member scope mismatch')
    for p, e in retained.items():
        portable(p)
        require(len(payload[p]) == e['bytes'] and sha(payload[p]) == e['sha256'],
                'Source package entry hash mismatch')
    evidence = copy.deepcopy(original_manifest['evidence'])
    omitted = []
    for e in evidence:
        if e['packaging_status'] == 'Packaged' and Path(e['artifact_id']).suffix.lower() in {'.raw', '.log'}:
            omitted.append({'experiment_id': e['experiment_id'], 'artifact_id': e['artifact_id'],
                            'source_sha256': e['source_sha256'], 'previous_derived_sha256': e['derived_sha256']})
            e.update(packaging_status='Not Packaged', package_path=None, derived_sha256=None,
                     redacted_fields=[])
    require(len(omitted) == 29, 'Exactly 29 existing packaged RAW/LOG entries must be omitted')
    entries = {e['experiment_id'] + '/' + e['artifact_id']: e for e in evidence}
    pages_before = {p: b.decode('utf-8') for p, b in payload.items() if p.endswith('.html')}
    require(len(pages_before) == 103, 'Source HTML scope mismatch')
    result = {}
    for p, b in payload.items():
        if p.endswith('.html'):
            text = b.decode('utf-8')
            projected = project(page_data(text), entries, p)
            text = DATA.sub(lambda m: m[1] + encode(projected) + m[3], text)
            text = sync_candidate_notice(text, p)
            text = sync_public_presentation(text, projected['view_kind'])
            result[p] = text.encode('utf-8')
        elif p.startswith('dataset/') and p.endswith('.json'):
            data = json.loads(b)
            old = copy.deepcopy(data)
            data['overview'] = project(data['overview'], entries, p)
            data['details'] = {rid: project(d, entries, p) for rid, d in data['details'].items()}
            require(strip_packaging(old['overview']) == strip_packaging(data['overview']), 'Overview values changed')
            for rid in old['details']:
                require(strip_packaging(old['details'][rid]) == strip_packaging(data['details'][rid]), 'Detail values changed')
            result[p] = json_bytes(data)
        elif p == 'README.md':
            result[p] = PUBLIC_README.encode('utf-8')
        else:
            require(p.endswith('.cir'), 'Unexpected retained payload')
            result[p] = b
    pages_after = {p: b.decode('utf-8') for p, b in result.items() if p.endswith('.html')}
    before_digest, after_digest = _projection_digest(pages_before), _projection_digest(pages_after)
    require(before_digest == after_digest, 'Saved display projection changed')
    summary = totals(datasets(pages_after))
    require(summary == original_manifest['totals'], 'Numerical or identity totals changed')
    manifest = {
        'schema': PUBLIC_SCHEMA, 'use': PUBLIC_USE, 'status': 'LOCAL CANDIDATE — NOT PUBLISHED',
        'public_release_authorized': False, 'public_data_permission': True,
        'software_license_decided': False, 'source_snapshot_commit': source_commit,
        'reference_source_S': original_manifest['source_commit_S'],
        'reference_private_delivery_D': 'd7b0541298ad28c0d53855bd832fb1a2ffd30681',
        'source_manifest_sha256': source_manifest_sha256,
        'production_note': 'Derived from supplied saved-package bytes; no experiment or original rebuild',
        'measurement_projection_sha256': after_digest, 'totals': summary,
        'approved_raw_log': [], 'evidence': evidence,
        'files': [{'path': p, 'bytes': len(b), 'sha256': sha(b),
                   'source_commit': 'd7b0541298ad28c0d53855bd832fb1a2ffd30681',
                   'source_path': 'demo/static/' + p,
                   'source_package_entry_sha256': retained[p]['sha256'],
                   'transform': 'local-candidate labels and packaging only' if b != payload[p] else 'unchanged'}
                  for p, b in sorted(result.items())],
        'manifest_hash_policy': 'Manifest excluded from own inventory; reviewer records its external hash',
        'verification_policy': 'Current execution evidence is recorded outside this candidate, without claiming acceptance'
    }
    result['package_manifest.json'] = json_bytes(manifest)
    return result, {'measurement_projection_before': before_digest,
                    'measurement_projection_after': after_digest, 'omitted_RAW_LOG': omitted}

def verify_public(root):
    """Validate only the local-candidate contract; never open a private source or Git."""
    root = Path(root).resolve()
    manifest_path = root / 'package_manifest.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    require(manifest.get('schema') == PUBLIC_SCHEMA and manifest.get('use') == PUBLIC_USE,
            'Local-candidate contract required; use private verify for the original contract')
    require(manifest.get('public_data_permission') is True, 'Owner-approved data scope required')
    for flag in ('public_release_authorized', 'software_license_decided'):
        require(manifest.get(flag) is False, 'Candidate cannot claim publication or licence')
    for key in ('source_snapshot_commit', 'reference_source_S', 'reference_private_delivery_D'):
        require(isinstance(manifest.get(key), str) and re.fullmatch(r'[0-9a-f]{40}', manifest[key]) is not None,
                'Invalid reference commit identity')
    require(manifest.get('approved_raw_log') == [], 'Local RAW/LOG scope mismatch')
    files = manifest['files']
    require(isinstance(files, list) and len(files) == 271, 'Local payload scope mismatch')
    names = [e['path'] for e in files]
    for n in names:
        portable(n)
    require(len(set(names)) == len(names) and len({n.casefold() for n in names}) == len(names), 'Duplicate file path')
    require('package_manifest.json' not in names, 'Manifest cannot inventory itself')
    require(collections.Counter(Path(n).suffix.lower() for n in names) ==
            {'.html': 103, '.json': 5, '.cir': 162, '.md': 1}, 'Local payload extension scope mismatch')
    require(not any(p.is_symlink() for p in root.rglob('*')), 'Symlink not allowed')
    actual = {p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file()}
    require(actual == set(names) | {'package_manifest.json'}, 'Unexpected/missing package files')
    for e in files:
        b = inside(root / portable(e['path']), root).read_bytes()
        require(sha(b) == e['sha256'] and len(b) == e['bytes'], 'Payload hash mismatch: ' + e['path'])
        if e['path'] == 'README.md':
            require(b == PUBLIC_README.encode('utf-8'), 'Public README guidance mismatch')
            # Only the exact approved README may contain this public contact.
            clean_text(b.decode('utf-8').replace('lukexu3@outlook.com', ''))
        else:
            clean_text(b.decode('utf-8'))
    clean_text(manifest_path.read_text(encoding='utf-8'))
    evidence = {}
    for e in manifest['evidence']:
        key = e['experiment_id'] + '/' + e['artifact_id']
        require(key not in evidence and e['packaging_status'] in STATES, 'Invalid evidence manifest')
        evidence[key] = e
        state = e['packaging_status']
        require(not (state == 'Source Missing' and e['source_access_status'] != 'missing'), 'Evidence contradicts original availability')
        require(not (state in {'Packaged', 'Not Packaged'} and e['source_access_status'] != 'available'),
                'Evidence contradicts original availability')
        if state == 'Packaged':
            require(Path(e['artifact_id']).suffix.lower() == '.cir', 'Only netlists may be packaged')
            p = inside(root / portable(e['package_path']), root)
            require(p.relative_to(root).as_posix() in names, 'Unlisted evidence')
            require(sha(p.read_bytes()) == e['derived_sha256'], 'Derived evidence hash mismatch')
        else:
            require(e['package_path'] is None and e['derived_sha256'] is None, 'Unpackaged evidence has payload')
    require(len(evidence) == 1404, 'Evidence scope mismatch')
    counts = dict(collections.Counter(e['packaging_status'] for e in evidence.values()))
    require(counts == {'Packaged': 162, 'Not Packaged': 990, 'Source Missing': 252}, 'Evidence packaging counts mismatch')
    pages = {n: (root / n).read_text(encoding='utf-8') for n in names if n.endswith('.html')}
    require(totals(datasets(pages)) == manifest['totals'], 'Data totals conflict')
    require(_projection_digest(pages) == manifest['measurement_projection_sha256'], 'Saved projection digest conflict')
    for relative, text in pages.items():
        require('class="showcase-candidate-notice"' in text and 'Internal private Demo' not in text, 'Candidate notice missing or private')
        require(public_notice(relative) in text, 'Candidate notice wording or link mismatch')
        require(PUBLIC_NOTICE_CSS in text, 'Candidate notice layout missing')
        parser = Links()
        parser.feed(text)
        for link in parser.links:
            check_link(link, root / relative, root)
        require(re.search(r'\b(?:fetch|XMLHttpRequest|WebSocket|sendBeacon)\s*\(', text) is None, 'Network API requires review')
        d = page_data(text)
        require(sync_public_presentation(text, d['view_kind']) == text,
                'Public presentation labels need refresh')
        walk_links(d, root / relative, root)
        for owner in owners(d):
            for a in owner['evidence']:
                e = evidence[owner['experiment']['experiment_id'] + '/' + a['artifact_id']]
                require(a['packaging_status'] == e['packaging_status']
                        and a['derived_sha256'] == e['derived_sha256']
                        and a['source_sha256'] == e['source_sha256'], 'Embedded evidence contradicts manifest')
                require((a['href'] is not None) == (e['packaging_status'] == 'Packaged'), 'Evidence href/status conflict')
                if a['href']:
                    require(inside((root / relative).parent / a['href'], root) == root / e['package_path'],
                            'Evidence maps to wrong candidate')
    for eid, data in datasets(pages).items():
        stored = json.loads((root / 'dataset' / (eid + '.json')).read_text(encoding='utf-8'))
        require(stored['experiment_id'] == eid, 'Dataset identity mismatch')
        require(strip_packaging(stored['overview']) == strip_packaging(data['overview']), 'Dataset overview conflict')
        require(set(stored['details']) == set(data['details']), 'Dataset record scope conflict')
        for rid in data['details']:
            require(strip_packaging(stored['details'][rid]) == strip_packaging(data['details'][rid]), 'Dataset detail conflict')
        for projection in [stored['overview']] + list(stored['details'].values()):
            walk_links({'evidence': projection['evidence']}, root / 'dataset' / (eid + '.json'), root)
            for owner in owners(projection):
                for a in owner['evidence']:
                    e = evidence[owner['experiment']['experiment_id'] + '/' + a['artifact_id']]
                    require(a['packaging_status'] == e['packaging_status'] and
                            a['derived_sha256'] == e['derived_sha256'] and a['source_sha256'] == e['source_sha256'],
                            'Dataset evidence contradicts manifest')
    return {'result': 'PASS', 'contract': PUBLIC_SCHEMA, 'files': len(actual),
            **manifest['totals'], 'raw_log_files': 0, 'evidence_status': counts,
            'source_commit_git_verified': False, 'public_release_authorized': False,
            'public_data_permission': True, 'software_license_decided': False,
            'manifest_sha256': sha(manifest_path.read_bytes())}

def build_public(source, destination):
    """Copy an explicitly supplied local candidate; not a rebuild from experiment data."""
    require(source is not None, 'Explicit --source local-candidate package required')
    source, destination = Path(source).resolve(), Path(destination).resolve()
    require(not destination.exists(), 'Destination must be new')
    require(not destination.is_relative_to(source) and not source.is_relative_to(destination),
            'Source and destination cannot overlap')
    verify_public(source)
    manifest = json.loads((source / 'package_manifest.json').read_text(encoding='utf-8'))
    destination.mkdir(parents=True, exist_ok=False)
    for relative in [e['path'] for e in manifest['files']] + ['package_manifest.json']:
        target = destination / portable(relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('xb') as handle:
            handle.write((source / relative).read_bytes())
    return verify_public(destination)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['build', 'verify', 'build-public', 'verify-public'],
                        help='build/verify keep the historical private WP5 contract; public modes use the local candidate contract')
    parser.add_argument('destination', type=Path)
    parser.add_argument('--repo', type=Path, help='Historical private build/source verification only')
    parser.add_argument('--source', type=Path, help='Explicit existing local-candidate source for build-public')
    args = parser.parse_args()
    if args.mode in {'build-public', 'verify-public'}:
        require(args.repo is None, 'Public mode never reads a private repository')
        require(args.mode != 'verify-public' or args.source is None, 'verify-public reads only its destination')
        result = build_public(args.source, args.destination) if args.mode == 'build-public' else verify_public(args.destination)
    else:
        require(args.source is None, '--source is only for build-public')
        require(args.mode != 'build' or args.repo is not None, 'Build requires --repo')
        result = build(args.repo, args.destination) if args.mode == 'build' else verify(args.destination, args.repo)
    print(json.dumps(result, ensure_ascii=True, indent=2))


if __name__ == '__main__':
    main()
