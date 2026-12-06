from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE_DIR = ROOT / "external" / "SDT-Source"
LOGO_DIR = ROOT / "logo"
LOGO_BASE_URL = "https://gh-proxy.org/https://raw.githubusercontent.com/sggc/SDU-IPTV-PRO/main/logo/"
EPG_URL = "https://gh-proxy.org/https://raw.githubusercontent.com/sggc/SD-EPG/main/EPG/sggc-desc.xml.gz"
RTP_PROXY_BASE_URL = "http://192.168.10.1:5140/rtp/"
SDT_FCC_SERVER = "150.138.8.132:8027"

CITY_NAMES = [
    "济南", "青岛", "淄博", "潍坊", "烟台", "威海", "日照", "临沂",
    "济宁", "泰安", "德州", "聊城", "滨州", "菏泽", "枣庄", "东营",
]
CITY_NAMES_EN = {
    "济南": "Jinan", "青岛": "Qingdao", "淄博": "Zibo", "潍坊": "Weifang",
    "烟台": "Yantai", "威海": "Weihai", "日照": "Rizhao", "临沂": "Linyi",
    "济宁": "Jining", "泰安": "Taian", "德州": "Dezhou", "聊城": "Liaocheng",
    "滨州": "Binzhou", "菏泽": "Heze", "枣庄": "Zaozhuang", "东营": "Dongying",
}
SOURCE_FILES = (
    "山东电信_按分类整理.m3u",
    "山东电信_华为_单播.m3u",
    "山东电信_华为_组播.m3u",
    "山东电信_华为_组播回看.m3u",
)
OUTPUTS = {
    "unicast": ("SDT-Unicast.m3u", "SDT-Unicast", "http"),
    "rtsp": ("SDT-Unicast-Rtsp.m3u", "SDT-Unicast-Rtsp", "rtsp"),
    "multicast": ("SDT-Multicast.m3u", "SDT-Multicast", "rtp"),
}
SUFFIXES = (
    "新闻综合", "经济生活", "海洋生活", "文化旅游", "经济科技", "综合频道",
    "新闻频道", "高清", "超清", "标清", "综合", "新闻", "生活", "公共",
    "文旅", "影视", "频道", "卫视", "高清版",
)
GENERIC_LOGO_WORDS = (
    "新闻", "综合", "生活", "公共", "民生", "频道", "电视", "卫视", "广电",
    "文旅", "经济", "影视", "高清", "超清", "标清", "有线", "QTV", "TV",
)
CITY_NAME_OVERRIDES = {"LZTV-1": "淄博"}
LOGO_NAME_ALIASES = {
    "LZTV-1": ("临淄TV-1", "淄博临淄1"),
    "山东广播电视台交通广播": ("山东交通广播",),
    "山东广播电视台经济广播": ("山东经济广播",),
    "山东齐鲁": ("齐鲁频道", "齐鲁频道高清"),
    "中国教育-1": ("中国教育1",),
    "中国教育-4": ("中国教育4",),
    "潍坊新闻": ("潍坊新闻综合", "潍坊1"),
    "都市剧场": ("济南都市",),
    "CCTV16-4K": ("CCTV16",),
    "济宁高新区": ("济宁高新",),
    "济南文旅体育": ("济南体育",),
    "山东海洋频道": ("海洋频道",),
}
CHANNEL_NAME_ALIASES = {
    "齐鲁频道": "山东齐鲁",
    "济南新闻": "济南新闻综合",
    "济南体育": "济南文旅体育",
    "济宁高新": "济宁高新区",
    "海洋频道": "山东海洋频道",
    "CCTV-4K": "CCTV4K",
    "CCTV16 4K": "CCTV16-4K",
}


@dataclass
class Channel:
    name: str
    url: str
    group: str
    source: str
    logo: str = ""
    city: str = ""


def parse_attributes(extinf: str) -> dict[str, str]:
    return {key: value for key, value in re.findall(r'([\w-]+)="([^"]*)"', extinf)}


