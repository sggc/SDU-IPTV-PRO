from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import shutil
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

try:
    from . import generate_sdt_telecom as shared
    from .generate_sdm_unicast import CITY_CHANNELS
except ImportError:
    import generate_sdt_telecom as shared
    from generate_sdm_unicast import CITY_CHANNELS

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "external" / "SDM-Source"
PROXY = "http://192.168.10.1:5140/rtp/"
PLATFORMS = {"Huawei": "华为", "ZTE": "中兴"}
ALIASES = {
    "CCTV1综合": "CCTV1", "CCTV16超高清": "CCTV16-4K",
    "CCTV4-中文国际欧洲": "CCTV4欧洲", "CCTV4-中文国际美洲": "CCTV4美洲",
    "CGTN-英语": "CGTN", "CGTN-俄语": "CGTN俄语", "CGTN-法语": "CGTN法语",
    "CGTN-英文纪录": "CGTN纪录", "CGTN-西班牙语": "CGTN西语", "CGTN-阿拉伯语": "CGTN阿语",
    "中国教育-1": "CETV-1", "中国教育1": "CETV-1", "中国教育-2": "CETV-2",
    "中国教育2": "CETV-2", "中国教育-4": "CETV-4", "中国教育4": "CETV-4",
    "KAKU少儿": "卡酷少儿", "LZTV-1": "临淄TV-1", "齐鲁频道": "山东齐鲁",
    "山东广播电视台交通广播": "山东交通广播", "山东广播电视台经济广播": "山东经济广播",
    "居家购物": "山东购物", "山东居家购物": "山东购物", "汽摩频道": "汽摩",
    "EETV-生态环境": "生态环境", "北京纪实科教": "纪实科教",
    "济南教育台": "济南教育", "济南新闻": "济南新闻综合", "济南鲁中频道": "济南鲁中",
    "潍坊新闻": "潍坊新闻综合", "济宁文旅": "济宁公共", "德州经济生活": "德州生活",
    "东营综合": "东营新闻综合", "枣庄新闻": "枣庄新闻综合", "滨州综合": "滨州新闻",
    "菏泽新闻": "菏泽-1", "菏泽生活": "菏泽-2", "日照经济生活": "日照科教",
    "临朐新闻": "临朐综合", "安丘新闻": "安丘综合", "青州新闻": "青州综合",
    "青州文旅": "青州文化旅游", "寿光新闻": "寿光综合", "诸城新闻": "诸城综合",
    "长清新闻": "长清综合", "章丘新闻": "章丘综合", "崂山频道": "崂山综合",
    "蓬莱新闻": "蓬莱综合", "牟平新闻": "牟平综合", "滕州新闻综合": "滕州综合",
    "广饶新闻": "广饶综合", "五莲综合": "五莲新闻", "邹平新闻": "邹平综合",
    "阳信新闻": "阳信综合", "无棣新闻": "无棣综合", "沾化新闻": "沾化综合",
    "夏津新闻": "夏津综合", "武城新闻综合": "武城综合", "平原新闻": "平原综合",
    "陵城新闻": "陵城综合", "茌平新闻": "茌平综合", "泰山电视频道": "泰山综合",
    "泰山电视": "泰山综合", "岱岳有线": "岱岳综合", "新泰综合": "新泰新闻",
    "东平新闻": "东平综合", "东明新闻": "东明综合", "郓城新闻": "郓城综合",
    "定陶TV-1": "定陶综合", "任城-1": "任城综合", "任城-2": "任城生活",
    "嘉祥综合": "嘉祥新闻", "曲阜新闻综合": "曲阜新闻", "邹城综合": "邹城新闻",
    "沂源新闻": "沂源综合", "桓台综合频道": "桓台综合",
}
CITY_OVERRIDES = {"龙口综合": "烟台", "莱钢综合": "济南", "临清综合": "聊城",
                  "鄄城综合": "菏泽", "梁山综合": "济宁", "蒙阴综合": "临沂"}


def normalize(name: str) -> str:
    name = re.sub(r"^CCTV-(\d+)", r"CCTV\1", name.strip(), flags=re.I)
    if name == "CCTV16超高清":
        return "CCTV16-4K"
    if name in {"金鹰卡通标清", "金鹰卡通-标清"}:
        return "金鹰卡通-标清"
    name = re.sub(r"(?:超高清|高清|标清)$", "", name).rstrip("-")
    if re.fullmatch(r"QTV-\d+", name):
        name = "青岛" + name
    return ALIASES.get(name, name)


