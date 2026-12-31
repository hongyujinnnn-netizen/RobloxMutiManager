"""Background worker task and one-shot 'Click Fast!' detection test for Fishing."""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

import mss
from PIL import Image

from rbx_manager.farm.base import TaskContext
from rbx_manager.platform.capture import bgr_to_pil, capture_region_bgr, resolve_scan_rect
from rbx_manager.platform.input_controller import interruptible_sleep
from rbx_manager.platform.window_manager import is_roblox_focused
from .config import FishingConfig
from .detector import (
    CaughtItem,
    ClickFastDetector,
    FishingBannerDetector,
    FishingItemDetector,
    OcrFn,
    WinOcrWorker,
)
from .stats import CatchRecord, FishingStats, MAX_FISHING_HISTORY


def run_click_fast_test(
    scan_target: Any,
    post_event: Callable[[str, Any], None] | None,
) -> None:
    """Capture one screenshot asynchronously and test for 'Click Fast!' bar."""

    def _emit(found: bool, metrics: str) -> None:
        if post_event is not None:
            post_event("test_result", (found, metrics))

    def _worker() -> None:
        try:
            scan_rect, target_desc = resolve_scan_rect(scan_target)
            if scan_rect is None:
                _emit(False, str(target_desc))
                return
            bgr = capture_region_bgr(scan_rect)
            if bgr is None:
                _emit(False, "Screen capture failed")
                return
            img = bgr_to_pil(bgr)
            found, metrics, _ = ClickFastDetector.detect(img, annotate=False)
            _emit(bool(found), str(metrics))
        except Exception as exc:
            _emit(False, f"Detection error: {exc}")

    threading.Thread(target=_worker, name="FarmTestClickFast", daemon=True).start()


def resolve_fishing_point(cfg: FishingConfig, settings: Any) -> tuple[int, int]:
    """Map Fishing tap coordinates onto the active Roblox window or screen.

    Prefers normalized relative coordinates (`cast_rx`, `cast_ry`) so cast positions scale
    automatically across different PCs, monitors, and resized Roblox windows. For legacy
    pixel-only profiles, falls back to window center if the stored pixel lies on or beyond
    the edge of a smaller window.
    """
    scan_rect, _ = resolve_scan_rect(settings.scan_target)
    if scan_rect is None:
        return int(cfg.cast_x), int(cfg.cast_y)

    max_x = max(0, scan_rect.width - 1)
    max_y = max(0, scan_rect.height - 1)
    if cfg.cast_rx is not None and cfg.cast_ry is not None:
        rx = max(0.0, min(1.0, float(cfg.cast_rx)))
        ry = max(0.0, min(1.0, float(cfg.cast_ry)))
        return scan_rect.x + int(round(rx * max_x)), scan_rect.y + int(round(ry * max_y))

    raw_x, raw_y = int(cfg.cast_x), int(cfg.cast_y)
    if (scan_rect.width > 20 and raw_x >= scan_rect.width - 4) or (
        scan_rect.height > 20 and raw_y >= scan_rect.height - 4
    ):
        return scan_rect.x + scan_rect.width // 2, scan_rect.y + scan_rect.height // 2

    px = scan_rect.x + min(max(0, raw_x), max_x)
    py = scan_rect.y + min(max(0, raw_y), max_y)
    return px, py


