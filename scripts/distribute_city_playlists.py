"""Distribute city variants from the seven SDM/SDT root playlists only.

This module never rebuilds or edits a root playlist.  It does not read capture
snapshots, maintained inputs, reports, logos, or another generated playlist.
The only permitted change in a city variant is its EXTINF group-title value.
"""
from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CITY_NAMES_EN = {
    "济南": "Jinan", "青岛": "Qingdao", "淄博": "Zibo", "潍坊": "Weifang",
    "烟台": "Yantai", "威海": "Weihai", "日照": "Rizhao", "临沂": "Linyi",
    "济宁": "Jining", "泰安": "Taian", "德州": "Dezhou", "聊城": "Liaocheng",
    "滨州": "Binzhou", "菏泽": "Heze", "枣庄": "Zaozhuang", "东营": "Dongying",
}
HUAWEI_CITIES = ("济南", "淄博", "临沂", "济宁", "泰安", "德州", "聊城", "菏泽", "滨州", "东营", "枣庄")
ZTE_CITIES = ("青岛", "烟台", "威海", "潍坊", "日照")
MASTERS = (
    "SDM-Unicast", "SDM-Unicast-Rtsp", "SDM-Multicast-Huawei", "SDM-Multicast-ZTE",
    "SDT-Unicast", "SDT-Unicast-Rtsp", "SDT-Multicast",
)
# These are locality labels, not channel data.  In particular, they never supply
# an old channel name, an address, an EPG identifier, a logo, or a channel order.
CITY_PREFIXES = {
    "济南": ("济南", "商河", "平阴", "济阳", "长清", "历城", "章丘", "莱芜", "莱钢", "钢城"),
    "青岛": ("青岛", "QTV", "胶州", "莱西", "崂山", "平度", "黄岛", "西海岸", "即墨"),
    "淄博": ("淄博", "张店", "沂源", "淄川", "高青", "桓台", "周村", "临淄"),
    "潍坊": ("潍坊", "安丘", "昌乐", "昌邑", "高密", "临朐", "青州", "寿光", "诸城", "奎文"),
    "烟台": ("烟台", "栖霞", "招远", "蓬莱", "长岛", "海阳", "牟平", "龙口", "莱阳", "莱州", "福山"),
    "威海": ("威海", "乳山", "荣成", "文登", "环翠"),
    "日照": ("日照", "莒县", "岚山", "五莲"),
    "临沂": ("临沂", "临沭", "兰陵", "沂南", "沂水", "河东", "红色影视", "莒南", "蒙阴", "费县", "平邑", "郯城"),
    "济宁": ("济宁", "任城", "兖州", "嘉祥", "曲阜", "汶上", "邹城", "鱼台", "泗水", "微山", "梁山", "金乡"),
    "泰安": ("泰安", "泰山", "岱岳", "东平", "肥城", "宁阳", "新泰"),
    "德州": ("德州", "临邑", "夏津", "宁津", "武城", "禹城", "齐河", "平原", "陵城", "乐陵", "庆云"),
    "聊城": ("聊城", "东阿", "临清", "冠县", "茌平", "莘县", "东昌", "阳谷", "高唐"),
    "滨州": ("滨州", "惠民", "邹平", "阳信", "无棣", "沾化", "博兴"),
    "菏泽": ("菏泽", "东明", "巨野", "郓城", "定陶", "单县", "鄄城", "曹县", "成武"),
    "枣庄": ("枣庄", "滕州", "山亭", "台儿庄", "峄城", "薛城"),
    "东营": ("东营", "广饶", "垦利", "利津", "河口"),
}
_PREFIX_OWNERS = sorted(
    ((prefix, city) for city, prefixes in CITY_PREFIXES.items() for prefix in prefixes),
    key=lambda item: (-len(item[0]), item[0]),
)
_PROTECTED_GROUPS = {"央视频道", "央视", "中央频道", "CCTV", "卫视频道", "卫视", "省级频道", "省频道"}
_ATTRIBUTE = re.compile(
    r'''(?<!\S)(?P<key>[^\s=]+)\s*=\s*(?P<value>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\s]+)'''
)


@dataclass(frozen=True)
class Entry:
    line_index: int
    comma: int
    name: str
    group: str
    group_span: tuple[int, int] | None
    owner: str | None


@dataclass(frozen=True)
class Playlist:
    lines: tuple[str, ...]
    entries: tuple[Entry, ...]


def _separator(line: str, label: str, number: int) -> int:
    quote = None
    escaped = False
    for index, character in enumerate(line):
        if quote:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == quote:
                quote = None
        elif character in {'"', "'"}:
            quote = character
        elif character == ",":
            return index
    raise ValueError(f"{label}:{number}: EXTINF has no unquoted name separator")


def _owner(group: str, name: str, epg_name: str) -> str | None:
    current = group.strip()
    if current in CITY_NAMES_EN:
        return current
    if current == "莱芜":
        return "济南"
    if current in _PROTECTED_GROUPS:
        return None
    for candidate in (name.strip(), epg_name.strip()):
        if candidate.upper().startswith(("CCTV", "CGTN")) or "卫视" in candidate:
            continue
        for prefix, city in _PREFIX_OWNERS:
            if candidate.startswith(prefix):
                return city
    return None


