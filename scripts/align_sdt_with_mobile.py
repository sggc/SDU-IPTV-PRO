from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import urlsplit

try:
    from . import generate_sdm_multicast as mobile
    from . import generate_sdt_telecom as telecom
    from .generate_sdm_unicast import CITY_CHANNELS
except ImportError:
    import generate_sdm_multicast as mobile
    import generate_sdt_telecom as telecom
    from generate_sdm_unicast import CITY_CHANNELS

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE_DIR = ROOT / "external" / "SDT-Source"
MASTERS = {mode: values[0] for mode, values in telecom.OUTPUTS.items()}
REFERENCE_FILES = ("SDM-Unicast.m3u", "SDM-Unicast-Rtsp.m3u")
# These two Telecom labels are absent from the shared alias table; HTTP is authoritative.
SEMANTIC_ALIASES = {"济宁高新区": "济宁高新", "山东海洋频道": "海洋频道"}


@dataclass(frozen=True)
class Entry:
    extinf: str
    url: str
    leading: tuple[str, ...] = ()
    options: tuple[str, ...] = ()

    @property
    def name(self) -> str:
        return split_extinf(self.extinf)[1].strip()

    @property
    def attrs(self) -> dict[str, str]:
        return telecom.parse_attributes(split_extinf(self.extinf)[0])

    @property
    def group(self) -> str:
        return self.attrs.get("group-title", "")


@dataclass(frozen=True)
class Playlist:
    header: tuple[str, ...]
    entries: tuple[Entry, ...]
    footer: tuple[str, ...] = ()


@dataclass
class Reference:
    entries: tuple[Entry, ...]
    names: dict[str, str]
    ranks: dict[str, int]
    origins: dict[str, str]
    cities: dict[str, str]
    hashes: dict[str, str]


@dataclass(frozen=True)
class Aligned:
    entry: Entry
    source_index: int
    original_name: str
    key: str
    city: str
    rank: int | None
    placement: str


def split_extinf(line: str) -> tuple[str, str]:
    quoted = False
    for index, char in enumerate(line):
        if char == '"':
            quoted = not quoted
        elif char == "," and not quoted:
            return line[:index], line[index + 1:]
    raise ValueError(f"EXTINF has no display-name separator: {line}")


def parse_text(text: str, label: str = "playlist") -> Playlist:
    entries: list[Entry] = []
    header: tuple[str, ...] = ()
    buffered: list[str] = []
    pending = ""
    leading: tuple[str, ...] = ()
    options: list[str] = []
    for number, raw in enumerate(text.lstrip("\ufeff").splitlines(), 1):
        line = raw.strip()
        if line.startswith("#EXTINF:"):
            if pending:
                raise ValueError(f"{label}:{number}: unpaired EXTINF")
            if not entries:
                header = tuple(buffered)
                leading = ()
            else:
                leading = tuple(buffered)
            buffered = []
            pending, options = raw, []
            if not split_extinf(pending)[1].strip():
                raise ValueError(f"{label}:{number}: empty display name")
        elif line and not line.startswith("#"):
            if not pending:
                raise ValueError(f"{label}:{number}: URL without EXTINF")
            entries.append(Entry(pending, raw, leading, tuple(options)))
            pending = ""
        elif pending:
            options.append(raw)
        else:
            buffered.append(raw)
    if pending:
        raise ValueError(f"{label}: unpaired EXTINF at EOF")
    if not entries or not header or not header[0].startswith("#EXTM3U"):
        raise ValueError(f"{label}: expected an EXTM3U header and playback entries")
    return Playlist(header, tuple(entries), tuple(buffered))


def parse_playlist(path: Path) -> Playlist:
    return parse_text(path.read_text(encoding="utf-8-sig"), str(path))


def semantic_key(name: str) -> str:
    key = mobile.normalize(name)
    return SEMANTIC_ALIASES.get(key, key)


def replace_attribute(prefix: str, key: str, value: str) -> str:
    if any(char in value for char in ('"', "\r", "\n")):
        raise ValueError(f"Invalid {key} attribute value: {value!r}")
    pattern = re.compile(r'(?<![\w-])' + re.escape(key) + r'="([^"]*)"')
    matches = list(pattern.finditer(prefix))
    if len(matches) > 1:
        raise ValueError(f"Duplicate {key} attribute: {prefix}")
    if not matches:
        return prefix + f' {key}="{value}"'
    match = matches[0]
    return prefix[:match.start(1)] + value + prefix[match.end(1):]


def rename_entry(entry: Entry, name: str) -> Entry:
    prefix, _ = split_extinf(entry.extinf)
    return replace(entry, extinf=replace_attribute(prefix, "tvg-name", name) + "," + name)


