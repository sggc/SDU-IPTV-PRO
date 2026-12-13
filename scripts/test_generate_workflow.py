import re
import shlex
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MASTERS = {
    "SDU-Unicast.m3u", "SDU-Multicast.m3u",
    "SDM-Unicast.m3u", "SDM-Unicast-Rtsp.m3u",
    "SDM-Multicast-Huawei.m3u", "SDM-Multicast-ZTE.m3u",
    "SDT-Unicast.m3u", "SDT-Unicast-Rtsp.m3u", "SDT-Multicast.m3u",
}
CITY_DIRECTORIES = {name.removesuffix(".m3u") for name in MASTERS
                    if not name.startswith("SDU-")}


class DailyWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workflow = (ROOT / ".github/workflows/generate.yml").read_text(encoding="utf-8")

    def test_daily_generation_does_not_run_snapshot_importers(self):
        self.assertIn("run: python scripts/distribute_city_playlists.py", self.workflow)
        for script in ("merge_sdm_unicast_additions.py", "generate_sdm_multicast.py",
                       "generate_sdt_unicast.py", "generate_sdt_telecom.py",
                       "align_sdt_with_mobile.py"):
            with self.subTest(script=script):
                self.assertNotIn("python scripts/" + script, self.workflow)
        self.assertNotIn("scripts.test_align_sdt_with_mobile", self.workflow)
        self.assertNotIn("scripts.test_generate_sdm_multicast", self.workflow)

    def test_unicom_city_multicast_is_maintained_independently(self):
        self.assertNotIn("generate_sdu_multicast.py", self.workflow)
        self.assertFalse((ROOT / "scripts/generate_sdu_multicast.py").exists())

    def test_byte_guard_covers_all_nine_root_masters(self):
        record = self.workflow.split("- name: Record all nine root masters", 1)[1]
        record = record.split("\n      - name:", 1)[0]
        paths = re.findall(r"\bSD[UMT]-[A-Za-z-]+\.m3u\b", record)
        self.assertEqual(len(paths), 9)
        self.assertEqual(set(paths), MASTERS)
        self.assertIn('sha256sum --check "$RUNNER_TEMP/iptv-root-masters.sha256"', self.workflow)
        self.assertLess(self.workflow.index("Record all nine root masters"),
                        self.workflow.index("run: python scripts/distribute_city_playlists.py"))
        self.assertLess(self.workflow.index("sha256sum --check"),
                        self.workflow.index("git add --"))

    def test_auto_commit_stages_only_the_seven_mobile_and_telecom_city_directories(self):
        command = re.search(r"git add -- (.+?)\n          if", self.workflow, re.S).group(1)
        directories = shlex.split(command.replace("\\\n", " "))
        self.assertEqual(set(directories), CITY_DIRECTORIES)
        self.assertEqual(len(directories), 7)
        self.assertNotIn("SDU-Multicast", directories)
        self.assertNotIn("git add -A", self.workflow)
        self.assertNotIn("git push --force", self.workflow)

    def test_distribution_regressions_run_and_generation_is_serialized(self):
        self.assertIn("scripts.test_distribute_city_playlists", self.workflow)
        self.assertIn("scripts.test_generate_workflow", self.workflow)
        self.assertIn("contents: write", self.workflow)
        self.assertIn("cancel-in-progress: false", self.workflow)


if __name__ == "__main__":
    unittest.main()