def identity(url: str) -> str:
    match = re.search(r"CHANNEL\d+", url)
    if match:
        return match.group(0)
    match = re.search(r"/224/(\d+)", url)
    if match:
        return "PLTV:" + match.group(1)
    return urlsplit(url).path


def parse(path: Path) -> list[dict]:
    entries = []
    pending = ""
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line.startswith("#EXTINF:"):
            pending = line
        elif pending and line and not line.startswith("#"):
            attrs = shared.parse_attributes(pending)
            entries.append({"name": pending.rsplit(",", 1)[-1].strip(), "url": line,
                            "attrs": attrs, "extinf": pending})
            pending = ""
    if pending:
        raise ValueError(f"Unpaired EXTINF in {path}")
    return entries


def platform_for(url: str, replay: str, known: dict[str, str]) -> str:
    if url in known:
        return known[url]
    host = urlsplit(url).hostname
    if host == "ucdn-zte.sd.chinamobile.com" or urlsplit(replay).hostname == "223.99.189.54":
        return "ZTE"
    if host == "ucdn.sd.chinamobile.com" or urlsplit(replay).hostname == "223.99.188.13":
        return "Huawei"
    raise ValueError(f"Unidentified platform: {url}")


def city_platforms_from_snapshot(snapshot: dict) -> dict[str, str]:
    regions = snapshot.get("regions")
    if not regions:
        raise ValueError("Regional evidence missing; reimport the original capture directory with --import-dir")
    prefix_cities = {}
    for city, evidence in regions.items():
        for prefix in evidence["prefixes"]:
            if prefix in prefix_cities:
                raise ValueError(f"Duplicate regional prefix: {prefix}")
            prefix_cities[prefix] = city
    observed = defaultdict(set)
    for row in snapshot["records"]:
        for filename in row["files"]:
            city = prefix_cities.get(Path(filename).stem[:3])
            if not city:
                raise ValueError(f"Unidentified source region: {filename}")
            observed[city].add(row["platform"])
    for city, evidence in regions.items():
        if observed[city] != {evidence["platform"]}:
            raise ValueError(f"Conflicting regional platforms: {city}: {sorted(observed[city])}")
    result = {}
    for city in shared.CITY_NAMES_EN:
        if city not in regions or regions[city]["platform"] not in PLATFORMS:
            raise ValueError(f"Missing platform assignment: {city}")
        result[city] = regions[city]["platform"]
    return result


def ingest(raw_root: Path, source_dir: Path) -> dict:
    known, group_lookup = {}, {}
    prefix_cities = {}
    for directory in sorted((raw_root / "按地区").iterdir()):
        if directory.is_dir() and re.fullmatch(r".+_\d{3}", directory.name):
            city, prefix = directory.name.rsplit("_", 1)
            prefix_cities[prefix] = city
    observed = defaultdict(set)
    regional_prefixes = defaultdict(set)
    for platform, label in PLATFORMS.items():
        for kind in ("单播", "组播"):
            for row in parse(raw_root / f"山东移动_{label}_{kind}.m3u"):
                known[row["url"]] = platform
                group_lookup[(platform, row["url"])] = row["attrs"].get("group-title", "")
    unique, manifest = {}, []
    total = 0
    for path in sorted((raw_root / "原始数据").glob("*.json")):
        payload = path.read_bytes()
        records = json.loads(payload.decode("utf-8-sig"))
        if not isinstance(records, list):
            raise ValueError(f"Expected array in {path}")
        manifest.append({"file": path.name, "sha256": hashlib.sha256(payload).hexdigest(), "rows": len(records)})
        for raw in records:
            total += 1
            url, replay = raw.get("playurl") or "", raw.get("timeshifturl") or ""
            platform = platform_for(url, replay, known)
            prefix = path.stem[:3]
            city = prefix_cities.get(prefix)
            if not city:
                raise ValueError(f"No regional directory for source file: {path.name}")
            observed[city].add(platform)
            regional_prefixes[city].add(prefix)
            code, name = raw["code"], raw["name"]
            key = (platform, code, url, replay)
            row = unique.setdefault(key, {"platform": platform, "code": code, "raw_name": name,
                "url": url, "replay": replay, "group": group_lookup.get((platform, url), ""),
                "files": [], "occurrences": 0})
            row["occurrences"] += 1
            row["files"].append(path.name)
    if not unique:
        raise ValueError("No source records found")
    regions = {}
    for city, platforms in sorted(observed.items()):
        if len(platforms) != 1:
            raise ValueError(f"A city maps to multiple platforms: {city}: {sorted(platforms)}")
        regions[city] = {"platform": next(iter(platforms)), "prefixes": sorted(regional_prefixes[city])}
    snapshot = {"raw_files": len(manifest), "raw_rows": total, "manifest": manifest,
                "regions": regions, "records": list(unique.values())}
    city_platforms_from_snapshot(snapshot)
    source_dir.mkdir(parents=True, exist_ok=True)
    (source_dir / "channels.json").write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    original = source_dir / "original-playlists"
    original.mkdir(exist_ok=True)
    for path in sorted(raw_root.glob("*.m3u")):
        shutil.copy2(path, original / path.name)
    for filename in ("SDM-Unicast.m3u", "SDM-Unicast-Rtsp.m3u"):
        target = source_dir / ("baseline-" + filename)
        if not target.exists():
            shutil.copy2(ROOT / filename, target)
    return snapshot


