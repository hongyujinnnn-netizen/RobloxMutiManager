"""Fast detectors for Roblox Fishing minigame, failure banners, and caught item popups.

Includes:
  - ClickFastDetector: Detects 'Click Fast!' / 'Tap Fast!' minigame bar.
  - WinOcrWorker: Zero-dependency persistent Windows 10/11 WinRT OCR worker.
  - FishingBannerDetector: Detects bottom-center coral-red 'It got away...' and
    'Cast into the water!' messages.
  - FishingItemDetector: Detects center-screen caught reward text (e.g. '8x Void Pearl').
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import tempfile
import threading
from typing import Callable

import cv2
import numpy as np
from PIL import Image, ImageDraw


OcrFn = Callable[[Image.Image], str]


class ClickFastDetector:
    """Detects the 'Click Fast!' / 'Tap Fast!' fishing minigame bar across aspect ratios & displays.

    Uses a wide bottom-screen search band with HSV+RGB color segmentation, connected-component
    geometry checks, spatial alignment between the lime-green progress bar and red STOP badge,
    and stroke-outlined white text detection so it adapts to 4:3, 16:10, 16:9, 21:9, resized
    multi-instance windows, HDR/color-profile shifts, and dark or bright backgrounds.
    """

    # Legacy normalized reference boxes kept for compatibility / fallback visualization
    BAR_BOX = (0.200, 0.790, 0.560, 0.930)
    FULL_BAR_BOX = (0.200, 0.785, 0.800, 0.940)
    STOP_BOX = (0.690, 0.800, 0.800, 0.940)
    TEXT_BOX = (0.360, 0.745, 0.590, 0.870)

    # Wide bottom-HUD search region covering any aspect ratio or window layout
    SEARCH_BOX = (0.050, 0.680, 0.950, 0.975)

    @staticmethod
    def _crop_rgb_array(rgb_arr: np.ndarray, box: tuple[float, float, float, float]) -> np.ndarray:
        h, w = rgb_arr.shape[:2]
        x1, y1 = max(0, int(w * box[0])), max(0, int(h * box[1]))
        x2, y2 = min(w, int(w * box[2])), min(h, int(h * box[3]))
        return rgb_arr[y1:y2, x1:x2]

    @staticmethod
    def _green_mask(rgb: np.ndarray, hsv: np.ndarray) -> np.ndarray:
        """Lime-green progress bar mask tolerant to HDR wash-out and bright yellow-green flashes."""
        r = rgb[:, :, 0].astype(np.int16)
        g = rgb[:, :, 1].astype(np.int16)
        b = rgb[:, :, 2].astype(np.int16)
        h_ch, s_ch, v_ch = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]

        hsv_lime = (
            (h_ch >= 33)
            & (h_ch <= 72)
            & (s_ch >= 80)
            & (v_ch >= 125)
            & ((g - r) >= 15)
            & ((g - b) >= 45)
        )
        rgb_lime = (
            (g >= 160)
            & (r >= 40)
            & (r <= 215)
            & (b <= 125)
            & ((g - b) >= 70)
            & ((g - r) >= 20)
        )
        return hsv_lime | rgb_lime

    @staticmethod
    def _red_mask(rgb: np.ndarray, hsv: np.ndarray) -> np.ndarray:
        """Red 'STOP' badge mask tolerant to HDR tone-mapping and slight hue shifts."""
        r = rgb[:, :, 0].astype(np.int16)
        g = rgb[:, :, 1].astype(np.int16)
        b = rgb[:, :, 2].astype(np.int16)
        h_ch, s_ch, v_ch = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]

        hsv_red = (
            ((h_ch <= 10) | (h_ch >= 170))
            & (s_ch >= 90)
            & (v_ch >= 115)
            & ((r - g) >= 45)
            & ((r - b) >= 40)
        )
        rgb_red = (
            (r >= 160)
            & (g <= 115)
            & (b <= 115)
            & ((r - g) >= 75)
            & ((r - b) >= 70)
        )
        return hsv_red | rgb_red

    @staticmethod
    def _outlined_white_mask(rgb: np.ndarray) -> np.ndarray:
        """White text pixels adjacent to a dark UIStroke outline (ignores plain bright snow/sky)."""
        max_c = rgb.max(axis=2).astype(np.int16)
        min_c = rgb.min(axis=2).astype(np.int16)
        white = (min_c >= 180) & ((max_c - min_c) <= 55)
        # Luminance <= 95 catches black UIStroke even under HDR/gamma lift while rejecting bright sky
        luma = (
            (rgb[:, :, 0].astype(np.int16) * 77)
            + (rgb[:, :, 1].astype(np.int16) * 150)
            + (rgb[:, :, 2].astype(np.int16) * 29)
        ) >> 8
        dark = luma <= 95
        k = max(5, min(11, int(round(min(rgb.shape[0], rgb.shape[1]) * 0.05)) | 1))
        kernel = np.ones((k, k), np.uint8)
        dark_near = cv2.dilate(dark.astype(np.uint8), kernel) > 0
        return white & dark_near

    @staticmethod
    def _find_components(
        mask: np.ndarray,
        *,
        min_area: float,
        min_w: float,
        max_w: float,
        min_h: float,
        max_h: float,
        min_solidity: float,
        min_aspect: float = 0.0,
        max_aspect: float = 999.0,
        x_range: tuple[float, float] | None = None,
    ) -> list[tuple[int, int, int, int, int]]:
        """Return qualifying (x, y, w, h, area) connected components sorted by area desc."""
        if not np.any(mask):
            return []
        # Close tiny gaps (e.g. white 'STOP' text inside red octagon or thin bar dividers)
        closed = cv2.morphologyEx(mask.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
        n_labels, _labels, stats, _centroids = cv2.connectedComponentsWithStats(closed, connectivity=8)
        out: list[tuple[int, int, int, int, int]] = []
        for lbl in range(1, n_labels):
            x = int(stats[lbl, cv2.CC_STAT_LEFT])
            y = int(stats[lbl, cv2.CC_STAT_TOP])
            bw = int(stats[lbl, cv2.CC_STAT_WIDTH])
            bh = int(stats[lbl, cv2.CC_STAT_HEIGHT])
            area = int(stats[lbl, cv2.CC_STAT_AREA])
            if area < min_area or bw < min_w or bw > max_w or bh < min_h or bh > max_h:
                continue
            aspect = bw / max(1.0, float(bh))
            if aspect < min_aspect or aspect > max_aspect:
                continue
            # Use raw un-closed pixel count inside bbox for solidity so noise doesn't inflate it
            raw_area = int(np.count_nonzero(mask[y : y + bh, x : x + bw]))
            solidity = raw_area / max(1.0, float(bw * bh))
            if solidity < min_solidity:
                continue
            if x_range is not None:
                cx = x + bw * 0.5
                if cx < x_range[0] or cx > x_range[1]:
                    continue
            out.append((x, y, bw, bh, raw_area))
        out.sort(key=lambda item: item[4], reverse=True)
        return out

    @classmethod
    def is_frame_black(cls, img: Image.Image) -> bool:
        """Return True if a captured frame is nearly all-black (e.g. blocked fullscreen/GPU)."""
        w, h = img.size
        if w < 16 or h < 16:
            return True
        rgb_img = img.convert("RGB") if img.mode != "RGB" else img
        arr = np.asarray(rgb_img, dtype=np.uint8)
        sample = arr[:: max(1, h // 48), :: max(1, w // 48)]
        return bool(int(sample.max()) <= 6)

    @classmethod
    def detect(
        cls,
        img: Image.Image,
        annotate: bool = False,
    ) -> tuple[bool, str, Image.Image]:
        """Return (detected, metrics_text, image_or_annotated)."""
        w, h = img.size
        if w < 100 or h < 100:
            return False, "Invalid image size", img

        rgb_img = img.convert("RGB") if img.mode != "RGB" else img
        arr = np.asarray(rgb_img, dtype=np.uint8)

        # Quick black-frame guard (exclusive fullscreen / hybrid GPU capture failure)
        sample = arr[:: max(1, h // 32), :: max(1, w // 32)]
        if int(sample.max()) <= 6:
            return False, f"ClickFast=NO (Black capture {w}x{h})", img

        sx1 = max(0, int(w * cls.SEARCH_BOX[0]))
        sy1 = max(0, int(h * cls.SEARCH_BOX[1]))
        sx2 = min(w, int(w * cls.SEARCH_BOX[2]))
        sy2 = min(h, int(h * cls.SEARCH_BOX[3]))
        roi_full = arr[sy1:sy2, sx1:sx2]
        if roi_full.size == 0:
            return False, "Invalid search ROI", img

        # Normalize search ROI width to <= 640px via INTER_AREA (fast + preserves thin text strokes)
        roi_h0, roi_w0 = roi_full.shape[:2]
        scale = 1.0
        if roi_w0 > 640:
            scale = 640.0 / float(roi_w0)
            roi = cv2.resize(
                roi_full,
                (640, max(16, int(round(roi_h0 * scale)))),
                interpolation=cv2.INTER_AREA,
            )
        else:
            roi = roi_full

        rh, rw = roi.shape[:2]
        full_w_s = w * scale
        full_h_s = h * scale
        hsv = cv2.cvtColor(roi, cv2.COLOR_RGB2HSV)

        green_mask = cls._green_mask(roi, hsv)
        red_mask = cls._red_mask(roi, hsv)

        # 1. Candidate lime-green progress bars (left-to-center of bottom HUD)
        bars = cls._find_components(
            green_mask,
            min_area=max(12.0, full_w_s * full_h_s * 0.00035),
            min_w=max(6.0, full_w_s * 0.015),
            max_w=full_w_s * 0.72,
            min_h=max(4.0, full_h_s * 0.012),
            max_h=full_h_s * 0.16,
            min_solidity=0.35,
            x_range=(0.0, rw * 0.85),
        )

        # 2. Candidate red STOP badges (right half of bottom HUD, roughly square in physical pixels)
        stops = cls._find_components(
            red_mask,
            min_area=max(16.0, full_w_s * full_h_s * 0.00045),
            min_w=max(8.0, full_w_s * 0.018),
            max_w=full_w_s * 0.22,
            min_h=max(8.0, full_h_s * 0.022),
            max_h=full_h_s * 0.20,
            min_solidity=0.28,
            min_aspect=0.40,
            max_aspect=2.40,
            x_range=(rw * 0.45, float(rw)),
        )

        # Check for a spatially aligned (GreenBar + RedSTOP) pair on the same horizontal row
        aligned_pair: tuple[tuple[int, int, int, int, int], tuple[int, int, int, int, int]] | None = None
        for b in bars[:6]:
            bx, by, bw, bh, _ba = b
            bcx = bx + bw * 0.5
            bcy = by + bh * 0.5
            for s in stops[:6]:
                sx, sy, sw, sh, _sa = s
                scx = sx + sw * 0.5
                scy = sy + sh * 0.5
                if scx <= bcx:
                    continue
                if sx < bx:
                    continue
                gap_x = sx - (bx + bw)
                if gap_x > full_w_s * 0.55:
                    continue
                dy = abs(scy - bcy)
                if dy <= max(bh, sh) * 1.15 and dy <= full_h_s * 0.10:
                    aligned_pair = (b, s)
                    break
            if aligned_pair is not None:
                break

        best_bar = aligned_pair[0] if aligned_pair is not None else (bars[0] if bars else None)
        best_stop = aligned_pair[1] if aligned_pair is not None else (stops[0] if stops else None)

        # 3. Dynamic outlined white 'Click Fast!' text check anchored to detected bar / STOP
        if aligned_pair is not None:
            bx, by, bw, bh, _ = aligned_pair[0]
            sx, sy, sw, sh, _ = aligned_pair[1]
            tx1 = max(0, bx)
            tx2 = min(rw, sx)
            ty1 = max(0, min(by, sy) - int(full_h_s * 0.10))
            ty2 = min(rh, max(by + bh, sy + sh))
        elif best_stop is not None:
            sx, sy, sw, sh, _ = best_stop
            tx1 = max(0, sx - int(full_w_s * 0.52))
            tx2 = max(tx1 + 1, sx)
            ty1 = max(0, sy - int(full_h_s * 0.10))
            ty2 = min(rh, sy + sh + int(full_h_s * 0.02))
        elif best_bar is not None:
            bx, by, bw, bh, _ = best_bar
            tx1 = max(0, bx)
            tx2 = min(rw, bx + bw + int(full_w_s * 0.18))
            ty1 = max(0, by - int(full_h_s * 0.10))
            ty2 = min(rh, by + bh + int(full_h_s * 0.02))
        else:
            tx1, ty1 = int(rw * 0.30), int(rh * 0.18)
            tx2, ty2 = int(rw * 0.68), int(rh * 0.72)

        text_ratio = 0.0
        text_found = False
        if tx2 > tx1 + 4 and ty2 > ty1 + 4:
            text_crop = roi[ty1:ty2, tx1:tx2]
            text_mask = cls._outlined_white_mask(text_crop)
            t_count = int(np.count_nonzero(text_mask))
            text_ratio = t_count / max(1, text_mask.size)
            if text_ratio >= 0.012:
                xs = np.where(text_mask)[1]
                span_w = int(xs.max() - xs.min()) if xs.size > 0 else 0
                if span_w >= max(10, int(full_w_s * 0.04)):
                    text_found = True

        # Wide horizontal bar criterion (used when STOP badge is missing/occluded)
        wide_bar = (
            best_bar is not None
            and best_bar[2] >= full_w_s * 0.075
            and (best_bar[2] / max(1.0, float(best_bar[3]))) >= 1.5
        )

        # Normalized ratios for readable diagnostics (comparable across resolutions)
        bar_ref_area = max(1.0, full_w_s * full_h_s * 0.050)
        stop_ref_area = max(1.0, full_w_s * full_h_s * 0.015)
        green_ratio = (best_bar[4] / bar_ref_area) if best_bar is not None else 0.0
        red_ratio = (best_stop[4] / stop_ref_area) if best_stop is not None else 0.0

        mode = "none"
        if aligned_pair is not None:
            detected = True
            mode = "bar+stop"
        elif best_stop is not None and text_found:
            detected = True
            mode = "stop+text"
        elif wide_bar and text_found:
            detected = True
            mode = "bar+text"
        else:
            detected = False

        metrics = (
            f"ClickFast={'YES' if detected else 'NO'} "
            f"(GreenBar:{min(100.0, green_ratio * 100):.1f}%, "
            f"RedSTOP:{min(100.0, red_ratio * 100):.1f}%, "
            f"Text:{text_ratio * 100:.1f}%, {mode}, {w}x{h})"
        )

        if not annotate:
            return detected, metrics, img

        annotated = rgb_img.copy()
        draw = ImageDraw.Draw(annotated)
        inv = 1.0 / scale
        main_color = "#00FF66" if detected else "#88C0D0"
        draw.rectangle([sx1, sy1, sx2, sy2], outline=main_color, width=2)
        if best_bar is not None:
            bx, by, bw, bh, _ = best_bar
            draw.rectangle(
                [
                    sx1 + int(bx * inv),
                    sy1 + int(by * inv),
                    sx1 + int((bx + bw) * inv),
                    sy1 + int((by + bh) * inv),
                ],
                outline="#00FF66",
                width=4,
            )
        if best_stop is not None:
            rx, ry, rw_b, rh_b, _ = best_stop
            draw.rectangle(
                [
                    sx1 + int(rx * inv),
                    sy1 + int(ry * inv),
                    sx1 + int((rx + rw_b) * inv),
                    sy1 + int((ry + rh_b) * inv),
                ],
                outline="#FF4444",
                width=3,
            )
        draw.rectangle(
            [
                sx1 + int(tx1 * inv),
                sy1 + int(ty1 * inv),
                sx1 + int(tx2 * inv),
                sy1 + int(ty2 * inv),
            ],
            outline="#FFEB3B",
            width=2,
        )
        return detected, metrics, annotated


# ---------------------------------------------------------------------------
# Persistent zero-dependency Windows 10/11 WinRT OCR Worker (~28ms/call)
# ---------------------------------------------------------------------------

_WIN_OCR_PS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
try {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
    $null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType=WindowsRuntime]
    $null = [Windows.Storage.StorageFile, Windows.Foundation, ContentType=WindowsRuntime]
    $null = [Windows.Globalization.Language, Windows.Foundation, ContentType=WindowsRuntime]

    $asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
    })[0]

    function Await($WinRtTask, $ResultType) {
        $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
        $netTask = $asTask.Invoke($null, @($WinRtTask))
        $netTask.Wait(-1) | Out-Null
        $netTask.Result
    }

    $ocr = $null
    try {
        $enLang = [Windows.Globalization.Language]::new('en-US')
        if ([Windows.Media.Ocr.OcrEngine]::IsLanguageSupported($enLang)) {
            $ocr = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($enLang)
        }
    } catch {}
    if ($null -eq $ocr) {
        $ocr = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
    }
    if ($null -eq $ocr) {
        [Console]::Out.WriteLine('{"ready":false,"error":"No WinRT OCR language available"}')
        [Console]::Out.Flush()
        exit 1
    }
    [Console]::Out.WriteLine('{"ready":true}')
    [Console]::Out.Flush()

    while ($true) {
        $line = [Console]::In.ReadLine()
        if ($null -eq $line) { break }
        $path = $line.Trim()
        if ($path -eq '' -or $path -eq '__EXIT__') { break }
        try {
            $file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($path)) ([Windows.Storage.StorageFile])
            $stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
            try {
                $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
                $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
                $res = Await ($ocr.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
                $payload = @{ ok = $true; text = [string]$res.Text } | ConvertTo-Json -Compress
            } finally {
                $stream.Dispose()
            }
            [Console]::Out.WriteLine($payload)
            [Console]::Out.Flush()
        } catch {
            $payload = @{ ok = $false; text = ""; error = [string]$_.Exception.Message } | ConvertTo-Json -Compress
            [Console]::Out.WriteLine($payload)
            [Console]::Out.Flush()
        }
    }
} catch {
    $payload = @{ ready = $false; error = [string]$_.Exception.Message } | ConvertTo-Json -Compress
    [Console]::Out.WriteLine($payload)
    [Console]::Out.Flush()
    exit 1
}
"""