def parse_m3u(path: Path) -> list[Channel]:
    channels: list[Channel] = []
    pending = ""
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if line.startswith("#EXTINF:"):
            pending = line
        elif pending and line and not line.startswith("#"):
            _, separator, display_name = pending.partition(",")
            attrs = parse_attributes(pending)
            name = attrs.get("tvg-name", display_name if separator else "").strip()
            if name:
                channels.append(Channel(
                    name=name,
                    url=line,
                    group=attrs.get("group-title", "").strip(),
                    source=path.name,
                    logo=attrs.get("tvg-logo", "").strip(),
                ))
            pending = ""
    return channels


def load_assets() -> tuple[dict[str, list[str]], dict[str, str]]:
    assets: dict[str, list[str]] = {}
    locality_owner: dict[str, set[str]] = {}
    for path in LOGO_DIR.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".svg"}:
            continue
        relative = path.relative_to(LOGO_DIR).as_posix()
        if relative.startswith(("山东已停用/", "山东已废弃/")):
            continue
        assets.setdefault(path.stem, []).append(relative)
        if path.parent.name == "山东":
            for city in CITY_NAMES:
                if path.stem.startswith(city):
                    locality = path.stem[len(city):]
                    if len(locality) >= 2 and not any(word in locality for word in GENERIC_LOGO_WORDS):
                        locality_owner.setdefault(locality, set()).add(city)
    unique_localities = {
        locality: next(iter(cities))
        for locality, cities in locality_owner.items()
        if len(cities) == 1
    }
    for files in assets.values():
        files.sort(key=lambda value: ("/山东/" not in f"/{value}", len(value), value))
    return assets, unique_localities


def collect_existing_logos() -> dict[str, str]:
    logo_map: dict[str, str] = {}
    paths = [ROOT / "SDT-Unicast.m3u", ROOT / "SDM-Unicast.m3u", ROOT / "SDM-Unicast-Rtsp.m3u"]
    paths.extend(DEFAULT_SOURCE_DIR / "maintained" / master for master, _, _ in OUTPUTS.values())
    for path in paths:
        if not path.exists():
            continue
        for channel in parse_m3u(path):
            if channel.logo:
                logo_map.setdefault(channel.name, channel.logo)
    return logo_map


def clean_name(name: str) -> str:
    value = re.sub(r"^\s*\d+[.、]\s*", "", name).strip()
    value = re.sub(r"^CCTV-(\d+)", r"CCTV\1", value, flags=re.IGNORECASE)
    value = re.sub(r"(?:超高清|高清版|超清|高清|标清)$", "", value).strip()
    if re.fullmatch(r"CCTV\d+-4K", value, flags=re.IGNORECASE):
        return value
    value = re.sub(r"-4K$", "4K", value, flags=re.IGNORECASE)
    return CHANNEL_NAME_ALIASES.get(value, value)


def owned_logo_path(logo: str) -> str:
    if not logo.startswith(LOGO_BASE_URL):
        return ""
    return logo[len(LOGO_BASE_URL):].split("?", 1)[0]


def has_usable_logo(channel: Channel, logo: str, assets: dict[str, list[str]]) -> bool:
    relative = owned_logo_path(logo)
    active_assets = {asset for paths in assets.values() for asset in paths}
    if relative not in active_assets:
        return False
    return not channel.city or relative.startswith("山东/")


def name_variants(name: str) -> list[str]:
    variants: list[str] = []
    current = clean_name(name)
    while current and current not in variants:
        variants.append(current)
        matched = next((suffix for suffix in SUFFIXES if current.endswith(suffix) and len(current) > len(suffix)), "")
        if not matched:
            break
        current = current[:-len(matched)]
    if name.endswith("高清"):
        variants.append(clean_name(name[:-2]))
    return list(dict.fromkeys(variants))


