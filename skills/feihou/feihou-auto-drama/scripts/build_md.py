"""Write FeiHou shot md (FEIHOU_SHOT blocks) from the same project data as the HTML pack.

    python scripts/build_md.py - <输出目录> [--join continue|relay]           # 项目数据走 stdin
    python scripts/build_md.py --from <任一制作包页面> <输出目录> [--join ...]  # 已有制作包转 md

md 给 ComfyUI 的「FeiHou Easy H3 分镜提示词」节点用：每镜一个块，`<Picture n>` 改写成全片固定的图卡卡位。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from build_pages import INVALID, LOADER_ASPECTS, LOADER_SECONDS, read_series, series_size, group_label
from continuation import WARNING, resolve_plan

MAX_CARDS = 9  # Media 节点最多 9 张图卡
RELAY_MAX_SECONDS = 15.0  # @relay 块整块采样，每块不超过 15 秒
SLOT = re.compile(r'<\s*(Picture|Image)\s+(\d+)\s*>', re.I)
OTHER_SLOT = re.compile(r'<\s*(Video|Audio)\s+\d+\s*>|@(?:图片|视频|音频)\d+', re.I)


def stamp(seconds: float) -> str:
    minutes, rest = divmod(round(seconds, 2), 60)
    return f'{int(minutes):02d}:{rest:05.2f}'


def file_stem(title: str) -> str:
    return INVALID.sub('', str(title or '').strip()).replace(' ', '_') or '作品'


def check_shots(p: dict, join: str) -> None:
    if p.get('prompt_format', 'h3') != 'h3':
        raise ValueError('分镜 md 只给 Easy H3 用，prompt_format 必须是 h3；Seedance 项目请交付 HTML 制作包')
    aspect = p.get('aspect_ratio')
    if aspect and aspect not in LOADER_ASPECTS:
        raise ValueError(f'画幅 {aspect} 不在 Easy H3 支持范围：{"、".join(sorted(LOADER_ASPECTS))}')
    for s in p['shots']:
        sid = s.get('id', '?')
        seconds = s.get('seconds')
        if not isinstance(seconds, (int, float)) or not LOADER_SECONDS[0] <= seconds <= LOADER_SECONDS[1]:
            raise ValueError(f'{sid}: seconds 必须在 {LOADER_SECONDS[0]}–{LOADER_SECONDS[1]} 秒之间')
        prompt = str(s.get('prompt_zh', '')).strip()
        if not prompt:
            raise ValueError(f'{sid}: prompt_zh 还没写，md 不能交付空块')
        if s.get('video_refs') or s.get('audio_refs') or OTHER_SLOT.search(prompt):
            raise ValueError(f'{sid}: 用了参考视频或参考音频；分镜 md 每块只能挑图卡，这个项目请交付 HTML 制作包')
        refs = s.get('references', [])
        if len(refs) > MAX_CARDS:
            raise ValueError(f'{sid}: 一镜最多 {MAX_CARDS} 张参考图')
        for _tag, n in SLOT.findall(prompt):
            if not 1 <= int(n) <= len(refs):
                raise ValueError(f'{sid}: <Picture {n}> 超出本镜 references（{len(refs)} 张）')
        if join == 'relay' and seconds > RELAY_MAX_SECONDS:
            raise ValueError(f'{sid}: {seconds} 秒超过 15 秒；@relay 每块整块采样，请把这一镜拆成两镜')


def split_cards(shots: list[dict]) -> list[list[dict]]:
    """按镜头顺序切成几份 md，每份用到的不同参考图不超过 9 张。"""
    parts, current, cards = [], [], []
    for s in shots:
        new = [r for r in dict.fromkeys(s.get('references', [])) if r not in cards]
        if current and len(cards) + len(new) > MAX_CARDS:
            parts.append(current)
            current, cards = [], []
            new = list(dict.fromkeys(s.get('references', [])))
        current.append(s)
        cards.extend(new)
    if current:
        parts.append(current)
    return parts


def render(p: dict, shots: list[dict], plan: dict, join: str, title: str) -> tuple[str, list[str]]:
    assets = {a.get('id'): a for a in p.get('assets', [])}
    cards: list[str] = []
    for s in shots:
        for r in s.get('references', []):
            if r not in cards:
                cards.append(r)
    notes = []
    lines = [f'# {title}', '@fps 24']
    if p.get('aspect_ratio'):
        lines.append(f'@aspect {p["aspect_ratio"]}')
    if cards:
        lines.append('@characters')
        for number, pid in enumerate(cards, 1):
            a = assets.get(pid, {})
            name = a.get('name') or pid
            file = a.get('file') or ''
            lines.append(f'{number} = {pid} {name}' + (f'（{file}）' if file else ''))
            if not file:
                notes.append(f'图卡 {number}（{pid} {name}）还没有图片文件，跑之前先生成并放进图卡 {number}')
    lines.append('')
    clock = 0.0
    for index, s in enumerate(shots, 1):
        refs = s.get('references', [])
        start, clock = clock, clock + float(s['seconds'])
        row = plan[s['id']]
        joined = row['transition'] == '接续' and row['continuation_frames'] != '0+0' and not row['first']
        if joined and index == 1:
            notes.append(f'{s["id"]} 是这份 md 的第一块，接不上上一份 md 的结尾，按硬切处理')
            joined = False
        prompt = SLOT.sub(lambda m: f'<Picture {cards.index(refs[int(m.group(2)) - 1]) + 1}>', str(s['prompt_zh']).strip())
        lines += [f'===== FEIHOU_SHOT {index:02d} =====', f'@range {stamp(start)}-{stamp(clock)}',
                  '@pictures ' + (','.join(str(cards.index(r) + 1) for r in dict.fromkeys(refs)) or 'none'),
                  '@video none', '@sound generated']
        if joined:
            lines.append('@relay' if join == 'relay' else '@continue')
        lines += ['', prompt, '']
    return '\n'.join(lines).rstrip() + '\n', notes


def build_md(p: dict, output: Path, join: str = 'continue') -> list[Path]:
    if not isinstance(p, dict) or not isinstance(p.get('shots'), list) or not p['shots']:
        raise ValueError('项目数据必须有非空的 shots')
    check_shots(p, join)
    rows = resolve_plan(p)
    pending = [r['id'] for r in rows if r['requires_approval'] and not r['approved']]
    if pending:
        raise ValueError(f'{"、".join(pending)} 超过 4 次接续，还没取得用户同意。{WARNING}')
    plan = {r['id']: r for r in rows}
    stem = file_stem(p.get('title'))
    n = series_size(p)
    groups: list[tuple[str, list[dict]]] = []
    if n:
        width = max(2, len(str(max(int(s.get('episode') or 1) for s in p['shots']))))
        by_group: dict[int, list] = {}
        for s in p['shots']:
            if type(s.get('episode')) is not int or s['episode'] < 1:
                raise ValueError(f'{s.get("id", "?")}: 连续剧每个镜头都要写 episode')
            by_group.setdefault((s['episode'] - 1) // n, []).append(s)
        for k in sorted(by_group):
            eps = [s['episode'] for s in by_group[k]]
            groups.append((f'_{group_label(min(eps), max(eps), width)}', by_group[k]))
    else:
        groups.append(('', p['shots']))
    output.mkdir(parents=True, exist_ok=True)
    written = []
    for suffix, shots in groups:
        parts = split_cards(shots)
        for number, part in enumerate(parts, 1):
            tail = f'{suffix}_{number}' if len(parts) > 1 else suffix
            text, notes = render(p, part, plan, join, f'{p.get("title", stem)}{tail.replace("_", " ")}'.strip())
            path = output / f'分镜_{stem}{tail}.md'
            path.write_text(text, encoding='utf-8', newline='\n')
            written.append(path)
            if len(parts) > 1:
                print(f'{path.name}: 参考图超过 {MAX_CARDS} 张，按镜头顺序拆成 {len(parts)} 份，每份的图卡单独排', file=sys.stderr)
            for note in notes:
                print(f'{path.name}: {note}', file=sys.stderr)
    return written


def main():
    if hasattr(sys.stdin, 'reconfigure'):
        sys.stdin.reconfigure(encoding='utf-8-sig')
        sys.stdout.reconfigure(encoding='utf-8')
        sys.stderr.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('source', nargs='?', help="'-' = 项目数据走 stdin")
    parser.add_argument('output', type=Path)
    parser.add_argument('--from', dest='page', type=Path, help='从已有制作包的任一页面读数据')
    parser.add_argument('--join', choices=('continue', 'relay'), default='continue',
                        help='接续镜写 @continue（默认）还是 @relay（新方法，每块不超过 15 秒）')
    args = parser.parse_args()
    if args.page:
        data = read_series(args.page)
    elif args.source == '-':
        data = json.load(sys.stdin)
    else:
        parser.error('Use - OUTPUT_DIR or --from PAGE OUTPUT_DIR')
    try:
        paths = build_md(data, args.output, args.join)
    except ValueError as error:
        sys.exit(f'分镜 md 未生成：{error}')
    for path in paths:
        print(path)


if __name__ == '__main__':
    main()