class WinOcrWorker:
    """Thread-safe persistent Windows 10/11 WinRT OCR subprocess (~28ms per call)."""

    def __init__(self, *, startup_timeout: float = 6.0, call_timeout: float = 1.8) -> None:
        self._startup_timeout = float(startup_timeout)
        self._call_timeout = float(call_timeout)
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._script_path: Path | None = None
        self._stdout_q: queue.Queue[str | None] = queue.Queue()
        self._reader_thread: threading.Thread | None = None
        self._available: bool | None = None  # None = not started yet
        self._closed: bool = False
        self._consecutive_failures: int = 0
        self._last_error: str = ""

    @property
    def is_ready(self) -> bool:
        """Non-blocking check: True only when the WinRT OCR worker is started and alive."""
        if self._closed or self._available is not True:
            return False
        proc = self._proc
        return proc is not None and proc.poll() is None

    @property
    def is_unavailable(self) -> bool:
        """Non-blocking check: True if OCR permanently failed to initialize on this PC."""
        return self._available is False

    @property
    def last_error(self) -> str:
        return self._last_error

    def _stdout_reader(self, pipe, out_q: queue.Queue[str | None]) -> None:
        try:
            for line in pipe:
                out_q.put(line)
        except Exception:
            pass
        finally:
            out_q.put(None)

    def _ensure_started_locked(self) -> bool:
        if self._closed or sys.platform != "win32":
            return False
        if self._available is False:
            return False
        if self._proc is not None and self._proc.poll() is None:
            return True

        # Clean up any dead prior process
        self._terminate_locked()

        try:
            fd, spath = tempfile.mkstemp(prefix="rmm_ocr_", suffix=".ps1")
            os.close(fd)
            script_path = Path(spath)
            script_path.write_text(_WIN_OCR_PS_SCRIPT, encoding="utf-8")
            self._script_path = script_path

            creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            proc = subprocess.Popen(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(script_path),
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=creation_flags,
            )
            out_q: queue.Queue[str | None] = queue.Queue()
            rt = threading.Thread(
                target=self._stdout_reader,
                args=(proc.stdout, out_q),
                name="WinOcrReader",
                daemon=True,
            )
            rt.start()

            self._proc = proc
            self._stdout_q = out_q
            self._reader_thread = rt

            try:
                ready_line = out_q.get(timeout=self._startup_timeout)
            except queue.Empty:
                self._last_error = f"WinRT OCR startup timed out after {self._startup_timeout:.0f}s"
                self._terminate_locked()
                self._available = False
                return False

            if not ready_line:
                self._last_error = "WinRT OCR worker exited before ready"
                self._terminate_locked()
                self._available = False
                return False

            info = json.loads(ready_line.strip())
            if not info.get("ready"):
                self._last_error = str(info.get("error") or "WinRT OCR unavailable")
                self._terminate_locked()
                self._available = False
                return False

            self._available = True
            self._consecutive_failures = 0
            return True
        except Exception as exc:
            self._last_error = f"{exc.__class__.__name__}: {exc}"
            self._terminate_locked()
            self._available = False
            return False

    def warmup(self) -> bool:
        """Start the WinRT OCR worker ahead of time so the first scan is ~28ms."""
        with self._lock:
            return self._ensure_started_locked()

    def recognize(self, img: Image.Image) -> str:
        """Run OCR on a preprocessed PIL image; returns empty string on failure."""
        with self._lock:
            if not self._ensure_started_locked():
                return ""
            proc = self._proc
            if proc is None or proc.stdin is None:
                return ""

            tmp_img: Path | None = None
            try:
                fd, p = tempfile.mkstemp(prefix="rmm_ocr_crop_", suffix=".png")
                os.close(fd)
                tmp_img = Path(p)
                img.save(tmp_img, format="PNG")

                proc.stdin.write(str(tmp_img) + "\n")
                proc.stdin.flush()

                try:
                    raw = self._stdout_q.get(timeout=self._call_timeout)
                except queue.Empty:
                    self._consecutive_failures += 1
                    self._last_error = f"WinRT OCR call timed out after {self._call_timeout:.1f}s"
                    self._terminate_locked()
                    if self._consecutive_failures >= 2:
                        self._available = False
                    return ""

                if not raw:
                    self._consecutive_failures += 1
                    self._terminate_locked()
                    if self._consecutive_failures >= 2:
                        self._available = False
                    return ""

                data = json.loads(raw.strip())
                if data.get("ok"):
                    self._consecutive_failures = 0
                    return str(data.get("text") or "").strip()
                return ""
            except Exception as exc:
                self._consecutive_failures += 1
                self._last_error = f"{exc.__class__.__name__}: {exc}"
                self._terminate_locked()
                if self._consecutive_failures >= 2:
                    self._available = False
                return ""
            finally:
                if tmp_img is not None:
                    try:
                        tmp_img.unlink(missing_ok=True)
                    except Exception:
                        pass

    def _terminate_locked(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is not None:
            try:
                if proc.stdin is not None:
                    try:
                        proc.stdin.write("__EXIT__\n")
                        proc.stdin.flush()
                    except Exception:
                        pass
                    try:
                        proc.stdin.close()
                    except Exception:
                        pass
                try:
                    proc.wait(timeout=0.5)
                except Exception:
                    proc.kill()
            except Exception:
                pass
        if self._script_path is not None:
            try:
                self._script_path.unlink(missing_ok=True)
            except Exception:
                pass
            self._script_path = None

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._terminate_locked()


# ---------------------------------------------------------------------------
# Failure Banner Detector: 'It got away...' & 'Cast into the water!'
# ---------------------------------------------------------------------------


def _mask_to_ocr_image(mask: np.ndarray, *, scale: float = 2.0, pad: int = 24) -> Image.Image:
    """Convert a boolean foreground text mask to a crisp black-on-white image for OCR."""
    bin_img = np.where(mask, 0, 255).astype(np.uint8)
    if scale != 1.0:
        bin_img = cv2.resize(bin_img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    if pad > 0:
        bin_img = cv2.copyMakeBorder(bin_img, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=255)
    return Image.fromarray(bin_img)


class FishingBannerDetector:
    """Detects bottom-center fishing failure banners ('It got away...' / 'Cast into the water!').

    Both banners appear in the bottom-center HUD slot:
      - Widened normalized ROI: x in [0.26, 0.72], y in [0.790, 0.935] (handles 4:3, 16:10, 16:9, 21:9)
      - Signature fill: bright coral-red (~RGB 245, 89, 89) surrounded by dark black outline.
    """

    ERROR_BOX = (0.26, 0.790, 0.72, 0.935)
    MIN_ERROR_RATIO = 0.005

    # Normalized event keys
    KIND_CAST_WATER = "cast_into_water"
    KIND_GOT_AWAY = "got_away"

    @classmethod
    def _extract_error_mask(cls, img: Image.Image) -> tuple[np.ndarray, float]:
        w, h = img.size
        if w < 100 or h < 100:
            return np.zeros((1, 1), dtype=bool), 0.0
        rgb_img = img.convert("RGB") if img.mode != "RGB" else img
        arr = np.asarray(rgb_img, dtype=np.uint8)
        x1, y1 = max(0, int(w * cls.ERROR_BOX[0])), max(0, int(h * cls.ERROR_BOX[1]))
        x2, y2 = min(w, int(w * cls.ERROR_BOX[2])), min(h, int(h * cls.ERROR_BOX[3]))
        crop = arr[y1:y2, x1:x2].astype(np.int16)
        if crop.size == 0:
            return np.zeros((1, 1), dtype=bool), 0.0

        coral = (
            (crop[:, :, 0] >= 175)
            & (crop[:, :, 1] >= 40)
            & (crop[:, :, 1] <= 160)
            & (crop[:, :, 2] >= 35)
            & (crop[:, :, 2] <= 155)
            & ((crop[:, :, 0] - crop[:, :, 1]) >= 60)
            & ((crop[:, :, 0] - crop[:, :, 2]) >= 65)
        )
        dark = (crop[:, :, 0] <= 85) & (crop[:, :, 1] <= 85) & (crop[:, :, 2] <= 85)
        kernel = np.ones((9, 9), np.uint8)
        dark_near = cv2.dilate(dark.astype(np.uint8), kernel) > 0
        outlined = coral & dark_near
        ratio = float(np.count_nonzero(outlined)) / max(1, outlined.size)
        if ratio < cls.MIN_ERROR_RATIO:
            return outlined, ratio
        # Crop cleanly around the outlined text using the un-clipped coral mask for crisp OCR
        ys, xs = np.where(outlined)
        py1, py2 = max(0, int(ys.min()) - 6), min(coral.shape[0], int(ys.max()) + 7)
        px1, px2 = max(0, int(xs.min()) - 6), min(coral.shape[1], int(xs.max()) + 7)
        return coral[py1:py2, px1:px2], ratio

    @classmethod
    def has_error_banner(cls, img: Image.Image) -> tuple[bool, float]:
        """Fast (<1ms) visual pre-check for a coral-red bottom failure banner."""
        _, ratio = cls._extract_error_mask(img)
        return ratio >= cls.MIN_ERROR_RATIO, ratio

    @classmethod
    def classify_error_text(cls, raw_text: str) -> str | None:
        """Classify OCR text into KIND_CAST_WATER, KIND_GOT_AWAY, or None."""
        clean = re.sub(r"[^a-z\s]", " ", (raw_text or "").lower())
        clean = re.sub(r"\s+", " ", clean).strip()
        if not clean:
            return None

        # 'Cast into the water!' (allow minor OCR noise like 'cast into water', 'into the water')
        if (
            ("cast" in clean and "water" in clean)
            or "into the water" in clean
            or "cast into" in clean
            or ("water" in clean and ("cast" in clean or "into" in clean))
        ):
            return cls.KIND_CAST_WATER

        # 'It got away...' (allow minor OCR noise like 'got away', 'it got')
        if (
            "got away" in clean
            or ("got" in clean and "away" in clean)
            or "it got" in clean
            or clean == "away"
        ):
            return cls.KIND_GOT_AWAY

        return None

    @classmethod
    def detect_error_banner(
        cls,
        img: Image.Image,
        ocr_fn: OcrFn | None = None,
    ) -> tuple[str | None, str]:
        """Return (kind, raw_text) if a failure banner is present, else (None, '')."""
        mask, ratio = cls._extract_error_mask(img)
        if ratio < cls.MIN_ERROR_RATIO:
            return None, ""

        raw_text = ""
        if ocr_fn is not None:
            ocr_img = _mask_to_ocr_image(mask, scale=2.0, pad=24)
            try:
                raw_text = (ocr_fn(ocr_img) or "").strip()
            except Exception:
                raw_text = ""

        kind = cls.classify_error_text(raw_text)
        if kind is not None:
            return kind, raw_text

        # If OCR is unavailable or returned nothing on an unmistakable horizontal coral text banner,
        # treat as got_away (recast without incrementing 3x water-stop counter).
        bh, bw = mask.shape[:2]
        is_banner_shape = bw >= max(30, bh * 2.2)
        if not raw_text and ratio >= 0.025 and is_banner_shape:
            return cls.KIND_GOT_AWAY, ""
        return None, raw_text


# ---------------------------------------------------------------------------
# Caught Item Reward Detector: e.g. '8x Void Pearl'
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CaughtItem:
    raw_text: str
    item_name: str
    quantity: int = 1

    @property
    def display_text(self) -> str:
        return f"{self.quantity}x {self.item_name}"


class FishingItemDetector:
    """Detects center-screen caught reward text after 'Click Fast!' (e.g. '8x Void Pearl').

    Normalized ROI: x in [0.22, 0.78], y in [0.350, 0.435]
    Signature: Bright outlined bold text centered directly beneath the reward icon.
    """

    REWARD_BOX = (0.22, 0.350, 0.78, 0.435)
    MIN_REWARD_RATIO = 0.010

    _IGNORED_PHRASES = (
        "hold to cast",
        "click fast",
        "tap fast",
        "it got away",
        "cast into the water",
        "slow mode",
        "shop",
        "index",
        "people",
        "money",
        "speed",
    )

    _PREFIX_QTY_RE = re.compile(r"^\s*(?:(\d+)\s*[xX×]|[xX×]\s*(\d+))\s+(.+?)\s*$")
    _SUFFIX_QTY_RE = re.compile(r"^\s*(.+?)\s+(?:[xX×]\s*(\d+)|(\d+)\s*[xX×])\s*$")

    @classmethod
    def _extract_reward_mask(cls, img: Image.Image) -> tuple[np.ndarray, float]:
        w, h = img.size
        if w < 100 or h < 100:
            return np.zeros((1, 1), dtype=bool), 0.0
        rgb_img = img.convert("RGB") if img.mode != "RGB" else img
        arr = np.asarray(rgb_img, dtype=np.uint8)
        x1, y1 = max(0, int(w * cls.REWARD_BOX[0])), max(0, int(h * cls.REWARD_BOX[1]))
        x2, y2 = min(w, int(w * cls.REWARD_BOX[2])), min(h, int(h * cls.REWARD_BOX[3]))
        crop = arr[y1:y2, x1:x2]
        if crop.size == 0:
            return np.zeros((1, 1), dtype=bool), 0.0

        # Bright white text fill surrounded by crisp dark Roblox UIStroke
        bright = (crop[:, :, 0] >= 220) & (crop[:, :, 1] >= 220) & (crop[:, :, 2] >= 220)
        dark = crop.max(axis=2) <= 55
        kernel = np.ones((11, 11), np.uint8)
        dark_near = cv2.dilate(dark.astype(np.uint8), kernel) > 0
        outlined = bright & dark_near
        ratio = float(np.count_nonzero(outlined)) / max(1, outlined.size)
        if ratio < cls.MIN_REWARD_RATIO:
            return outlined, ratio
        # Crop cleanly around the outlined text using the un-clipped bright mask so thick
        # glyph interiors (e.g. 'i', 'o') stay 100% intact for WinRT OCR.
        ys, xs = np.where(outlined)
        py1, py2 = max(0, int(ys.min()) - 6), min(bright.shape[0], int(ys.max()) + 7)
        px1, px2 = max(0, int(xs.min()) - 6), min(bright.shape[1], int(xs.max()) + 7)
        return bright[py1:py2, px1:px2], ratio

    @classmethod
    def has_reward_banner(cls, img: Image.Image) -> tuple[bool, float]:
        """Fast (<1ms) visual pre-check for a center-screen outlined reward label."""
        _, ratio = cls._extract_reward_mask(img)
        return ratio >= cls.MIN_REWARD_RATIO, ratio

    @classmethod
    def _normalize_item_name(cls, name: str) -> str:
        # Keep letters, digits, spaces, apostrophes, hyphens
        cleaned = re.sub(r"[^A-Za-z0-9'\-\s]", " ", name)
        cleaned = re.sub(r"\s+", " ", cleaned).strip(" -'")
        if not cleaned:
            return ""
        # Title-case words nicely so 'void pearl' and 'Void Pearl' merge cleanly
        words = []
        for w in cleaned.split():
            if w.isupper() and len(w) <= 3:
                words.append(w)
            else:
                words.append(w[0].upper() + w[1:].lower() if len(w) > 1 else w.upper())
        return " ".join(words)

    @classmethod
    def parse_item_text(cls, raw_text: str) -> CaughtItem | None:
        """Parse OCR text like '8x Void Pearl' or 'Void Pearl x3' into a CaughtItem."""
        text = re.sub(r"\s+", " ", (raw_text or "").strip())
        if not text:
            return None

        low = text.lower()
        for bad in cls._IGNORED_PHRASES:
            if bad in low:
                return None

        qty = 1
        item_raw = text

        m_pre = cls._PREFIX_QTY_RE.match(text)
        if m_pre:
            qty = int(m_pre.group(1) or m_pre.group(2) or "1")
            item_raw = m_pre.group(3)
        else:
            m_suf = cls._SUFFIX_QTY_RE.match(text)
            if m_suf:
                item_raw = m_suf.group(1)
                qty = int(m_suf.group(2) or m_suf.group(3) or "1")

        item_name = cls._normalize_item_name(item_raw)
        # Require at least 3 letters so stray symbols / noise don't register as items
        alpha_count = sum(1 for ch in item_name if ch.isalpha())
        if alpha_count < 3 or len(item_name) > 48:
            return None

        qty = max(1, min(99999, qty))
        return CaughtItem(raw_text=text, item_name=item_name, quantity=qty)

    @classmethod
    def detect_caught_item(
        cls,
        img: Image.Image,
        ocr_fn: OcrFn | None = None,
    ) -> CaughtItem | None:
        """Detect and parse center-screen caught reward text, or return None."""
        if ocr_fn is None:
            return None
        mask, ratio = cls._extract_reward_mask(img)
        if ratio < cls.MIN_REWARD_RATIO:
            return None
        ocr_img = _mask_to_ocr_image(mask, scale=2.0, pad=24)
        try:
            raw_text = (ocr_fn(ocr_img) or "").strip()
        except Exception:
            return None
        return cls.parse_item_text(raw_text)