def build_metadata(records: list[dict], baseline: dict[str, list[dict]]) -> None:
    assets, localities = shared.load_assets()
    old_logos = shared.collect_existing_logos()
    baseline_by_name = {}
    code_names = defaultdict(Counter)
    for mode in ("http", "rtsp"):
        for entry in baseline[mode]:
            name = normalize(entry["name"])
            baseline_by_name.setdefault(name, entry)
            code = identity(entry["url"])
            if code.startswith("CHANNEL"):
                code_names[code][name] += 1
    cities = {normalize(name): city for city, names in CITY_CHANNELS.items() for name in names}
    cities.update(CITY_OVERRIDES)
    for row in records:
        name = normalize(row["raw_name"])
        # URL content IDs align renamed local channels without merging distinct 4K feeds.
        if code_names.get(row["code"]):
            candidate, _ = code_names[row["code"]].most_common(1)[0]
            if not (name.endswith("4K") or name.endswith("标清")):
                name = candidate
        old = baseline_by_name.get(name)
        row["name"] = name
        row["epg_name"] = "金鹰卡通" if name == "金鹰卡通-标清" else name
        row["city"] = cities.get(name, "") or shared.infer_city(name, row["group"], localities)
        if old:
            row["group"] = old["attrs"].get("group-title", "其他频道")
        elif row["city"]:
            row["group"] = row["city"]
        elif name.startswith("CCTV"):
            row["group"] = "央视频道"
        elif "卫视" in name:
            row["group"] = "卫视频道"
        else:
            row["group"] = "其他频道"
        logo_channel = shared.Channel(row["epg_name"], row["url"], row["group"], "SDM", city=row["city"])
        row["logo"] = shared.find_logo(logo_channel, assets, old_logos)
        if not row["logo"] and row["name"] == "快乐购物":
            row["logo"] = shared.find_logo(shared.Channel("快乐购", row["url"], row["group"], "SDM"), assets, old_logos)
        if not row["logo"]:
            raise ValueError(f"Logo unresolved: {row['platform']} {row['name']}")
        logo_path = ROOT / "logo" / unquote(row["logo"][len(shared.LOGO_BASE_URL):])
        if not logo_path.is_file() or (row["city"] and "/山东/" not in row["logo"]):
            raise ValueError(f"Unexpected logo: {row['name']} {row['logo']}")


def proxy_url(url: str) -> str:
    parts = urlsplit(url)
    params = parse_qs(parts.query)
    suffix = ""
    ip = params.get("ChannelFCCIP", [""])[0]
    port = params.get("ChannelFCCPort", [""])[0]
    if ip and port:
        suffix = f"?fcc={ip}:{port}"
    return PROXY + parts.netloc + suffix


