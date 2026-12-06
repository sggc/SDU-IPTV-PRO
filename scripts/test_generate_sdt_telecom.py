import tempfile
import unittest
from collections import Counter
from pathlib import Path

from scripts import generate_sdt_telecom as gen


class TelecomPlaylistGenerationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.assets, cls.localities = gen.load_assets()
        cls.old_logos = gen.collect_existing_logos()
        cls.channels, cls.parsed_count = gen.load_sources(gen.DEFAULT_SOURCE_DIR, cls.localities)
        for channels in cls.channels.values():
            for channel in channels:
                if not gen.has_usable_logo(channel, channel.logo, cls.assets):
                    channel.logo = gen.find_logo(channel, cls.assets, cls.old_logos)
        cls.mobile_order = gen.mobile_channel_order()
        for mode in cls.channels:
            cls.channels[mode] = gen.sort_channels_like_mobile(cls.channels[mode], cls.mobile_order)
        cls.replay_index = gen.build_replay_index(cls.channels)

    def test_snapshots_parse_dedupe_and_follow_mobile_order(self):
        self.assertEqual(self.parsed_count, 1072)
        self.assertEqual({mode: len(items) for mode, items in self.channels.items()}, {
            "unicast": 248,
            "rtsp": 259,
            "multicast": 260,
        })
        for mode, channels in self.channels.items():
            self.assertEqual(len({(item.name, item.url) for item in channels}), len(channels))
            self.assertTrue(all(gen.mode_for(item.url) == mode for item in channels))
        ranks = [self.mobile_order[gen.clean_name(item.name)] for item in self.channels["unicast"]
                 if gen.clean_name(item.name) in self.mobile_order]
        self.assertEqual(ranks, sorted(ranks))

    def test_mobile_name_cleanup_and_alias_mapping(self):
        self.assertEqual(gen.clean_name("CCTV-16高清"), "CCTV16")
        self.assertEqual(gen.clean_name("CCTV-4K 超高清"), "CCTV4K")
        self.assertEqual(gen.clean_name("CCTV-16 4K"), "CCTV16-4K")
        self.assertEqual(gen.clean_name("CCTV16-4K"), "CCTV16-4K")
        self.assertEqual(gen.clean_name("湖南卫视-4K"), "湖南卫视4K")
        self.assertEqual(gen.clean_name("济宁高新"), "济宁高新区")
        self.assertEqual(gen.clean_name("济南体育"), "济南文旅体育")
        self.assertEqual(gen.clean_name("海洋频道"), "山东海洋频道")
        self.assertEqual(gen.clean_name("中国教育-1标清"), "中国教育-1")
        self.assertEqual(gen.clean_name("齐鲁频道高清"), "山东齐鲁")
        self.assertEqual(gen.clean_name("济南新闻高清"), "济南新闻综合")
        self.assertEqual(gen.clean_name("青岛QTV-1"), "青岛QTV-1")
        self.assertTrue(all(
            not channel.name.endswith(("高清", "标清", "超清", "超高清", "高清版"))
            for channels in self.channels.values()
            for channel in channels
        ))
        qilu = next(item for item in self.channels["unicast"] if item.name == "山东齐鲁")
        self.assertEqual(qilu.group, "山东频道")
        weifang_news = next(item for item in self.channels["unicast"] if item.name == "潍坊新闻")
        self.assertTrue(weifang_news.logo.startswith(gen.LOGO_BASE_URL + "山东/"))
        self.assertNotIn("山东已停用", weifang_news.logo)
        self.assertNotIn("山东已废弃", weifang_news.logo)
        cctv4k = next(item for item in self.channels["rtsp"] if item.name == "CCTV4K")
        cctv16_4k = next(item for item in self.channels["rtsp"] if item.name == "CCTV16-4K")
        self.assertTrue(cctv4k.logo.endswith("/logo/CCTV4K.png"))
        self.assertTrue(cctv16_4k.logo.endswith("/logo/CCTV16.png"))
        jining = next(item for item in self.channels["unicast"] if item.name == "济宁高新区")
        self.assertTrue(jining.logo.startswith(gen.LOGO_BASE_URL + "山东/"))
        urban_theatre = next(item for item in self.channels["unicast"] if item.name == "都市剧场")
        self.assertTrue(urban_theatre.logo.endswith("/logo/山东/济南都市.png"))

    def test_city_mapping_includes_linzi_and_preserves_city_groups(self):
        lz_tv = next(item for item in self.channels["unicast"] if item.name == "LZTV-1")
        self.assertEqual(lz_tv.city, "淄博")
        self.assertEqual(gen.city_group(lz_tv, "淄博"), "山东频道")
        self.assertEqual(gen.city_group(lz_tv, "济南"), "县级频道")
        self.assertTrue(lz_tv.logo.endswith("/logo/山东/淄博临淄1.png"))

        municipal = next(item for item in self.channels["unicast"] if item.name == "青岛QTV-1")
        self.assertEqual(municipal.group, "市级频道")
        self.assertEqual(gen.city_group(municipal, "青岛"), "市级频道")

    def test_multicast_proxy_and_http_then_rtsp_replay_priority(self):
        self.assertEqual(
            gen.multicast_proxy_url("rtp://239.21.1.120:5002"),
            "http://192.168.10.1:5140/rtp/239.21.1.120:5002?fcc=150.138.8.132:8027",
        )
        mcast = gen.Channel("ONLY-RTSP", "rtp://239.21.1.120:5002", "其他频道", "test")
        http = gen.Channel("HTTP-AVAILABLE", "http://origin/live.m3u8", "其他频道", "test")
        rtsp = gen.Channel("ONLY-RTSP", "rtsp://origin/live.smil", "其他频道", "test")
        index = {
            "unicast": {"HTTP-AVAILABLE": [http]},
            "rtsp": {"ONLY-RTSP": [rtsp]},
        }
        self.assertIs(gen.find_replay_channel(mcast, index), rtsp)
        http_mcast = gen.Channel("HTTP-AVAILABLE", "rtp://239.21.1.121:5002", "其他频道", "test")
        self.assertIs(gen.find_replay_channel(http_mcast, index), http)
        self.assertIn('catchup="append"', gen.extinf(mcast, "其他频道", "multicast", index))
        self.assertIn('catchup="default"', gen.extinf(http_mcast, "其他频道", "multicast", index))
        self.assertIn("startTime=", gen.extinf(http_mcast, "其他频道", "multicast", index))
        marine = next(item for item in self.channels["multicast"] if item.name == "山东海洋频道")
        marine_replay = gen.find_replay_channel(marine, self.replay_index)
        self.assertEqual(gen.mode_for(marine_replay.url), "unicast")
        self.assertIn("CHANNEL00000662", marine_replay.url)

    def test_all_outputs_have_valid_proxy_urls_logos_and_replay(self):
        self.assertTrue(all(channel.logo for values in self.channels.values() for channel in values))
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            counts = gen.write_outputs(self.channels, output_dir, self.replay_index)
            self.assertEqual(counts, {"unicast": 248, "rtsp": 259, "multicast": 260})
            entry_count, missing_logos, missing_replays = gen.validate_outputs(
                self.channels, output_dir, self.replay_index
            )
            self.assertEqual(entry_count, sum(counts.values()) * 17)
            self.assertEqual(missing_logos, [])
            self.assertEqual(missing_replays, [])
            for _, (master, city_dir, _) in gen.OUTPUTS.items():
                self.assertTrue((output_dir / master).is_file())
                self.assertEqual(len(list((output_dir / city_dir).glob("*.m3u"))), 16)

    def test_available_city_local_channel_counts_are_explicit(self):
        counts = Counter(
            channel.city
            for channel in self.channels["unicast"]
            if channel.city and channel.group != "市级频道"
        )
        self.assertGreater(counts["济南"], 0)
        self.assertGreater(counts["淄博"], 0)
        self.assertEqual(counts["枣庄"], 0)


if __name__ == "__main__":
    unittest.main()