class FishingTask:
    """Runs Hold Cast -> Detect 'Click Fast!' / Failure Banner -> Rapid Burst -> Detect Item."""

    FISHING_MAX_WATER_MISSES: int = 3
    FISHING_POST_REEL_SCAN_SEC: float = 2.2
    FISHING_BANNER_CLEAR_MAX_SEC: float = 1.8

    def __init__(self, ctx: TaskContext) -> None:
        self._ctx = ctx
        self._water_misses: int = 0
        self._last_anti_afk: float = time.monotonic()

        raw_cfg = ctx.get_config() if ctx.get_config is not None else None
        if isinstance(raw_cfg, FishingConfig):
            self._cfg = FishingConfig.from_dict(raw_cfg.to_dict())
        elif isinstance(raw_cfg, dict):
            self._cfg = FishingConfig.from_dict(raw_cfg)
        else:
            self._cfg = FishingConfig()

        self._stats = FishingStats.from_dict(ctx.stats if isinstance(ctx.stats, dict) else {})

    def on_config_changed(self, cfg: Any) -> None:
        if isinstance(cfg, FishingConfig):
            new_cfg = FishingConfig.from_dict(cfg.to_dict())
        elif isinstance(cfg, dict):
            new_cfg = FishingConfig.from_dict(cfg)
        else:
            return
        with self._ctx.lock:
            self._cfg = new_cfg

    def reset_stats(self) -> None:
        with self._ctx.lock:
            self._stats = FishingStats()
            self._water_misses = 0

    def _capture_frame(self, sct: mss.mss, settings: Any) -> Image.Image | None:
        if self._ctx.capture_pil_frame is not None:
            return self._ctx.capture_pil_frame(sct, settings)
        scan_rect, _ = resolve_scan_rect(settings.scan_target)
        if scan_rect is None:
            return None
        bgr = capture_region_bgr(scan_rect, sct=sct)
        if bgr is None:
            return None
        return bgr_to_pil(bgr)

    def _emit_fishing_status(self, running: bool, label: str) -> None:
        self._ctx.emit_status(
            running,
            label,
            0.0,
            feature_stats=self._stats.to_dict(),
            feature_live={"water_misses": self._water_misses} if running else {},
        )

    def _wait_for_error_banner_clear(
        self,
        sct: mss.mss,
        settings: Any,
        stop_event: threading.Event,
        max_wait: float | None = None,
    ) -> None:
        """Wait briefly for a bottom coral failure banner to fade so the next loop won't double-count it."""
        limit = self.FISHING_BANNER_CLEAR_MAX_SEC if max_wait is None else float(max_wait)
        if limit <= 0:
            return
        deadline = time.monotonic() + limit
        while time.monotonic() < deadline and not stop_event.is_set():
            img = self._capture_frame(sct, settings)
            if img is not None:
                still_vis, _ = FishingBannerDetector.has_error_banner(img)
                if not still_vis:
                    return
            if not interruptible_sleep(0.08, stop_event):
                return

    def run(self, stop_event: threading.Event) -> None:
        """Runs the Hold Cast -> Wait for 'Click Fast!' / Failure Banner -> Rapid Burst -> Detect Item loop."""
        last_wait_log = 0.0
        self._water_misses = 0
        self._stats.last_stop_reason = ""
        self._last_anti_afk = time.monotonic()

        with self._ctx.lock:
            init_cfg = self._cfg

        mb_txt = "Multi-Burst ON" if init_cfg.keep_clicking_while_visible else "Single Burst"
        self._ctx.log(
            f"STARTED [FISHING]: Hold {init_cfg.hold_seconds:.1f}s | Wait {init_cfg.wait_timeout_seconds:.1f}s | "
            f"{init_cfg.click_count}x @ {init_cfg.click_interval_ms}ms | Pos ({init_cfg.cast_x}, {init_cfg.cast_y}) | "
            f"{mb_txt}. Press {self._ctx.estop_key_label} for Emergency Stop."
        )
        self._emit_fishing_status(True, "Starting Fishing...")

        ocr_worker: WinOcrWorker | None = None
        ocr_unavail_logged = False
        if self._ctx.ocr_fn is not None:
            ocr_fn: OcrFn = self._ctx.ocr_fn
        else:
            ocr_worker = WinOcrWorker()
            threading.Thread(
                target=ocr_worker.warmup, name="FishingOcrWarmup", daemon=True
            ).start()
            ocr_fn = ocr_worker.recognize

        mss_cls = getattr(mss, "MSS", mss.mss)
        try:
            with mss_cls() as sct:
                while not stop_event.is_set():
                    with self._ctx.lock:
                        cfg = self._cfg
                    screen_rule = self._ctx.get_screen_rule() if self._ctx.get_screen_rule is not None else None
                    settings = self._ctx.get_settings()

                    if self._ctx.input_paused.is_set():
                        interruptible_sleep(0.05, stop_event)
                        continue

                    if settings.only_when_roblox_focused and not is_roblox_focused():
                        now_m = time.monotonic()
                        if now_m - last_wait_log > 6.0:
                            self._ctx.log("[FISHING] Paused: waiting for Roblox Player window to be focused...")
                            last_wait_log = now_m
                        self._emit_fishing_status(True, "Waiting for Roblox focus")
                        interruptible_sleep(0.25, stop_event)
                        continue

                    if self._ctx.maybe_run_screen_match is not None:
                        self._ctx.maybe_run_screen_match(sct, screen_rule, settings)
                    if stop_event.is_set():
                        break

                    self._stats.casts += 1
                    loop_num = self._stats.casts
                    tx, ty = resolve_fishing_point(cfg, settings)
                    hold_ms = int(round(cfg.hold_seconds * 1000))

                    # ==================== STEP 1: HOLD TO CAST ====================
                    self._emit_fishing_status(True, f"HOLDING CAST ({cfg.hold_seconds:.1f}s)")
                    self._ctx.log(
                        f"[FISHING][Loop #{loop_num}] Step 1: Holding cast at ({tx}, {ty}) for {cfg.hold_seconds:.1f}s..."
                    )

                    hold_done = threading.Event()
                    hold_ok = [False]

                    def _do_hold(px: int = tx, py: int = ty, dms: int = hold_ms) -> None:
                        try:
                            hold_ok[0] = self._ctx.controller.hold_mouse(
                                px, py, dms, button="left", stop_event=stop_event
                            )
                        finally:
                            hold_done.set()

                    hold_th = threading.Thread(target=_do_hold, name="FishingHold", daemon=True)
                    hold_th.start()
                    hold_t0 = time.monotonic()
                    while not hold_done.is_set():
                        if stop_event.is_set():
                            break
                        rem = max(0.0, cfg.hold_seconds - (time.monotonic() - hold_t0))
                        self._emit_fishing_status(True, f"HOLDING CAST ({rem:.1f}s left)")
                        interruptible_sleep(0.18, stop_event)

                    hold_th.join(timeout=1.0)
                    if stop_event.is_set() or not hold_ok[0]:
                        break

                    # ==================== STEP 2: DETECT 'CLICK FAST!' OR FAILURE BANNER ====================
                    self._emit_fishing_status(True, "WAITING FOR 'CLICK FAST!'")
                    self._ctx.log(
                        f"[FISHING][Loop #{loop_num}] Step 2: Scanning for 'Click Fast!' bar (max {cfg.wait_timeout_seconds:.1f}s)..."
                    )

                    wait_start = time.monotonic()
                    last_emit = wait_start - 1.0
                    last_err_ocr = 0.0
                    detected_click_fast = False
                    early_banner_kind: str | None = None
                    early_banner_text = ""
                    none_frames = 0
                    black_frames = 0
                    capture_warned = False

                    # Non-blocking single-slot background OCR for real WinOcrWorker so Step 2
                    # never stalls scanning for 'Click Fast!' on slower or AV-scanned PCs.
                    banner_ocr_busy = threading.Event()
                    banner_ocr_lock = threading.Lock()
                    banner_ocr_result: dict[str, Any] = {"kind": None, "text": ""}

                    def _dispatch_async_banner_ocr(frame_copy: Image.Image) -> None:
                        try:
                            k, txt = FishingBannerDetector.detect_error_banner(
                                frame_copy, ocr_fn=ocr_fn
                            )
                            if k is not None:
                                with banner_ocr_lock:
                                    if banner_ocr_result["kind"] is None:
                                        banner_ocr_result["kind"] = k
                                        banner_ocr_result["text"] = txt
                        except Exception:
                            pass
                        finally:
                            banner_ocr_busy.clear()

                    while (time.monotonic() - wait_start) < cfg.wait_timeout_seconds:
                        if stop_event.is_set():
                            break
                        if settings.only_when_roblox_focused and not is_roblox_focused():
                            self._emit_fishing_status(True, "Waiting for Roblox focus")
                            interruptible_sleep(0.2, stop_event)
                            continue

                        if ocr_worker is not None and not ocr_unavail_logged and ocr_worker.is_unavailable:
                            ocr_unavail_logged = True
                            err_detail = f" ({ocr_worker.last_error})" if ocr_worker.last_error else ""
                            self._ctx.log(
                                f"[FISHING] Windows OCR unavailable on this PC{err_detail} — "
                                "'Click Fast!' detection continues normally, but caught item names may show as Unknown."
                            )

                        now = time.monotonic()
                        if (now - last_emit) >= 0.25:
                            el = now - wait_start
                            self._emit_fishing_status(
                                True,
                                f"WAITING FOR 'CLICK FAST!' ({el:.1f}s / {cfg.wait_timeout_seconds:.0f}s)",
                            )
                            last_emit = now

                        img = self._capture_frame(sct, settings)
                        if img is not None:
                            none_frames = 0
                            is_cf, metrics, _ = ClickFastDetector.detect(img, annotate=False)
                            if is_cf:
                                detected_click_fast = True
                                self._water_misses = 0
                                self._ctx.log(f"[FISHING][Loop #{loop_num}] 'Click Fast!' DETECTED! {metrics}")
                                break

                            if "Black capture" in metrics:
                                black_frames += 1
                                if black_frames >= 20 and not capture_warned:
                                    capture_warned = True
                                    self._ctx.log(
                                        f"[FISHING][Loop #{loop_num}] Warning: screen capture is all black ({metrics}) — "
                                        "try Borderless/Windowed Roblox mode or check GPU/overlay settings."
                                    )
                            else:
                                black_frames = 0

                            # Check if an async background banner OCR already completed
                            with banner_ocr_lock:
                                if banner_ocr_result["kind"] is not None:
                                    early_banner_kind = banner_ocr_result["kind"]
                                    early_banner_text = banner_ocr_result["text"]
                                    break

                            has_err, _ = FishingBannerDetector.has_error_banner(img)
                            if has_err and (now - last_err_ocr) >= 0.20:
                                last_err_ocr = now
                                if ocr_worker is None:
                                    # Injected/test synchronous OCR
                                    kind, raw_txt = FishingBannerDetector.detect_error_banner(
                                        img, ocr_fn=ocr_fn
                                    )
                                    if kind is not None:
                                        early_banner_kind = kind
                                        early_banner_text = raw_txt
                                        break
                                elif ocr_worker.is_ready:
                                    if not banner_ocr_busy.is_set():
                                        banner_ocr_busy.set()
                                        threading.Thread(
                                            target=_dispatch_async_banner_ocr,
                                            args=(img.copy(),),
                                            name="FishingBannerOcr",
                                            daemon=True,
                                        ).start()
                                elif ocr_worker.is_unavailable:
                                    kind, raw_txt = FishingBannerDetector.detect_error_banner(
                                        img, ocr_fn=None
                                    )
                                    if kind is not None:
                                        early_banner_kind = kind
                                        early_banner_text = raw_txt
                                        break
                        else:
                            none_frames += 1
                            if none_frames >= 12 and not capture_warned:
                                capture_warned = True
                                self._ctx.log(
                                    f"[FISHING][Loop #{loop_num}] Warning: screen capture failed repeatedly — "
                                    "check that Roblox window is visible and not minimized."
                                )
                            if not interruptible_sleep(0.15, stop_event):
                                break
                            continue

                        if not interruptible_sleep(0.025, stop_event):
                            break

                    if stop_event.is_set():
                        break

                    # Handle early 'Cast into the water!' / 'It got away...' (restart loop, NOT a catch)
                    if not detected_click_fast and early_banner_kind is not None:
                        if early_banner_kind == FishingBannerDetector.KIND_CAST_WATER:
                            self._water_misses += 1
                            label_txt = early_banner_text or "Cast into the water!"
                            self._ctx.log(
                                f"[FISHING][Loop #{loop_num}] '{label_txt}' "
                                f"({self._water_misses}/{self.FISHING_MAX_WATER_MISSES}) — not a catch."
                            )
                            if self._water_misses >= self.FISHING_MAX_WATER_MISSES:
                                self._stats.last_stop_reason = (
                                    f"Cast into the water! ({self.FISHING_MAX_WATER_MISSES}x in a row)"
                                )
                                self._ctx.log(
                                    f"[FISHING] Auto-stopped: 'Cast into the water!' detected "
                                    f"{self.FISHING_MAX_WATER_MISSES} times in a row. Face the water and restart."
                                )
                                stop_event.set()
                                break
                            self._emit_fishing_status(
                                True,
                                f"CAST INTO WATER ({self._water_misses}/{self.FISHING_MAX_WATER_MISSES}) — Recasting",
                            )
                            self._wait_for_error_banner_clear(sct, settings, stop_event)
                            continue

                        # 'It got away...' — cast landed in water, so reset water-miss streak & restart
                        self._water_misses = 0
                        label_txt = early_banner_text or "It got away..."
                        self._ctx.log(
                            f"[FISHING][Loop #{loop_num}] '{label_txt}' — not a catch. Restarting loop..."
                        )
                        self._emit_fishing_status(True, "IT GOT AWAY — Recasting")
                        self._wait_for_error_banner_clear(sct, settings, stop_event)
                        continue

                    # ==================== STEP 3: RAPID CLICK BURST ====================
                    if detected_click_fast:
                        self._water_misses = 0
                        burst_num = 0
                        click_succeeded = False
                        while not stop_event.is_set():
                            burst_num += 1
                            self._emit_fishing_status(
                                True,
                                f"CLICKING FAST! ({cfg.click_count}x Burst #{burst_num})",
                            )
                            self._ctx.log(
                                f"[FISHING][Loop #{loop_num}] Step 3: Sending {cfg.click_count}x burst #{burst_num} @ {cfg.click_interval_ms}ms..."
                            )
                            tx, ty = resolve_fishing_point(cfg, settings)
                            ok_click = self._ctx.controller.fast_click(
                                tx,
                                ty,
                                count=cfg.click_count,
                                interval_ms=cfg.click_interval_ms,
                                stop_event=stop_event,
                            )
                            if not ok_click:
                                break
                            click_succeeded = True

                            if not cfg.keep_clicking_while_visible or burst_num >= 4:
                                break

                            img_chk = self._capture_frame(sct, settings)
                            if img_chk is not None:
                                still_cf, _, _ = ClickFastDetector.detect(img_chk, annotate=False)
                                if not still_cf:
                                    break
                            else:
                                break

                        # ==================== STEP 3B: DETECT CATCH RESULT & ITEM ====================
                        if click_succeeded and not stop_event.is_set():
                            self._emit_fishing_status(True, "DETECTING CATCH...")
                            post_start = time.monotonic()
                            last_post_ocr = 0.0
                            caught_item: CaughtItem | None = None
                            reel_failed_kind: str | None = None
                            reel_failed_text = ""

                            while (time.monotonic() - post_start) < self.FISHING_POST_REEL_SCAN_SEC:
                                if stop_event.is_set():
                                    break
                                img_post = self._capture_frame(sct, settings)
                                if img_post is not None:
                                    now_p = time.monotonic()
                                    if (now_p - last_post_ocr) >= 0.12:
                                        post_ocr: OcrFn | None = (
                                            ocr_fn
                                            if (ocr_worker is None or ocr_worker.is_ready)
                                            else None
                                        )
                                        has_err, _ = FishingBannerDetector.has_error_banner(img_post)
                                        if has_err:
                                            last_post_ocr = now_p
                                            kind, raw_txt = FishingBannerDetector.detect_error_banner(
                                                img_post, ocr_fn=post_ocr
                                            )
                                            if kind is not None:
                                                reel_failed_kind = kind
                                                reel_failed_text = raw_txt
                                                break

                                        if post_ocr is not None:
                                            has_rew, _ = FishingItemDetector.has_reward_banner(img_post)
                                            if has_rew:
                                                last_post_ocr = now_p
                                                item = FishingItemDetector.detect_caught_item(
                                                    img_post, ocr_fn=post_ocr
                                                )
                                                if item is not None:
                                                    caught_item = item
                                                    break

                                if not interruptible_sleep(0.06, stop_event):
                                    break

                            if stop_event.is_set():
                                break

                            if reel_failed_kind is not None:
                                if reel_failed_kind == FishingBannerDetector.KIND_CAST_WATER:
                                    self._water_misses += 1
                                    self._ctx.log(
                                        f"[FISHING][Loop #{loop_num}] '{reel_failed_text or 'Cast into the water!'}' "
                                        f"({self._water_misses}/{self.FISHING_MAX_WATER_MISSES}) — not a catch."
                                    )
                                    if self._water_misses >= self.FISHING_MAX_WATER_MISSES:
                                        self._stats.last_stop_reason = (
                                            f"Cast into the water! ({self.FISHING_MAX_WATER_MISSES}x in a row)"
                                        )
                                        stop_event.set()
                                        break
                                else:
                                    self._water_misses = 0
                                    self._ctx.log(
                                        f"[FISHING][Loop #{loop_num}] '{reel_failed_text or 'It got away...'}' "
                                        "after reel — not counted as a catch. Restarting..."
                                    )
                                self._emit_fishing_status(True, "IT GOT AWAY — Recasting")
                                self._wait_for_error_banner_clear(sct, settings, stop_event)
                                continue

                            self._stats.catches += 1
                            ts_full = time.strftime("%Y-%m-%d %H:%M:%S")
                            ts_str = ts_full[-8:]
                            if caught_item is not None:
                                prev_qty = self._stats.items_total.get(caught_item.item_name, 0)
                                self._stats.items_total[caught_item.item_name] = prev_qty + caught_item.quantity
                                self._stats.history.append(
                                    CatchRecord(
                                        ts=ts_full,
                                        time=ts_str,
                                        item=caught_item.item_name,
                                        qty=caught_item.quantity,
                                    )
                                )
                                if len(self._stats.history) > MAX_FISHING_HISTORY:
                                    del self._stats.history[:-MAX_FISHING_HISTORY]
                                self._stats.last_item = caught_item.display_text
                                self._emit_fishing_status(True, f"CAUGHT {caught_item.display_text}")
                                self._ctx.log(
                                    f"[FISHING][Loop #{loop_num}] Caught {caught_item.display_text}! "
                                    f"(Total {caught_item.item_name}: {self._stats.items_total[caught_item.item_name]}, "
                                    f"Catches: {self._stats.catches})"
                                )
                            else:
                                self._stats.history.append(
                                    CatchRecord(ts=ts_full, time=ts_str, item="Unknown catch", qty=0)
                                )
                                if len(self._stats.history) > MAX_FISHING_HISTORY:
                                    del self._stats.history[:-MAX_FISHING_HISTORY]
                                self._emit_fishing_status(True, "CAUGHT ITEM")
                                self._ctx.log(
                                    f"[FISHING][Loop #{loop_num}] Completed reel burst! Catches: {self._stats.catches}"
                                )
                    else:
                        self._ctx.log(
                            f"[FISHING][Loop #{loop_num}] No 'Click Fast!' within {cfg.wait_timeout_seconds:.1f}s. Recasting..."
                        )

                    if stop_event.is_set():
                        break

                    # ==================== STEP 4: LOOP COOLDOWN ====================
                    if cfg.cooldown_seconds > 0:
                        self._emit_fishing_status(True, f"COOLDOWN ({cfg.cooldown_seconds:.1f}s)")
                        if not interruptible_sleep(cfg.cooldown_seconds, stop_event):
                            break

                    if (
                        not stop_event.is_set()
                        and settings.anti_afk_enabled
                        and (time.monotonic() - self._last_anti_afk) >= settings.anti_afk_interval_sec
                    ):
                        self._last_anti_afk = time.monotonic()
                        if not settings.only_when_roblox_focused or is_roblox_focused():
                            self._ctx.controller.press_key(settings.anti_afk_key, stop_event=stop_event)
                            self._ctx.log(f"[FISHING] Anti-AFK heartbeat: pressed [{settings.anti_afk_key.upper()}]")
        except Exception as exc:
            self._ctx.log(f"[FISHING] Error: {exc}")
        finally:
            if ocr_worker is not None:
                ocr_worker.close()
            self._ctx.controller.release_all()
            stop_label = (
                f"Stopped: {self._stats.last_stop_reason}"
                if self._stats.last_stop_reason
                else "Stopped"
            )
            self._emit_fishing_status(False, stop_label)
