from __future__ import annotations

import concurrent.futures
from dataclasses import dataclass

import numpy as np

from vid2slides.adapters.base import VideoSourceAdapter
from vid2slides.models import SlideCandidate, VideoSourceMeta


@dataclass
class DetectionConfig:
    scan_fps: float = 1.0
    scan_size: tuple[int, int] = (320, 180)
    subtitle_mask_bottom: float = 0.18
    header_mask_top: float = 0.12
    edge_thresh: int = 22
    removed_edge_cut: float = 0.32
    mad_cut: float = 14.0
    additive_merge_thresh: float = 0.72
    tail_refine: bool = True
    tail_refine_fps: float = 4.0
    tail_refine_workers: int = 4


def compute_edges(img: np.ndarray, thresh: int = 22) -> np.ndarray:
    f = img.astype(np.int16)
    mag = np.zeros_like(f)
    mag[:, 1:] += np.abs(f[:, 1:] - f[:, :-1])
    mag[1:, :] += np.abs(f[1:, :] - f[:-1, :])
    return mag > thresh


def dilate(mask: np.ndarray, radius: int = 1) -> np.ndarray:
    h, w = mask.shape
    padded = np.pad(mask, radius, mode="constant", constant_values=False)
    out = np.zeros_like(mask)
    span = 2 * radius + 1
    for dy in range(span):
        for dx in range(span):
            out |= padded[dy : dy + h, dx : dx + w]
    return out


def detect_slides_from_frames(
    frames: np.ndarray,
    timestamps: np.ndarray,
    cfg: DetectionConfig,
) -> list[SlideCandidate]:
    n, h, _ = frames.shape
    if n == 0:
        return []

    y1_full = int(h * (1.0 - cfg.subtitle_mask_bottom))
    y0_body = int(h * cfg.header_mask_top)
    rois = frames[:, :y1_full, :]
    body_rois = frames[:, y0_body:y1_full, :]

    edges = [compute_edges(rois[i], cfg.edge_thresh) for i in range(n)]
    dil1 = [dilate(e, radius=1) for e in edges]
    edge_counts = np.array([int(e.sum()) for e in edges], dtype=np.float64)

    mads = np.zeros(n, dtype=np.float64)
    removed_ratios = np.zeros(n, dtype=np.float64)
    added_ratios = np.zeros(n, dtype=np.float64)

    for i in range(1, n):
        mads[i] = float(np.mean(np.abs(rois[i].astype(np.int16) - rois[i - 1].astype(np.int16))))
        prev_cnt = edge_counts[i - 1]
        curr_cnt = edge_counts[i]
        if prev_cnt > 80:
            removed_ratios[i] = float((edges[i - 1] & ~dil1[i]).sum()) / prev_cnt
        if curr_cnt > 80:
            added_ratios[i] = float((edges[i] & ~dil1[i - 1]).sum()) / curr_cnt

    boundaries = [0]
    for i in range(1, n):
        is_cut = (
            removed_ratios[i] > cfg.removed_edge_cut
            or mads[i] > cfg.mad_cut
            or (edge_counts[i - 1] < 120 and edge_counts[i] > 400 and added_ratios[i] > 0.6)
        )
        if is_cut and (i - boundaries[-1] >= 1):
            boundaries.append(i)
    boundaries.append(n)

    raw_slides: list[SlideCandidate] = []
    for s_idx in range(len(boundaries) - 1):
        a, b = boundaries[s_idx], boundaries[s_idx + 1]
        if b <= a:
            continue
        seg_edges = edge_counts[a:b]
        if float(seg_edges.max()) < 150:
            continue
        if (b - a) == 1 and 0 < s_idx < len(boundaries) - 2:
            if mads[a] > 6.0 and (a + 1 < n and mads[a + 1] > 6.0):
                continue

        best_i = a
        best_score = -1e9
        max_e = float(seg_edges.max()) + 1e-6
        for i in range(a, b):
            prev_m = mads[i] if i > a else 0.0
            next_m = mads[i + 1] if (i + 1) < b else 0.0
            motion = min(prev_m, next_m) if (b - a) > 1 else 0.0
            completeness = edge_counts[i] / max_e
            progress_bonus = 0.08 * ((i - a) / max(1, (b - a - 1)))
            score = completeness + progress_bonus - 0.15 * min(motion, 10.0)
            if score > best_score:
                best_score = score
                best_i = i

        raw_slides.append(
            SlideCandidate(
                rep_idx=best_i,
                rep_time=float(timestamps[best_i]),
                start_time=float(timestamps[a]),
                end_time=float(timestamps[b - 1]),
                frame_count=int(b - a),
                edge_count=int(edge_counts[best_i]),
                appearances=[
                    {
                        "start": round(float(timestamps[a]), 3),
                        "end": round(float(timestamps[b - 1]), 3),
                        "rep": round(float(timestamps[best_i]), 3),
                    }
                ],
            )
        )

    # Pass 1: Adjacent & cross-chapter deduplication (preserving chronological first-appearance)
    deduped: list[SlideCandidate] = []
    for cand in raw_slides:
        ci = cand.rep_idx
        merged = False
        for existing in deduped:
            ei = existing.rep_idx
            mad = float(np.mean(np.abs(rois[ci].astype(np.int16) - rois[ei].astype(np.int16))))
            c_in_e = float((edges[ci] & dil1[ei]).sum()) / (edge_counts[ci] + 1e-6)
            e_in_c = float((edges[ei] & dil1[ci]).sum()) / (edge_counts[ei] + 1e-6)
            overlap = min(c_in_e, e_in_c)
            is_prev = existing is deduped[-1]
            is_additive = is_prev and (e_in_c > 0.85 and mad < 10.0)
            is_same = (
                ((mad < 4.5 and overlap > 0.78) or (overlap > 0.88 and mad < 7.0))
                if is_prev
                else (mad < 3.0 and overlap > 0.82)
            )
            if is_same or is_additive:
                existing.appearances.extend(cand.appearances)
                if is_prev:
                    existing.end_time = max(existing.end_time, cand.end_time)
                    if cand.edge_count >= existing.edge_count:
                        existing.rep_idx = ci
                        existing.rep_time = cand.rep_time
                        existing.edge_count = cand.edge_count
                merged = True
                break
        if not merged:
            deduped.append(cand)

    # Pass 2: Stricter consecutive additive-animation merge on content body ROI
    # (keeps only the most complete final state of progressive animations)
    if len(deduped) <= 1:
        return deduped

    body_edges = [compute_edges(body_rois[s.rep_idx], max(18, cfg.edge_thresh - 2)) for s in deduped]
    body_dil2 = [dilate(e, radius=2) for e in body_edges]
    body_ecnts = [int(e.sum()) for e in body_edges]

    merged_final: list[SlideCandidate] = [deduped[0]]
    kept_indices = [0]
    for idx in range(1, len(deduped)):
        prev_k = kept_indices[-1]
        prev_cnt = body_ecnts[prev_k]
        curr_cnt = body_ecnts[idx]
        prev_in_curr = (
            float((body_edges[prev_k] & body_dil2[idx]).sum()) / prev_cnt if prev_cnt > 50 else 0.0
        )
        if prev_in_curr >= cfg.additive_merge_thresh and curr_cnt >= prev_cnt * 0.92:
            # Current slide contains previous slide + additional content -> keep current as final state
            prev_slide = merged_final[-1]
            curr_slide = deduped[idx]
            curr_slide.start_time = min(prev_slide.start_time, curr_slide.start_time)
            curr_slide.appearances = prev_slide.appearances + curr_slide.appearances
            merged_final[-1] = curr_slide
            kept_indices[-1] = idx
        else:
            merged_final.append(deduped[idx])
            kept_indices.append(idx)

    return merged_final


