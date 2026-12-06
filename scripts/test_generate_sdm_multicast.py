import copy
import csv
import json
import re
import tempfile
import unittest
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from scripts import generate_sdm_multicast as generator
from scripts import merge_sdm_unicast_additions as merger

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "external" / "SDM-Source"


def playback_key(row):
    """Keep playback data strict while allowing maintained channel labels/logos."""
    attrs = tuple(sorted((key, value) for key, value in row["attrs"].items()
                         if key not in {"tvg-name", "tvg-logo"}))
    return row["extinf"].split(None, 1)[0], attrs, row["url"]


def assert_unicast_preserved(case, baseline, current, additions):
    baseline_keys = list(map(playback_key, baseline))
    original = Counter(baseline_keys)
    case.assertEqual(Counter(map(playback_key, current)),
                     original + Counter(map(playback_key, additions)))
    case.assertEqual([playback_key(row) for row in current
                      if playback_key(row) in original], baseline_keys)


class UnicastPreservationTests(unittest.TestCase):
    @staticmethod
    def entry(name, url):
        attrs = {"tvg-name": name, "tvg-logo": "logo/" + name + ".png",
                 "group-title": "其他频道", "catchup": "default",
                 "catchup-source": url + "?startTime=${(b)10}&endTime=${(e)10}"}
        return {"name": name, "url": url, "attrs": attrs,
                "extinf": "#EXTINF:-1 " + " ".join(f'{key}="{value}"' for key, value in attrs.items()) + "," + name}

    def test_channel_rename_and_logo_update_preserve_playback(self):
        original = self.entry("影视解说", "http://stream/CHANNEL00002032")
        renamed = self.entry("NBL", original["url"])
        added = self.entry("新增频道", "http://stream/CHANNEL00000047")
        assert_unicast_preserved(self, [original], [added, renamed], [added])

    def test_playback_attribute_and_duration_changes_are_rejected(self):
        original = self.entry("频道A", "http://stream/CHANNEL00000001")
        for field in ("group-title", "catchup", "catchup-source", "catchup-days", "tvg-id"):
            with self.subTest(field=field):
                changed = copy.deepcopy(original)
                changed["attrs"][field] = "changed"
                with self.assertRaises(AssertionError):
                    assert_unicast_preserved(self, [original], [changed], [])
        for field in ("url", "extinf"):
            with self.subTest(field=field):
                changed = copy.deepcopy(original)
                changed[field] = ("http://other/CHANNEL00000001" if field == "url"
                                  else changed[field].replace("#EXTINF:-1", "#EXTINF:60", 1))
                with self.assertRaises(AssertionError):
                    assert_unicast_preserved(self, [original], [changed], [])

    def test_removal_and_unexpected_duplicates_are_rejected(self):
        first = self.entry("频道A", "http://stream/CHANNEL00000001")
        second = self.entry("频道B", "http://stream/CHANNEL00000002")
        baseline = [first, first, second]
        assert_unicast_preserved(self, baseline, baseline, [])
        for changed in ([first, second], [first, first, second, second]):
            with self.subTest(entries=len(changed)), self.assertRaises(AssertionError):
                assert_unicast_preserved(self, baseline, changed, [])

    def test_existing_entry_order_is_preserved(self):
        first = self.entry("频道A", "http://stream/CHANNEL00000001")
        second = self.entry("频道B", "http://stream/CHANNEL00000002")
        with self.assertRaises(AssertionError):
            assert_unicast_preserved(self, [first, second], [second, first], [])


