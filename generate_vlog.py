#!/usr/bin/env python3
"""
Vlog Auto-Editor — Folder or Single mode
- Transcribe speech and auto-translate to English if not English (faster-whisper)
- Burn captions with vlog style
- Apply filter presets
- Normalize size/fps/audio
- Concatenate all clips
- Mix original audio (65%) + BGM (35%) with 2s fades
"""

import os
import re
import shlex
import subprocess
import sys
import tempfile
from datetime import timedelta
from typing import List, Tuple, Dict, Optional

# =========================
# ======== DEFAULTS =======
# =========================

MODE = "folder"  # "folder" or "single"

TARGET_WIDTH  = 1920
TARGET_HEIGHT = 1080
TARGET_FPS    = 30

# ---- Folder mode defaults ----
INPUT_DIR      = "./samples"
FINAL_OUTPUT   = "./final_vlog.mp4"
CLIP_PRESETS   = "1:bwvib;2:vibrant;3:clean"
GLOBAL_FILTER_PRESET = "clean"
TRANSLATE_PREFERENCE = True
BURN_SUBS      = True
MODEL_NAME     = "small"
FADE_DURATION  = 2.0  # for music fades

# Background music discovery
MUSIC_FALLBACK = None  # e.g., "./samples/bgm.mp3"

# ---- Single-file mode defaults ----
SINGLE_INPUT   = "./samples/v1.mov"
SINGLE_OUTPUT  = "./final_single.mp4"
SINGLE_MUSIC   = "./samples/bgm.mp3"
SINGLE_FILTER_PRESET = "vibrant"
SINGLE_TRANSLATE_PREFERENCE = True
SINGLE_BURN_SUBS = True

# ---- Caption appearance (burned) ----
CAPTION_STYLE = (
    "FontName=Helvetica Neue,FontSize=24,"
    "PrimaryColour=&HFFFFFF,OutlineColour=&H000000,Outline=2,Shadow=1,MarginV=50"
)

# =========================
# ====== FILTERS/LUTS =====
# =========================

FILTER_CHOICES = {
    "none","clean","vibrant","cinematic","soft","moody","warm","bw","vintage","cool","bwvib"
}

def build_filter_chain(preset: str) -> str:
    """Return an FFmpeg -vf chain string for a given preset (applied BEFORE subtitles)."""
    if preset == "clean":
        return (
            "hqdn3d=1.2:1.2:6:6,"
            "unsharp=5:5:0.6:3:3:0.3,"
            "eq=saturation=1.08:contrast=1.03:brightness=0.005"
        )
    if preset == "vibrant":
        return (
            "unsharp=5:5:0.7:3:3:0.35,"
            "eq=saturation=1.22:contrast=1.06:brightness=0.01,"
            "gradfun=strength=0.6"
        )
    if preset == "cinematic":
        return (
            "curves=preset=lighter,"
            "colorbalance=rm=0.03:bm=-0.02:rh=0.04:bh=-0.03,"
            "eq=saturation=1.12:contrast=1.04,"
            "vignette=PI/5:0.35,"
            "unsharp=5:5:0.5:3:3:0.25"
        )
    if preset == "soft":
        return (
            "eq=contrast=0.95:saturation=0.9:brightness=0.01,"
            "hqdn3d=1.5:1.5:6:6"
        )
    if preset == "moody":
        return (
            "eq=saturation=0.7:contrast=1.1:brightness=-0.02,"
            "hue=s=0.95:h=10"
        )
    if preset == "warm":
        return (
            "colorbalance=rm=0.05:gm=0.02:bm=-0.02:rh=0.05:gh=0.02:bh=-0.03,"
            "eq=saturation=1.05"
        )
    if preset == "bw":
        return "hue=s=0,eq=contrast=1.2:brightness=0.02"
    if preset == "vintage":
        return (
            "curves=preset=vintage,"
            "eq=saturation=0.9,"
            "noise=alls=20:allf=t"
        )
    if preset == "cool":
        return (
            "eq=saturation=0.85:contrast=1.05,"
            "hue=h=200:s=0.95"
        )
    if preset == "bwvib":
        # Black & white for first 2s, then vibrant after
        return (
            "hue=s=0:enable='lt(t,2)',"
            "eq=contrast=1.2:brightness=0.02:enable='lt(t,2)',"
            "eq=saturation=1.22:contrast=1.06:brightness=0.01:enable='gte(t,2)',"
            "unsharp=5:5:0.7:3:3:0.35:enable='gte(t,2)',"
            "gradfun=strength=0.6:enable='gte(t,2)'"
        )
    return ""  # none