def infer_city(name: str, group: str, localities: dict[str, str]) -> str:
    if group in CITY_NAMES:
        return group
    normalized = clean_name(name)
    if normalized in CITY_NAME_OVERRIDES:
        return CITY_NAME_OVERRIDES[normalized]
    for city in sorted(CITY_NAMES, key=len, reverse=True):
        if normalized.startswith(city):
            return city
    if normalized.startswith("QTV"):
        return "青岛"
    for locality in sorted(localities, key=len, reverse=True):
        if normalized.startswith(locality):
            return localities[locality]
    return ""


def normalize_channel(channel: Channel, localities: dict[str, str]) -> Channel:
    name = clean_name(channel.name)
    city = infer_city(name, channel.group, localities)
    group = channel.group or "其他频道"
    if name == "山东齐鲁":
        group = "山东频道"
    if group not in CITY_NAMES and group != "市级频道" and city:
        group = city
    return Channel(name, channel.url, group, channel.source, channel.logo, city)


def find_logo(channel: Channel, assets: dict[str, list[str]], old_logos: dict[str, str]) -> str:
    aliases = LOGO_NAME_ALIASES.get(clean_name(channel.name), ())
    variants = name_variants(channel.name)
    for alias in aliases:
        variants.extend(name_variants(alias))
    for variant in dict.fromkeys(variants):
        old_logo = old_logos.get(variant, "")
        if old_logo and has_usable_logo(channel, old_logo, assets):
            return old_logo

    candidates = list(variants)
    if channel.name.startswith("山东"):
        candidates.extend(name_variants(channel.name[2:]))
    if channel.city:
        for variant in variants:
            remainder = variant[len(channel.city):] if variant.startswith(channel.city) else variant
            if remainder:
                candidates.extend((channel.city + remainder, remainder))
        for stem in assets:
            if stem.startswith(channel.city):
                locality = stem[len(channel.city):]
                if locality and any(variant.startswith(locality) or locality.startswith(variant) for variant in candidates):
                    candidates.append(stem)

    for candidate in dict.fromkeys(candidates):
        matching_assets = assets.get(candidate, [])
        if channel.city:
            matching_assets = [asset for asset in matching_assets if asset.startswith("山东/")]
        if matching_assets:
            return LOGO_BASE_URL + matching_assets[0]
        prefix_matches = [
            stem for stem, paths in assets.items()
            if stem.startswith(candidate) and len(stem) - len(candidate) <= 4
            and (not channel.city or any(path.startswith("山东/") for path in paths))
        ]
        if len(prefix_matches) == 1:
            return LOGO_BASE_URL + assets[prefix_matches[0]][0]

    if channel.city:
        for candidate in (channel.city, channel.city + "频道"):
            if candidate in assets:
                return LOGO_BASE_URL + assets[candidate][0]
    if any(token in channel.name.upper() for token in ("4K", "8K", "UHD")) and "8K-UHD" in assets:
        return LOGO_BASE_URL + assets["8K-UHD"][0]
    return ""


def mode_for(url: str) -> str:
    scheme = urlsplit(url).scheme.lower()
    if scheme in {"http", "https"}:
        return "unicast"
    if scheme == "rtsp":
        return "rtsp"
    if scheme in {"rtp", "udp", "igmp"}:
        return "multicast"
    return ""


def load_sources(source_dir: Path, localities: dict[str, str]) -> tuple[dict[str, list[Channel]], int]:
    missing = [name for name in SOURCE_FILES if not (source_dir / name).is_file()]
    if missing:
        raise FileNotFoundError("Missing source playlist(s): " + ", ".join(missing))

    by_mode: dict[str, list[Channel]] = {key: [] for key in OUTPUTS}
    keys: dict[str, set[tuple[str, str]]] = {key: set() for key in OUTPUTS}
    parsed_count = 0
    for source_name in SOURCE_FILES:
        for raw_channel in parse_m3u(source_dir / source_name):
            parsed_count += 1
            mode = mode_for(raw_channel.url)
            if not mode:
                continue
            channel = normalize_channel(raw_channel, localities)
            key = (channel.name, channel.url)
            if key not in keys[mode]:
                keys[mode].add(key)
                by_mode[mode].append(channel)
            else:
                existing = next(item for item in by_mode[mode] if (item.name, item.url) == key)
                if existing.group == "其他频道" and channel.group != "其他频道":
                    existing.group = channel.group
                    existing.city = channel.city
    return by_mode, parsed_count


