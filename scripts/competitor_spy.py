#!/usr/bin/env python3
"""Competitor Ad Library Longevity Spy & Reel Transcript/Keyframe Extractor.

Runs inside `brand-studio-devcontainer:latest` using pre-installed `cv2`,
`Pillow`, `faster-whisper`, and `requests`. Reads `.env` silently in memory —
never prints or logs API keys.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

import cv2
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from untrusted_data import sanitize_external_text, wrap_untrusted_payload  # noqa: E402
import paths as studio_paths  # noqa: E402


def _load_env_key(key: str) -> str:
    if os.environ.get(key):
        return os.environ[key]
    env_file = ROOT / ".env"
    if env_file.exists():
        for raw in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = raw.strip()
            if s and not s.startswith("#") and "=" in s:
                k, v = s.split("=", 1)
                if k.strip() == key:
                    return v.strip().strip('"').strip("'")
    return ""


def extract_reel_beats(video_path: Path, out_dir: Path, num_frames: int = 6) -> Dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise RuntimeError(f"Could not open video: {video_path}")
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 24.0)
    duration_s = round(total_frames / fps, 2) if fps > 0 else 0.0

    thumbs: List[Image.Image] = []
    timestamps: List[float] = []
    indices = [int(i * max(total_frames - 1, 0) / max(num_frames - 1, 1)) for i in range(num_frames)]
    for idx in indices:
        cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ok, frame = cap.read()
        if not ok:
            continue
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        im = Image.fromarray(rgb)
        im.thumbnail((270, 480))
        thumbs.append(im)
        timestamps.append(round(idx / fps, 2) if fps > 0 else 0.0)
    cap.release()

    sheet_path = out_dir / f"{video_path.stem}_beats_sheet.png"
    if thumbs:
        w, h = thumbs[0].size
        pad = 12
        sheet = Image.new("RGB", (len(thumbs) * (w + pad) + pad, h + 50), "#FAF6F0")
        draw = ImageDraw.Draw(sheet)
        font = ImageFont.load_default()
        for i, (im, ts) in enumerate(zip(thumbs, timestamps)):
            x = pad + i * (w + pad)
            sheet.paste(im, (x, 32))
            draw.text((x + 6, 10), f"Beat {i+1} ({ts:.1f}s)", fill="#12100E", font=font)
        sheet.save(sheet_path)

    transcript_segments: List[Dict[str, Any]] = []
    wav_tmp = out_dir / f"{video_path.stem}_audio_tmp.wav"
    ff = subprocess.run(
        ["ffmpeg", "-y", "-i", str(video_path), "-vn", "-ac", "1", "-ar", "16000", str(wav_tmp)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if ff.returncode == 0 and wav_tmp.exists() and wav_tmp.stat().st_size > 1024:
        try:
            from faster_whisper import WhisperModel
            model = WhisperModel("tiny", device="cpu", compute_type="int8")
            segs, _info = model.transcribe(str(wav_tmp), beam_size=1)
            for s in segs:
                clean_txt, flags = sanitize_external_text(s.text.strip())
                transcript_segments.append({
                    "start": round(s.start, 2),
                    "end": round(s.end, 2),
                    "text": clean_txt,
                    "injection_flags": flags,
                })
        except Exception as exc:
            transcript_segments.append({"start": 0.0, "end": 0.0, "text": f"[Whisper fallback: {exc}]"})
        finally:
            wav_tmp.unlink(missing_ok=True)
    else:
        wav_tmp.unlink(missing_ok=True)

    inj_count = sum(len(s.get("injection_flags", [])) for s in transcript_segments)
    result = wrap_untrusted_payload({
        "video": str(video_path),
        "duration_s": duration_s,
        "fps": round(fps, 2),
        "beat_timestamps_s": timestamps,
        "beats_sheet": str(sheet_path),
        "transcript": transcript_segments,
        "opening_3s_hook": " ".join(s["text"] for s in transcript_segments if s.get("start", 99) <= 3.5).strip(),
    }, injection_flags_count=inj_count)
    (out_dir / f"{video_path.stem}_spy.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    return result


def filter_long_running_ads(ads: List[Dict[str, Any]], min_days: int = 30) -> List[Dict[str, Any]]:
    now = dt.datetime.now(dt.timezone.utc)
    winners = []
    for ad in ads:
        start_raw = ad.get("startDate") or ad.get("ad_delivery_start_time") or ""
        days_active = int(ad.get("days_active", 0) or 0)
        if start_raw and not days_active:
            try:
                start_dt = dt.datetime.fromisoformat(str(start_raw).replace("Z", "+00:00"))
                if start_dt.tzinfo is None:
                    start_dt = start_dt.replace(tzinfo=dt.timezone.utc)
                days_active = max(0, (now - start_dt).days)
            except ValueError:
                days_active = 0
        if days_active >= min_days:
            raw_head = ad.get("title") or ad.get("headline", "")
            raw_body = (
                ad.get("body") or ad.get("ad_creative_bodies", [""])[0]
                if isinstance(ad.get("ad_creative_bodies"), list)
                else ad.get("body", "")
            )[:240]
            clean_head, f1 = sanitize_external_text(raw_head)
            clean_body, f2 = sanitize_external_text(raw_body)
            winners.append({
                "page_name": sanitize_external_text(ad.get("pageName") or ad.get("page_name", "Unknown"))[0],
                "days_active": days_active,
                "headline": clean_head,
                "body": clean_body,
                "url": ad.get("adArchiveID") or ad.get("url", ""),
                "injection_flags": sorted(set(f1 + f2)),
            })
    winners.sort(key=lambda x: x["days_active"], reverse=True)
    return winners


def main() -> int:
    parser = argparse.ArgumentParser(description="Competitor Ad Library & Reel Transcript Spy")
    parser.add_argument("--reel-video", default="", help="Local .mp4 Reel to extract beats + Whisper transcript")
    parser.add_argument("--ad-json", default="", help="Cached Meta Ad Library JSON file to filter for >=30d ads")
    parser.add_argument("--ad-library-query", default="", help="Brand/keyword for live Apify Ad Library actor (requires --live)")
    parser.add_argument("--country", default="", help="ISO country code for Ad Library (default: AD_LIBRARY_COUNTRY env or ALL)")
    parser.add_argument("--min-days", type=int, default=30)
    parser.add_argument("--live", action="store_true", help="Allow live Apify API call if APIFY_TOKEN present in .env")
    parser.add_argument("--out-dir", default=str(studio_paths.STRATEGY_SPY_DIR))
    args = parser.parse_args()

    out_dir = Path(args.out_dir) if Path(args.out_dir).is_absolute() else ROOT / args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    output: Dict[str, Any] = {"ok": True}

    if args.reel_video:
        vp = Path(args.reel_video) if Path(args.reel_video).is_absolute() else ROOT / args.reel_video
        output["reel_spy"] = extract_reel_beats(vp, out_dir)

    if args.ad_json:
        jp = Path(args.ad_json) if Path(args.ad_json).is_absolute() else ROOT / args.ad_json
        ads = json.loads(jp.read_text(encoding="utf-8"))
        if isinstance(ads, dict):
            ads = ads.get("items") or ads.get("data") or []
        output["long_running_ads"] = filter_long_running_ads(ads, args.min_days)

    if args.ad_library_query and args.live:
        token = _load_env_key("APIFY_TOKEN")
        if not token or token.startswith("your_"):
            output["apify_warning"] = "APIFY_TOKEN not configured in .env (see .env.example); skipped live Ad Library query."
        else:
            import requests
            country = args.country or _load_env_key("AD_LIBRARY_COUNTRY") or "ALL"
            url = "https://api.apify.com/v2/acts/apify~facebook-ads-scraper/run-sync-get-dataset-items"
            payload = {
                "startUrls": [{
                    "url": f"https://www.facebook.com/ads/library/?active_status=active&ad_type=all&country={country}&q={args.ad_library_query}"
                }],
                "resultsLimit": 25,
            }
            r = requests.post(url, params={"token": token}, json=payload, timeout=90)
            if r.status_code == 200:
                items = r.json()
                output["long_running_ads"] = filter_long_running_ads(items, args.min_days)
                (out_dir / f"ad_lib_{args.ad_library_query.replace(' ', '_')}.json").write_text(
                    json.dumps(output["long_running_ads"], indent=2), encoding="utf-8"
                )
            else:
                output["apify_error"] = f"HTTP {r.status_code}"

    ad_inj = sum(len(a.get("injection_flags", [])) for a in output.get("long_running_ads", []))
    print(json.dumps(wrap_untrusted_payload(output, injection_flags_count=ad_inj), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
