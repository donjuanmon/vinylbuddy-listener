import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from vinylbuddy_listener.__main__ import ListenerConfig, SilenceWatcher

QUIET = {"success": False, "silence_skipped": True}
NO_MATCH = {"success": False, "error": "No match"}
MATCH = {"success": True, "recording": {"title": "Sleigh Ride"}}


def config(**changes):
    values = dict(
        server_url="http://server/", endpoint="/x", shared_token="", capture_device="d",
        capture_seconds=14, interval_seconds=15, sample_rate=44100, channels=2,
        audio_type="audio/wav", tmp_dir=Path("tmp"), request_timeout=60,
        silence_rms_threshold=150, match_cooldown_seconds=45, no_match_cooldown_seconds=15,
        same_track_cooldown_seconds=45, min_retry_seconds=15, upload_trim_lead_seconds=2,
        upload_trim_tail_seconds=2,
    )
    return ListenerConfig(**(values | changes))


class SilenceTest(unittest.TestCase):
    def setUp(self):
        patcher = patch("vinylbuddy_listener.__main__.requests.post", return_value=Mock())
        self.post = patcher.start()
        self.addCleanup(patcher.stop)

    def feed(self, *results, **changes):
        watcher = SilenceWatcher(config(**changes))
        for result in results:
            watcher.update(result)
        return watcher

    def test_clears_once_after_four_quiet_clips(self):
        watcher = self.feed(MATCH, QUIET, QUIET, QUIET)
        self.post.assert_not_called()
        for _ in range(5):
            watcher.update(QUIET)
        self.post.assert_called_once_with(
            "http://server/api/clear_now_playing", headers={}, timeout=10
        )

    def test_sound_starts_the_count_again(self):
        self.feed(MATCH, QUIET, QUIET, QUIET, NO_MATCH, QUIET, QUIET, QUIET)
        self.post.assert_not_called()

    def test_a_failed_recording_does_not_count(self):
        self.feed(MATCH, QUIET, QUIET, QUIET, None)
        self.post.assert_not_called()

    def test_leaves_matches_from_other_clients_alone(self):
        self.feed(*[QUIET] * 6)
        self.post.assert_not_called()

    def test_works_again_for_the_next_record(self):
        self.feed(*[MATCH, *[QUIET] * 5] * 2)
        self.assertEqual(self.post.call_count, 2)

    def test_tries_again_after_a_failure(self):
        self.post.side_effect = [requests.ConnectionError(), Mock()]
        watcher = self.feed(MATCH, QUIET, QUIET, QUIET)
        with self.assertRaises(requests.ConnectionError):
            watcher.update(QUIET)
        watcher.update(QUIET)
        watcher.update(QUIET)
        self.assertEqual(self.post.call_count, 2)

    def test_zero_turns_it_off_and_the_token_is_sent(self):
        self.feed(MATCH, *[QUIET] * 6, quiet_clips_to_clear=0)
        self.post.assert_not_called()
        self.feed(MATCH, *[QUIET] * 4, shared_token="t")
        self.assertEqual(self.post.call_args.kwargs["headers"], {"x-vinylbuddy-token": "t"})


if __name__ == "__main__":
    unittest.main()
