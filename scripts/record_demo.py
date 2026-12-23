# Copyright 2026 Antigravity Clean-Room Contributors
# Licensed under the Apache License, Version 2.0
#
# Records a studio-grade 1920x1080 30fps h264+aac narrated demo MP4 (-16 LUFS)
# for ProofTensor (2026 Bittensor Global Hackathon) using Playwright Chromium +
# edge-tts Neural TTS + ffmpeg.

from __future__ import annotations

import asyncio
import http.server
import json
import os
import socketserver
import subprocess
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "web" / "dist"
WORK = Path(r"D:\tmp\prooftensor_video")
OUT_MP4 = Path(r"D:\Hackathons\15_Bittensor_Global_Hackathon_2027-01\ProofTensor_Demo_1080p.mp4")
FFMPEG = r"D:\Tools\ffmpeg\ffmpeg.exe"
FFPROBE = r"D:\Tools\ffmpeg\ffprobe.exe"
VOICE = "en-US-AndrewMultilingualNeural"

CHAPTERS = [
    (
        "ch1_intro",
        "01 / Asymmetric Proof-Mining Subnet",
        "Meet ProofTensor, a formal verification proof-mining subnet for Bittensor. "
        "Instead of subjective LLM scoring that leaks emissions to weight copiers, miners compete via commit-reveal "
        "to find Z3 SMT proofs or real exploit counterexamples across five smart-contract and consensus invariants.",
        "intro",
    ),
    (
        "ch2_lab",
        "02 / Live Commit-Reveal & Independent Verifier",
        "In the live Commit-Reveal Proof Lab, every miner binds its solution with a length-prefixed SHA-256 hash "
        "before reveal. The independent verifier checks concrete exploit witnesses directly by substitution. "
        "Honest miners score full reward while lazy fake miners and replay attackers receive exactly zero.",
        "lab",
    ),
    (
        "ch3_z3",
        "03 / 6/6 Z3 Bounded-Model Incentive Proofs",
        "To harden incentive mechanism design, thirty percent of the Track One rubric, six core safety theorems "
        "are formally proved UNSAT with Z3 under explicit bounded assumptions: U16F16 emission conservation, "
        "commit-reveal binding, convex Sybil non-profitability, liquid alpha lag disadvantage, and exact kappa clipping.",
        "proofs",
    ),
    (
        "ch4_redteam",
        "04 / Bit-Exact Yuma v2 Oracle & 60-Epoch Red-Team",
        "Our TypeScript Yuma v2 simulator matches Python bit for bit across two hundred randomized metagraphs "
        "and two hundred fast-check fuzz runs. Over sixty red-team epochs, weight-copying validator ROI drops from "
        "one point zero to zero point five six seven, and Sybil or replay miner share collapses to zero percent.",
        "yuma",
    ),
    (
        "ch5_rpc",
        "05 / Live Subtensor Storage & Track 1 Testnet Gate",
        "Finally, pure-Python twox128 storage queries read live Finney and Testnet state directly from Bittensor RPC, "
        "confirming a one Test TAO registration lock cost. ProofTensor is ready for live Testnet deployment today, "
        "with zero-rewrite compatibility for Track Two developer tooling.",
        "testnet",
    ),
]


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(DIST), **kwargs)

    def log_message(self, format, *args):
        pass


def _start_server():
    httpd = socketserver.TCPServer(("127.0.0.1", 0), _QuietHandler)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    return httpd, port


async def _synth_tts(text: str, out_mp3: Path) -> None:
    import edge_tts

    comm = edge_tts.Communicate(text, VOICE, rate="+4%")
    await comm.save(str(out_mp3))