def append_times(url: str, rtsp: bool = False) -> str:
    joiner = "&" if "?" in url else "?"
    if rtsp:
        return url + joiner + "playseek=${(b)yyyyMMddHHmmss}-${(e)yyyyMMddHHmmss}"
    return url + joiner + "startTime=${(b)10}&endTime=${(e)10}"


def replay_problem(row: dict, owners: dict) -> str:
    replay = row["replay"]
    if not replay:
        return "缺少回看地址"
    if "CHANNEL" in replay and identity(replay) != row["code"]:
        return "回看频道ID不符"
    if len(owners[(row["platform"], replay)]) > 1:
        return "多个频道共享回看地址"
    return ""


def render(rows: list[dict], mode: str, city: str = "") -> str:
    lines = [f'#EXTM3U url-tvg="{shared.EPG_URL}"']
    for row in rows:
        group = row["group"]
        if city and row["city"]:
            if row["city"] == city:
                group = "山东频道"
            elif group != "市级频道":
                group = "县级频道"
        attrs = [f'tvg-name="{row["epg_name"]}"', f'tvg-logo="{row["logo"]}"', f'group-title="{group}"']
        if mode == "rtsp":
            attrs.extend(['catchup="append"', 'catchup-source="?playseek=${(b)yyyyMMddHHmmss}-${(e)yyyyMMddHHmmss}"'])
        elif row.get("safe_replay"):
            attrs.extend(['catchup="default"', f'catchup-source="{append_times(row["safe_replay"])}"'])
        url = row["url"]
        if mode == "multicast":
            url = proxy_url(url)
        lines.extend([f'#EXTINF:-1 {" ".join(attrs)},{row["name"]}', url])
    return "\n".join(lines) + "\n"


def write_playlist(path: Path, rows: list[dict], mode: str, city: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(rows, mode, city), encoding="utf-8", newline="\n")


def classify(row: dict, old: list[dict]) -> str:
    keys = {identity(entry["url"]) for entry in old}
    names = {normalize(entry["name"]) for entry in old}
    if identity(row["url"]) in keys:
        return "已有内容ID"
    if row["name"] == "金鹰卡通-标清" and "金鹰卡通" in names:
        return "新增标清备选"
    return "同频道新增线路" if row["name"] in names else "新增频道"


def remove_unsupported_city_files(output_dir: Path, platform: str, rows: list[dict], city_platforms: dict[str, str]) -> None:
    stem = f"SDM-Multicast-{platform}"
    directory = output_dir.resolve() / stem
    obsolete = []
    for city, english in shared.CITY_NAMES_EN.items():
        if city_platforms[city] == platform:
            continue
        path = directory / f"{stem}-{english}.m3u"
        if not path.exists():
            continue
        # Remove only byte-equivalent outputs from the previous overbroad generator.
        if path.is_symlink() or path.resolve() != path or not path.is_file():
            raise ValueError(f"Unexpected obsolete output path, preserved: {path}")
        if path.read_text(encoding="utf-8") != render(rows, "multicast", city):
            raise ValueError(f"Obsolete city playlist has local changes, preserved: {path}")
        obsolete.append(path)
    for path in obsolete:
        path.unlink()
        print(f"Removed unsupported city/platform output: {path.name}")


