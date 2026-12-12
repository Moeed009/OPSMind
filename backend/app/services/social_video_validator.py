"""Streaming MP4 upload handling and ffmpeg-based Reels/Video content validation."""

from __future__ import annotations

import hashlib
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, BinaryIO

from fastapi import HTTPException, status

from app.core.config import Settings

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_INPUT_FORMAT_RE = re.compile(r"Input #\d+,\s*([^,]+(?:,[^,]+)*),\s*from\s")
_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_VIDEO_STREAM_RE = re.compile(r"Stream #\d+:\d+[^\n]*?:\s*Video:\s*([a-zA-Z0-9_]+)(.*)")
_AUDIO_STREAM_RE = re.compile(r"Stream #\d+:\d+[^\n]*?:\s*Audio:\s*([a-zA-Z0-9_]+)")
_RES_RE = re.compile(r",\s*(\d{2,5})x(\d{2,5})(?:\s|,|\[)")
_ROTATE_META_RE = re.compile(r"(?:rotate\s*:\s*(-?\d+)|rotation of\s*(-?\d+(?:\.\d+)?)\s*degrees)", re.I)

_REELS_ASPECT_MIN = 0.50
_REELS_ASPECT_MAX = 0.62


@dataclass(frozen=True)
class VideoProbeResult:
    container: str
    video_codec: str
    audio_codec: str | None
    width: int
    height: int
    duration_seconds: float
    rotation_degrees: int = 0


@dataclass(frozen=True)
class VideoValidationResult:
    probe: VideoProbeResult
    aspect_ratio_warning: str | None = None
    platform_warnings: dict[str, str] = field(default_factory=dict)
    platform_validation: dict[str, dict[str, Any]] = field(default_factory=dict)


def sanitize_video_filename(raw_name: str | None) -> str:
    leaf = Path((raw_name or "").replace("\\", "/")).name.strip()
    cleaned = _SAFE_FILENAME_RE.sub("_", leaf).strip("._")
    if not cleaned:
        cleaned = "video.mp4"
    stem = Path(cleaned).stem[:110].strip("._") or "video"
    return f"{stem}.mp4"


def stream_upload_to_tempfile(
    source: BinaryIO,
    dest_path: Path,
    *,
    max_bytes: int,
    chunk_size: int = 1024 * 1024,
) -> tuple[int, str]:
    """Stream upload to dest_path, compute SHA-256 while streaming, and abort at max_bytes + 1."""
    hasher = hashlib.sha256()
    total = 0
    with dest_path.open("wb") as out:
        while True:
            chunk = source.read(chunk_size)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise HTTPException(
                    status.HTTP_413_CONTENT_TOO_LARGE,
                    f"Video exceeds the maximum upload size of {max_bytes // (1024 * 1024)} MB.",
                )
            hasher.update(chunk)
            out.write(chunk)
    if total == 0:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Uploaded video file is empty.")
    return total, hasher.hexdigest()


def parse_ffmpeg_probe_output(stderr_text: str) -> VideoProbeResult:
    fmt_match = _INPUT_FORMAT_RE.search(stderr_text)
    container = fmt_match.group(1).strip().lower() if fmt_match else ""

    dur_match = _DURATION_RE.search(stderr_text)
    if not dur_match:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Could not read video duration. Ensure the file is a valid, non-corrupted MP4.",
        )
    duration_seconds = (
        int(dur_match.group(1)) * 3600
        + int(dur_match.group(2)) * 60
        + float(dur_match.group(3))
    )

    vid_match = _VIDEO_STREAM_RE.search(stderr_text)
    if not vid_match:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "No video stream found in uploaded file.",
        )
    video_codec = vid_match.group(1).strip().lower()
    res_match = _RES_RE.search(vid_match.group(2))
    if not res_match:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Could not determine video resolution.",
        )
    width = int(res_match.group(1))
    height = int(res_match.group(2))

    aud_match = _AUDIO_STREAM_RE.search(stderr_text)
    audio_codec = aud_match.group(1).strip().lower() if aud_match else None

    rotation = 0
    rot_match = _ROTATE_META_RE.search(stderr_text)
    if rot_match:
        raw_rot = rot_match.group(1) or rot_match.group(2)
        if raw_rot is not None:
            rotation = int(round(float(raw_rot))) % 360
    if rotation in (90, 270):
        width, height = height, width

    return VideoProbeResult(
        container=container,
        video_codec=video_codec,
        audio_codec=audio_codec,
        width=width,
        height=height,
        duration_seconds=round(duration_seconds, 2),
        rotation_degrees=rotation,
    )


def probe_mp4_with_ffmpeg(file_path: Path, *, timeout_seconds: float = 15.0) -> VideoProbeResult:
    with file_path.open("rb") as fh:
        header = fh.read(64)
    if b"ftyp" not in header:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Uploaded file is not a valid MP4 container (missing MP4 signature).",
        )

    import imageio_ffmpeg

    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    try:
        proc = subprocess.run(
            [ffmpeg_exe, "-hide_banner", "-i", str(file_path)],
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Timed out inspecting video file.",
        ) from exc

    return parse_ffmpeg_probe_output(proc.stderr or "")


