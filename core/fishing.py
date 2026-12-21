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
    """Detects the 'Click Fast!' / 'Tap Fast!' fishing minigame bar on both PC and landscape layouts.

    Regions (normalized 0..1):
      1. Lime-Green Progress Bar Fill: x in [0.200, 0.560], y in [0.790, 0.930]
      2. Red 'STOP' Octagon Badge:     x in [0.690, 0.800], y in [0.800, 0.940]
      3. White 'Tap/Click Fast!' Text: x in [0.360, 0.590], y in [0.745, 0.870]
    """

    BAR_BOX = (0.200, 0.790, 0.560, 0.930)
    FULL_BAR_BOX = (0.200, 0.785, 0.800, 0.940)
    STOP_BOX = (0.690, 0.800, 0.800, 0.940)
    TEXT_BOX = (0.360, 0.745, 0.590, 0.870)

    @staticmethod
    def _crop_rgb_array(rgb_arr: np.ndarray, box: tuple[float, float, float, float]) -> np.ndarray:
        h, w = rgb_arr.shape[:2]
        x1, y1 = max(0, int(w * box[0])), max(0, int(h * box[1]))
        x2, y2 = min(w, int(w * box[2])), min(h, int(h * box[3]))
        sub = rgb_arr[y1:y2, x1:x2]
        if sub.shape[0] > 4 and sub.shape[1] > 4:
            sub = sub[::2, ::2]
        return sub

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

        # 1. Lime-Green Progress Bar region
        bar = cls._crop_rgb_array(arr, cls.BAR_BOX)
        bar_total = max(1, bar.shape[0] * bar.shape[1])
        br, bg, bb = bar[:, :, 0].astype(np.int16), bar[:, :, 1].astype(np.int16), bar[:, :, 2].astype(np.int16)
        green_count = int(np.count_nonzero((bg >= 175) & (br >= 50) & (br <= 195) & (bb <= 95) & ((bg - bb) >= 95)))
        green_ratio = green_count / bar_total

        # 2. Red 'STOP' badge region
        stop = cls._crop_rgb_array(arr, cls.STOP_BOX)
        stop_total = max(1, stop.shape[0] * stop.shape[1])
        sr, sg, sb = stop[:, :, 0].astype(np.int16), stop[:, :, 1].astype(np.int16), stop[:, :, 2].astype(np.int16)
        red_count = int(np.count_nonzero((sr >= 170) & (sg <= 90) & (sb <= 90) & ((sr - sg) >= 90)))
        red_ratio = red_count / stop_total

        # 3. White 'Tap Fast!' / 'Click Fast!' text region
        text = cls._crop_rgb_array(arr, cls.TEXT_BOX)
        text_total = max(1, text.shape[0] * text.shape[1])
        white_count = int(np.count_nonzero((text[:, :, 0] >= 220) & (text[:, :, 1] >= 220) & (text[:, :, 2] >= 220)))
        white_ratio = white_count / text_total

        detected = (
            (green_ratio >= 0.018 and red_ratio >= 0.025)
            or (green_ratio >= 0.018 and white_ratio >= 0.030)
            or (red_ratio >= 0.025 and white_ratio >= 0.030)
        )

        metrics = (
            f"ClickFast={'YES' if detected else 'NO'} "
            f"(GreenBar:{green_ratio * 100:.1f}%, RedSTOP:{red_ratio * 100:.1f}%, Text:{white_ratio * 100:.1f}%)"
        )

        if not annotate:
            return detected, metrics, img

        annotated = rgb_img.copy()
        draw = ImageDraw.Draw(annotated)
        fx1, fy1, fx2, fy2 = (
            int(w * cls.FULL_BAR_BOX[0]),
            int(h * cls.FULL_BAR_BOX[1]),
            int(w * cls.FULL_BAR_BOX[2]),
            int(h * cls.FULL_BAR_BOX[3]),
        )
        sx1, sy1, sx2, sy2 = (
            int(w * cls.STOP_BOX[0]),
            int(h * cls.STOP_BOX[1]),
            int(w * cls.STOP_BOX[2]),
            int(h * cls.STOP_BOX[3]),
        )
        tx1, ty1, tx2, ty2 = (
            int(w * cls.TEXT_BOX[0]),
            int(h * cls.TEXT_BOX[1]),
            int(w * cls.TEXT_BOX[2]),
            int(h * cls.TEXT_BOX[3]),
        )
        main_color = "#00FF66" if detected else "#88C0D0"
        draw.rectangle([fx1, fy1, fx2, fy2], outline=main_color, width=4)
        draw.rectangle([sx1, sy1, sx2, sy2], outline="#FF4444", width=3)
        draw.rectangle([tx1, ty1, tx2, ty2], outline="#FFEB3B", width=2)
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
                self._terminate_locked()
                self._available = False
                return False

            if not ready_line:
                self._terminate_locked()
                self._available = False
                return False

            info = json.loads(ready_line.strip())
            if not info.get("ready"):
                self._terminate_locked()
                self._available = False
                return False

            self._available = True
            return True
        except Exception:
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
                    self._terminate_locked()
                    return ""

                if not raw:
                    self._terminate_locked()
                    return ""

                data = json.loads(raw.strip())
                if data.get("ok"):
                    return str(data.get("text") or "").strip()
                return ""
            except Exception:
                self._terminate_locked()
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

    Both banners appear in the exact same bottom-center HUD slot:
      - Normalized ROI: x in [0.34, 0.66], y in [0.835, 0.892]
      - Signature fill: bright coral-red (~RGB 245, 89, 89) surrounded by dark black outline.
    """

    ERROR_BOX = (0.34, 0.835, 0.66, 0.892)
    MIN_ERROR_RATIO = 0.015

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
            (crop[:, :, 0] >= 185)
            & (crop[:, :, 1] >= 45)
            & (crop[:, :, 1] <= 150)
            & (crop[:, :, 2] >= 35)
            & (crop[:, :, 2] <= 140)
            & ((crop[:, :, 0] - crop[:, :, 1]) >= 75)
            & ((crop[:, :, 0] - crop[:, :, 2]) >= 80)
        )
        dark = (crop[:, :, 0] <= 75) & (crop[:, :, 1] <= 75) & (crop[:, :, 2] <= 75)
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

        # If OCR is unavailable or returned nothing on an unmistakable coral banner,
        # treat as got_away (recast without incrementing 3x water-stop counter).
        if not raw_text and ratio >= 0.040:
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
