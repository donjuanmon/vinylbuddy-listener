"""Headless listener for Vinyl Buddy."""

from __future__ import annotations

import argparse
import logging
import os
import struct
import subprocess
import tempfile
import time
import wave
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv


LOGGER = logging.getLogger("vinylbuddy_listener")


@dataclass
class ListenerConfig:
    server_url: str
    endpoint: str
    shared_token: str
    capture_device: str
    capture_seconds: int
    interval_seconds: int
    sample_rate: int
    channels: int
    audio_type: str
    tmp_dir: Path
    request_timeout: int
    silence_rms_threshold: int
    match_cooldown_seconds: int
    no_match_cooldown_seconds: int
    same_track_cooldown_seconds: int
    min_retry_seconds: int
    upload_trim_lead_seconds: int
    upload_trim_tail_seconds: int
    quiet_clips_to_clear: int = 4

    @property
    def clear_url(self) -> str:
        return f"{self.server_url.rstrip('/')}/api/clear_now_playing"

    @property
    def report_url(self) -> str:
        return f"{self.server_url.rstrip('/')}/api/listener_report"

    @property
    def upload_url(self) -> str:
        return f"{self.server_url.rstrip('/')}{self.endpoint}"


def load_config() -> ListenerConfig:
    load_dotenv()
    return ListenerConfig(
        server_url=os.environ.get("VINYLBUDDY_SERVER_URL", "http://crunchytaco.local:3000"),
        endpoint=os.environ.get("VINYLBUDDY_ENDPOINT", "/api/identify-shazam"),
        shared_token=os.environ.get("VINYLBUDDY_SHARED_TOKEN", ""),
        capture_device=os.environ.get("VINYLBUDDY_CAPTURE_DEVICE", "default"),
        capture_seconds=int(os.environ.get("VINYLBUDDY_CAPTURE_SECONDS", "14")),
        interval_seconds=int(os.environ.get("VINYLBUDDY_INTERVAL_SECONDS", "15")),
        sample_rate=int(os.environ.get("VINYLBUDDY_SAMPLE_RATE", "44100")),
        channels=int(os.environ.get("VINYLBUDDY_CHANNELS", "2")),
        audio_type=os.environ.get("VINYLBUDDY_AUDIO_TYPE", "audio/wav"),
        tmp_dir=Path(os.environ.get("VINYLBUDDY_TMP_DIR", "./tmp")),
        request_timeout=int(os.environ.get("VINYLBUDDY_REQUEST_TIMEOUT", "60")),
        silence_rms_threshold=int(os.environ.get("VINYLBUDDY_SILENCE_RMS_THRESHOLD", "150")),
        match_cooldown_seconds=int(os.environ.get("VINYLBUDDY_MATCH_COOLDOWN_SECONDS", "45")),
        no_match_cooldown_seconds=int(os.environ.get("VINYLBUDDY_NO_MATCH_COOLDOWN_SECONDS", "15")),
        same_track_cooldown_seconds=int(os.environ.get("VINYLBUDDY_SAME_TRACK_COOLDOWN_SECONDS", "45")),
        min_retry_seconds=int(os.environ.get("VINYLBUDDY_MIN_RETRY_SECONDS", "15")),
        upload_trim_lead_seconds=int(os.environ.get("VINYLBUDDY_UPLOAD_TRIM_LEAD_SECONDS", "2")),
        upload_trim_tail_seconds=int(os.environ.get("VINYLBUDDY_UPLOAD_TRIM_TAIL_SECONDS", "2")),
        quiet_clips_to_clear=int(os.environ.get("VINYLBUDDY_QUIET_CLIPS_TO_CLEAR", "4")),
    )


def configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def health_check(config: ListenerConfig) -> None:
    health_url = f"{config.server_url.rstrip('/')}/api/health"
    response = requests.get(health_url, timeout=10)
    response.raise_for_status()
    payload = response.json()
    LOGGER.info("Server health: %s", payload)


def record_clip(config: ListenerConfig, output_path: Path) -> None:
    command = [
        "arecord",
        "-D",
        config.capture_device,
        "-f",
        "S16_LE",
        "-r",
        str(config.sample_rate),
        "-c",
        str(config.channels),
        "-d",
        str(config.capture_seconds),
        str(output_path),
    ]
    LOGGER.info("Recording %ss clip from %s", config.capture_seconds, config.capture_device)
    subprocess.run(command, check=True)


def auth_headers(config: ListenerConfig) -> dict[str, str]:
    return {"x-vinylbuddy-token": config.shared_token} if config.shared_token else {}


def clear_now_playing(config: ListenerConfig) -> None:
    response = requests.post(config.clear_url, headers=auth_headers(config), timeout=10)
    response.raise_for_status()