def mobile_channel_order() -> dict[str, int]:
    mobile_playlist = ROOT / "SDM-Unicast.m3u"
    if not mobile_playlist.is_file():
        raise FileNotFoundError(f"Mobile ordering playlist not found: {mobile_playlist}")
    order: dict[str, int] = {}
    for index, channel in enumerate(parse_m3u(mobile_playlist)):
        order.setdefault(clean_name(channel.name), index)
    return order


def sort_channels_like_mobile(channels: list[Channel], order: dict[str, int]) -> list[Channel]:
    fallback = len(order)
    return [
        channel
        for _, channel in sorted(
            enumerate(channels),
            key=lambda item: (order.get(clean_name(item[1].name), fallback + item[0]), item[0]),
        )
    ]


def build_replay_index(channels_by_mode: dict[str, list[Channel]]) -> dict[str, dict[str, list[Channel]]]:
    index: dict[str, dict[str, list[Channel]]] = {"unicast": {}, "rtsp": {}}
    for mode in ("unicast", "rtsp"):
        for channel in channels_by_mode[mode]:
            index[mode].setdefault(clean_name(channel.name), []).append(channel)
    return index


def find_replay_channel(channel: Channel, replay_index: dict[str, dict[str, list[Channel]]]) -> Channel | None:
    identity = clean_name(channel.name)
    for mode in ("unicast", "rtsp"):
        matches = replay_index[mode].get(identity, [])
        if matches:
            return next((candidate for candidate in matches if candidate.city == channel.city), matches[0])
    return None


def multicast_proxy_url(url: str) -> str:
    parsed = urlsplit(url)
    endpoint = f"{parsed.netloc}{parsed.path}".strip("/")
    if not endpoint or parsed.scheme.lower() not in {"rtp", "udp", "igmp"}:
        raise ValueError(f"Unsupported multicast URL: {url}")
    return f"{RTP_PROXY_BASE_URL}{endpoint}?fcc={SDT_FCC_SERVER}"


def catchup_source(channel: Channel, mode: str) -> str:
    if mode == "unicast":
        joiner = "&" if "?" in channel.url else "?"
        return f'{channel.url}{joiner}startTime=${{(b)10}}&endTime=${{(e)10}}'
    if mode == "rtsp":
        joiner = "&" if "?" in channel.url else "?"
        return f'{joiner}playseek=${{(b)yyyyMMddHHmmss}}-${{(e)yyyyMMddHHmmss}}'
    return ""


def extinf(
    channel: Channel,
    group: str,
    mode: str,
    replay_index: dict[str, dict[str, list[Channel]]] | None = None,
) -> str:
    fields = [f'tvg-name="{channel.name}"']
    if channel.logo:
        fields.append(f'tvg-logo="{channel.logo}"')
    if mode == "unicast":
        fields.extend((
            'catchup="default"',
            f'catchup-source="{catchup_source(channel, mode)}"',
            'catchup-days="7"',
            'tvg-shift="0"',
        ))
    elif mode == "rtsp":
        fields.extend((
            'catchup="append"',
            f'catchup-source="{catchup_source(channel, mode)}"',
        ))
    elif mode == "multicast" and replay_index:
        replay = find_replay_channel(channel, replay_index)
        replay_mode = mode_for(replay.url) if replay else ""
        if replay and replay_mode == "unicast":
            fields.extend((
                'catchup="default"',
                f'catchup-source="{catchup_source(replay, replay_mode)}"',
                'catchup-days="7"',
                'tvg-shift="0"',
            ))
        elif replay and replay_mode == "rtsp":
            fields.extend((
                'catchup="append"',
                f'catchup-source="{catchup_source(replay, replay_mode)}"',
            ))
    fields.append(f'group-title="{group}"')
    return f'#EXTINF:-1 {" ".join(fields)},{channel.name}'