def parse_playlist(path: Path) -> Playlist:
    """Validate complete EXTINF/URL pairs while retaining every original line."""
    if not path.is_file():
        raise FileNotFoundError(f"Missing root master playlist: {path}")
    try:
        text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError(f"Root master is not UTF-8: {path}") from error
    if not text.lstrip("\ufeff").strip():
        raise ValueError(f"Empty root master playlist: {path}")
    lines = tuple(text.splitlines(keepends=True))
    entries = []
    pending = None
    for index, line in enumerate(lines):
        value = line.strip()
        if index == 0:
            value = value.lstrip("\ufeff").lstrip()
        if value.startswith("#EXTINF:"):
            if pending is not None:
                raise ValueError(f"{path}:{index + 1}: EXTINF without its playback URL")
            comma = _separator(line, str(path), index + 1)
            attrs = {}
            group_span = None
            for match in _ATTRIBUTE.finditer(line[:comma]):
                key = match.group("key").lower()
                raw = match.group("value")
                quoted = raw[:1] in {'"', "'"}
                attrs[key] = raw[1:-1] if quoted else raw
                if key == "group-title":
                    if group_span is not None:
                        raise ValueError(f"{path}:{index + 1}: duplicate group-title attribute")
                    start, end = match.span("value")
                    group_span = (start + 1, end - 1) if quoted else (start, end)
            name = line[comma + 1:].rstrip("\r\n").strip()
            group = attrs.get("group-title", "")
            pending = Entry(index, comma, name, group, group_span,
                            _owner(group, name, attrs.get("tvg-name", "")))
        elif not value or value.startswith("#"):
            continue
        elif pending is None:
            raise ValueError(f"{path}:{index + 1}: playback URL without EXTINF")
        else:
            entries.append(pending)
            pending = None
    if pending is not None:
        raise ValueError(f"{path}:{pending.line_index + 1}: EXTINF without its playback URL")
    if not entries:
        raise ValueError(f"Root master contains no channels: {path}")
    return Playlist(lines, tuple(entries))


def render(playlist: Playlist, city: str) -> bytes:
    lines = list(playlist.lines)
    for entry in playlist.entries:
        if entry.owner == city:
            group = "山东频道"
        elif entry.owner and entry.group != "市级频道":
            group = "县级频道"
        else:
            continue
        if group == entry.group:
            continue
        line = lines[entry.line_index]
        if entry.group_span is None:
            insertion = len(line[:entry.comma].rstrip(" \t"))
            lines[entry.line_index] = line[:insertion] + f' group-title="{group}"' + line[insertion:]
        else:
            start, end = entry.group_span
            lines[entry.line_index] = line[:start] + group + line[end:]
    return "".join(lines).encode("utf-8")


def generate(root: Path = ROOT, output_dir: Path | None = None) -> dict:
    """Write 96 city variants; preflight all seven masters before any writes."""
    root = Path(root).resolve()
    output = root if output_dir is None else Path(output_dir).resolve()
    # No output file or directory is touched until all root inputs are valid.
    playlists = {stem: parse_playlist(root / f"{stem}.m3u") for stem in MASTERS}
    source_paths = {(root / f"{stem}.m3u").resolve()
                    for stem in (*MASTERS, "SDU-Unicast", "SDU-Multicast")}
    prepared = []
    summary = {"source_files": len(playlists), "generated_playlists": 0,
               "written_playlists": 0, "masters": {}}
    for stem, playlist in playlists.items():
        cities = (HUAWEI_CITIES if stem == "SDM-Multicast-Huawei" else
                  ZTE_CITIES if stem == "SDM-Multicast-ZTE" else tuple(CITY_NAMES_EN))
        paths = []
        for city in cities:
            relative = Path(stem) / f"{stem}-{CITY_NAMES_EN[city]}.m3u"
            target = output / relative
            if target.is_symlink() or target.resolve() in source_paths:
                raise ValueError(f"Refusing an output that aliases a root master: {target}")
            if target.is_file() and any(source.is_file() and target.samefile(source)
                                        for source in source_paths):
                raise ValueError(f"Refusing an output that aliases a root master: {target}")
            if target.exists() and not target.is_file():
                raise ValueError(f"City output is not a regular file: {target}")
            if target.parent.exists() and not target.parent.is_dir():
                raise ValueError(f"City output directory is not a directory: {target.parent}")
            prepared.append((target, render(playlist, city)))
            paths.append(relative.as_posix())
        summary["masters"][f"{stem}.m3u"] = {
            "entries": len(playlist.entries), "cities": list(cities), "playlists": paths,
        }
    for target, content in prepared:
        if target.is_file() and target.read_bytes() == content:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        summary["written_playlists"] += 1
    summary["generated_playlists"] = len(prepared)
    return summary


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args(argv)
    try:
        summary = generate(args.root, args.output_dir)
    except (OSError, ValueError) as error:
        parser.exit(2, f"{parser.prog}: error: {error}\n")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