def change_group(entry: Entry, group: str) -> Entry:
    prefix, display = split_extinf(entry.extinf)
    return replace(entry, extinf=replace_attribute(prefix, "group-title", group) + "," + display)


def record_multiset(entries: tuple[Entry, ...] | list[Entry]) -> Counter:
    # Mask only the mutable name value; all other original EXTINF bytes stay significant.
    return Counter((entry.url, re.sub(r'(?<![\w-])tvg-name="[^"]*"', 'tvg-name=""',
                                    split_extinf(entry.extinf)[0])) for entry in entries)


def maintained_dir(source_dir: Path) -> Path:
    nested = source_dir / "maintained"
    candidate = nested if nested.is_dir() else source_dir
    missing = [name for name in MASTERS.values() if not (candidate / name).is_file()]
    if missing:
        raise FileNotFoundError("Missing maintained playlists: " + ", ".join(missing)
                                + "; capture the current complete masters with --capture-current")
    return candidate


def capture_current(current_dir: Path, source_dir: Path) -> Path:
    target = source_dir if source_dir.name == "maintained" else source_dir / "maintained"
    payloads = {}
    for name in MASTERS.values():
        payload = (current_dir / name).read_bytes()
        parse_text(payload.decode("utf-8-sig"), name)
        destination = target / name
        if destination.is_symlink() or (destination.exists() and destination.read_bytes() != payload):
            raise FileExistsError(f"Existing maintained input differs; preserved: {destination}")
        payloads[name] = payload
    target.mkdir(parents=True, exist_ok=True)
    for name, payload in payloads.items():
        destination = target / name
        if not destination.exists():
            with destination.open("xb") as stream:
                stream.write(payload)
    return target


def city_owners() -> dict[str, str]:
    owners = {semantic_key(name): city for city, names in CITY_CHANNELS.items() for name in names}
    owners.update({semantic_key(name): city for name, city in mobile.CITY_OVERRIDES.items()})
    return owners


def infer_city(entry: Entry, owners: dict[str, str], localities: dict[str, str]) -> str:
    return owners.get(semantic_key(entry.name), "") or telecom.infer_city(entry.name, entry.group, localities)


def load_reference(reference_dir: Path, localities: dict[str, str]) -> Reference:
    names: dict[str, str] = {}
    ranks: dict[str, int] = {}
    origins: dict[str, str] = {}
    cities: dict[str, str] = {}
    hashes: dict[str, str] = {}
    http_entries: tuple[Entry, ...] = ()
    owners = city_owners()
    for filename in REFERENCE_FILES:
        path = reference_dir / filename
        if not path.is_file() and filename == REFERENCE_FILES[1]:
            continue
        playlist = parse_playlist(path)
        hashes[filename] = hashlib.sha256(path.read_bytes()).hexdigest()
        if filename == REFERENCE_FILES[0]:
            http_entries = playlist.entries
        for index, entry in enumerate(playlist.entries):
            key = semantic_key(entry.name)
            names.setdefault(key, entry.name)
            origins.setdefault(key, filename)
            cities.setdefault(key, infer_city(entry, owners, localities))
            if filename == REFERENCE_FILES[0]:
                ranks.setdefault(key, index)
    return Reference(http_entries, names, ranks, origins, cities, hashes)


def insertion_point(index: int, entry: Entry, city: str, source: tuple[Entry, ...],
                    reference: Reference) -> tuple[int, int, str]:
    name = semantic_key(entry.name)
    if "卫视" in name and name.endswith("4K"):
        base = semantic_key(name[:-2].rstrip("-"))
        if base in reference.ranks:
            return reference.ranks[base], 1, "satellite-4k-adjacent"
    if city:
        municipal = entry.group == "市级频道"
        candidates = [position for position, other in enumerate(reference.entries)
                      if reference.cities.get(semantic_key(other.name)) == city
                      and (other.group == "市级频道") == municipal]
        if candidates:
            return max(candidates), 1, "city-category:" + city
    candidates = [position for position, other in enumerate(reference.entries) if other.group == entry.group]
    if candidates:
        return max(candidates), 1, "original-group:" + entry.group
    peers = [(position, reference.ranks[semantic_key(other.name)]) for position, other in enumerate(source)
             if other.group == entry.group and semantic_key(other.name) in reference.ranks]
    previous = [(position, rank) for position, rank in peers if position < index]
    if previous:
        return previous[-1][1], 1, "previous-group-peer"
    if peers:
        return peers[0][1], -1, "next-group-peer"
    return len(reference.entries), 1, "unclassified-tail"