def city_group(channel: Channel, city: str) -> str:
    if channel.group == "市级频道":
        return channel.group
    if channel.city:
        return "山东频道" if channel.city == city else "县级频道"
    return channel.group or "其他频道"


def render_playlist(
    channels: list[Channel],
    mode: str,
    city: str = "",
    replay_index: dict[str, dict[str, list[Channel]]] | None = None,
) -> str:
    lines = [f'#EXTM3U url-tvg="{EPG_URL}"']
    for channel in channels:
        group = city_group(channel, city) if city else channel.group
        url = multicast_proxy_url(channel.url) if mode == "multicast" else channel.url
        lines.extend((extinf(channel, group, mode, replay_index), url))
    return "\n".join(lines) + "\n"


def write_outputs(
    channels_by_mode: dict[str, list[Channel]],
    output_dir: Path,
    replay_index: dict[str, dict[str, list[Channel]]],
) -> dict[str, int]:
    counts: dict[str, int] = {}
    for mode, (master_name, city_dir_name, _) in OUTPUTS.items():
        channels = channels_by_mode[mode]
        if not channels:
            raise ValueError(f"No {mode} channels were parsed from the source snapshots")
        (output_dir / master_name).write_text(
            render_playlist(channels, mode, replay_index=replay_index), encoding="utf-8", newline="\n"
        )
        city_dir = output_dir / city_dir_name
        city_dir.mkdir(parents=True, exist_ok=True)
        counts[mode] = len(channels)
        for city in CITY_NAMES:
            path = city_dir / f"{master_name[:-4]}-{CITY_NAMES_EN[city]}.m3u"
            path.write_text(
                render_playlist(channels, mode, city, replay_index), encoding="utf-8", newline="\n"
            )
    return counts


def validate_outputs(
    channels_by_mode: dict[str, list[Channel]],
    output_dir: Path,
    replay_index: dict[str, dict[str, list[Channel]]],
) -> tuple[int, list[str], list[str]]:
    entry_count = 0
    missing_logos: list[str] = []
    missing_replays: list[str] = []
    for mode, (master_name, city_dir_name, _) in OUTPUTS.items():
        expected = len(channels_by_mode[mode])
        paths = [output_dir / master_name]
        paths.extend(
            output_dir / city_dir_name / f"{master_name[:-4]}-{CITY_NAMES_EN[city]}.m3u"
            for city in CITY_NAMES
        )
        expected_protocol = "unicast" if mode == "multicast" else mode
        for path in paths:
            lines = path.read_text(encoding="utf-8").splitlines()
            entries = [line for line in lines if line.startswith("#EXTINF:")]
            streams = [line for line in lines if line.strip() and not line.startswith("#")]
            if len(entries) != expected or len(streams) != expected:
                raise ValueError(f"{path}: expected {expected} entries and URLs; found {len(entries)} entries and {len(streams)} URLs")
            if any(mode_for(url) != expected_protocol for url in streams):
                raise ValueError(f"{path}: contains a URL from the wrong playback protocol")
            if mode == "multicast" and any(
                not url.startswith(RTP_PROXY_BASE_URL) or f"?fcc={SDT_FCC_SERVER}" not in url
                for url in streams
            ):
                raise ValueError(f"{path}: multicast URL is missing the HTTP proxy or FCC endpoint")
            if path == paths[0]:
                for channel, line in zip(channels_by_mode[mode], entries):
                    attrs = parse_attributes(line)
                    logo = attrs.get("tvg-logo", "")
                    if not logo:
                        missing_logos.append(f"{path.name}: {channel.name}")
                    if not logo.startswith(LOGO_BASE_URL):
                        raise ValueError(f"{path}: logo is outside this repository for {channel.name}")
                    logo_path = owned_logo_path(logo)
                    if logo_path.startswith(("山东已停用/", "山东已废弃/")):
                        raise ValueError(f"{path}: disabled Shandong logo path for {channel.name}")
                    if channel.city and not logo_path.startswith("山东/"):
                        raise ValueError(f"{path}: local Shandong channel logo is not in logo/山东 for {channel.name}")
                    if mode == "multicast" and find_replay_channel(channel, replay_index) is None:
                        missing_replays.append(channel.name)
                    elif mode == "multicast" and not attrs.get("catchup-source"):
                        raise ValueError(f"{path}: replay source missing for {channel.name}")
        entry_count += expected * len(paths)
    return entry_count, missing_logos, sorted(set(missing_replays))


