import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from tests.test_silence import config
from vinylbuddy_listener.__main__ import report, run_once


def record(sample):
    def write(_config, path):
        with wave.open(str(path), "wb") as wav:
            wav.setnchannels(2)
            wav.setsampwidth(2)
            wav.setframerate(44100)
            wav.writeframes(sample.to_bytes(2, "little") * 2 * 44100 * 5)
    return write


class ReportTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.config = config(tmp_dir=Path(folder.name), shared_token="t")
        patcher = patch("vinylbuddy_listener.__main__.requests.post")
        self.post = patcher.start()
        self.addCleanup(patcher.stop)
        self.post.return_value = Mock(json=lambda: {"success": True})

    def run_with(self, sample):
        with patch("vinylbuddy_listener.__main__.record_clip", record(sample)):
            return run_once(self.config)

    def test_a_quiet_clip_is_reported_and_not_uploaded(self):
        self.assertTrue(self.run_with(20)["silence_skipped"])
        self.post.assert_called_once_with(
            "http://server/api/listener_report",
            json={"outcome": "quiet", "threshold": 150, "level": 20},
            headers={"x-vinylbuddy-token": "t"},
            timeout=10,
        )

    def test_an_upload_carries_the_level(self):
        self.run_with(1000)
        self.post.assert_called_once()
        self.assertEqual(self.post.call_args.args[0], "http://server/x")
        self.assertEqual(self.post.call_args.kwargs["headers"], {
            "x-vinylbuddy-token": "t",
            "x-vinylbuddy-level": "1000",
            "x-vinylbuddy-threshold": "150",
        })

    def test_a_server_that_is_down_or_older_does_not_stop_the_listener(self):
        self.post.side_effect = requests.ConnectionError()
        self.assertTrue(self.run_with(20)["silence_skipped"])
        self.post.side_effect = None
        self.post.return_value.raise_for_status.side_effect = requests.HTTPError("404")
        report(self.config, "capture_error", error="x")


if __name__ == "__main__":
    unittest.main()
