# Vinyl Buddy Listener

`vinylbuddy-listener` is a headless Raspberry Pi listener for [Vinyl Buddy](https://github.com/potseeslc/vinylbuddy).

It captures short clips from a local ALSA device, uploads them to a Vinyl Buddy server, and lets the server update now-playing data for the web kiosk and Home Assistant.

This repo is meant for bare-metal Linux installs on listener devices such as a Raspberry Pi 3. It is intentionally not Docker-first so local USB audio access stays simple.

## What It Does

- records a short WAV clip with `arecord`
- uploads that clip to Vinyl Buddy
- logs whether a match was found
- waits, then repeats

## Requirements

- Linux device with ALSA capture support
- Python 3.11+
- `arecord`
- network access to a Vinyl Buddy server

## Quick Start

1. Clone this repo on the Pi
2. Create a virtualenv
3. Copy `.env.example` to `.env`
4. Update the ALSA device and server URL
5. Optional: set `VINYLBUDDY_SHARED_TOKEN` if the server protects write endpoints
6. Run the listener once

```bash
git clone https://github.com/potseeslc/vinylbuddy-listener.git
cd vinylbuddy-listener
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python -m vinylbuddy_listener --once
```

## Configuration

The listener reads configuration from environment variables or a local `.env` file.

Important settings:

- `VINYLBUDDY_SERVER_URL`
- `VINYLBUDDY_SHARED_TOKEN`
- `VINYLBUDDY_CAPTURE_DEVICE`
- `VINYLBUDDY_CAPTURE_SECONDS`
- `VINYLBUDDY_INTERVAL_SECONDS`
- `VINYLBUDDY_ENDPOINT`
- `VINYLBUDDY_SILENCE_RMS_THRESHOLD`
- `VINYLBUDDY_MATCH_COOLDOWN_SECONDS`
- `VINYLBUDDY_NO_MATCH_COOLDOWN_SECONDS`
- `VINYLBUDDY_SAME_TRACK_COOLDOWN_SECONDS`
- `VINYLBUDDY_MIN_RETRY_SECONDS`
- `VINYLBUDDY_UPLOAD_TRIM_LEAD_SECONDS`
- `VINYLBUDDY_UPLOAD_TRIM_TAIL_SECONDS`
- `VINYLBUDDY_QUIET_CLIPS_TO_CLEAR`: tell the server the record has stopped after this many quiet clips in a row (default 4, about two minutes; 0 turns it off)

The listener is intentionally more aggressive than a typical “one match then wait two minutes” poller. By default it:

- records a slightly longer clip (`14s`)
- retries more quickly after a miss (`15s`)
- shortens successful cooldowns using detected track duration when available
- trims the first and last two seconds off the upload so Shazam hears the middle of the song more often

That makes it more likely to catch the handoff between adjacent songs on a vinyl side.

If the Vinyl Buddy server is configured with `VINYLBUDDY_SHARED_TOKEN`, set the same value in the listener `.env` so uploads include the required header automatically.

## Systemd

A sample unit file is included at [vinylbuddy-listener.service](/Users/colterwilson/Documents/vinylbuddy-listener/systemd/vinylbuddy-listener.service).

## Related Repos

- [Vinyl Buddy](https://github.com/potseeslc/vinylbuddy)
- [Vinyl Buddy Home Assistant Integration](https://github.com/potseeslc/vinylbuddy-homeassistant)