def main() -> int:
    parser = argparse.ArgumentParser(description="Format Shandong Telecom playlists and generate city variants.")
    parser.add_argument("--source-dir", type=Path, default=DEFAULT_SOURCE_DIR)
    parser.add_argument("--output-dir", type=Path, default=ROOT)
    args = parser.parse_args()

    maintained = args.source_dir / "maintained"
    if args.source_dir.name == "maintained":
        maintained = args.source_dir
    if maintained.is_dir():
        try:
            from . import align_sdt_with_mobile as alignment
        except ImportError:
            import align_sdt_with_mobile as alignment
        summary = alignment.generate(maintained, args.output_dir)
        print("Aligned maintained Telecom entries: " + ", ".join(
            f"{mode}={counts['entries']}" for mode, counts in summary["modes"].items()
        ))
        return 0

    assets, localities = load_assets()
    old_logos = collect_existing_logos()
    channels_by_mode, parsed_count = load_sources(args.source_dir, localities)
    for channels in channels_by_mode.values():
        for channel in channels:
            if not has_usable_logo(channel, channel.logo, assets):
                channel.logo = find_logo(channel, assets, old_logos)

    order = mobile_channel_order()
    for mode in channels_by_mode:
        channels_by_mode[mode] = sort_channels_like_mobile(channels_by_mode[mode], order)
    replay_index = build_replay_index(channels_by_mode)
    counts = write_outputs(channels_by_mode, args.output_dir, replay_index)
    generated_entries, missing_logos, missing_replays = validate_outputs(
        channels_by_mode, args.output_dir, replay_index
    )
    print(f"Parsed source entries: {parsed_count}")
    print(f"Unique playback entries: HTTP={counts['unicast']}, RTSP={counts['rtsp']}, multicast={counts['multicast']}")
    replay_modes = Counter(
        mode_for(replay.url) if (replay := find_replay_channel(channel, replay_index)) else "missing"
        for channel in channels_by_mode["multicast"]
    )
    print(f"Multicast replay sources: HTTP={replay_modes['unicast']}, RTSP fallback={replay_modes['rtsp']}, missing={replay_modes['missing']}")
    print(f"Generated master and 16-city playlists: {generated_entries} entries across all files")
    print(f"Channel order: SDM-Unicast.m3u ({len(order)} reference channels)")
    local_counts = Counter(
        channel.city
        for channel in channels_by_mode["unicast"]
        if channel.city and channel.group != "市级频道"
    )
    print("HTTP local/county channels by city:")
    for city in CITY_NAMES:
        print(f"  {city}: {local_counts.get(city, 0)}")
    if missing_logos:
        print(f"Logo review required for {len(missing_logos)} entries: {', '.join(missing_logos[:20])}")
    else:
        print("Logo check: every generated channel has a tvg-logo")
    if missing_replays:
        print(f"No matching HTTP/RTSP replay entry: {', '.join(missing_replays)}")
    else:
        print("Multicast replay check: every channel uses HTTP replay or RTSP fallback")
    for mode, (_, city_dir_name, _) in OUTPUTS.items():
        print(f"  {city_dir_name}: {len(CITY_NAMES)} city files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
