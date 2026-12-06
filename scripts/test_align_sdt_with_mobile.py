import contextlib
import hashlib
import io
import json
import re
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from scripts import align_sdt_with_mobile as gen
from scripts import generate_sdt_telecom as legacy


def fixture_entry(name, group="其他频道", url="http://fixture/live", tvg_name=None):
    epg = name if tvg_name is None else tvg_name
    return gen.Entry(f'#EXTINF:-1 tvg-name="{epg}" tvg-logo="fixture.png" '
                     f'group-title="{group}" catchup="default" '
                     'catchup-source="http://fixture/replay?value=1,2" resolution="3840x2160" ,'
                     + name, url)


def write_fixture(path, entries):
    text = "\n".join(["#EXTM3U", *(line for row in entries for line in (row.extinf, row.url))]) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")


def immutable_attributes(entries):
    return Counter((entry.url, tuple(sorted((key, value) for key, value in entry.attrs.items()
                                           if key != "tvg-name"))) for entry in entries)


def output_hashes(directory):
    return {path.relative_to(directory).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in directory.rglob("*") if path.is_file()}


class TelecomAlignmentUnitTests(unittest.TestCase):
    def test_shared_aliases_and_quality_keys_are_distinct(self):
        for old, canonical in (("LZTV-1", "临淄TV-1"), ("潍坊新闻", "潍坊新闻综合"),
                               ("菏泽新闻", "菏泽-1"), ("中国教育-1", "CETV-1"),
                               ("济宁高新区", "济宁高新"), ("山东海洋频道", "海洋频道")):
            self.assertEqual(gen.semantic_key(old), gen.semantic_key(canonical))
        for high, base in (("CCTV16-4K", "CCTV16"), ("湖南卫视4K", "湖南卫视"),
                           ("金鹰卡通-标清", "金鹰卡通")):
            self.assertNotEqual(gen.semantic_key(high), gen.semantic_key(base))
        self.assertEqual(gen.semantic_key("CCTV16超高清"), "CCTV16-4K")

    def test_reference_uses_http_display_name_before_epg_and_rtsp(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            write_fixture(directory / "SDM-Unicast.m3u", [
                fixture_entry("EETV-生态环境", tvg_name="生态环境"), fixture_entry("济宁高新"),
                fixture_entry("海洋频道"), fixture_entry("金鹰卡通"), fixture_entry("金鹰卡通-标清"),
            ])
            write_fixture(directory / "SDM-Unicast-Rtsp.m3u", [
                fixture_entry("生态环境"), fixture_entry("中国教育1"),
            ])
            reference = gen.load_reference(directory, {})
            source = gen.Playlist(("#EXTM3U",), (
                fixture_entry("山东海洋频道"), fixture_entry("济宁高新区"), fixture_entry("中国教育-1"),
                fixture_entry("生态环境"), fixture_entry("金鹰卡通-标清"),
            ))
            rows = gen.align_playlist(source, reference, {})
            names = [row.entry.name for row in rows]
            self.assertIn("EETV-生态环境", names)
            self.assertIn("中国教育1", names)
            self.assertIn("济宁高新", names)
            self.assertIn("海洋频道", names)
            self.assertIn("金鹰卡通-标清", names)
            self.assertEqual(reference.origins[gen.semantic_key("生态环境")], "SDM-Unicast.m3u")
            gen.validate_master(source, gen.parse_text(gen.render(source, rows)), reference)

    def test_telecom_only_channels_use_local_category_instead_of_tail(self):
        reference_entries = (
            fixture_entry("CCTV1", "央视频道"), fixture_entry("辽宁卫视", "卫视频道"),
            fixture_entry("CETV-1", "其他频道"), fixture_entry("烟台新闻", "市级频道"),
            fixture_entry("烟台公共", "市级频道"), fixture_entry("郓城综合", "菏泽"),
            fixture_entry("任城综合", "济宁"), fixture_entry("张店综合", "淄博"),
        )
        reference = gen.Reference(reference_entries,
            {gen.semantic_key(row.name): row.name for row in reference_entries},
            {gen.semantic_key(row.name): index for index, row in enumerate(reference_entries)}, {},
            {gen.semantic_key(row.name): gen.infer_city(row, gen.city_owners(), {}) for row in reference_entries}, {})
        source = gen.Playlist(("#EXTM3U",), (
            fixture_entry("辽宁卫视4K", "卫视频道"), fixture_entry("梁山综合", "济宁"),
            fixture_entry("生态环境", "其他频道"), fixture_entry("鄄城综合", "菏泽"),
            fixture_entry("烟台影视", "市级频道"), *reversed(reference_entries),
        ))
        rows = gen.align_playlist(source, reference, {})
        names = [row.entry.name for row in rows]
        for extra, peer in (("辽宁卫视4K", "辽宁卫视"), ("生态环境", "CETV-1"),
                            ("烟台影视", "烟台公共"), ("鄄城综合", "郓城综合"),
                            ("梁山综合", "任城综合")):
            self.assertEqual(names.index(extra), names.index(peer) + 1)
        self.assertEqual(names[-1], "张店综合")
        gen.validate_master(source, gen.parse_text(gen.render(source, rows)), reference)

    def test_parser_preserves_quoted_commas_options_and_duplicate_urls(self):
        source = gen.Playlist(("#EXTM3U",), (
            gen.replace(fixture_entry("CCTV3"), options=("#EXTVLCOPT:http-user-agent=Fixture",)),
            fixture_entry("CCTV5"), fixture_entry("CCTV5"),
        ))
        text = "\n".join([*source.header, *(line for row in source.entries
                            for line in (row.extinf, *row.options, row.url))]) + "\n"
        parsed = gen.parse_text(text)
        self.assertEqual(parsed, source)
        self.assertEqual(len(parsed.entries), 3)
        self.assertEqual(len({entry.url for entry in parsed.entries}), 1)
        self.assertEqual(parsed.entries[0].attrs["catchup-source"], "http://fixture/replay?value=1,2")
        with self.assertRaisesRegex(ValueError, "unpaired"):
            gen.parse_text("#EXTM3U\n" + source.entries[0].extinf + "\n")

    def test_capture_is_byte_exact_and_different_existing_inputs_are_preserved(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            current = directory / "current"
            current.mkdir()
            source = directory / "source"
            for name in gen.MASTERS.values():
                write_fixture(current / name, [fixture_entry("CCTV1")])
            maintained = gen.capture_current(current, source)
            self.assertEqual(gen.capture_current(current, source), maintained)
            for name in gen.MASTERS.values():
                self.assertEqual((maintained / name).read_bytes(), (current / name).read_bytes())
            changed = maintained / next(iter(gen.MASTERS.values()))
            changed.write_text("# local edit\n", encoding="utf-8")
            before = output_hashes(maintained)
            with self.assertRaisesRegex(FileExistsError, "preserved"):
                gen.capture_current(current, source)
            self.assertEqual(output_hashes(maintained), before)

    def test_partial_maintained_input_fails_before_legacy_generation(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary)
            (source / "maintained").mkdir()
            with patch("sys.argv", ["generate_sdt_telecom.py", "--source-dir", str(source)]):
                with patch.object(legacy, "load_sources", side_effect=AssertionError("legacy must stay unused")):
                    with self.assertRaisesRegex(FileNotFoundError, "Missing maintained"):
                        legacy.main()


class MaintainedTelecomAlignmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.output_dir = Path(cls.temporary.name)
        cls.input_dir = gen.maintained_dir(gen.DEFAULT_SOURCE_DIR)
        cls.sources = {mode: gen.parse_playlist(cls.input_dir / name) for mode, name in gen.MASTERS.items()}
        _, cls.localities = legacy.load_assets()
        cls.reference = gen.load_reference(gen.ROOT, cls.localities)
        cls.summary = gen.generate(gen.DEFAULT_SOURCE_DIR, cls.output_dir)
        cls.outputs = {mode: gen.parse_playlist(cls.output_dir / name) for mode, name in gen.MASTERS.items()}

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def test_all_781_records_keep_urls_and_non_name_attributes_as_multisets(self):
        expected_counts = {"unicast": 258, "rtsp": 258, "multicast": 265}
        self.assertEqual(sum(len(source.entries) for source in self.sources.values()), 781)
        for mode, source in self.sources.items():
            output = self.outputs[mode]
            self.assertEqual(len(source.entries), expected_counts[mode])
            self.assertEqual(len(output.entries), expected_counts[mode])
            self.assertEqual(immutable_attributes(source.entries), immutable_attributes(output.entries))
            self.assertEqual(gen.record_multiset(source.entries), gen.record_multiset(output.entries))
            gen.validate_master(source, output, self.reference)

    def test_names_use_actual_mobile_displays_and_http_ranks_are_monotonic(self):
        for mode, output in self.outputs.items():
            ranks = []
            for entry in output.entries:
                key = gen.semantic_key(entry.name)
                self.assertEqual(entry.name, self.reference.names.get(key, entry.name))
                self.assertEqual(entry.attrs["tvg-name"], entry.name)
                if key in self.reference.ranks:
                    ranks.append(self.reference.ranks[key])
            self.assertEqual(ranks, sorted(ranks), mode)
            by_original = {row.original_name: row.entry.name for row in
                           gen.align_playlist(self.sources[mode], self.reference, self.localities)}
            for name in ("LZTV-1", "潍坊新闻", "菏泽新闻", "中国教育-1", "中国教育-2", "中国教育-4"):
                if name in by_original:
                    self.assertEqual(by_original[name], self.reference.names[gen.semantic_key(name)])
            for old, canonical in (("济宁高新区", "济宁高新"), ("山东海洋频道", "海洋频道")):
                if old in by_original:
                    self.assertEqual(by_original[old], self.reference.names.get(gen.semantic_key(old), old))
            self.assertIn(self.reference.names[gen.semantic_key("生态环境")], [entry.name for entry in output.entries])

    def test_four_k_hls_and_rtsp_fallbacks_survive_without_collapsing_hd(self):
        self.assertEqual(Counter(urlsplit(row.url).scheme for row in self.outputs["unicast"].entries),
                         {"http": 252, "rtsp": 6})
        for mode, expected in (("unicast", 10), ("rtsp", 11), ("multicast", 16)):
            source = [row for row in self.sources[mode].entries if "4K" in row.name]
            output = [row for row in self.outputs[mode].entries if "4K" in row.name]
            self.assertEqual(len(output), expected)
            self.assertEqual(immutable_attributes(source), immutable_attributes(output))
            self.assertIn("CCTV16", [row.name for row in self.outputs[mode].entries])
            self.assertIn("CCTV16-4K", [row.name for row in self.outputs[mode].entries])
            for row in output:
                self.assertIn("4K", row.name)
        fallback_source = [row for row in self.sources["unicast"].entries if row.url.startswith("rtsp://")]
        fallback_output = [row for row in self.outputs["unicast"].entries if row.url.startswith("rtsp://")]
        self.assertEqual(immutable_attributes(fallback_source), immutable_attributes(fallback_output))
        hls_source = [row for row in self.sources["unicast"].entries if "fmt=ts2hls" in row.url]
        hls_output = [row for row in self.outputs["unicast"].entries if "fmt=ts2hls" in row.url]
        self.assertEqual(len(hls_output), 4)
        self.assertEqual(immutable_attributes(hls_source), immutable_attributes(hls_output))
        for row in self.outputs["multicast"].entries:
            self.assertTrue(row.url.startswith(legacy.RTP_PROXY_BASE_URL))
            self.assertIn("?fcc=" + legacy.SDT_FCC_SERVER, row.url)

    def test_shared_rtsp_urls_are_preserved_per_channel_record(self):
        source = self.sources["rtsp"].entries
        output = self.outputs["rtsp"].entries
        self.assertEqual(len(output), 258)
        self.assertEqual(len({row.url for row in output}), 238)
        shared = {url: count for url, count in Counter(row.url for row in source).items() if count > 1}
        self.assertTrue(shared)
        self.assertEqual(Counter(row.url for row in source), Counter(row.url for row in output))
        for url in shared:
            expected = Counter((gen.semantic_key(row.name), tuple(sorted((key, value) for key, value in row.attrs.items()
                                                                         if key != "tvg-name")))
                               for row in source if row.url == url)
            actual = Counter((gen.semantic_key(row.name), tuple(sorted((key, value) for key, value in row.attrs.items()
                                                                       if key != "tvg-name")))
                             for row in output if row.url == url)
            self.assertEqual(actual, expected)

    def test_all_48_city_outputs_keep_main_order_and_only_change_expected_groups(self):
        owners = gen.city_owners()
        total = 0
        for mode, name in gen.MASTERS.items():
            master = self.outputs[mode]
            stem = Path(name).stem
            city_dir = self.output_dir / stem
            self.assertEqual(len(list(city_dir.glob("*.m3u"))), 16)
            for city, english in legacy.CITY_NAMES_EN.items():
                city_playlist = gen.parse_playlist(city_dir / f"{stem}-{english}.m3u")
                self.assertEqual([(row.name, row.url) for row in city_playlist.entries],
                                 [(row.name, row.url) for row in master.entries])
                for expected, actual in zip(master.entries, city_playlist.entries):
                    owner = gen.infer_city(expected, owners, self.localities)
                    group = expected.group if expected.group == "市级频道" else (
                        "山东频道" if owner == city else "县级频道") if owner else expected.group
                    self.assertEqual(actual.group, group)
                    self.assertEqual(actual.extinf, re.sub(r'group-title="[^"]*"',
                                                         'group-title="' + group + '"', expected.extinf))
                total += 1
        self.assertEqual(total, 48)

    def test_city_ownership_handles_linzi_longkou_laigang_and_local_extras(self):
        owners = gen.city_owners()
        for name, city in (("LZTV-1", "淄博"), ("临淄TV-1", "淄博"), ("龙口综合", "烟台"),
                           ("莱钢综合", "济南"), ("鄄城综合", "菏泽"), ("梁山综合", "济宁"),
                           ("烟台影视", "烟台")):
            self.assertEqual(gen.infer_city(fixture_entry(name), owners, self.localities), city)
        for mode, name in gen.MASTERS.items():
            stem = Path(name).stem
            for city, english, channel in (("淄博", "Zibo", "临淄TV-1"), ("烟台", "Yantai", "龙口综合")):
                current = gen.parse_playlist(self.output_dir / stem / f"{stem}-{english}.m3u")
                entry = next(row for row in current.entries if row.name == channel)
                self.assertEqual(entry.group, "山东频道", (mode, city, channel))

    def test_second_generation_and_default_entrypoint_are_deterministic(self):
        before = output_hashes(self.output_dir)
        inputs_before = output_hashes(self.input_dir)
        repeated = gen.generate(self.input_dir, self.output_dir)
        self.assertEqual(repeated, self.summary)
        self.assertEqual(output_hashes(self.output_dir), before)
        with patch("sys.argv", ["generate_sdt_telecom.py", "--output-dir", str(self.output_dir)]):
            with patch.object(legacy, "load_sources", side_effect=AssertionError("legacy must stay unused")):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(legacy.main(), 0)
        self.assertEqual(output_hashes(self.output_dir), before)
        self.assertEqual(output_hashes(self.input_dir), inputs_before)
        report = json.loads((self.output_dir / "reports" / "SDT" / "name-order.json").read_text(encoding="utf-8"))
        self.assertEqual(report, self.summary)


if __name__ == "__main__":
    unittest.main()