def refine_slide_tails(
    adapter: VideoSourceAdapter,
    meta: VideoSourceMeta,
    slides: list[SlideCandidate],
    lowres_frames: np.ndarray,
    cfg: DetectionConfig,
) -> int:
    """For slides whose representative frame is at the segment tail, sample at 4fps (0.25s)
    just before the next transition to catch any last-moment animation elements."""
    if not cfg.tail_refine or not slides:
        return 0

    y1 = int(cfg.scan_size[1] * (1.0 - cfg.subtitle_mask_bottom))
    step = 1.0 / cfg.scan_fps
    tasks: list[tuple[int, float, float, np.ndarray]] = []

    for i, sl in enumerate(slides):
        # Only refine if the representative frame is at the tail AND content was still growing
        # (or the segment is very short), avoiding unnecessary HTTP seeks on static slides.
        if (sl.end_time - sl.rep_time) > step * 1.1:
            continue
        if sl.frame_count > 2 and sl.rep_idx > 0:
            prev_roi = lowres_frames[sl.rep_idx - 1, :y1, :]
            curr_roi = lowres_frames[sl.rep_idx, :y1, :]
            tail_mad = float(np.mean(np.abs(curr_roi.astype(np.int16) - prev_roi.astype(np.int16))))
            prev_e_cnt = int(compute_edges(prev_roi, cfg.edge_thresh).sum())
            curr_e_cnt = int(compute_edges(curr_roi, cfg.edge_thresh).sum())
            growth = (curr_e_cnt - prev_e_cnt) / max(1, prev_e_cnt)
            if tail_mad < 1.2 and growth < 0.03:
                continue
        next_start = slides[i + 1].start_time if (i + 1) < len(slides) else meta.duration
        window_start = sl.rep_time
        window_end = min(next_start, sl.rep_time + step * 1.2)
        if window_end - window_start < 0.35:
            continue
        ref_roi = lowres_frames[sl.rep_idx, :y1, :]
        tasks.append((i, window_start, window_end, ref_roi))

    if not tasks:
        return 0

    def _refine_one(item: tuple[int, float, float, np.ndarray]) -> tuple[int, float | None]:
        idx, t0, t1, ref_roi = item
        try:
            sub_frames, sub_ts = adapter.stream_lowres_frames(
                meta,
                fps=cfg.tail_refine_fps,
                size=cfg.scan_size,
                time_range=(t0, t1),
            )
        except Exception:
            return idx, None
        if len(sub_frames) == 0:
            return idx, None

        ref_e = compute_edges(ref_roi, cfg.edge_thresh)
        ref_cnt = int(ref_e.sum())
        best_ts = None
        best_cnt = ref_cnt

        for j in range(len(sub_frames)):
            roi = sub_frames[j, :y1, :]
            e = compute_edges(roi, cfg.edge_thresh)
            d = dilate(e, radius=1)
            # Still the same slide if most of ref_e is preserved
            preserved = float((ref_e & d).sum()) / (ref_cnt + 1e-6)
            if preserved < 0.72:
                break
            cnt = int(e.sum())
            if cnt > best_cnt * 1.03:
                best_cnt = cnt
                best_ts = float(sub_ts[j])
        return idx, best_ts

    refined_cnt = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=cfg.tail_refine_workers) as pool:
        for idx, new_ts in pool.map(_refine_one, tasks):
            if new_ts is not None and new_ts > slides[idx].rep_time:
                slides[idx].rep_time = new_ts
                slides[idx].tail_refined = True
                refined_cnt += 1
    return refined_cnt
