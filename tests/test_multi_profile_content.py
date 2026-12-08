import json
import tempfile
import unittest
import urllib.request
from pathlib import Path

from core.marquee_overlay import MarqueeOverlayServer
from core.title_rotation import pick_next_title
from core.video_library import pick_next_video


class TestMultiProfileContent(unittest.TestCase):
    def test_video_cross_profile_claims_avoid_duplicates(self):
        with tempfile.TemporaryDirectory() as td:
            vdir = Path(td) / "videos"
            vdir.mkdir()
            for name in ("a.mp4", "b.mp4", "c.mp4"):
                (vdir / name).write_bytes(b"0")
            claims = Path(td) / "video_claims.json"
            picked = set()
            for idx in range(3):
                res = pick_next_video(
                    vdir,
                    Path(td) / f"state_{idx}.json",
                    profile_key=f"p_{idx}",
                    shared_claims_path=claims,
                )
                self.assertTrue(res["success"])
                picked.add(res["video_path"])
            self.assertEqual(len(picked), 3)

    def test_title_cross_profile_claims_avoid_duplicates(self):
        with tempfile.TemporaryDirectory() as td:
            titles = ["T1", "T2", "T3"]
            claims = Path(td) / "title_claims.json"
            picked = set()
            for idx in range(3):
                res = pick_next_title(
                    titles,
                    Path(td) / f"tstate_{idx}.json",
                    profile_key=f"p_{idx}",
                    shared_claims_path=claims,
                )
                self.assertTrue(res["success"])
                picked.add(res["title"])
            self.assertEqual(len(picked), 3)

    def test_shared_marquee_server_isolates_profiles(self):
        with tempfile.TemporaryDirectory() as td:
            p0 = Path(td) / "p0"
            p1 = Path(td) / "p1"
            p0.mkdir()
            p1.mkdir()
            (p0 / "live_comments.json").write_text(
                json.dumps({"comments": [{"id": "1", "user_id": "u1", "nickname": "Alice", "content": "awesome live!"}]}),
                encoding="utf-8",
            )
            (p1 / "live_comments.json").write_text(
                json.dumps({"comments": [{"id": "2", "user_id": "u2", "nickname": "Bob", "content": "great stream!"}]}),
                encoding="utf-8",
            )
            srv = MarqueeOverlayServer(ipc_dir=p0, config_getter=lambda: {}, port=0)
            srv.register_profile("p_1", p1, lambda: {})
            srv.start()
            try:
                port = srv.port
                self.assertTrue(srv.marquee_url_for("p_1").endswith("/marquee/p_1"))
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/marquee/p_1", timeout=3) as r:
                    data = json.loads(r.read().decode("utf-8"))
                joined = " ".join(str(x) for x in data.get("items", []))
                self.assertIn("bob", joined.lower())
                self.assertNotIn("alice", joined.lower())
            finally:
                srv.stop()


if __name__ == "__main__":
    unittest.main()