def align_playlist(source: Playlist, reference: Reference, localities: dict[str, str]) -> list[Aligned]:
    owners = city_owners()
    result = []
    for index, entry in enumerate(source.entries):
        key = semantic_key(entry.name)
        name = reference.names.get(key, entry.name)
        renamed = rename_entry(entry, name)
        city = infer_city(renamed, owners, localities) or infer_city(entry, owners, localities)
        rank = reference.ranks.get(key)
        if rank is None:
            anchor, side, placement = insertion_point(index, entry, city, source.entries, reference)
        else:
            anchor, side, placement = rank, 0, "mobile-http"
        row = Aligned(renamed, index, entry.name, key, city, rank, placement)
        result.append(((anchor, side, index), row))
    return [row for _, row in sorted(result, key=lambda pair: pair[0])]


def render(source: Playlist, rows: list[Aligned], city: str = "") -> str:
    lines = list(source.header)
    for row in rows:
        entry = row.entry
        if city:
            channel = telecom.Channel(entry.name, entry.url, entry.group, "maintained", city=row.city)
            entry = change_group(entry, telecom.city_group(channel, city))
        lines.extend((*entry.leading, entry.extinf, *entry.options, entry.url))
    lines.extend(source.footer)
    return "\n".join(lines) + "\n"


def validate_master(source: Playlist, output: Playlist, reference: Reference) -> None:
    if record_multiset(source.entries) != record_multiset(output.entries):
        raise ValueError("Playback record multiset changed beyond names/order")
    ranks = []
    for entry in output.entries:
        key = semantic_key(entry.name)
        if entry.name != reference.names.get(key, entry.name) or entry.attrs.get("tvg-name") != entry.name:
            raise ValueError(f"Noncanonical channel name: {entry.name}")
        if key in reference.ranks:
            ranks.append(reference.ranks[key])
    if ranks != sorted(ranks):
        raise ValueError("Shared channels differ from the Mobile HTTP relative order")


def validate_city(master: Playlist, city_playlist: Playlist, rows: list[Aligned], city: str) -> None:
    if len(city_playlist.entries) != len(master.entries):
        raise ValueError(f"Wrong city entry count: {city}")
    for expected, actual, row in zip(master.entries, city_playlist.entries, rows):
        channel = telecom.Channel(expected.name, expected.url, expected.group, "maintained", city=row.city)
        if actual != change_group(expected, telecom.city_group(channel, city)):
            raise ValueError(f"City output changed fields beyond group-title: {city}: {expected.name}")