def _ffprobe_duration(path: Path) -> float:
    out = subprocess.check_output(
        [FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
        text=True,
    ).strip()
    return float(out)


def _capture_chapter_frames(base_url: str, frames_dir: Path) -> dict[str, Path]:
    frames_dir.mkdir(parents=True, exist_ok=True)
    out: dict[str, Path] = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(viewport={"width": 1920, "height": 1080})
        page = ctx.new_page()
        page.goto(base_url, wait_until="domcontentloaded")
        page.wait_for_timeout(1400)

        # ch1_intro
        p1 = frames_dir / "ch1_intro.png"
        page.screenshot(path=str(p1))
        out["ch1_intro"] = p1

        # ch2_lab: run commit-reveal round & scroll slightly to show results
        page.get_by_role("button", name="Run Commit-Reveal Round").click()
        page.wait_for_timeout(700)
        page.evaluate("window.scrollTo(0, 420)")
        page.wait_for_timeout(300)
        p2 = frames_dir / "ch2_lab.png"
        page.screenshot(path=str(p2))
        out["ch2_lab"] = p2

        # ch3_z3: proofs tab
        page.evaluate("window.scrollTo(0, 0)")
        page.get_by_role("button", name="2. Z3 Incentive Proofs (6/6)").click()
        page.wait_for_timeout(500)
        page.evaluate("window.scrollTo(0, 380)")
        page.wait_for_timeout(200)
        p3 = frames_dir / "ch3_z3.png"
        page.screenshot(path=str(p3))
        out["ch3_z3"] = p3

        # ch4_redteam: yuma tab
        page.evaluate("window.scrollTo(0, 0)")
        page.get_by_role("button", name="3. Yuma v2 + Red-Team Bench").click()
        page.wait_for_timeout(500)
        page.evaluate("window.scrollTo(0, 380)")
        page.wait_for_timeout(200)
        p4 = frames_dir / "ch4_redteam.png"
        page.screenshot(path=str(p4))
        out["ch4_redteam"] = p4

        # ch5_rpc: testnet tab
        page.evaluate("window.scrollTo(0, 0)")
        page.get_by_role("button", name="4. Live RPC & Testnet Gate").click()
        page.wait_for_timeout(500)
        page.evaluate("window.scrollTo(0, 380)")
        page.wait_for_timeout(200)
        p5 = frames_dir / "ch5_rpc.png"
        page.screenshot(path=str(p5))
        out["ch5_rpc"] = p5

        browser.close()
    return out


def _esc_drawtext(s: str) -> str:
    return s.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def main() -> None:
    os.environ["TMP"] = r"D:\tmp"
    os.environ["TEMP"] = r"D:\tmp"
    WORK.mkdir(parents=True, exist_ok=True)
    OUT_MP4.parent.mkdir(parents=True, exist_ok=True)

    # 1. Generate Neural TTS per chapter
    audio_files: dict[str, Path] = {}
    durations: dict[str, float] = {}
    for cid, _, text, _ in CHAPTERS:
        mp3 = WORK / f"{cid}.mp3"
        if not mp3.exists() or mp3.stat().st_size == 0:
            asyncio.run(_synth_tts(text, mp3))
        audio_files[cid] = mp3
        durations[cid] = _ffprobe_duration(mp3) + 0.45

    # 2. Capture crisp 1920x1080 frames from the real built React app
    httpd, port = _start_server()
    try:
        frames = _capture_chapter_frames(f"http://127.0.0.1:{port}/", WORK / "frames")
    finally:
        httpd.shutdown()

    # 3. Build individual normalized segment MP4s with crisp lower-third title bar
    seg_paths: list[Path] = []
    for cid, title, _, _ in CHAPTERS:
        seg = WORK / f"{cid}.mp4"
        dur = durations[cid]
        vf = (
            f"scale=1920:1080:force_original_aspect_ratio=decrease,"
            f"pad=1920:1080:(ow-iw)/2:(oh-ih)/2:color=#070b12,"
            f"drawbox=x=0:y=1008:w=1920:h=72:color=#04080f@0.88:t=fill,"
            f"drawbox=x=0:y=1008:w=1920:h=2:color=#22d3ee@0.8:t=fill,"
            f"drawtext=text='{_esc_drawtext(title)}':x=48:y=1028:fontsize=28:fontcolor=#e6eef8:font=Arial,"
            f"fps=30,format=yuv420p"
        )
        cmd = [
            FFMPEG, "-y",
            "-loop", "1", "-t", f"{dur:.3f}", "-i", str(frames[cid]),
            "-i", str(audio_files[cid]),
            "-filter_complex",
            f"[0:v]{vf}[v];[1:a]apad=pad_dur=0.45,loudnorm=I=-16:TP=-1.5:LRA=11[a]",
            "-map", "[v]", "-map", "[a]",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
            "-shortest",
            str(seg),
        ]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        seg_paths.append(seg)

    # 4. Concat all segments cleanly
    list_file = WORK / "concat.txt"
    list_file.write_text("\n".join(f"file '{p.as_posix()}'" for p in seg_paths), encoding="utf-8")
    subprocess.run(
        [
            FFMPEG, "-y", "-f", "concat", "-safe", "0", "-i", str(list_file),
            "-c:v", "libx264", "-preset", "medium", "-crf", "21", "-movflags", "+faststart",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
            str(OUT_MP4),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    total_dur = _ffprobe_duration(OUT_MP4)
    size_mb = OUT_MP4.stat().st_size / (1024 * 1024)
    print(json.dumps({"output": str(OUT_MP4), "duration_sec": round(total_dur, 2), "size_mb": round(size_mb, 2)}, indent=2))


if __name__ == "__main__":
    main()
