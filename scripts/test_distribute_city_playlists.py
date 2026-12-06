import contextlib
import hashlib
import io
import json
import re
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from scripts import distribute_city_playlists as distributor


HEADER = '\ufeff#EXTM3U url-tvg="https://epg.invalid/a,b.xml" x-root="keep"\r\n# root comment\r\n\r\n'
BLOCKS = [
    '#EXTINF:-1 tvg-name="CCTV1" group-title="央视频道" resolution="1920x1080" ,CCTV1\r\nhttp://live/duplicate\r\n',
    '#EXTINF:-1 tvg-name="山东卫视" group-title="卫视频道",山东卫视\r\nhttp://live/satellite\r\n',
    '#EXTINF:-1 tvg-name="山东齐鲁" group-title="山东频道",山东齐鲁\r\nhttp://live/provincial\r\n',
    '#EXTINF:-1 tvg-name="烟台综合" tvg-logo="http://logo/a,b.png" group-title="济南",烟台综合\r\n'
    '#EXTVLCOPT:http-user-agent=Root client,1\r\n#KODIPROP:inputstream.adaptive.manifest_type=hls\r\n'
    '# inline channel comment\r\nhttp://live/city-explicit?token=a,b\r\n',
    '#EXTINF:-1 tvg-name="济南,综合" x-note="keep,comma" group-title="市级频道",济南新闻,综合\r\nhttp://live/jinan\r\n',
    '#EXTINF:-1 tvg-name="临清综合" group-title=聊城 catchup="default" '
    'catchup-source="http://replay/a,b?begin=${(b)10}&end=${(e)10}",临清综合\r\nhttp://live/linqing\r\n',
    "#EXTINF:-1 tvg-name='菏泽-1' group-title='市级频道',菏泽-1\r\nhttp://live/heze\r\n",
    '#EXTINF:-1 tvg-name="莱钢综合" resolution="1920x1080" ,莱钢综合\r\nhttp://live/laigang\r\n',
    '#EXTINF:-1 tvg-name="金鹰卡通" group-title="其他频道",金鹰卡通\r\nhttp://live/duplicate\r\n',
    '#EXTINF:-1 tvg-name="金鹰卡通" group-title="其他频道",金鹰卡通-标清\r\nhttp://live/duplicate\r\n',
    '#EXTINF:-1 tvg-name="CCTV16-4K" group-title="央视频道",CCTV16-4K\r\nhttp://live/duplicate\r\n',
    '#EXTINF:-1 tvg-name="完全重复" group-title="未知分类",完全重复\r\nhttp://live/exact-duplicate\r\n',
    '#EXTINF:-1 tvg-name="完全重复" group-title="未知分类",完全重复\r\nhttp://live/exact-duplicate\r\n',
]
SOURCE_BYTES = (HEADER + ''.join(BLOCKS) + '# footer comment').encode('utf-8')
GROUP = re.compile(r'''\s+group-title\s*=\s*(?:"[^"\r\n]*"|'[^'\r\n]*'|[^\s,]+)''', re.I)


def without_groups(content):
    return GROUP.sub('', content.decode('utf-8')).encode('utf-8')


def hashes(root):
    names = (*distributor.MASTERS, 'SDU-Unicast', 'SDU-Multicast')
    return {name: hashlib.sha256((root / (name + '.m3u')).read_bytes()).hexdigest()
            for name in names}


def extinf_lines(content):
    return [line for line in content.decode('utf-8-sig').splitlines() if line.startswith('#EXTINF:')]


def urls(content):
    return [line for line in content.decode('utf-8-sig').splitlines()
            if line and not line.startswith('#')]


class DistributorTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.root = self.base / 'source'
        self.root.mkdir()
        self.output = self.base / 'output'
        for stem in (*distributor.MASTERS, 'SDU-Unicast', 'SDU-Multicast'):
            (self.root / (stem + '.m3u')).write_bytes(SOURCE_BYTES)

    def city(self, stem='SDM-Unicast', city='济南', output=None):
        directory = self.output if output is None else output
        return directory / stem / f'{stem}-{distributor.CITY_NAMES_EN[city]}.m3u'

    def test_exact_96_outputs_with_11_5_mobile_platform_split_and_untouched_9_roots(self):
        before = hashes(self.root)
        summary = distributor.generate(self.root, self.output)
        self.assertEqual(summary['source_files'], 7)
        self.assertEqual(summary['generated_playlists'], 96)
        self.assertEqual(summary['written_playlists'], 96)
        self.assertEqual(hashes(self.root), before)
        self.assertFalse((self.root / 'external').exists())
        self.assertFalse((self.root / 'reports').exists())
        self.assertFalse((self.root / 'logo').exists())
        expected = set()
        for stem in distributor.MASTERS:
            details = summary['masters'][stem + '.m3u']
            self.assertEqual(details['entries'], len(BLOCKS))
            expected_cities = (set(distributor.HUAWEI_CITIES) if stem.endswith('Huawei') else
                               set(distributor.ZTE_CITIES) if stem.endswith('ZTE') else
                               set(distributor.CITY_NAMES_EN))
            self.assertEqual(set(details['cities']), expected_cities)
            self.assertEqual(len(details['playlists']), len(expected_cities))
            expected.update(details['playlists'])
        actual = {path.relative_to(self.output).as_posix() for path in self.output.rglob('*') if path.is_file()}
        self.assertEqual(actual, expected)
        self.assertEqual(len(list((self.output / 'SDM-Multicast-Huawei').iterdir())), 11)
        self.assertEqual(len(list((self.output / 'SDM-Multicast-ZTE').iterdir())), 5)
        self.assertFalse((self.output / 'SDU-Unicast').exists())
        self.assertFalse((self.output / 'SDU-Multicast').exists())
        self.assertTrue(set(distributor.HUAWEI_CITIES).isdisjoint(distributor.ZTE_CITIES))
        self.assertEqual(set(distributor.HUAWEI_CITIES) | set(distributor.ZTE_CITIES), set(distributor.CITY_NAMES_EN))

    def test_all_bytes_except_group_preserved_in_all_city_outputs(self):
        summary = distributor.generate(self.root, self.output)
        expected = without_groups(SOURCE_BYTES)
        for details in summary['masters'].values():
            for relative in details['playlists']:
                with self.subTest(path=relative):
                    result = (self.output / relative).read_bytes()
                    self.assertEqual(without_groups(result), expected)
                    self.assertTrue(result.startswith(HEADER.encode('utf-8')))
                    self.assertTrue(result.endswith(b'# footer comment'))
                    self.assertIn(b'resolution="1920x1080" ,CCTV1\r\n', result)
                    self.assertEqual(Counter(urls(result)), Counter(urls(SOURCE_BYTES)))
                    self.assertEqual(urls(result), urls(SOURCE_BYTES))
                    self.assertEqual(len(extinf_lines(result)), len(BLOCKS))

    def test_group_city_takes_priority_and_city_localization_is_the_only_change(self):
        distributor.generate(self.root, self.output)
        jinan = extinf_lines(self.city().read_bytes())
        yantai = extinf_lines(self.city(city='烟台').read_bytes())
        liaocheng = extinf_lines(self.city(city='聊城').read_bytes())
        heze = extinf_lines(self.city(city='菏泽').read_bytes())
        # The root's explicit 济南 group wins over the conflicting 烟台 display name.
        self.assertIn('group-title="山东频道"', jinan[3])
        self.assertIn('group-title="县级频道"', yantai[3])
        self.assertIn('group-title="山东频道"', jinan[4])
        self.assertIn('group-title="市级频道"', yantai[4])
        self.assertIn('group-title=山东频道', liaocheng[5])
        self.assertIn('group-title=县级频道', jinan[5])
        self.assertIn("group-title='山东频道'", heze[6])
        self.assertIn("group-title='市级频道'", jinan[6])
        self.assertIn(' group-title="山东频道" ,莱钢综合', jinan[7])
        self.assertIn(' group-title="县级频道" ,莱钢综合', yantai[7])
        for index in (0, 1, 2, 8, 9, 10, 11, 12):
            self.assertEqual(jinan[index], extinf_lines(SOURCE_BYTES)[index])

    def test_changed_root_controls_names_logos_urls_order_insertions_and_deletions(self):
        distributor.generate(self.root, self.output)
        changed = (
            '\ufeff#EXTM3U new-header="current-root"\n# current order\n'
            '#EXTINF:-1 tvg-name="更新4K" tvg-logo="https://logo/new,4k.png" group-title="其他频道" '
            'resolution="3840x2160" ,更新4K\nhttp://new/4k\n'
            '#EXTINF:-1 tvg-name="新NBL" tvg-logo="https://logo/new.png" group-title="济南" '
            'catchup="append" catchup-source="http://new/replay?b=${(b)10}" resolution="1920x1080" ,新NBL\n'
            '#EXTVLCOPT:http-referrer=https://new/\nhttp://new/live\n'
            '#EXTINF:-1 tvg-name="新增" group-title="其他频道",新增标清\nhttp://new/live\n'
        ).encode('utf-8')
        (self.root / 'SDM-Unicast.m3u').write_bytes(changed)
        before = hashes(self.root)
        # Deliberately stale snapshots must not be used, even if they exist.
        poison = self.root / 'external' / 'SDT-Source' / 'maintained'
        poison.mkdir(parents=True)
        (poison / 'SDM-Unicast.m3u').write_bytes(SOURCE_BYTES)
        report = self.root / 'reports'
        report.mkdir()
        (report / 'SDM-Unicast.m3u').write_bytes(SOURCE_BYTES)
        summary = distributor.generate(self.root, self.output)
        self.assertEqual(summary['masters']['SDM-Unicast.m3u']['entries'], 3)
        for city in distributor.CITY_NAMES_EN:
            result = self.city(city=city).read_bytes()
            self.assertEqual(without_groups(result), without_groups(changed))
            self.assertEqual(urls(result), ['http://new/4k', 'http://new/live', 'http://new/live'])
            self.assertNotIn('影视解说', result.decode('utf-8'))
            self.assertIn('resolution="1920x1080" ', result.decode('utf-8'))
        self.assertEqual(hashes(self.root), before)
        self.assertEqual((poison / 'SDM-Unicast.m3u').read_bytes(), SOURCE_BYTES)

    def test_identical_names_and_urls_and_hd_sd_4k_are_never_deduplicated(self):
        distributor.generate(self.root, self.output)
        content = self.city().read_bytes()
        names = [entry.name for entry in distributor.parse_playlist(self.city()).entries]
        self.assertEqual(names.count('完全重复'), 2)
        self.assertIn('金鹰卡通', names)
        self.assertIn('金鹰卡通-标清', names)
        self.assertIn('CCTV16-4K', names)
        self.assertEqual(urls(content).count('http://live/duplicate'), 4)
        self.assertEqual(urls(content).count('http://live/exact-duplicate'), 2)

    def test_idempotence_and_unrelated_files_are_preserved(self):
        custom = self.output / 'SDM-Multicast-Huawei' / 'SDM-Multicast-Huawei-Qingdao.m3u'
        custom.parent.mkdir(parents=True)
        custom.write_bytes(b'custom platform file: never delete\n')
        note = self.output / 'SDT-Unicast' / 'notes.txt'
        note.parent.mkdir(parents=True)
        note.write_bytes(b'keep this unrelated file')
        first = distributor.generate(self.root, self.output)
        files = [self.output / relative for details in first['masters'].values() for relative in details['playlists']]
        before = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in files}
        second = distributor.generate(self.root, self.output)
        self.assertEqual(second['generated_playlists'], 96)
        self.assertEqual(second['written_playlists'], 0)
        self.assertEqual(before, {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in files})
        self.assertEqual(custom.read_bytes(), b'custom platform file: never delete\n')
        self.assertEqual(note.read_bytes(), b'keep this unrelated file')

    def test_default_output_is_root_and_sdu_files_are_not_read_or_distributed(self):
        # SDU is outside this module's responsibility, including its validation.
        (self.root / 'SDU-Unicast.m3u').write_bytes(b'not a playlist')
        before = hashes(self.root)
        summary = distributor.generate(self.root)
        self.assertEqual(summary['generated_playlists'], 96)
        self.assertTrue(self.city(output=self.root).is_file())
        self.assertFalse((self.root / 'SDU-Unicast').exists())
        self.assertEqual(hashes(self.root), before)

    def test_output_hardlink_cannot_modify_any_root_master(self):
        target = self.city()
        target.parent.mkdir(parents=True)
        try:
            target.hardlink_to(self.root / 'SDU-Multicast.m3u')
        except OSError as error:
            self.skipTest(f'Filesystem does not support hard links: {error}')
        before = hashes(self.root)
        with self.assertRaisesRegex(ValueError, 'aliases a root master'):
            distributor.generate(self.root, self.output)
        self.assertEqual(hashes(self.root), before)
        self.assertEqual(target.read_bytes(), SOURCE_BYTES)

    def test_missing_late_master_fails_before_any_output_is_written(self):
        (self.root / 'SDT-Multicast.m3u').unlink()
        with self.assertRaisesRegex(FileNotFoundError, 'Missing root master.*SDT-Multicast'):
            distributor.generate(self.root, self.output)
        self.assertFalse(self.output.exists())

    def test_empty_header_only_and_invalid_utf8_master_fail_before_writes(self):
        for content in (b'', b' \r\n\t', b'\xef\xbb\xbf\r\n', b'#EXTM3U\n# comment\n', b'\xff'):
            with self.subTest(content=content):
                (self.root / 'SDT-Multicast.m3u').write_bytes(content)
                with self.assertRaises(ValueError):
                    distributor.generate(self.root, self.output)
                self.assertFalse(self.output.exists())

    def test_unpaired_or_malformed_extinf_fails_before_existing_output_is_touched(self):
        sentinel = self.city()
        sentinel.parent.mkdir(parents=True)
        sentinel.write_bytes(b'previous output must survive validation failure')
        bad_values = (
            '#EXTM3U\n#EXTINF:-1,missing URL\n# option only\n',
            '#EXTM3U\n#EXTINF:-1,first\n#EXTINF:-1,second\nhttp://live\n',
            '#EXTM3U\nhttp://orphan\n',
            '#EXTM3U\n#EXTINF:-1 tvg-name="unterminated,channel\nhttp://live\n',
            '#EXTM3U\n#EXTINF:-1 no-name-separator\nhttp://live\n',
        )
        for value in bad_values:
            with self.subTest(value=value):
                (self.root / 'SDT-Multicast.m3u').write_bytes(value.encode('utf-8'))
                with self.assertRaises(ValueError):
                    distributor.generate(self.root, self.output)
                self.assertEqual(sentinel.read_bytes(), b'previous output must survive validation failure')
                self.assertEqual([path for path in self.output.rglob('*') if path.is_file()], [sentinel])

    def test_cli_root_and_output_dir(self):
        stream = io.StringIO()
        before = hashes(self.root)
        with contextlib.redirect_stdout(stream):
            distributor.main(['--root', str(self.root), '--output-dir', str(self.output)])
        self.assertEqual(json.loads(stream.getvalue())['generated_playlists'], 96)
        self.assertEqual(hashes(self.root), before)
        self.assertTrue(self.city().is_file())

    def test_escaped_quotes_and_quoted_commas_are_not_reparsed_or_reformatted(self):
        content = (
            '\ufeff#EXTM3U\n'
            '#EXTINF:-1 tvg-name="临清,原名" x-note="keep \\"quoted,field\\"" '
            'group-title="聊城" resolution="1920x1080" ,临清,新名字\n'
            '#KODIPROP:inputstream.adaptive.license_key=key,keep\n'
            'http://new/live?commas=a,b'
        ).encode('utf-8')
        for stem in distributor.MASTERS:
            (self.root / (stem + '.m3u')).write_bytes(content)
        distributor.generate(self.root, self.output)
        result = self.city(city='聊城').read_bytes()
        self.assertEqual(without_groups(result), without_groups(content))
        self.assertEqual(distributor.parse_playlist(self.city(city='聊城')).entries[0].name, '临清,新名字')
        self.assertFalse(result.endswith(b'\n'))


if __name__ == '__main__':
    unittest.main()
