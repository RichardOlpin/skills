"""Shared video keyframe extraction, contact-sheet rendering, and Whisper transcription."""

import logging
import os
from pathlib import Path

os.environ.setdefault("HF_HUB_DISABLE_IMPLICIT_TOKEN", "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
logging.getLogger("huggingface_hub").setLevel(logging.ERROR)

import av
from PIL import Image, ImageDraw, ImageFont

SAMPLE_INTERVAL_SECONDS = 0.5
MIN_CUT_SECONDS = 1.0
SCENE_DIFF_THRESHOLD = 18.0
KEYFRAME_ONLY_DURATION_SECONDS = 120.0

PORTRAIT_LAYOUT = (4, 2, 360, 640)   # cols, rows, tile_w, tile_h
LANDSCAPE_LAYOUT = (2, 4, 720, 405)  # cols, rows, tile_w, tile_h


def clock(seconds):
    minutes, seconds = divmod(max(0, int(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}:{minutes:02}:{seconds:02}"
    return f"{minutes}:{seconds:02}"


def frame_signature(pil_image):
    """Downsample a frame to 64x64 grayscale bytes for fast scene-change comparison."""
    small = pil_image.convert("L").resize((64, 64), Image.Resampling.BILINEAR)
    return small.tobytes()


def signature_distance(sig_a, sig_b):
    return sum(abs(a - b) for a, b in zip(sig_a, sig_b)) / len(sig_a)


def extract_media_features(
    video_path,
    *,
    max_keyframes=16,
    max_gap_seconds=5.0,
    min_cut_seconds=MIN_CUT_SECONDS,
    scene_diff_threshold=SCENE_DIFF_THRESHOLD,
):
    """Inspect duration, audio presence, and scene-aware keyframes from a video file."""
    keyframes = []
    last_sampled_t = -999.0
    last_kept_t = -999.0
    last_sig = None
    duration = 0.0
    has_audio = False

    with av.open(str(video_path)) as container:
        has_audio = bool(container.streams.audio)
        if container.duration is not None:
            duration = float(container.duration / av.time_base)
        if not container.streams.video:
            return duration, has_audio, []

        stream = container.streams.video[0]
        if duration >= KEYFRAME_ONLY_DURATION_SECONDS:
            stream.codec_context.skip_frame = "NONKEY"

        time_base = float(stream.time_base) if stream.time_base else (1.0 / 30.0)
        for index, frame in enumerate(container.decode(stream)):
            pts_seconds = frame.pts * time_base if frame.pts is not None else index * time_base
            duration = max(duration, pts_seconds)
            if pts_seconds - last_sampled_t < SAMPLE_INTERVAL_SECONDS and last_kept_t >= 0:
                continue
            last_sampled_t = pts_seconds

            pil = frame.to_image()
            sig = frame_signature(pil)
            if last_sig is None:
                mean_luma = sum(sig) / len(sig)
                if pts_seconds < 0.4 and mean_luma < 8:
                    continue
                keep = True
            else:
                elapsed = pts_seconds - last_kept_t
                diff = signature_distance(sig, last_sig)
                keep = (elapsed >= min_cut_seconds and diff >= scene_diff_threshold) or (
                    elapsed >= max_gap_seconds
                )

            if keep:
                keyframes.append((pts_seconds, pil))
                last_kept_t = pts_seconds
                last_sig = sig

        if not keyframes:
            container.seek(0)
            stream.codec_context.skip_frame = "DEFAULT"
            for frame in container.decode(stream):
                t = frame.pts * time_base if frame.pts is not None else 0.0
                keyframes.append((t, frame.to_image()))
                break

    if len(keyframes) > max_keyframes:
        step = (len(keyframes) - 1) / (max_keyframes - 1)
        keyframes = [keyframes[round(i * step)] for i in range(max_keyframes)]

    return duration, has_audio, keyframes


def fit_tile(image, width, height):
    """Fit a frame inside a tile with dark letterbox padding."""
    canvas = Image.new("RGB", (width, height), (18, 18, 18))
    scale = min(width / image.width, height / image.height)
    resized = image.resize(
        (max(1, round(image.width * scale)), max(1, round(image.height * scale))),
        Image.Resampling.LANCZOS,
    )
    offset = ((width - resized.width) // 2, (height - resized.height) // 2)
    canvas.paste(resized, offset)
    return canvas


def render_contact_sheets(keyframes, out_dir, prefix):
    """Render timestamped contact sheets (4x2 portrait or 2x4 landscape) and return metadata."""
    if not keyframes:
        return []
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    sample_img = keyframes[0][1]
    cols_max, rows_max, tile_w, tile_h = (
        LANDSCAPE_LAYOUT if sample_img.width >= sample_img.height else PORTRAIT_LAYOUT
    )
    per_sheet = cols_max * rows_max
    gutter = 4
    font = ImageFont.load_default(size=20)
    sheets = []

    for sheet_idx in range(0, len(keyframes), per_sheet):
        batch = keyframes[sheet_idx : sheet_idx + per_sheet]
        cols = min(cols_max, len(batch))
        rows = (len(batch) + cols - 1) // cols
        sheet_w = cols * tile_w + (cols - 1) * gutter
        sheet_h = rows * tile_h + (rows - 1) * gutter
        sheet = Image.new("RGB", (sheet_w, sheet_h), (24, 24, 24))

        for tile_idx, (timestamp, pil_img) in enumerate(batch):
            tile = fit_tile(pil_img, tile_w, tile_h)
            draw = ImageDraw.Draw(tile)
            label = f"[{clock(timestamp)}]"
            bbox = draw.textbbox((0, 0), label, font=font)
            pad_x, pad_y = 8, 5
            box = (
                10,
                10,
                10 + (bbox[2] - bbox[0]) + pad_x * 2,
                10 + (bbox[3] - bbox[1]) + pad_y * 2,
            )
            draw.rectangle(box, fill=(0, 0, 0))
            draw.text(
                (10 + pad_x - bbox[0], 10 + pad_y - bbox[1]),
                label,
                fill=(255, 255, 255),
                font=font,
            )

            col = tile_idx % cols
            row = tile_idx // cols
            x = col * (tile_w + gutter)
            y = row * (tile_h + gutter)
            sheet.paste(tile, (x, y))

        number = (sheet_idx // per_sheet) + 1
        sheet_path = (out_dir / f"{prefix}-sheet-{number}.jpg").resolve()
        sheet.save(sheet_path, format="JPEG", quality=85)
        sheets.append((sheet_path, batch[0][0], batch[-1][0]))

    return sheets


def format_segments(segments, paragraph_seconds=15):
    """Group Whisper segments into timestamped paragraphs, filtering music hallucinations."""
    paragraphs = []
    start = None
    for seg in segments:
        no_speech = getattr(seg, "no_speech_prob", 0.0) or 0.0
        text = " ".join((seg.text or "").split())
        if not text or no_speech > 0.7:
            continue
        seconds = float(seg.start or 0.0)
        if start is None or seconds - start >= paragraph_seconds:
            start = seconds
            paragraphs.append([f"[{clock(seconds)}]"])
        paragraphs[-1].append(text)
    return "\n\n".join(" ".join(words) for words in paragraphs)


class Transcriber:
    """Lazy Whisper loader shared across clips in a run."""

    def __init__(self, model_name="base", paragraph_seconds=15):
        self.model_name = model_name
        self.paragraph_seconds = paragraph_seconds
        self._model = None

    def transcribe(self, media_path):
        if self._model is None:
            from faster_whisper import WhisperModel

            self._model = WhisperModel(self.model_name, device="cpu", compute_type="int8")
        segments, info = self._model.transcribe(
            str(media_path),
            vad_filter=True,
            condition_on_previous_text=False,
            no_speech_threshold=0.6,
            compression_ratio_threshold=2.4,
        )
        text = format_segments(segments, paragraph_seconds=self.paragraph_seconds)
        return info.language, text