def _check_platform_limits(
    probe: VideoProbeResult,
    size_bytes: int,
    *,
    max_size_mb: int,
    min_dur: float,
    max_dur: float,
    min_w: int,
    min_h: int,
    max_w: int,
    max_h: int,
) -> list[str]:
    issues: list[str] = []
    if size_bytes > max_size_mb * 1024 * 1024:
        issues.append(f"file size exceeds {max_size_mb} MB")
    if probe.duration_seconds < min_dur or probe.duration_seconds > max_dur:
        issues.append(
            f"duration {probe.duration_seconds:.1f}s is outside {min_dur:g}s-{max_dur:g}s"
        )
    if probe.width < min_w or probe.height < min_h:
        issues.append(
            f"resolution {probe.width}x{probe.height} is below minimum {min_w}x{min_h}"
        )
    if probe.width > max_w or probe.height > max_h:
        issues.append(
            f"resolution {probe.width}x{probe.height} exceeds maximum {max_w}x{max_h}"
        )
    return issues


def validate_social_video(
    probe: VideoProbeResult,
    size_bytes: int,
    settings: Settings,
) -> VideoValidationResult:
    if "mp4" not in probe.container and "mov" not in probe.container:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Unsupported container format '{probe.container or 'unknown'}'. Only MP4 (H.264/AAC) is supported.",
        )

    if probe.video_codec in ("hevc", "h265", "hev1", "hvc1"):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "HEVC (H.265) video is not supported. Re-export as H.264 (AVC) MP4 "
            "(on iPhone: Settings -> Camera -> Formats -> Most Compatible; "
            "or convert with ffmpeg: -c:v libx264 -c:a aac).",
        )
    if probe.video_codec != "h264":
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Unsupported video codec '{probe.video_codec}'. Only H.264 (AVC) MP4 is supported.",
        )
    if probe.audio_codec is not None and probe.audio_codec != "aac":
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Unsupported audio codec '{probe.audio_codec}'. Only AAC audio (or silent video) is supported.",
        )

    fb_issues = _check_platform_limits(
        probe,
        size_bytes,
        max_size_mb=settings.facebook_video_max_size_mb,
        min_dur=settings.facebook_video_min_duration_seconds,
        max_dur=settings.facebook_video_max_duration_seconds,
        min_w=settings.facebook_video_min_width,
        min_h=settings.facebook_video_min_height,
        max_w=settings.facebook_video_max_width,
        max_h=settings.facebook_video_max_height,
    )
    ig_issues = _check_platform_limits(
        probe,
        size_bytes,
        max_size_mb=settings.instagram_reel_max_size_mb,
        min_dur=settings.instagram_reel_min_duration_seconds,
        max_dur=settings.instagram_reel_max_duration_seconds,
        min_w=settings.instagram_reel_min_width,
        min_h=settings.instagram_reel_min_height,
        max_w=settings.instagram_reel_max_width,
        max_h=settings.instagram_reel_max_height,
    )

    if fb_issues and ig_issues:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Video violates both Facebook ({'; '.join(fb_issues)}) and Instagram ({'; '.join(ig_issues)}) limits.",
        )

    platform_warnings: dict[str, str] = {}
    if fb_issues:
        platform_warnings["facebook"] = f"Facebook may reject this video: {'; '.join(fb_issues)}."
    if ig_issues:
        platform_warnings["instagram"] = f"Instagram Reels may reject this video: {'; '.join(ig_issues)}."

    ratio = probe.width / max(1, probe.height)
    aspect_warning: str | None = None
    ig_warnings: list[str] = []
    if not (_REELS_ASPECT_MIN <= ratio <= _REELS_ASPECT_MAX):
        aspect_warning = (
            f"Video aspect ratio is {probe.width}x{probe.height} (not 9:16). "
            "Instagram Reels may crop or reject non-9:16 videos."
        )
        ig_warnings.append(aspect_warning)
        if "instagram" in platform_warnings:
            platform_warnings["instagram"] = f"{platform_warnings['instagram']} {aspect_warning}"
        else:
            platform_warnings["instagram"] = aspect_warning

    platform_validation: dict[str, dict[str, Any]] = {
        "facebook": {"valid": not fb_issues, "errors": fb_issues, "warnings": []},
        "instagram": {"valid": not ig_issues, "errors": ig_issues, "warnings": ig_warnings},
    }

    return VideoValidationResult(
        probe=probe,
        aspect_ratio_warning=aspect_warning,
        platform_warnings=platform_warnings,
        platform_validation=platform_validation,
    )


def validate_video_for_platform(
    probe: VideoProbeResult,
    size_bytes: int,
    platform: str,
    settings: Settings,
) -> tuple[bool, list[str]]:
    """Re-evaluate per-platform limits for a target platform ('facebook' or 'instagram')."""
    if platform == "facebook":
        issues = _check_platform_limits(
            probe,
            size_bytes,
            max_size_mb=settings.facebook_video_max_size_mb,
            min_dur=settings.facebook_video_min_duration_seconds,
            max_dur=settings.facebook_video_max_duration_seconds,
            min_w=settings.facebook_video_min_width,
            min_h=settings.facebook_video_min_height,
            max_w=settings.facebook_video_max_width,
            max_h=settings.facebook_video_max_height,
        )
        return (not issues, issues)
    if platform == "instagram":
        issues = _check_platform_limits(
            probe,
            size_bytes,
            max_size_mb=settings.instagram_reel_max_size_mb,
            min_dur=settings.instagram_reel_min_duration_seconds,
            max_dur=settings.instagram_reel_max_duration_seconds,
            min_w=settings.instagram_reel_min_width,
            min_h=settings.instagram_reel_min_height,
            max_w=settings.instagram_reel_max_width,
            max_h=settings.instagram_reel_max_height,
        )
        return (not issues, issues)
    return (False, [f"Unsupported target platform '{platform}'."])