def write_reports(report_dir: Path, summary: dict, audit: list[dict]) -> None:
    report_dir.mkdir(parents=True, exist_ok=True)
    fields = ["mode", "source_index", "output_index", "original_name", "name", "semantic_key",
              "reference_playlist", "reference_rank", "group", "city", "placement", "url"]
    with (report_dir / "name-order.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(audit)
    (report_dir / "name-order.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                                encoding="utf-8", newline="\n")
    lines = ["# 山东电信频道命名与排序对齐", "",
             "以移动HTTP主清单的真实显示名和相对顺序为准，RTSP仅补充HTTP缺少的规范名。",
             "语义键复用移动组播生成器的别名表；4K与高清保持独立。", "",
             "完整输入为 external/SDT-Source/maintained/ 下三份维护版存档。",
             "按原记录多重集校验，保留URL、logo、resolution、原分组、回看和FCC等全部非名称字段；共享URL逐条保留。", "",
             "| 模式 | 输入/输出条数 | 改名 | 位置改变 | 移动HTTP匹配 | 4K | 唯一URL |", "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for mode, counts in summary["modes"].items():
        lines.append(f"| {mode} | {counts['entries']} | {counts['renamed']} | {counts['reordered']} | {counts['http_matches']} | {counts['four_k']} | {counts['unique_urls']} |")
    unmatched = sorted({name for counts in summary["modes"].values() for name in counts["telecom_only"]})
    lines.extend(["", "改名与位置改变均相对维护输入存档逐条统计。"])
    if unmatched:
        lines.extend(["", "当前移动两主表缺少以下频道，保留电信原显示名：" + "、".join(unmatched)
                      + "。日后参考出现同义频道时再取其真实显示名。"])
    lines.extend(["", "每种模式生成16地市，共48份；城市版继承主表顺序与参数，仅按原有 city_group 规则替换 group-title。",
                  "市级频道保持原组，本市县级归山东频道，其他城市县级归县级频道。临淄归淄博、龙口归烟台、莱钢归济南。", "",
                  "电信独有台按原分组及地市靠相应类别插入；独有卫视4K可邻近对应卫视，不影响共享频道的移动HTTP相对顺序。", "",
                  "HTTP主表保留原有HTTP/HLS与RTSP 4K备选混排；RTSP的共享地址维持输入现状。本次进行离线结构校验，播放连通性未测试。", "",
                  "```text", "python scripts/align_sdt_with_mobile.py", "python scripts/generate_sdt_telecom.py",
                  "python -m unittest scripts.test_align_sdt_with_mobile scripts.test_generate_sdt_telecom", "```", "",
                  "首次建立存档使用 --capture-current；已有内容不同的存档会原样保留并报错。",
                  "后续手工维护先更新 maintained 存档，再运行默认入口；重复生成使用同一输入且结果确定。", "",
                  "逐条源位置、新位置和改名见 name-order.csv；输入与移动参考的SHA-256及验证结果见 name-order.json。", ""])
    (report_dir / "name-order.md").write_text("\n".join(lines), encoding="utf-8", newline="\n")


def generate(source_dir: Path = DEFAULT_SOURCE_DIR, output_dir: Path = ROOT,
             reference_dir: Path = ROOT) -> dict:
    input_dir = maintained_dir(source_dir)
    sources = {mode: parse_playlist(input_dir / name) for mode, name in MASTERS.items()}
    if any((output_dir / name).resolve() == (input_dir / name).resolve() for name in MASTERS.values()):
        raise ValueError("Output masters must be separate from maintained inputs")
    _, localities = telecom.load_assets()
    reference = load_reference(reference_dir, localities)
    all_rows = {mode: align_playlist(source, reference, localities) for mode, source in sources.items()}
    rendered = {mode: render(sources[mode], rows) for mode, rows in all_rows.items()}
    # Validate every complete master before writing any output.
    for mode, text in rendered.items():
        validate_master(sources[mode], parse_text(text, MASTERS[mode]), reference)
    output_dir.mkdir(parents=True, exist_ok=True)
    audit = []
    summary = {"reference": reference.hashes, "inputs": {}, "modes": {}, "city_playlists": 48,
               "validation": {"record_multisets_preserved": True, "mobile_http_order_monotonic": True,
                              "city_group_only": True}, "playback_tested": False}
    for mode, rows in all_rows.items():
        name = MASTERS[mode]
        path = output_dir / name
        path.write_text(rendered[mode], encoding="utf-8", newline="\n")
        master = parse_playlist(path)
        validate_master(sources[mode], master, reference)
        city_dir = output_dir / Path(name).stem
        city_dir.mkdir(parents=True, exist_ok=True)
        for city, english in telecom.CITY_NAMES_EN.items():
            city_path = city_dir / f"{Path(name).stem}-{english}.m3u"
            city_path.write_text(render(sources[mode], rows, city), encoding="utf-8", newline="\n")
            validate_city(master, parse_playlist(city_path), rows, city)
        summary["inputs"][name] = hashlib.sha256((input_dir / name).read_bytes()).hexdigest()
        summary["modes"][mode] = {"entries": len(rows), "renamed": sum(row.original_name != row.entry.name for row in rows),
                                  "reordered": sum(position != row.source_index for position, row in enumerate(rows)),
                                  "http_matches": sum(row.rank is not None for row in rows),
                                  "four_k": sum("4K" in row.entry.name.upper() for row in rows),
                                  "unique_urls": len({row.entry.url for row in rows}),
                                  "protocols": dict(sorted(Counter(urlsplit(row.entry.url).scheme for row in rows).items())),
                                  "telecom_only": [row.entry.name for row in rows if row.key not in reference.names]}
        for position, row in enumerate(rows):
            audit.append({"mode": mode, "source_index": row.source_index + 1, "output_index": position + 1,
                          "original_name": row.original_name, "name": row.entry.name, "semantic_key": row.key,
                          "reference_playlist": reference.origins.get(row.key, ""),
                          "reference_rank": row.rank + 1 if row.rank is not None else "",
                          "group": row.entry.group, "city": row.city, "placement": row.placement, "url": row.entry.url})
    write_reports(output_dir / "reports" / "SDT", summary, audit)
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Align complete maintained Telecom playlists with Mobile names and order.")
    parser.add_argument("--source-dir", type=Path, default=DEFAULT_SOURCE_DIR)
    parser.add_argument("--output-dir", type=Path, default=ROOT)
    parser.add_argument("--reference-dir", type=Path, default=ROOT)
    parser.add_argument("--capture-current", action="store_true", help="Archive current output masters without overwriting different inputs.")
    args = parser.parse_args()
    if args.capture_current:
        capture_current(args.output_dir, args.source_dir)
    summary = generate(args.source_dir, args.output_dir, args.reference_dir)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