class IdentityTests(unittest.TestCase):
    def test_quality_variants_remain_distinct(self):
        self.assertEqual(generator.normalize("CCTV-16超高清"), "CCTV16-4K")
        self.assertEqual(generator.normalize("CCTV-16高清"), "CCTV16")
        self.assertEqual(generator.normalize("CCTV-5+高清"), "CCTV5+")
        self.assertEqual(generator.normalize("金鹰卡通标清"), "金鹰卡通-标清")
        self.assertEqual(generator.normalize("金鹰卡通-标清"), "金鹰卡通-标清")
        self.assertEqual(generator.normalize("金鹰卡通高清"), "金鹰卡通")

    def test_unrelated_hosts_share_the_same_content_identity(self):
        self.assertEqual(generator.identity("http://node-a/00/SNM/CHANNEL00000047/index.m3u8"),
                         generator.identity("rtsp://node-b/11111111/CHANNEL00000047"))
        self.assertEqual(generator.identity("rtsp://node/PLTV/88888888/224/3221227683/384100291.smil"), "PLTV:3221227683")

    def test_proxy_keeps_each_original_fcc(self):
        for address in ("223.99.189.18", "223.99.189.16"):
            actual = generator.proxy_url("rtp://239.253.2.202:9756?ChannelFCCPort=8089&ChannelFCCIP=" + address)
            self.assertEqual(actual, generator.PROXY + "239.253.2.202:9756?fcc=" + address + ":8089")
        self.assertEqual(generator.proxy_url("rtp://239.253.7.43:53043"), generator.PROXY + "239.253.7.43:53043")

    def test_shared_replay_is_rejected_even_when_the_id_looks_valid(self):
        row = {"platform": "Huawei", "code": "CHANNEL00000001", "replay": "rtsp://node/PLTV/88888888/224/123/a.smil"}
        owners = defaultdict(set, {("Huawei", row["replay"]): {"CHANNEL00000001", "CHANNEL00000002"}})
        self.assertEqual(generator.replay_problem(row, owners), "多个频道共享回看地址")
        row["replay"] = "http://node/CHANNEL00004002/index.m3u8"
        self.assertEqual(generator.replay_problem(row, owners), "回看频道ID不符")

    def test_existing_query_is_preserved_for_catchup(self):
        self.assertEqual(generator.append_times("http://node/channel?channelid=1"),
                         "http://node/channel?channelid=1&startTime=${(b)10}&endTime=${(e)10}")