def report(config: ListenerConfig, outcome: str, **details: Any) -> None:
    """Tells the server about a clip that isn't uploaded. Only for the page, so it may fail."""
    try:
        response = requests.post(
            config.report_url,
            json={"outcome": outcome, "threshold": config.silence_rms_threshold, **details},
            headers=auth_headers(config),
            timeout=10,
        )
        response.raise_for_status()
    except requests.RequestException as error:
        LOGGER.warning("Could not report to the server: %s", error)


class SilenceWatcher:
    """Tells the server that the record has stopped, instead of leaving it to time out."""

    def __init__(self, config: ListenerConfig) -> None:
        self.config = config
        self.quiet_clips = 0
        # Only clear what this listener matched, in case another client matched something.
        self.matched = False

    def update(self, result: dict[str, Any] | None) -> None:
        if result is None:
            return  # nothing was heard or sent, so this says nothing about the record
        if not result.get("silence_skipped"):
            self.quiet_clips = 0
            self.matched = self.matched or bool(result.get("success"))
            return
        self.quiet_clips += 1
        needed = self.config.quiet_clips_to_clear
        if needed > 0 and self.matched and self.quiet_clips >= needed:
            clear_now_playing(self.config)  # if this fails, the next quiet clip tries again
            self.matched = False
            LOGGER.info("Cleared now playing after %s quiet clips", self.quiet_clips)


def upload_clip(config: ListenerConfig, clip_path: Path, rms_level: int) -> dict[str, Any]:
    with clip_path.open("rb") as audio_file:
        response = requests.post(
            config.upload_url,
            files={"audio": (clip_path.name, audio_file, config.audio_type)},
            headers={
                **auth_headers(config),
                "x-vinylbuddy-level": str(rms_level),
                "x-vinylbuddy-threshold": str(config.silence_rms_threshold),
            },
            timeout=config.request_timeout,
        )

    response.raise_for_status()
    return response.json()


def prepare_upload_clip(config: ListenerConfig, source_path: Path) -> Path:
    """Trim the edges off the capture so uploads focus on the middle of the song."""
    trimmed_path = source_path.with_name(f"{source_path.stem}-upload{source_path.suffix}")

    lead_seconds = max(0, config.upload_trim_lead_seconds)
    tail_seconds = max(0, config.upload_trim_tail_seconds)

    if lead_seconds == 0 and tail_seconds == 0:
        shutil.copyfile(source_path, trimmed_path)
        return trimmed_path

    with wave.open(str(source_path), "rb") as source_wav:
        params = source_wav.getparams()
        frame_rate = source_wav.getframerate()
        total_frames = source_wav.getnframes()

        start_frame = min(total_frames, int(lead_seconds * frame_rate))
        end_frame = max(start_frame, total_frames - int(tail_seconds * frame_rate))
        frame_count = max(0, end_frame - start_frame)

        if frame_count <= 0:
            shutil.copyfile(source_path, trimmed_path)
            return trimmed_path

        source_wav.setpos(start_frame)
        trimmed_frames = source_wav.readframes(frame_count)

    with wave.open(str(trimmed_path), "wb") as trimmed_wav:
        trimmed_wav.setparams(params)
        trimmed_wav.writeframes(trimmed_frames)

    return trimmed_path


def measure_rms(clip_path: Path) -> int:
    with wave.open(str(clip_path), "rb") as wav_file:
        rms_values: list[int] = []
        chunk_size = 4096
        sample_width = wav_file.getsampwidth()
        frame_width = wav_file.getnchannels() * sample_width

        while True:
            frames = wav_file.readframes(chunk_size)
            if not frames:
                break
            sample_count = len(frames) // sample_width
            if sample_count == 0:
                continue

            if sample_width != 2:
                raise ValueError(f"Unsupported sample width for RMS calculation: {sample_width}")

            if len(frames) % frame_width != 0:
                continue

            samples = struct.unpack(f"<{sample_count}h", frames)
            square_sum = sum(sample * sample for sample in samples)
            rms_values.append(int((square_sum / sample_count) ** 0.5))

    if not rms_values:
        return 0

    return sum(rms_values) // len(rms_values)


def extract_track_key(result: dict[str, Any]) -> str | None:
    if not result.get("success"):
        return None

    recording = result.get("recording") or {}
    release = result.get("release") or {}
    title = recording.get("title") or ""
    artist = recording.get("artist") or release.get("artist") or ""
    album = release.get("title") or ""

    key = "|".join(part.strip().lower() for part in (artist, title, album) if part)
    return key or None