# =========================
# ======= UTILITIES =======
# =========================

VIDEO_EXTS = (".mp4",".mov",".m4v",".MP4",".MOV",".M4V")
AUDIO_EXTS = (".mp3",".m4a",".wav",".flac",".aac",".MP3",".M4A",".WAV",".FLAC",".AAC")

def run_ffprobe_duration(path: str) -> float:
    return float(subprocess.check_output([
        "ffprobe","-v","error","-show_entries","format=duration",
        "-of","default=noprint_wrappers=1:nokey=1", path
    ]).decode().strip())

def has_audio_stream(path: str) -> bool:
    try:
        out = subprocess.check_output([
            "ffprobe","-v","error","-select_streams","a",
            "-show_entries","stream=index","-of","csv=p=0", path
        ]).decode().strip()
        return bool(out)
    except subprocess.CalledProcessError:
        return False

def sec_to_srt_timestamp(sec: float) -> str:
    td = timedelta(seconds=sec)
    total_seconds = int(td.total_seconds())
    hours = total_seconds // 3600
    minutes = (total_seconds % 3600) // 60
    seconds = total_seconds % 60
    milliseconds = int((td.total_seconds() - total_seconds) * 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{milliseconds:03d}"

def write_srt(segments, srt_path):
    with open(srt_path, "w", encoding="utf-8") as f:
        for i, seg in enumerate(segments, start=1):
            start_ts = sec_to_srt_timestamp(seg["start"])
            end_ts   = sec_to_srt_timestamp(seg["end"])
            text     = seg["text"].replace("\r", "").strip()
            f.write(f"{i}\n{start_ts} --> {end_ts}\n{text}\n\n")

def extract_audio(input_video, out_wav):
    cmd = ["ffmpeg","-y","-i",input_video,"-vn","-ac","1","-ar","16000","-acodec","pcm_s16le",out_wav]
    print("[ffmpeg]", " ".join(cmd)); subprocess.check_call(cmd)

def apply_video_filters(input_video: str, output_video: str, filter_chain: str):
    # scale-to-fit, then pad to exact canvas; force even dims for 4:2:0
    norm = (
        f"scale={TARGET_WIDTH}:{TARGET_HEIGHT}:force_original_aspect_ratio=decrease:"
        f"flags=lanczos:force_divisible_by=2,"
        f"pad={TARGET_WIDTH}:{TARGET_HEIGHT}:(ow-iw)/2:(oh-ih)/2"
    )
    vf = norm if not filter_chain else f"{filter_chain},{norm}"

    cmd = [
        "ffmpeg","-y","-i",input_video,
        "-vf", vf,
        "-r", str(TARGET_FPS),
        "-c:v","libx264","-crf","20","-preset","fast","-pix_fmt","yuv420p",
        "-c:a","aac","-b:a","192k","-ar","48000","-ac","2",
        "-movflags","+faststart",
        output_video
    ]
    print("[ffmpeg] filters:", " ".join(cmd)); subprocess.check_call(cmd)

def burn_subtitles(input_video, srt_path, output_video):
    norm = (
        f"scale={TARGET_WIDTH}:{TARGET_HEIGHT}:force_original_aspect_ratio=decrease:"
        f"flags=lanczos:force_divisible_by=2,"
        f"pad={TARGET_WIDTH}:{TARGET_HEIGHT}:(ow-iw)/2:(oh-ih)/2"
    )
    sub_filter = f"{norm},subtitles={shlex.quote(srt_path)}:force_style='{CAPTION_STYLE}'"
    # If source has no audio, inject silent stereo so later concat is stable
    if has_audio_stream(input_video):
        cmd = [
            "ffmpeg","-y","-i",input_video,
            "-vf", sub_filter,
            "-r", str(TARGET_FPS),
            "-c:v","libx264","-crf","20","-preset","fast","-pix_fmt","yuv420p",
            "-c:a","aac","-b:a","192k","-ar","48000","-ac","2",
            "-movflags","+faststart",
            output_video
        ]
    else:
        cmd = [
            "ffmpeg","-y",
            "-i", input_video,
            "-f","lavfi","-i","anullsrc=channel_layout=stereo:sample_rate=48000",
            "-shortest",
            "-filter:v", sub_filter,
            "-map","0:v:0","-map","1:a:0",
            "-r", str(TARGET_FPS),
            "-c:v","libx264","-crf","20","-preset","fast","-pix_fmt","yuv420p",
            "-c:a","aac","-b:a","192k",
            "-movflags","+faststart",
            output_video
        ]
    print("[ffmpeg] burn_subs:", " ".join(cmd)); subprocess.check_call(cmd)

def concat_clips(burned_paths: List[str], output_path: str):
    with tempfile.NamedTemporaryFile("w", delete=False, suffix=".txt") as f:
        for p in burned_paths:
            f.write(f"file '{p}'\n")
        list_path = f.name
    try:
        subprocess.check_call([
            "ffmpeg","-y","-f","concat","-safe","0","-i",list_path,
            "-c:v","libx264","-crf","20","-preset","fast","-pix_fmt","yuv420p",
            "-vsync","cfr", "-r", str(TARGET_FPS),
            "-c:a","aac","-b:a","192k","-ar","48000","-ac","2",
            "-movflags","+faststart",
            output_path
        ])
    finally:
        os.remove(list_path)

def mix_original_with_bgm(input_video, music_file, output_video,
                          voice_gain=0.65, music_gain=0.35, fade_duration=2.0):
    """
    Keep original sound + add BGM:
      - Original voice/ambience @ voice_gain (0.65)
      - Music @ music_gain (0.35) with fade in/out
    If the input has no audio, we output just the BGM.
    """
    duration = run_ffprobe_duration(input_video)
    start_out = max(duration - fade_duration, 0)
    tmp_music = "tmp_music_loop.aac"

    # Prepare looped music with fade
    subprocess.check_call([
        "ffmpeg","-y",
        "-stream_loop","-1","-i", music_file,
        "-t", str(duration),
        "-af", f"afade=t=in:st=0:d={fade_duration},afade=t=out:st={start_out}:d={fade_duration}",
        "-ac","2","-ar","48000",
        "-c:a","aac","-b:a","192k",
        tmp_music
    ])

    if has_audio_stream(input_video):
        filter_complex = (
            f"[0:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
            f"volume={voice_gain}[voice];"
            f"[1:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
            f"volume={music_gain}[bgm];"
            f"[voice][bgm]amix=inputs=2:duration=longest:dropout_transition=3[aout]"
        )
        cmd = [
            "ffmpeg","-y",
            "-i", input_video, "-i", tmp_music,
            "-filter_complex", filter_complex,
            "-map", "0:v:0", "-map", "[aout]",
            "-c:v", "copy",
            "-c:a", "aac", "-b:a", "192k",
            "-shortest",
            "-movflags","+faststart",
            output_video
        ]
    else:
        cmd = [
            "ffmpeg","-y","-i", input_video, "-i", tmp_music,
            "-map","0:v:0","-map","1:a:0",
            "-c:v","copy","-c:a","aac","-shortest",
            "-movflags","+faststart",
            output_video
        ]

    print("[ffmpeg] mix_original_with_bgm:", " ".join(cmd))
    subprocess.check_call(cmd)
    os.remove(tmp_music)

def transcribe_with_whisper(wav_path, model_name="small", translate_preference=True):
    """
    Auto-detect language. If source isn't English and translate_preference=True -> translate to English.
    Otherwise just transcribe in the detected language.
    """
    from faster_whisper import WhisperModel
    model = WhisperModel(model_name, compute_type="int8")
    # Quick pass to detect language
    segments_iter, info = model.transcribe(wav_path, task="transcribe", language=None, vad_filter=True)
    detected = (info.language or "en").lower()
    task = "translate" if (translate_preference and detected != "en") else "transcribe"

    # Real pass
    segments_iter, _info2 = model.transcribe(wav_path, task=task, language=None, vad_filter=True)
    segments = []
    for seg in segments_iter:
        segments.append({"start": float(seg.start), "end": float(seg.end), "text": seg.text.strip()})
    return segments

# =========================
# ===== FOLDER HELPERS ====
# =========================

def parse_clip_presets(s: Optional[str]) -> Dict[int,str]:
    """
    "1:bwvib;2:vibrant;3:clean" -> {1:"bwvib", 2:"vibrant", 3:"clean"}
    """
    out: Dict[int,str] = {}
    if not s: return out
    for part in s.split(";"):
        part = part.strip()
        if not part: continue
        idx, preset = part.split(":")
        idx = int(idx.strip()); preset = preset.strip()
        if preset not in FILTER_CHOICES:
            print(f"[warn] Unknown preset '{preset}' for clip {idx}; falling back to global.")
            continue
        out[idx] = preset
    return out

def find_videos_in_order(folder: str) -> List[Tuple[int,str]]:
    """
    Find all video files; order by the first integer in the filename (1,2,3...).
    Files without a number are ignored.
    """
    items: List[Tuple[int,str]] = []
    for name in os.listdir(folder):
        if name.startswith("."):  # skip hidden
            continue
        path = os.path.join(folder, name)
        if not os.path.isfile(path): continue
        if name.endswith(VIDEO_EXTS):
            m = re.search(r"(\\d+)", name)
            if m:
                idx = int(m.group(1))
                items.append((idx, path))
    items.sort(key=lambda x: x[0])
    return items

def find_bgm(folder: str, fallback: Optional[str]) -> Optional[str]:
    """Prefer file starting with 'bgm' (case-insensitive), else fallback."""
    for name in os.listdir(folder):
        lower = name.lower()
        path = os.path.join(folder, name)
        if not os.path.isfile(path): continue
        if lower.startswith("bgm") and lower.endswith(AUDIO_EXTS):
            return path
    return fallback

# =========================
# ====== MAIN FLOWS =======
# =========================

def process_single_clip(input_video: str, out_burned_path: str,
                        preset: str, translate_preference: bool, model_name: str):
    with tempfile.TemporaryDirectory() as tmpdir:
        wav = os.path.join(tmpdir,"audio.wav")
        srt = os.path.join(tmpdir,"captions.srt")
        filtered = os.path.join(tmpdir,"filtered.mp4")

        # 1) audio -> transcript (auto-detect language; translate only if needed)
        extract_audio(input_video, wav)
        segs = transcribe_with_whisper(wav_path=wav, model_name=model_name,
                                       translate_preference=translate_preference)
        write_srt(segs, srt)

        # 2) filters before subtitles + normalize canvas/fps/audio
        chain = build_filter_chain(preset)
        base_for_burn = input_video
        if chain:
            apply_video_filters(input_video, filtered, chain)
            base_for_burn = filtered

        # 3) burn captions (uniform codec for concat)
        burn_subtitles(base_for_burn, srt, out_burned_path)

def run_folder_mode():
    folder = INPUT_DIR
    if not folder or not os.path.isdir(folder):
        print("ERROR: Set INPUT_DIR to a valid folder path."); sys.exit(1)

    videos = find_videos_in_order(folder)
    print("[info] Found clips:", [os.path.basename(p) for _, p in videos])
    if not videos:
        print("ERROR: No numbered video files found in:", folder); sys.exit(1)

    clip_map = parse_clip_presets(CLIP_PRESETS)
    music_file = find_bgm(folder, MUSIC_FALLBACK)
    if not music_file or not os.path.exists(music_file):
        print("ERROR: No background music found. Put a file named 'bgm*.mp3/m4a/wav' in the folder or set MUSIC_FALLBACK.")
        sys.exit(1)

    out_final = FINAL_OUTPUT or os.path.join(folder, "final_vlog.mp4")

    burned_outputs: List[str] = []
    with tempfile.TemporaryDirectory() as tmpdir:
        for idx, path in videos:
            preset = clip_map.get(idx, GLOBAL_FILTER_PRESET)
            if preset not in FILTER_CHOICES:
                print(f"[warn] Unknown preset '{preset}' for clip {idx}; using 'clean'.")
                preset = "clean"
            out_burned = os.path.join(tmpdir, f"clip_{idx:03d}_burned.mp4")
            print(f"[clip {idx}] preset={preset} -> {out_burned}")
            process_single_clip(path, out_burned, preset, TRANSLATE_PREFERENCE, MODEL_NAME)
            burned_outputs.append(out_burned)

        # Concat all burned clips (normalized canvas/fps/audio)
        combined_path = os.path.join(tmpdir, "combined.mp4")
        concat_clips(burned_outputs, combined_path)

        # Mix original audio (65%) + BGM (35%) with fades
        mix_original_with_bgm(combined_path, music_file, out_final,
                              voice_gain=0.65, music_gain=0.35, fade_duration=FADE_DURATION)

    print("\\nDone ✅  Final video:", out_final)

def run_single_mode():
    input_video  = SINGLE_INPUT
    output_video = SINGLE_OUTPUT
    music_file   = SINGLE_MUSIC

    if not os.path.exists(input_video):
        print("ERROR: SINGLE_INPUT not found:", input_video); sys.exit(1)
    if not music_file or not os.path.exists(music_file):
        print("ERROR: SINGLE_MUSIC not found:", music_file); sys.exit(1)

    with tempfile.TemporaryDirectory() as tmpdir:
        wav   = os.path.join(tmpdir,"audio.wav")
        srt   = os.path.join(tmpdir,"captions.srt")
        filt  = os.path.join(tmpdir,"filtered.mp4")
        burned= os.path.join(tmpdir,"burned.mp4")

        extract_audio(input_video, wav)
        segs = transcribe_with_whisper(wav_path=wav, model_name=MODEL_NAME,
                                       translate_preference=SINGLE_TRANSLATE_PREFERENCE)
        write_srt(segs, srt)

        chain = build_filter_chain(SINGLE_FILTER_PRESET)
        video_for_burn = input_video
        if chain:
            apply_video_filters(input_video, filt, chain)
            video_for_burn = filt

        if SINGLE_BURN_SUBS:
            burn_subtitles(video_for_burn, srt, burned)
            base = burned
        else:
            base = video_for_burn

        # Mix original + music
        mix_original_with_bgm(base, music_file, output_video,
                              voice_gain=0.65, music_gain=0.35, fade_duration=FADE_DURATION)

    print("\\nDone ✅  Output:", output_video)

# =========================
# ========= MAIN ==========
# =========================

def main():
    if MODE == "folder":
        run_folder_mode()
    elif MODE == "single":
        run_single_mode()
    else:
        print("ERROR: MODE must be 'folder' or 'single'"); sys.exit(1)

if __name__ == "__main__":
    main()