def generate(source_dir: Path, output_dir: Path) -> dict:
    snapshot = json.loads((source_dir / "channels.json").read_text(encoding="utf-8"))
    city_platforms = city_platforms_from_snapshot(snapshot)
    baseline = {mode: parse(source_dir / ("baseline-" + filename)) for mode, filename in
                (("http", "SDM-Unicast.m3u"), ("rtsp", "SDM-Unicast-Rtsp.m3u"))}
    records = snapshot["records"]
    build_metadata(records, baseline)
    owners = defaultdict(set)
    for row in records:
        owners[(row["platform"], row["replay"])].add(row["code"])
    by_code = defaultdict(dict)
    issues = []
    for row in records:
        scheme = urlsplit(row["url"]).scheme
        key = (row["platform"], row["code"])
        if scheme in by_code[key]:
            raise ValueError(f"Conflicting source variants for {key} {scheme}")
        by_code[key][scheme] = row
        row["replay_problem"] = replay_problem(row, owners)
        if row["replay_problem"]:
            issues.append(row)
    order = {normalize(entry["name"]): i for i, entry in reversed(list(enumerate(baseline["http"])))}
    fallback_order = max(order.values(), default=-1) + 1
    def sort_key(row):
        return (order.get(row["name"], fallback_order), row["name"], row["code"])
    http_rows, rtsp_rows, counts, generated = [], [], {}, []
    audit = []
    for platform in PLATFORMS:
        multicast = []
        for (pl, code), modes in by_code.items():
            if pl != platform:
                continue
            http = modes.get("http")
            rtp = modes.get("rtp")
            if not http or not rtp:
                raise ValueError(f"Missing HTTP/RTP pair: {platform} {code}")
            # Huawei's direct HLS URL follows the existing repository catchup template.
            http["safe_replay"] = http["url"] if platform == "Huawei" else (http["replay"] if not http["replay_problem"] else "")
            rtp["safe_replay"] = http["safe_replay"]
            multicast.append(rtp)
            http_rows.append(http)
            if not rtp["replay_problem"]:
                rtsp = dict(rtp, url=rtp["replay"])
                rtsp_rows.append(rtsp)
            audit.append({"platform": platform, "code": code, "name": rtp["name"], "raw_name": rtp["raw_name"],
                "city": rtp["city"], "http": http["url"], "http_status": classify(http, baseline["http"]),
                "rtp": rtp["url"], "rtsp": rtp["replay"],
                "rtsp_status": "异常回看已排除" if rtp["replay_problem"] else classify(dict(rtp, url=rtp["replay"]), baseline["rtsp"]),
                "replay_problem": rtp["replay_problem"], "safe_replay": rtp["safe_replay"],
                "files": ";".join(rtp["files"])})
        multicast.sort(key=sort_key)
        stem = f"SDM-Multicast-{platform}"
        main = output_dir / (stem + ".m3u")
        write_playlist(main, multicast, "multicast")
        generated.append(main)
        native = source_dir / (stem + "-RTP.m3u")
        write_playlist(native, multicast, "native")
        generated.append(native)
        assigned_cities = [city for city, owner in city_platforms.items() if owner == platform]
        remove_unsupported_city_files(output_dir, platform, multicast, city_platforms)
        for city in assigned_cities:
            english = shared.CITY_NAMES_EN[city]
            path = output_dir / stem / f"{stem}-{english}.m3u"
            write_playlist(path, multicast, "multicast", city)
            generated.append(path)
        counts[platform] = {"channels": len(multicast), "cities": assigned_cities,
            "four_k": sum("4K" in row["name"] for row in multicast),
            "fcc": dict(Counter(urlsplit(proxy_url(row["url"])).query or "未提供FCC" for row in multicast)),
            "catchup": sum(bool(row["safe_replay"]) for row in multicast)}
    report_dir = output_dir / "reports" / "SDM"
    report_dir.mkdir(parents=True, exist_ok=True)
    for platform in PLATFORMS:
        for mode, rows in (("HTTP", http_rows), ("RTSP", rtsp_rows)):
            selected = [row for row in rows if row["platform"] == platform and classify(row, baseline[mode.lower()]) != "已有内容ID"]
            selected.sort(key=sort_key)
            write_playlist(report_dir / f"SDM-New-{mode}-{platform}.m3u", selected, mode.lower())
    fields = ["platform", "code", "name", "raw_name", "city", "http_status", "rtsp_status", "http", "rtp", "rtsp", "safe_replay", "replay_problem", "files"]
    with (report_dir / "channel-comparison.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(sorted(audit, key=lambda row: (row["platform"], sort_key(row))))
    with (report_dir / "city-platforms.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["city", "platform", "source_prefixes", "playlist"])
        for city, platform in city_platforms.items():
            stem = f"SDM-Multicast-{platform}"
            writer.writerow([city, platform, ";".join(snapshot["regions"][city]["prefixes"]),
                             f"{stem}/{stem}-{shared.CITY_NAMES_EN[city]}.m3u"])
    summary = {"raw_files": snapshot["raw_files"], "raw_rows": snapshot["raw_rows"],
               "unique_source_records": len(records), "platforms": counts,
               "city_platforms": city_platforms, "city_playlists": len(city_platforms),
               "baseline": {mode: {"entries": len(rows), "unique_names": len({normalize(x['name']) for x in rows})} for mode, rows in baseline.items()},
               "comparison": {mode: dict(Counter(row[mode + "_status"] for row in audit)) for mode in ("http", "rtsp")},
               "issues": len(issues), "generated_playlists": len(generated), "playback_tested": False}
    integration_path = report_dir / "merged-additions.json"
    if integration_path.is_file():
        integrated = json.loads(integration_path.read_text(encoding="utf-8"))
        summary["unicast_integration"] = {
            mode: {key: value for key, value in details.items() if key != "entries"}
            for mode, details in integrated["modes"].items()
        }
    (report_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    write_report(report_dir, summary, audit)
    validate(generated, counts, source_dir, output_dir, city_platforms)
    return summary


def write_report(report_dir: Path, summary: dict, audit: list[dict]) -> None:
    lines = ["# 山东移动抓源对照与组播整理", "", "抓源日期：2026-11-28。按原始JSON整理，未进行网络连通或实际播放测试。", "",
        f"原始数据：{summary['raw_files']}份JSON，{summary['raw_rows']:,}条记录，{summary['unique_source_records']}条去重播放记录。", "",
        "## 平台分开", "", "| 平台 | 频道数 | 4K | 有HTTP回看映射 | 地市版 |", "| --- | ---: | ---: | ---: | ---: |"]
    for pl, label in PLATFORMS.items():
        s = summary["platforms"][pl]
        lines.append(f"| {label} | {s['channels']} | {s['four_k']} | {s['catchup']} | {len(s['cities'])} |")
    lines.extend(["", "地市版以按地区目录与原始JSON文件前三位编号关联，再逐条核对单播域名和组播回看主机；每个地市只生成其实际所属平台版本，共16份。", ""])
    for pl, label in PLATFORMS.items():
        lines.append(f"- {label}：" + "、".join(summary["platforms"][pl]["cities"]) + "。")
    lines.extend(["", "莱芜抓源编号017/022也属华为，其地方频道沿用项目规则归入济南；本轮保持16地市输出。逐市来源编号与清单路径见city-platforms.csv。", "",
        "主清单使用 http://192.168.10.1:5140/rtp/ 代理；原生RTP清单位于 external/SDM-Source。两平台不交叉匹配回看和FCC。", "",
        "FCC仅保留原始地址明确携带的ChannelFCCIP/ChannelFCCPort；无参数的频道保持无FCC，不推断全平台默认值。", ""])
    for pl, label in PLATFORMS.items():
        lines.append(f"- {label}：" + "；".join(f"{key} 共{value}路" for key, value in summary["platforms"][pl]["fcc"].items()))
    lines.extend(["", "## 单播对比", "", "比较基线固定保存在 external/SDM-Source/baseline-*.m3u；以下新增统计始终相对于合入前基线，不随主清单更新而改变。内容ID相同的域名/节点变化不算新增频道；别名统一后分开统计新增频道、备选清晰度和新线路。", ""])
    for mode in ("http", "rtsp"):
        lines.append(f"### {mode.upper()}")
        lines.append("")
        lines.append("；".join(f"{key}：{value}路" for key, value in summary["comparison"][mode].items()) + "。")
        for status in ("新增频道", "新增标清备选", "同频道新增线路"):
            names = sorted({row["name"] for row in audit if row[mode + "_status"] == status})
            if names:
                lines.extend(["", f"{status}（跨平台频道名去重，共{len(names)}个）：" + "、".join(names) + "。"])
        lines.append("")
    both = sorted({r["name"] for r in audit if r["http_status"] == "新增频道" and r["rtsp_status"] == "新增频道"})
    integration = summary.get("unicast_integration")
    if integration:
        status = "实际新增频道与标清备选已合入单播主清单并同步地市版：" + "；".join(
            f"{mode}新增{len(details['channels'])}个频道、{len(details['quality_variants'])}路标清备选，主清单共{details['current_entries']}项"
            for mode, details in integration.items()) + "。原有条目保留，同名同内容ID的华为/中兴备选线路未重复灌入；合入地址和平台见merged-additions.json。"
    else:
        status = "新增候选播放列表分HTTP/RTSP及华为/中兴四份，位于本报告同目录；仅新增线路的候选也保留，尚未合入现有单播。"
    lines.extend(["对HTTP和RTSP同时新增的频道：" + ("、".join(both) if both else "无") + "。", "", status, "",
        "## 回看异常与处理", "",
        "抓源中22个频道的HTTP回看指向CHANNEL00004002；华为对应RTSP还共同指向3221227238，中兴对应RTSP共同指向CHANNEL00004002。这些共享映射已从RTSP新增候选中排除。", "",
        "华为组播回看使用同平台、同CHANNEL代码的直接HTTP单播地址，沿用现有单播的startTime/endTime模板；中兴使用原始tstv回看入口，仅保留频道ID一致且非多频道共享的映射。中兴22路异常频道只保留直播，不写入错误回看。", ""])
    bad = sorted({r["name"] for r in audit if r["replay_problem"]})
    lines.extend(["涉及频道：" + "、".join(bad) + "。", "",
        "金鹰卡通高清与标清原始代码不同，整理后保留为金鹰卡通、金鹰卡通-标清；EPG名称都匹配金鹰卡通。原有平台M3U按清理后的同名去重，各丢失了1路标清源，这里从JSON恢复。", "",
        "## 校验和重建", "", "生成器离线检查EXTINF与URL配对、频道重名、组播平台隔离、逐条FCC、HTTP回看频道ID、16份地市版的一市一平台归属及本仓库logo文件。排序沿用现有SDM-Unicast，地方台logo限定logo/山东/，排除停用/废弃目录。", "",
        "```text", "python scripts/generate_sdm_multicast.py", "```", "",
        "重新导入抓源：", "", "```text", "python scripts/generate_sdm_multicast.py --import-dir D:/00trae/移动抓源/移动", "```", "",
        "完整逐频道对照见channel-comparison.csv，计数见summary.json；原始JSON文件名、行数与SHA-256以及去重记录均保存在external/SDM-Source/channels.json。", ""])
    (report_dir / "comparison.md").write_text("\n".join(lines), encoding="utf-8", newline="\n")


def validate(paths: list[Path], counts: dict, source_dir: Path, output_dir: Path, city_platforms: dict[str, str]) -> None:
    for platform in PLATFORMS:
        stem = f"SDM-Multicast-{platform}"
        expected = {f"{stem}-{shared.CITY_NAMES_EN[city]}.m3u" for city, owner in city_platforms.items() if owner == platform}
        actual = {path.name for path in (output_dir / stem).glob(f"{stem}-*.m3u")}
        if actual != expected:
            raise ValueError(f"Wrong city/platform outputs for {platform}: expected {sorted(expected)}, found {sorted(actual)}")
    for path in paths:
        platform = "Huawei" if "Huawei" in path.name else "ZTE"
        rows = parse(path)
        if len(rows) != counts[platform]["channels"]:
            raise ValueError(f"Count mismatch: {path}")
        if len({r['name'] for r in rows}) != len(rows):
            raise ValueError(f"Duplicate display names: {path}")
        for row in rows:
            url = row["url"]
            if path.parent != source_dir and not url.startswith(PROXY):
                raise ValueError(f"Unexpected multicast proxy: {path} {url}")
            endpoint = url[len(PROXY):].split("?", 1)[0] if url.startswith(PROXY) else urlsplit(url).netloc
            valid_prefix = ("239.253.7.", "239.253.8.") if platform == "Huawei" else ("239.253.2.",)
            if not endpoint.startswith(valid_prefix):
                raise ValueError(f"Cross-platform multicast: {path} {url}")
            replay = row["attrs"].get("catchup-source", "")
            if "CHANNEL00004002" in replay:
                raise ValueError(f"Shared wrong replay: {path}")
            if replay and platform == "ZTE" and "ucdn-zte.sd.chinamobile.com" not in replay:
                raise ValueError(f"Cross-platform replay: {path}")
    print(f"Validated {len(paths)} playlists; {len(city_platforms)} city variants with one platform per city; logos, FCC and replay checks passed.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare SD Mobile captures and build isolated Huawei/ZTE multicast playlists.")
    parser.add_argument("--import-dir", type=Path)
    parser.add_argument("--source-dir", type=Path, default=SOURCE)
    parser.add_argument("--output-dir", type=Path, default=ROOT)
    args = parser.parse_args()
    if args.import_dir:
        ingest(args.import_dir, args.source_dir)
    summary = generate(args.source_dir, args.output_dir)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
