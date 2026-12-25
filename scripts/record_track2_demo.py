# Copyright 2026 Antigravity Clean-Room Contributors
# Licensed under the Apache License, Version 2.0
#
# Records a crisp ~75-85s 1920x1080 30fps narrated Track 2 demo MP4 for ProofTensor.
# Zero desktop leakage: uses headless Playwright Chromium + real subprocess CLI output
# rendered cleanly in a high-contrast terminal card + edge-tts Neural voiceover + ffmpeg.

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path

os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", r"D:\Tools\playwright-browsers")
os.environ.setdefault("TMP", r"D:\tmp")
os.environ.setdefault("TEMP", r"D:\tmp")

import edge_tts
from PIL import Image, ImageDraw, ImageFont
from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parent.parent
FFMPEG = r"D:\Tools\ffmpeg\ffmpeg.exe"
FFPROBE = r"D:\Tools\ffmpeg\ffprobe.exe"
FONT_BOLD = r"C:\Windows\Fonts\arialbd.ttf"
FONT_REG = r"C:\Windows\Fonts\arial.ttf"
FONT_MONO = r"C:\Windows\Fonts\consola.ttf"
LIVE_URL = "https://dividendforensics.github.io/prooftensor-bittensor/"
VOICE = "en-US-AndrewNeural"
W, H = 1920, 1080
FPS = 30

WORK_DIR = Path(r"D:\tmp\pt_demo_work")
OUT_MP4 = Path(r"D:\Hackathons\15_Bittensor_Global_Hackathon_2027-01\ProofTensor_Track2_Demo_1080p.mp4")