class CleanupTests(unittest.TestCase):
    def test_cleanup_removes_only_unchanged_wrong_platform_city_files(self):
        row = {"epg_name": "CCTV1", "name": "CCTV1", "logo": "", "group": "央视频道", "city": "",
               "url": "rtp://239.253.7.43:53043"}
        city_platforms = {city: "Huawei" for city in generator.shared.CITY_NAMES_EN}
        city_platforms["青岛"] = "ZTE"
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            directory = output / "SDM-Multicast-Huawei"
            directory.mkdir()
            wrong = directory / "SDM-Multicast-Huawei-Qingdao.m3u"
            correct = directory / "SDM-Multicast-Huawei-Jinan.m3u"
            wrong.write_text(generator.render([row], "multicast", "青岛"), encoding="utf-8")
            correct.write_text("retained city playlist\n", encoding="utf-8")
            generator.remove_unsupported_city_files(output, "Huawei", [row], city_platforms)
            self.assertFalse(wrong.exists())
            self.assertEqual(correct.read_text(encoding="utf-8"), "retained city playlist\n")
            wrong.write_text("manually edited playlist\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "has local changes, preserved"):
                generator.remove_unsupported_city_files(output, "Huawei", [row], city_platforms)
            self.assertEqual(wrong.read_text(encoding="utf-8"), "manually edited playlist\n")


class SnapshotOutputTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.snapshot = json.loads((SOURCE / "channels.json").read_text(encoding="utf-8"))
        cls.city_platforms = generator.city_platforms_from_snapshot(cls.snapshot)
        cls.sources = defaultdict(dict)
        for row in cls.snapshot["records"]:
            if row["url"].startswith("rtp://"):
                cls.sources[row["platform"]][urlsplit(row["url"]).netloc] = row
        cls.masters = {platform: generator.parse(ROOT / f"SDM-Multicast-{platform}.m3u") for platform in generator.PLATFORMS}
        with (ROOT / "reports/SDM/channel-comparison.csv").open(encoding="utf-8-sig", newline="") as stream:
            cls.audit = list(csv.DictReader(stream))

    def test_raw_inventory_is_complete(self):
        self.assertEqual(sum(item["rows"] for item in self.snapshot["manifest"]), self.snapshot["raw_rows"])
        self.assertEqual(len(self.snapshot["manifest"]), self.snapshot["raw_files"])
        for platform, entries in self.masters.items():
            self.assertEqual(len(entries), len(self.sources[platform]))
            self.assertEqual(len(entries), len({row["name"] for row in entries}))

    def test_every_address_fcc_and_replay_match_original_channel(self):
        for platform, entries in self.masters.items():
            actual_endpoints = set()
            for entry in entries:
                self.assertTrue(entry["url"].startswith(generator.PROXY))
                address = entry["url"][len(generator.PROXY):].split("?", 1)[0]
                raw = self.sources[platform][address]
                actual_endpoints.add(address)
                original_query = parse_qs(urlsplit(raw["url"]).query)
                actual_query = parse_qs(urlsplit(entry["url"]).query)
                if original_query.get("ChannelFCCIP") and original_query.get("ChannelFCCPort"):
                    expected = original_query["ChannelFCCIP"][0] + ":" + original_query["ChannelFCCPort"][0]
                    self.assertEqual(actual_query, {"fcc": [expected]})
                else:
                    self.assertEqual(actual_query, {})
                replay = entry["attrs"].get("catchup-source", "")
                if replay:
                    self.assertNotIn("CHANNEL00004002", replay)
                    self.assertEqual(re.search(r"CHANNEL\d+", replay).group(), raw["code"])
                    self.assertEqual(urlsplit(replay).hostname, "ucdn.sd.chinamobile.com" if platform == "Huawei" else "ucdn-zte.sd.chinamobile.com")
            self.assertEqual(actual_endpoints, set(self.sources[platform]))

    def test_all_city_playlists_preserve_streams_and_local_groups(self):
        for platform, main in self.masters.items():
            by_name = {row["name"]: row for row in self.audit if row["platform"] == platform}
            stem = "SDM-Multicast-" + platform
            for city, english in generator.shared.CITY_NAMES_EN.items():
                if self.city_platforms[city] != platform:
                    continue
                entries = generator.parse(ROOT / stem / f"{stem}-{english}.m3u")
                self.assertEqual([(row["name"], row["url"]) for row in entries], [(row["name"], row["url"]) for row in main])
                for entry, original in zip(entries, main):
                    owner = by_name[entry["name"]]["city"]
                    expected = original["attrs"]["group-title"]
                    if owner == city:
                        expected = "山东频道"
                    elif owner and expected != "市级频道":
                        expected = "县级频道"
                    self.assertEqual(entry["attrs"]["group-title"], expected)

    def test_each_city_has_exactly_one_capture_supported_platform(self):
        self.assertEqual(set(self.city_platforms), set(generator.shared.CITY_NAMES_EN))
        for city, english in generator.shared.CITY_NAMES_EN.items():
            present = []
            for platform in generator.PLATFORMS:
                stem = f"SDM-Multicast-{platform}"
                if (ROOT / stem / f"{stem}-{english}.m3u").exists():
                    present.append(platform)
            self.assertEqual(present, [self.city_platforms[city]], city)
        self.assertEqual({city for city, platform in self.city_platforms.items() if platform == "ZTE"},
                         {"青岛", "烟台", "威海", "潍坊", "日照"})
        self.assertEqual(self.city_platforms["泰安"], "Huawei")

    def test_regional_platforms_are_backed_by_original_address_evidence(self):
        prefixes = {prefix: city for city, data in self.snapshot["regions"].items() for prefix in data["prefixes"]}
        observed = defaultdict(set)
        for row in self.snapshot["records"]:
            detected = generator.platform_for(row["url"], row["replay"], {})
            for filename in row["files"]:
                observed[prefixes[Path(filename).stem[:3]]].add(detected)
        for city, evidence in self.snapshot["regions"].items():
            self.assertEqual(observed[city], {evidence["platform"]}, city)
        invalid = copy.deepcopy(self.snapshot)
        invalid["regions"]["青岛"]["platform"] = "Huawei"
        with self.assertRaisesRegex(ValueError, "Conflicting regional platforms"):
            generator.city_platforms_from_snapshot(invalid)
        invalid.pop("regions")
        with self.assertRaisesRegex(ValueError, "Regional evidence missing"):
            generator.city_platforms_from_snapshot(invalid)

    def test_logos_are_active_local_assets_and_shandong_channels_use_shandong(self):
        for platform, entries in self.masters.items():
            by_name = {row["name"]: row for row in self.audit if row["platform"] == platform}
            for entry in entries:
                logo = entry["attrs"].get("tvg-logo", "")
                self.assertTrue(logo.startswith(generator.shared.LOGO_BASE_URL))
                relative = unquote(logo[len(generator.shared.LOGO_BASE_URL):])
                self.assertTrue((ROOT / "logo" / relative).is_file(), relative)
                self.assertNotIn("山东已停用", relative)
                self.assertNotIn("山东已废弃", relative)
                if by_name[entry["name"]]["city"]:
                    self.assertTrue(relative.startswith("山东/"), relative)

    def test_4k_and_standard_definition_are_preserved(self):
        for entries in self.masters.values():
            by_name = {row["name"]: row for row in entries}
            self.assertEqual(sum("4K" in name for name in by_name), 11)
            self.assertIn("CCTV4K", by_name)
            self.assertIn("CCTV16-4K", by_name)
            for name in ("金鹰卡通", "金鹰卡通-标清"):
                self.assertEqual(by_name[name]["attrs"]["tvg-name"], "金鹰卡通")

    def test_baseline_unicast_entries_are_preserved_and_additions_verified(self):
        expected_channels = {
            "HTTP": {"财富天下", "四海钓鱼", "快乐购物", "临清综合", "莱钢综合", "龙口综合"},
            "RTSP": {"滕州综合", "广饶综合", "龙口综合"},
        }
        for mode, filename in merger.MASTERS.items():
            baseline = generator.parse(SOURCE / ("baseline-" + filename))
            current = generator.parse(ROOT / filename)
            additions = merger.planned_additions(ROOT, mode)
            assert_unicast_preserved(self, baseline, current, additions)
            self.assertEqual({row["name"] for row in additions if not row["name"].endswith("-标清")}, expected_channels[mode])
            self.assertEqual([row["name"] for row in additions if row["name"].endswith("-标清")], ["金鹰卡通-标清"])
            for row in additions:
                raw_addresses = {raw["url"] if mode == "HTTP" else raw["replay"]
                                 for raw in self.snapshot["records"] if raw["platform"] == row["platform"]}
                self.assertIn(row["url"], raw_addresses)
                self.assertTrue(row["attrs"].get("catchup-source"))
            names = {row["name"] for row in current}
            self.assertTrue({"金鹰卡通", "金鹰卡通-标清"}.issubset(names))

    def test_unicast_city_files_include_added_channels_and_preserve_parameters(self):
        owners = {"临清综合": "聊城", "莱钢综合": "济南", "龙口综合": "烟台",
                  "滕州综合": "枣庄", "广饶综合": "东营"}
        for filename in merger.MASTERS.values():
            stem = Path(filename).stem
            master = generator.parse(ROOT / filename)
            for city, english in generator.shared.CITY_NAMES_EN.items():
                rows = generator.parse(ROOT / stem / f"{stem}-{english}.m3u")
                self.assertEqual([(row["name"], row["url"]) for row in rows],
                                 [(row["name"], row["url"]) for row in master])
                for row, original in zip(rows, master):
                    self.assertEqual({k: v for k, v in row["attrs"].items() if k != "group-title"},
                                     {k: v for k, v in original["attrs"].items() if k != "group-title"})
                    if row["name"] in owners:
                        expected = "山东频道" if owners[row["name"]] == city else "县级频道"
                        self.assertEqual(row["attrs"]["group-title"], expected, (city, row["name"]))

    def test_report_candidates_are_exactly_the_unseen_identities(self):
        for platform in generator.PLATFORMS:
            for mode in ("HTTP", "RTSP"):
                rows = generator.parse(ROOT / "reports/SDM" / f"SDM-New-{mode}-{platform}.m3u")
                expected = {row["http" if mode == "HTTP" else "rtsp"] for row in self.audit
                            if row["platform"] == platform and row[mode.lower() + "_status"] not in ("已有内容ID", "异常回看已排除")}
                self.assertEqual({row["url"] for row in rows}, expected)
                self.assertEqual(len(rows), len(expected))


if __name__ == "__main__":
    unittest.main()
