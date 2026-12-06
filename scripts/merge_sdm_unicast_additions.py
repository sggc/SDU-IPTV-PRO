from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

try:
    from . import generate_sdm_multicast as source
except ImportError:
    import generate_sdm_multicast as source

ROOT = Path(__file__).resolve().parents[1]
MASTERS = {"HTTP": "SDM-Unicast.m3u", "RTSP": "SDM-Unicast-Rtsp.m3u"}


def planned_additions(root: Path, mode: str) -> list[dict]:
    baseline = source.parse(root / "external" / "SDM-Source" / ("baseline-" + MASTERS[mode]))
    names = {source.normalize(row["name"]) for row in baseline}
    identifiers = {source.identity(row["url"]) for row in baseline}
    additions = []
    for platform in source.PLATFORMS:
        path = root / "reports" / "SDM" / f"SDM-New-{mode}-{platform}.m3u"
        for row in source.parse(path):
            name, identifier = source.normalize(row["name"]), source.identity(row["url"])
            if name in names or identifier in identifiers:
                continue
            additions.append(dict(row, platform=platform, source=path.relative_to(root).as_posix()))
            names.add(name)
            identifiers.add(identifier)
    return additions


def spans(text: str) -> tuple[list[str], list[dict]]:
    lines = text.splitlines(keepends=True)
    rows = []
    pending = None
    for index, line in enumerate(lines):
        value = line.strip()
        if value.startswith("#EXTINF:"):
            if pending is not None:
                raise ValueError("Unpaired EXTINF before another entry")
            pending = index
        elif value and not value.startswith("#") and pending is not None:
            extinf = lines[pending].strip()
            rows.append({"start": pending, "end": index + 1, "name": extinf.rsplit(",", 1)[-1].strip(),
                         "url": value, "attrs": source.shared.parse_attributes(extinf), "extinf": extinf})
            pending = None
    if pending is not None:
        raise ValueError("Unpaired EXTINF at end of playlist")
    return lines, rows


def insert_entry(text: str, row: dict, reference: list[dict]) -> str:
    lines, current = spans(text)
    name = source.normalize(row["name"])
    group = row["attrs"].get("group-title", "")
    matching_group = [item for item in current if item["attrs"].get("group-title", "") == group]
    anchor = None
    if name.endswith("-标清"):
        hd = next((item for item in current if source.normalize(item["name"]) == name[:-3]), None)
        if hd:
            anchor = hd["end"]
    ref_names = [source.normalize(item["name"]) for item in reference]
    if anchor is None and name in ref_names:
        rank = ref_names.index(name)
        candidates = matching_group or current
        by_name = {source.normalize(item["name"]): item for item in reversed(candidates)}
        for following in ref_names[rank + 1:]:
            if following in by_name:
                anchor = by_name[following]["start"]
                break
        if anchor is None:
            for previous in reversed(ref_names[:rank]):
                if previous in by_name:
                    anchor = by_name[previous]["end"]
                    break
    if anchor is None:
        anchor = matching_group[-1]["end"] if matching_group else len(lines)
    block = row["extinf"] + "\n" + row["url"] + "\n"
    if anchor and not lines[anchor - 1].endswith(("\n", "\r")):
        block = "\n" + block
    lines.insert(anchor, block)
    return "".join(lines)


def merge(root: Path) -> dict:
    prepared = {}
    manifest = {"capture_date": "2026-11-28", "playback_tested": False, "modes": {}}
    originals = {mode: (root / filename).read_text(encoding="utf-8-sig") for mode, filename in MASTERS.items()}
    references = {mode: source.parse(root / filename) for mode, filename in MASTERS.items()}
    for mode, filename in MASTERS.items():
        before = references[mode]
        text = originals[mode]
        additions = planned_additions(root, mode)
        names = {source.normalize(row["name"]) for row in before}
        identifiers = {source.identity(row["url"]) for row in before}
        added_now = []
        for row in additions:
            name, identifier = source.normalize(row["name"]), source.identity(row["url"])
            if name in names or identifier in identifiers:
                continue
            text = insert_entry(text, row, references["RTSP" if mode == "HTTP" else "HTTP"])
            names.add(name)
            identifiers.add(identifier)
            added_now.append(row["name"])
        _, after = spans(text)
        old_pairs = Counter((row["extinf"], row["url"]) for row in before)
        new_pairs = Counter((row["extinf"], row["url"]) for row in after)
        if old_pairs - new_pairs or len(after) != len(before) + len(added_now):
            raise ValueError(f"Existing entries changed during merge: {filename}")
        expected_delta = Counter((row["extinf"], row["url"]) for row in additions
                                 if row["name"] in added_now)
        if new_pairs - old_pairs != expected_delta:
            raise ValueError(f"Unexpected insertion during merge: {filename}")
        prepared[filename] = text
        present = {(source.normalize(row["name"]), source.identity(row["url"])) for row in after}
        verified = [row for row in additions
                    if (source.normalize(row["name"]), source.identity(row["url"])) in present]
        if len(verified) != len(additions):
            raise ValueError(f"An addition conflicts with a locally maintained entry: {filename}")
        baseline_count = len(source.parse(root / "external" / "SDM-Source" / ("baseline-" + filename)))
        manifest["modes"][mode] = {
            "playlist": filename, "baseline_entries": baseline_count, "current_entries": len(after),
            "integrated_entries": len(verified),
            "channels": [row["name"] for row in verified if not row["name"].endswith("-标清")],
            "quality_variants": [row["name"] for row in verified if row["name"].endswith("-标清")],
            "entries": [{key: row[key] for key in ("name", "url", "platform", "source")} for row in verified],
        }
        print(f"{filename}: {len(before)} -> {len(after)}; added now: {', '.join(added_now) or 'none'}")
    for filename, text in prepared.items():
        path = root / filename
        if path.read_text(encoding="utf-8-sig") != text:
            path.write_text(text, encoding="utf-8", newline="")
    report = root / "reports" / "SDM" / "merged-additions.json"
    manifest_text = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    if not report.is_file() or report.read_text(encoding="utf-8") != manifest_text:
        report.write_text(manifest_text, encoding="utf-8")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Merge verified new mobile channels without replacing existing routes.")
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    merge(args.root)


if __name__ == "__main__":
    main()