def probe_duration(path: Path) -> float:
    res = subprocess.run(
        [
            FFPROBE, "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        capture_output=True, text=True, check=True,
    )
    return float(res.stdout.strip())


async def synth_tts(text: str, out_mp3: Path) -> float:
    comm = edge_tts.Communicate(text=text, voice=VOICE, rate="+2%")
    await comm.save(str(out_mp3))
    return probe_duration(out_mp3)


def make_overlay_png(badge: str, subtitle: str, out_png: Path) -> None:
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    f_top = ImageFont.truetype(FONT_BOLD, 24)
    bb = d.textbbox((0, 0), badge, font=f_top)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    d.rounded_rectangle([32, 22, 32 + tw + 62, 22 + th + 20], radius=12, fill=(7, 13, 24, 225), outline=(16, 185, 129, 220), width=2)
    d.ellipse([48, 22 + (th + 20) // 2 - 6, 60, 22 + (th + 20) // 2 + 6], fill=(16, 185, 129, 255))
    d.text((70, 22 + 10 - bb[1]), badge, font=f_top, fill=(241, 245, 249, 255))

    # Subtle bottom caption strip
    d.rectangle([0, H - 94, W, H], fill=(7, 13, 24, 232))
    d.line([(0, H - 94), (W, H - 94)], fill=(16, 185, 129, 190), width=3)
    f_sub = ImageFont.truetype(FONT_REG, 27)
    bb2 = d.textbbox((0, 0), subtitle, font=f_sub)
    tw2 = bb2[2] - bb2[0]
    if tw2 > W - 80:
        f_sub = ImageFont.truetype(FONT_REG, 23)
        bb2 = d.textbbox((0, 0), subtitle, font=f_sub)
        tw2 = bb2[2] - bb2[0]
    tx = max(40, (W - tw2) // 2)
    d.text((tx, H - 64), subtitle, font=f_sub, fill=(248, 250, 252, 255))
    img.save(out_png)


def make_terminal_card_png(cli_output: str, header_text: str, out_png: Path) -> None:
    img = Image.new("RGB", (W, H), (7, 13, 20))
    d = ImageDraw.Draw(img)

    # Outer terminal frame
    pad_x, pad_top, pad_bot = 80, 96, 122
    d.rounded_rectangle([pad_x, pad_top, W - pad_x, H - pad_bot], radius=16, fill=(11, 20, 32), outline=(45, 72, 100), width=2)
    # Title bar
    d.rounded_rectangle([pad_x, pad_top, W - pad_x, pad_top + 48], radius=16, fill=(16, 29, 46))
    d.rectangle([pad_x, pad_top + 28, W - pad_x, pad_top + 48], fill=(16, 29, 46))
    for i, col in enumerate(((239, 68, 68), (245, 158, 11), (16, 185, 129))):
        cx = pad_x + 28 + i * 24
        cy = pad_top + 24
        d.ellipse([cx - 6, cy - 6, cx + 6, cy + 6], fill=col)
    f_hdr = ImageFont.truetype(FONT_BOLD, 20)
    d.text((pad_x + 110, pad_top + 13), header_text, font=f_hdr, fill=(186, 230, 253))

    f_mono = ImageFont.truetype(FONT_MONO, 22)
    y = pad_top + 72
    for line in cli_output.splitlines():
        if y > H - pad_bot - 36:
            break
        if line.startswith("$ "):
            color = (52, 211, 153)
        elif line.startswith("==="):
            color = (103, 232, 249)
        elif "max_div_err=" in line or "within_0.01%=True" in line:
            color = (167, 243, 208)
        elif line.strip().startswith("UID"):
            color = (148, 163, 184)
        else:
            color = (226, 232, 240)
        d.text((pad_x + 36, y), line, font=f_mono, fill=color)
        y += 30
    img.save(out_png)


def capture_real_cli_output() -> str:
    py = sys.executable
    cmds = [
        (
            "$ python -m prooftensor replay --from-snapshot tests/fixtures/epochs/sn2_9792105.json",
            [py, "-m", "prooftensor", "replay", "--from-snapshot", str(ROOT / "tests" / "fixtures" / "epochs" / "sn2_9792105.json")],
        ),
        (
            "$ python -m prooftensor replay --from-snapshot tests/fixtures/epochs/sn57_9792902.json",
            [py, "-m", "prooftensor", "replay", "--from-snapshot", str(sorted((ROOT / "tests" / "fixtures" / "epochs").glob("sn57_*.json"))[0])],
        ),
    ]
    blocks: list[str] = []
    for label, cmd in cmds:
        proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, check=True)
        lines = proc.stdout.strip().splitlines()
        # Keep concise readable lines per command
        blocks.append(label)
        blocks.extend(lines[:8])
        blocks.append("")
    blocks.append("$ # Full 143-subnet sweep (v0.4.1): 132/132 Yuma (100%), 138/143 total <0.01%, 0 RPC errors")
    return "\n".join(blocks)


async def record_browser_scene(scene_idx: int, duration_sec: float, action_fn) -> tuple[Path, float]:
    rec_dir = WORK_DIR / f"pw_s{scene_idx}"
    rec_dir.mkdir(parents=True, exist_ok=True)
    for old in rec_dir.glob("*.webm"):
        old.unlink()

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=["--disable-gpu-sandbox", "--no-sandbox"])
        ctx = await browser.new_context(
            viewport={"width": 1440, "height": 810},
            record_video_dir=str(rec_dir),
            record_video_size={"width": 1440, "height": 810},
        )
        t_rec_start = time.monotonic()
        page = await ctx.new_page()
        await page.goto(LIVE_URL, wait_until="networkidle", timeout=45000)
        await page.wait_for_timeout(1000)
        # Click/scroll to the scene's opening state BEFORE marking clip_start
        clip_start = await action_fn(page, duration_sec, t_rec_start)
        vid = page.video
        await ctx.close()
        await browser.close()
        return Path(await vid.path()), clip_start


def encode_video_segment(src_video: Path, overlay_png: Path, audio_mp3: Path, out_mp4: Path, dur: float, start_offset: float = 0.0) -> None:
    # Frame the live browser cleanly between top badge (y=76) and bottom caption (y=986) -> 902px high, zero overlap
    cmd = [
        FFMPEG, "-y",
        "-ss", f"{max(0.0, start_offset):.2f}",
        "-i", str(src_video),
        "-i", str(overlay_png),
        "-i", str(audio_mp3),
        "-filter_complex",
        f"[0:v]scale=1840:896:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:78+(896-ih)/2:color=#070D14,fps={FPS},setsar=1[b];"
        f"[b][1:v]overlay=0:0,fade=t=in:st=0:d=0.25,fade=t=out:st={max(0.4, dur-0.30):.2f}:d=0.30,format=yuv420p[v]",
        "-map", "[v]", "-map", "2:a",
        "-t", f"{dur:.2f}",
        "-c:v", "libx264", "-preset", "medium", "-crf", "20",
        "-c:a", "aac", "-b:a", "128k", "-ar", "44100",
        str(out_mp4),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def encode_still_segment(card_png: Path, overlay_png: Path, audio_mp3: Path, out_mp4: Path, dur: float) -> None:
    cmd = [
        FFMPEG, "-y",
        "-loop", "1", "-t", f"{dur:.2f}", "-i", str(card_png),
        "-i", str(overlay_png),
        "-i", str(audio_mp3),
        "-filter_complex",
        f"[0:v]fps={FPS},setsar=1[b];"
        f"[b][1:v]overlay=0:0,fade=t=in:st=0:d=0.25,fade=t=out:st={max(0.4, dur-0.30):.2f}:d=0.30,format=yuv420p[v]",
        "-map", "[v]", "-map", "2:a",
        "-t", f"{dur:.2f}",
        "-c:v", "libx264", "-preset", "medium", "-crf", "20",
        "-c:a", "aac", "-b:a", "128k", "-ar", "44100",
        str(out_mp4),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


async def act_s1_hero(page, dur: float, t0: float) -> float:
    clip_start = time.monotonic() - t0
    await page.wait_for_timeout(int(max(2000, (dur * 0.50) * 1000)))
    await page.mouse.wheel(0, 260)
    await page.wait_for_timeout(int(max(2000, (dur * 0.55) * 1000)))
    return clip_start


async def act_s2b_replay_fails(page, dur: float, t0: float) -> float:
    await page.mouse.wheel(0, 500)
    await page.wait_for_timeout(400)
    clip_start = time.monotonic() - t0
    await page.wait_for_timeout(int(max(1500, (dur * 0.30) * 1000)))
    await page.get_by_role("button", name="Err (>=0.01%)").click()
    await page.wait_for_timeout(int(max(2000, (dur * 0.78) * 1000)))
    return clip_start


async def act_s3_lint(page, dur: float, t0: float) -> float:
    await page.get_by_role("button", name="2. Config Linter").click()
    await page.mouse.wheel(0, 480)
    await page.wait_for_timeout(400)
    clip_start = time.monotonic() - t0
    await page.wait_for_timeout(int(max(1500, (dur * 0.25) * 1000)))
    await page.get_by_role("button", name="LA_WITHOUT_YUMA3 (2)").click()
    await page.wait_for_timeout(int(max(2000, (dur * 0.38) * 1000)))
    await page.get_by_role("button", name="NULL_CONSENSUS_WITH_YUMA_FLAGS (5)").click()
    await page.wait_for_timeout(int(max(2000, (dur * 0.45) * 1000)))
    return clip_start


async def act_s4_whatif(page, dur: float, t0: float) -> float:
    await page.get_by_role("button", name="3. What-If & Copier Lab").click()
    await page.mouse.wheel(0, 480)
    await page.wait_for_timeout(400)
    clip_start = time.monotonic() - t0
    await page.wait_for_timeout(int(max(2000, (dur * 0.45) * 1000)))
    # Switch to SN2 so viewer sees live tab switch too, then back to headline SN28
    await page.get_by_role("button", name="SN2", exact=True).click()
    await page.wait_for_timeout(int(max(1500, (dur * 0.25) * 1000)))
    await page.get_by_role("button", name="SN28", exact=True).click()
    await page.wait_for_timeout(int(max(2000, (dur * 0.40) * 1000)))
    return clip_start


async def act_s5_cli(page, dur: float, t0: float) -> float:
    await page.get_by_role("button", name="4. CLI Quickstart & CI").click()
    await page.mouse.wheel(0, 480)
    await page.wait_for_timeout(400)
    clip_start = time.monotonic() - t0
    await page.wait_for_timeout(int(max(2500, (dur + 0.8) * 1000)))
    return clip_start


async def main() -> None:
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    OUT_MP4.parent.mkdir(parents=True, exist_ok=True)

    print("[1/5] Capturing real CLI output from saved mainnet fixtures...", flush=True)
    cli_text = capture_real_cli_output()
    term_png = WORK_DIR / "s2a_terminal.png"
    make_terminal_card_png(cli_text, "prooftensor CLI  ·  Real Mainnet Replay Output (Windows / Linux / macOS)", term_png)

    scenes = [
        {
            "key": "s1",
            "badge": "PROOFTENSOR  ·  TRACK 2: TOOLS & INFRASTRUCTURE",
            "subtitle": "Replay any Bittensor subnet epoch, lint settings, and simulate changes on real mainnet data.",
            "narration": (
                "Meet ProofTensor, an open-source developer toolkit for the twenty twenty-six Bittensor Global Hackathon, "
                "Track Two, Tools and Infrastructure. Zero wallet and zero testnet deployment required. "
                "Replay any mainnet subnet epoch, lint inactive settings, and simulate parameter changes before going on-chain."
            ),
            "mode": "browser",
            "action": act_s1_hero,
        },
        {
            "key": "s2a",
            "badge": "1 / 3  ·  CLI EPOCH REPLAY (132 / 132 YUMA — 100.0%)",
            "subtitle": "SN2 (Yuma3 + LA): 0.0012% max div err  |  SN44 (Multi-Mech): 0.0015%  |  SN57 (Null): 0.0013%",
            "narration": (
                "First, the replay command follows subtensor's run epoch Rust logic using pure Python and NumPy. "
                "Subnet Two replays Yuma Three with Liquid Alpha within zero point zero zero one two percent error, "
                "and Subnet Fifty-Seven replays Null consensus within zero point zero zero one three percent."
            ),
            "mode": "still",
            "card": term_png,
        },
        {
            "key": "s2b",
            "badge": "FULL 143-SUBNET SWEEP  ·  138 / 143 WITHIN 0.01%",
            "subtitle": "132/132 Yuma (123 single + 9 multi-mech) & 138/143 total <0.01%. Max residual 0.0916% (SN3).",
            "narration": (
                "Across all one hundred forty-three non-root Finney subnets with zero RPC errors, "
                "one hundred percent of Yuma subnets — one hundred twenty-three single and nine multi-mechanism — "
                "and one hundred thirty-eight of one hundred forty-three overall match within zero point zero one percent. "
                "All five remaining Null residuals are disclosed openly right here."
            ),
            "mode": "browser",
            "action": act_s2b_replay_fails,
        },
        {
            "key": "s3",
            "badge": "2 / 3  ·  CHAIN-GROUNDED CONFIG LINTER",
            "subtitle": "Zero arbitrary risk scores: LA_WITHOUT_YUMA3 (SN74, SN111) & NULL_CONSENSUS_WITH_YUMA_FLAGS (5)",
            "narration": (
                "Second, the config linter emits zero arbitrary risk scores. "
                "On live mainnet state, it flags Liquid Alpha enabled without Yuma Three on Subnets Seventy-Four and One Eleven, "
                "and five Null consensus subnets where Yuma Three flags are completely bypassed."
            ),
            "mode": "browser",
            "action": act_s3_lint,
        },
        {
            "key": "s4",
            "badge": "3 / 3  ·  MULTI-EPOCH WHAT-IF & VOLATILE COPIER LAB",
            "subtitle": "SN28 (8 epochs, turnover 0.4138, drift 0.0032pp): Copier ROI 1.0211x -> 0.6154x -> 0.5277x -> 0.3724x",
            "narration": (
                "Third, what-if replays eight consecutive real epochs with warmup excluded and baseline drift always shown. "
                "On high-turnover Subnet Twenty-Eight, with zero point zero zero three two percentage point drift, "
                "a ten percent weight-copier drops from one point zero two X at lag zero "
                "to zero point six two X at lag one — minus forty percent — and zero point three seven X at lag three."
            ),
            "mode": "browser",
            "action": act_s4_whatif,
        },
        {
            "key": "s5",
            "badge": "PROOFTENSOR v0.4.1  ·  APACHE-2.0  ·  29/29 TESTS GREEN",
            "subtitle": "pip install \".[dev]\"   |   Windows + Linux CI 29/29 PASS   |   github.com/dividendforensics/prooftensor-bittensor",
            "narration": (
                "Install with pip install dot dev, run replay, lint, and what-if anywhere, "
                "or drop the GitHub Actions workflow into your subnet repo. "
                "Twenty-nine tests pass across Windows and Linux. ProofTensor is Apache Two Point Zero and live now."
            ),
            "mode": "browser",
            "action": act_s5_cli,
        },
    ]

    seg_paths: list[Path] = []
    total_dur = 0.0
    print("[2/5] Synthesizing narration & recording scenes...", flush=True)
    for idx, sc in enumerate(scenes, 1):
        mp3 = WORK_DIR / f"{sc['key']}.mp3"
        ov = WORK_DIR / f"{sc['key']}_ov.png"
        seg = WORK_DIR / f"{sc['key']}.mp4"
        tts_dur = await synth_tts(sc["narration"], mp3)
        dur = tts_dur + 0.55
        total_dur += dur
        make_overlay_png(sc["badge"], sc["subtitle"], ov)
        print(f"  Scene {idx}/{len(scenes)} ({sc['key']}): {dur:.2f}s ({sc['mode']})", flush=True)
        if sc["mode"] == "still":
            encode_still_segment(sc["card"], ov, mp3, seg, dur)
        else:
            webm, clip_start = await record_browser_scene(idx, dur, sc["action"])
            print(f"    -> clip_start={clip_start:.2f}s", flush=True)
            encode_video_segment(webm, ov, mp3, seg, dur, start_offset=clip_start)
        seg_paths.append(seg)

    print(f"[3/5] Concatenating {len(seg_paths)} segments (~{total_dur:.1f}s) -> {OUT_MP4}...", flush=True)
    list_txt = WORK_DIR / "concat.txt"
    list_txt.write_text("\n".join(f"file '{p.as_posix()}'" for p in seg_paths), encoding="utf-8")
    subprocess.run(
        [
            FFMPEG, "-y", "-f", "concat", "-safe", "0", "-i", str(list_txt),
            "-c:v", "libx264", "-preset", "medium", "-crf", "20",
            "-c:a", "aac", "-b:a", "128k", "-ar", "44100",
            "-movflags", "+faststart",
            str(OUT_MP4),
        ],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
    )

    print("[4/5] Probing final MP4 & audio volume...", flush=True)
    pr = subprocess.run(
        [
            FFPROBE, "-v", "error",
            "-show_entries", "format=duration,size:stream=codec_type,codec_name,width,height,r_frame_rate",
            "-of", "default=noprint_wrappers=1",
            str(OUT_MP4),
        ],
        capture_output=True, text=True, check=True,
    )
    print(pr.stdout.strip(), flush=True)

    vol = subprocess.run(
        [FFMPEG, "-i", str(OUT_MP4), "-af", "volumedetect", "-f", "null", "NUL"],
        capture_output=True, text=True, check=True,
    )
    for line in vol.stderr.splitlines():
        if "mean_volume" in line or "max_volume" in line:
            print(line.strip(), flush=True)

    print("[5/5] Extracting 3 QA keyframes...", flush=True)
    fdir = Path(r"D:\tmp\pt_demo_frames")
    fdir.mkdir(parents=True, exist_ok=True)
    final_dur = probe_duration(OUT_MP4)
    for name, frac in (("frame_1_terminal.png", 0.23), ("frame_2_lint.png", 0.54), ("frame_3_whatif.png", 0.78)):
        t = max(1.0, final_dur * frac)
        subprocess.run(
            [FFMPEG, "-y", "-ss", f"{t:.2f}", "-i", str(OUT_MP4), "-frames:v", "1", str(fdir / name)],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        )
        print(f"  Saved {fdir / name} @ {t:.1f}s", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