def extract_duration_seconds(result: dict[str, Any] | None) -> int | None:
    if not result or not result.get("success"):
        return None

    recording = result.get("recording") or {}
    raw_duration = recording.get("duration")
    if raw_duration is None:
        return None

    try:
        duration = int(raw_duration)
    except (TypeError, ValueError):
        return None

    if duration <= 0:
        return None

    if duration > 1000:
        duration = duration // 1000

    return duration


def clamp_sleep_seconds(value: int, minimum: int, maximum: int) -> int:
    return max(minimum, min(value, maximum))


def determine_sleep_seconds(
    config: ListenerConfig,
    result: dict[str, Any] | None,
    current_track_key: str | None,
    previous_track_key: str | None,
) -> int:
    if result is None:
        return config.interval_seconds

    if not result.get("success"):
        return config.no_match_cooldown_seconds

    duration_seconds = extract_duration_seconds(result)
    adaptive_retry_seconds = None
    if duration_seconds:
        adaptive_retry_seconds = clamp_sleep_seconds(
            max(duration_seconds // 3, config.min_retry_seconds),
            config.min_retry_seconds,
            config.match_cooldown_seconds,
        )

    if current_track_key and current_track_key == previous_track_key:
        if adaptive_retry_seconds is not None:
            return clamp_sleep_seconds(
                adaptive_retry_seconds,
                config.min_retry_seconds,
                config.same_track_cooldown_seconds,
            )
        return config.same_track_cooldown_seconds

    if adaptive_retry_seconds is not None:
        return adaptive_retry_seconds

    return config.match_cooldown_seconds


def run_once(config: ListenerConfig) -> dict[str, Any]:
    config.tmp_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=config.tmp_dir, suffix=".wav", delete=False) as temp_file:
        clip_path = Path(temp_file.name)
    upload_path = clip_path

    try:
        record_clip(config, clip_path)
        rms_level = measure_rms(clip_path)
        LOGGER.info("Average RMS level: %s", rms_level)
        if rms_level < config.silence_rms_threshold:
            LOGGER.info(
                "Skipping upload because RMS %s is below silence threshold %s",
                rms_level,
                config.silence_rms_threshold,
            )
            report(config, "quiet", level=rms_level)
            return {
                "success": False,
                "method": "listener",
                "error": "Silence threshold not reached",
                "silence_skipped": True,
                "rms_level": rms_level,
            }

        upload_path = prepare_upload_clip(config, clip_path)
        LOGGER.info(
            "Uploading prepared clip %s (lead trim %ss, tail trim %ss)",
            upload_path.name,
            config.upload_trim_lead_seconds,
            config.upload_trim_tail_seconds,
        )
        result = upload_clip(config, upload_path, rms_level)
        if result.get("success"):
            recording = result.get("recording") or {}
            LOGGER.info(
                "Matched track: %s - %s",
                recording.get("artist") or "Unknown artist",
                recording.get("title") or "Unknown title",
            )
        else:
            LOGGER.info(
                "No match: %s",
                result.get("error") or result.get("message") or "Unknown failure",
            )
        return result
    finally:
        try:
            clip_path.unlink()
        except FileNotFoundError:
            pass
        if upload_path != clip_path:
            try:
                upload_path.unlink()
            except FileNotFoundError:
                pass


def main() -> None:
    parser = argparse.ArgumentParser(description="Headless Vinyl Buddy listener")
    parser.add_argument("--once", action="store_true", help="Capture and upload a single clip")
    parser.add_argument("--health-check", action="store_true", help="Only verify server health")
    args = parser.parse_args()

    configure_logging()
    config = load_config()

    if args.health_check:
        health_check(config)
        return

    if args.once:
        run_once(config)
        return

    LOGGER.info("Starting Vinyl Buddy listener loop")
    last_track_key: str | None = None
    silence = SilenceWatcher(config)
    while True:
        result: dict[str, Any] | None = None
        current_track_key: str | None = None
        previous_track_key = last_track_key
        try:
            result = run_once(config)
            current_track_key = extract_track_key(result)
            if current_track_key:
                last_track_key = current_track_key
            silence.update(result)
        except requests.RequestException as error:
            LOGGER.error("Network error: %s", error)
        except subprocess.CalledProcessError as error:
            LOGGER.error("Capture failed: %s", error)
            report(config, "capture_error", error=f"arecord ended with status {error.returncode}")
        except Exception as error:  # pragma: no cover - final safety net
            LOGGER.exception("Unexpected listener error: %s", error)

        sleep_seconds = determine_sleep_seconds(
            config,
            result,
            current_track_key,
            previous_track_key,
        )
        LOGGER.info("Sleeping for %ss before next capture", sleep_seconds)
        time.sleep(sleep_seconds)


if __name__ == "__main__":
    main()
