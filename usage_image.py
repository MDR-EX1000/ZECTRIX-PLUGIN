"""Render GPT and DeepSeek usage as a 400x300 1-bit dashboard."""

from __future__ import annotations

import argparse
import io
import math
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol, Sequence

from PIL import Image, ImageDraw, ImageFont

from api_usage import (
    AgyUsageError,
    DeepSeekUsageError,
    GptUsageError,
    usage_agy,
    usage_deepseek,
    usage_gpt,
    usage_gpt_metrics,
)


# The layout is authored directly on the panel's native 400x300 grid.
IMAGE_WIDTH = 400
IMAGE_HEIGHT = 300
_LAYOUT_SCALE = 1
_LOGICAL_WIDTH = IMAGE_WIDTH // _LAYOUT_SCALE
_LOGICAL_HEIGHT = IMAGE_HEIGHT // _LAYOUT_SCALE
_BANNER_HEIGHT = 32
_SLOGAN_SIZE = 13
_SLOGAN_MINIMUM_SIZE = 11
_GPT_PROGRESS_TOP = 78
_SECTION_DIVIDER_Y = 158
_DEEPSEEK_TOP = 178
_DEEPSEEK_METRIC_TOP = 202
_DEEPSEEK_DETAIL_OFFSET = 61
_DEEPSEEK_SEPARATOR_TOP = 222
_DEEPSEEK_SEPARATOR_BOTTOM = 257
_DEEPSEEK_VALUE_SIZE = 20
_DEEPSEEK_VALUE_MINIMUM_SIZE = 14
# Geometry is drawn directly on the native 400x300 grid with no resampling,
# so every line lands on exact pixels; only text AA is quantized at the end.
_RENDER_SCALE = 1
_V2_MARGIN = 14
_V2_CONTENT_RIGHT = _LOGICAL_WIDTH - _V2_MARGIN
_V2_GAUGE_CENTER_Y = 94
_V2_GAUGE_RADIUS = 48
_V2_GAUGE_ARC_WIDTH = 9
_V3_HEADER_MIDDLE = 16
_V3_HEADER_RULE_Y = 34
_V3_GPT_LABEL_TOP = 42
_V3_GPT_NUMBER_BASELINE = 160
_V3_GPT_BAR_LEFT = 14
_V3_GPT_BAR_RIGHT = 222
_V3_GPT_BAR_TOP = 174
_V3_GPT_BAR_BOTTOM = 184
_V3_GPT_CAPTION_TOP = 192
_V3_GPT_LOGO_SIZE = 20
_V3_DIVIDER_X = 237
_V3_DIVIDER_TOP = 45
_V3_DIVIDER_BOTTOM = 200
_V3_RIGHT_COLUMN_X = 250
_V3_METRICS_BAND_TOP = 205
_V3_KEYS_PER_VIEW = 4
_V3_KEY_VIEW_SECONDS = 15 * 60
_V3_DEEPSEEK_TITLE_TOP = 212
_V3_DEEPSEEK_LABEL_TOP = 236
_V3_DEEPSEEK_VALUE_TOP = 250
_V3_DEEPSEEK_DETAIL_TOP = 281
_V3_DEEPSEEK_SEPARATOR_TOP = 238
_V3_DEEPSEEK_SEPARATOR_BOTTOM = 280
_V3_CREDIT_MIDDLE = 162
_V3_CREDIT_TEXT_SIZE = 12
_V3_CREDIT_LOGO_SIZE = 24
_V3_CREDIT_TEXT_LOGO_GAP = 6
_V3_CREDIT_LOGO_GAP = 5
_V3_CREDIT_FILL = 0
_V3_CREDIT_X_BIAS = 8
_V3_CREDIT_LOGO_X_BIAS = 6
_V3_CREDIT_Y_BIAS = 6
_CHIP_RADIUS = 3
_ONE_DECIMAL = Decimal("0.1")
_WHOLE_NUMBER = Decimal("1")
_DISPLAY_TIMEZONE = timezone(timedelta(hours=8))
CPA_MGMT_KEY_FILE = "~/.config/zectrix/cpa_mgmt_key"
_FONT_ASSET_DIR = Path(__file__).resolve().parent / "assets" / "fonts"
_LOGO_ASSET_DIR = Path(__file__).resolve().parent / "assets" / "logos"
_V3_GPT_LOGO_FILE = _LOGO_ASSET_DIR / "gpt.png"
_V3_DEEPSEEK_LOGO_FILE = _LOGO_ASSET_DIR / "deepseek.png"
_AGY_GEMINI_LOGO_FILE = _LOGO_ASSET_DIR / "gemini.png"
_AGY_CLAUDE_LOGO_FILE = _LOGO_ASSET_DIR / "claude.png"
_MONTH_NAMES = (
    "JAN",
    "FEB",
    "MAR",
    "APR",
    "MAY",
    "JUN",
    "JUL",
    "AUG",
    "SEP",
    "OCT",
    "NOV",
    "DEC",
)
ENGLISH_SLOGANS = (
    "IT WORKS ON MY MACHINE",
    "LGTM. SHIP IT.",
    "PROMPT GOES BRRR",
    "NO TESTS, ONLY VIBES",
    "ONE MORE PROMPT",
    "404: SLEEP NOT FOUND",
    "MAY THE CODE BE WITH YOU",
)
CHINESE_SLOGANS = (
    "上下文已加载",
    "人类负责想，AI 负责敲",
    "先跑起来再说",
    "再重构最后一次",
    "这次一定不改需求",
    "缓存命中，心情稳定",
    "最后再改亿点点",
)
DAILY_SLOGANS = tuple(
    slogan
    for pair in zip(ENGLISH_SLOGANS, CHINESE_SLOGANS)
    for slogan in pair
)

_FONT_REGULAR = (
    "/usr/share/fonts/truetype/lato/Lato-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)
_FONT_SEMIBOLD = (
    "/usr/share/fonts/truetype/lato/Lato-Semibold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)
_FONT_BOLD = (
    "/usr/share/fonts/truetype/lato/Lato-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)
_FONT_BLACK = (
    "/usr/share/fonts/truetype/lato/Lato-Black.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)
_FONT_MONO = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationMono-Bold.ttf",
)
_FONT_MONO_REGULAR = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
)
_FONT_SLOGAN = (
    str(_FONT_ASSET_DIR / "NotoSansSC-Slogan-Medium.otf"),
    str(_FONT_ASSET_DIR / "msyh.ttc"),
    str(_FONT_ASSET_DIR / "msyhbd.ttc"),
)
_FONT_CREDIT = (
    "/usr/share/fonts/truetype/lato/Lato-Semibold.ttf",
    "/usr/share/fonts/truetype/lato/Lato-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
)


class UsageImageError(RuntimeError):
    """Raised when usage data cannot be rendered."""


@dataclass(frozen=True)
class RenderContext:
    """Immutable input passed to a registered visual design."""

    gpt: Mapping[str, Any] | None
    deepseek: Mapping[str, Any] | None
    updated_at: datetime
    slogan: str
    width: int = IMAGE_WIDTH
    height: int = IMAGE_HEIGHT
    agy: Mapping[str, Any] | None = None
    gpt_metrics: Mapping[str, Any] | None = None


class UsageDesign(Protocol):
    """Protocol implemented by one dashboard visual design."""

    name: str
    description: str
    auto_rotate: bool

    def render(self, context: RenderContext) -> bytes:
        """Render one complete PNG from a context."""


@dataclass(frozen=True)
class _FunctionDesign:
    name: str
    description: str
    renderer: Callable[[RenderContext], bytes]
    auto_rotate: bool = True

    def render(self, context: RenderContext) -> bytes:
        return self.renderer(context)


_DESIGNS: dict[str, UsageDesign] = {}


def register_design(
    name: str,
    renderer: Callable[[RenderContext], bytes],
    *,
    description: str = "",
    auto_rotate: bool = True,
) -> None:
    """Register a named visual design.

    Registration is intentionally small and explicit: adding a new design
    does not require changing the data collection or push layers.
    """

    normalized = name.strip().lower()
    if not normalized:
        raise ValueError("design name must not be empty")
    if not callable(renderer):
        raise TypeError("design renderer must be callable")
    if normalized == "rotate":
        raise ValueError("'rotate' is reserved for automatic selection")
    if normalized in _DESIGNS:
        raise ValueError(f"design already registered: {normalized}")
    _DESIGNS[normalized] = _FunctionDesign(
        name=normalized,
        description=description.strip(),
        renderer=renderer,
        auto_rotate=auto_rotate,
    )


def list_designs() -> tuple[UsageDesign, ...]:
    """Return registered designs in deterministic rotation order."""

    return tuple(_DESIGNS.values())


def _design_day_number(moment: datetime) -> int:
    if moment.tzinfo is None:
        raise ValueError("moment must be timezone-aware")
    return moment.astimezone(_DISPLAY_TIMEZONE).date().toordinal()


def design_index_for_day(moment: datetime, design_count: int) -> int:
    """Return the design index for a UTC+8 calendar day.

    Designs advance one slot per local calendar day. This keeps automatic
    rotation predictable: with two designs, consecutive days alternate
    between them, independent of how often the image is generated.
    """

    if design_count <= 0:
        raise ValueError("design_count must be greater than zero")
    day_number = _design_day_number(moment)
    return (day_number + 1) % design_count


def resolve_design_name(
    design: str,
    moment: datetime,
    *,
    designs: Sequence[UsageDesign] | None = None,
) -> str:
    """Resolve an explicit design name or the automatic daily rotation."""

    normalized = design.strip().lower()
    using_custom_designs = designs is not None
    available = tuple(designs) if using_custom_designs else list_designs()
    if not available:
        raise UsageImageError("No usage image designs are registered")
    normalized_names: list[str] = []
    for item in available:
        item_name = item.name.strip().lower()
        if not item_name:
            raise ValueError("registered design name must not be empty")
        if item_name in normalized_names:
            raise ValueError(f"duplicate design name: {item_name}")
        normalized_names.append(item_name)
    by_name = dict(zip(normalized_names, available))
    if normalized == "rotate":
        rotating = (
            available
            if using_custom_designs
            else tuple(item for item in available if item.auto_rotate)
        )
        if not rotating:
            raise UsageImageError(
                "No usage image designs participate in automatic rotation"
            )
        rotating_names = [item.name.strip().lower() for item in rotating]
        return rotating_names[
            design_index_for_day(moment, len(rotating_names))
        ]
    if normalized not in by_name:
        available_names = ", ".join(by_name) or "none"
        raise ValueError(
            f"unknown design {design!r}; available designs: {available_names}"
        )
    return normalized


@dataclass
class UsageCollection:
    """Usage values collected from the provider-specific helpers."""

    gpt: dict[str, Any] | None = None
    deepseek: dict[str, Any] | None = None
    agy: dict[str, Any] | None = None
    errors: dict[str, str] = field(default_factory=dict)
    gpt_metrics: dict[str, Any] | None = None

    @property
    def has_data(self) -> bool:
        return (
            self.gpt is not None
            or self.gpt_metrics is not None
            or self.deepseek is not None
            or self.agy is not None
        )


def _read_optional_secret_file(path: str | Path) -> str | None:
    secret_path = Path(path).expanduser()
    try:
        value = secret_path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise UsageImageError(
            f"Cannot read credential file {secret_path}: {exc}"
        ) from exc
    return value or None


def collect_usage(
    provider: str = "both",
    *,
    timeout: float = 10.0,
    gpt_api_key: str | None = None,
    cpa_mgmt_key_file: str | Path = CPA_MGMT_KEY_FILE,
    include_gpt_metrics: bool = False,
    deepseek_dashboard_token: str | None = None,
    agy_bin: str | None = None,
) -> UsageCollection:
    """Collect current usage while allowing one provider to fail."""

    if provider not in {"both", "gpt", "deepseek", "agy"}:
        raise ValueError(
            "provider must be one of: both, gpt, deepseek, agy"
        )
    if timeout <= 0:
        raise ValueError("timeout must be greater than zero")

    result = UsageCollection()

    if provider in {"both", "gpt"}:
        key = (gpt_api_key or os.getenv("CPA_MGMT_KEY", "")).strip()
        if not key:
            key = _read_optional_secret_file(cpa_mgmt_key_file)
        try:
            result.gpt = usage_gpt(api_key=key, timeout=timeout)
        except (GptUsageError, ValueError) as exc:
            result.errors["gpt"] = str(exc)

        if include_gpt_metrics and (key or result.gpt is not None):
            try:
                result.gpt_metrics = usage_gpt_metrics(api_key=key, timeout=timeout)
            except (GptUsageError, ValueError) as exc:
                result.errors["gpt_metrics"] = str(exc)

    if provider in {"both", "deepseek"}:
        try:
            result.deepseek = usage_deepseek(
                dashboard_token=deepseek_dashboard_token,
                timeout=timeout,
            )
        except (DeepSeekUsageError, ValueError) as exc:
            result.errors["deepseek"] = str(exc)

    if provider == "agy":
        try:
            result.agy = usage_agy(agy_bin=agy_bin, timeout=max(timeout, 15.0))
        except (AgyUsageError, ValueError) as exc:
            result.errors["agy"] = str(exc)

    return result


def _font(
    size: int,
    *,
    weight: str = "regular",
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    configured_slogan_font = os.getenv("SLOGAN_FONT_FILE", "").strip()
    candidates = {
        "regular": _FONT_REGULAR,
        "semibold": _FONT_SEMIBOLD,
        "bold": _FONT_BOLD,
        "black": _FONT_BLACK,
        "mono": _FONT_MONO,
        "mono-regular": _FONT_MONO_REGULAR,
        "credit": _FONT_CREDIT,
        "slogan": (
            *((configured_slogan_font,) if configured_slogan_font else ()),
            *_FONT_SLOGAN,
        ),
    }[weight]

    for path in candidates:
        try:
            return ImageFont.truetype(path, max(1, size))
        except OSError:
            continue
    return ImageFont.load_default()


def _number(value: Any) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _one_decimal(value: Any, suffix: str = "") -> str:
    number = _number(value)
    if number is None:
        return "N/A"
    rounded = number.quantize(_ONE_DECIMAL, rounding=ROUND_HALF_UP)
    return f"{format(rounded, '.1f')}{suffix}"


def _whole_number(value: Any, suffix: str = "") -> str:
    number = _number(value)
    if number is None:
        return "N/A"
    rounded = number.quantize(_WHOLE_NUMBER, rounding=ROUND_HALF_UP)
    return f"{format(rounded, '.0f')}{suffix}"


def _decimal_with_space(value: Any, suffix: str = "") -> str:
    """Format a one-decimal number with a hair space after the decimal point.

    On a 400x300 1-bit panel a baseline dot tends to fuse with the adjacent
    digits; a hair space keeps '44.3' readable without changing the number.
    """

    text = _one_decimal(value, suffix)
    if text == "N/A":
        return text
    return text.replace(".", ".\u200a")


def daily_slogan(moment: datetime) -> str:
    """Return alternating English and Chinese slogans by UTC+8 day."""

    if moment.tzinfo is None:
        raise ValueError("moment must be timezone-aware")
    display_day = moment.astimezone(_DISPLAY_TIMEZONE).date()
    ordinal = display_day.toordinal()
    pool = ENGLISH_SLOGANS if ordinal % 2 == 0 else CHINESE_SLOGANS
    return pool[(ordinal // 2) % len(pool)]


def _slogan_weight(text: str) -> str:
    """Latin slogans use Lato Bold; CJK slogans use the CJK slogan font."""

    return "bold" if text.isascii() else "slogan"


def _nested(
    payload: Mapping[str, Any] | None,
    section: str,
    field_name: str,
) -> Any:
    if not isinstance(payload, Mapping):
        return None
    value = payload.get(section)
    if not isinstance(value, Mapping):
        return None
    return value.get(field_name)


def _remaining_quota_percent(
    payload: Mapping[str, Any] | None,
    section: str,
) -> Decimal | None:
    """Resolve remaining quota percentage, converting legacy used_percent if needed."""

    remaining = _number(_nested(payload, section, "remaining_percent"))
    if remaining is not None:
        return remaining
    used = _number(_nested(payload, section, "used_percent"))
    if used is not None:
        return max(Decimal("0"), min(Decimal("100"), Decimal("100") - used))
    return None


def _s(value: float | int) -> int:
    return round(float(value) * _RENDER_SCALE * _LAYOUT_SCALE)


class _Canvas:
    """Draw shapes at native panel resolution and replay text, then quantize."""

    def __init__(self, width: int = IMAGE_WIDTH, height: int = IMAGE_HEIGHT):
        self.image = Image.new(
            "L",
            (width * _RENDER_SCALE, height * _RENDER_SCALE),
            color=255,
        )
        self.draw = ImageDraw.Draw(self.image)
        self._text_ops: list[
            tuple[tuple[int, int], str, int, str, int, str | None]
        ] = []

    def text(
        self,
        position: tuple[float, float],
        text: str,
        *,
        size: int,
        weight: str = "regular",
        fill: int = 0,
        anchor: str | None = None,
    ) -> None:
        self._text_ops.append(
            (
                (
                    round(position[0] * _LAYOUT_SCALE),
                    round(position[1] * _LAYOUT_SCALE),
                ),
                text,
                max(1, round(size * _LAYOUT_SCALE)),
                weight,
                fill,
                anchor,
            )
        )

    def text_width(self, text: str, size: int, weight: str) -> float:
        return self.draw.textlength(text, font=_font(size, weight=weight))

    def cap_centered_text(
        self,
        position: tuple[float, float],
        text: str,
        *,
        size: int,
        weight: str = "regular",
        fill: int = 0,
        anchor: str = "lm",
    ) -> None:
        """Center text on the visible glyph cap-height rather than font metrics."""

        scaled_size = max(1, round(size * _LAYOUT_SCALE))
        font = _font(scaled_size, weight=weight)
        box = self.draw.textbbox((0, 0), text, font=font, anchor="ls")
        cap_center_scaled = (box[1] + box[3]) / 2
        baseline_y = position[1] * _LAYOUT_SCALE - cap_center_scaled
        self._text_ops.append(
            (
                (round(position[0] * _LAYOUT_SCALE), round(baseline_y)),
                text,
                scaled_size,
                weight,
                fill,
                f"{anchor[0]}s",
            )
        )

    def line(self, *args: Any, **kwargs: Any) -> None:
        self.draw.line(*args, **kwargs)

    def fill_rect(
        self,
        left: int,
        top: int,
        right: int,
        bottom: int,
        *,
        fill: int,
    ) -> None:
        """Fill the half-open box [left, right) x [top, bottom) exactly."""

        self.draw.rectangle((left, top, right - 1, bottom - 1), fill=fill)

    def outline_rect(
        self,
        left: int,
        top: int,
        right: int,
        bottom: int,
        *,
        outline: int,
        width: int,
    ) -> None:
        """Stroke the half-open box [left, right) x [top, bottom) exactly."""

        self.draw.rectangle(
            (left, top, right - 1, bottom - 1),
            outline=outline,
            width=width,
        )

    def finalize(self) -> Image.Image:
        if self.image.size == (IMAGE_WIDTH, IMAGE_HEIGHT):
            flattened = self.image
        else:
            flattened = self.image.resize(
                (IMAGE_WIDTH, IMAGE_HEIGHT),
                Image.Resampling.LANCZOS,
            )
        text_draw = ImageDraw.Draw(flattened)
        for position, text, size, weight, fill, anchor in self._text_ops:
            text_draw.text(
                position,
                text,
                font=_font(size, weight=weight),
                fill=fill,
                anchor=anchor,
            )
        # Hard-threshold to 1-bit so the saved PNG matches the panel exactly;
        # dithering would scatter the anti-aliased edges into noise.
        return flattened.convert("1", dither=Image.Dither.NONE)


def _draw_text(
    draw: _Canvas,
    position: tuple[float, float],
    text: str,
    *,
    size: int,
    weight: str = "regular",
    fill: int = 0,
    anchor: str | None = None,
) -> None:
    draw.text(
        position,
        text,
        size=size,
        weight=weight,
        fill=fill,
        anchor=anchor,
    )


def _fit_text(
    draw: _Canvas,
    position: tuple[float, float],
    text: str,
    *,
    max_width: int,
    size: int,
    minimum_size: int,
    weight: str,
    fill: int = 0,
    anchor: str | None = None,
) -> None:
    for candidate_size in range(size, minimum_size - 1, -1):
        if draw.text_width(text, candidate_size, weight) <= max_width:
            draw.text(
                position,
                text,
                size=candidate_size,
                weight=weight,
                fill=fill,
                anchor=anchor,
            )
            return

    _draw_text(
        draw,
        position,
        text,
        size=minimum_size,
        weight=weight,
        fill=fill,
        anchor=anchor,
    )


def _fit_cap_centered_text(
    draw: _Canvas,
    position: tuple[float, float],
    text: str,
    *,
    max_width: int,
    size: int,
    minimum_size: int,
    weight: str,
    fill: int = 0,
    anchor: str = "lm",
) -> None:
    """Shrink text to fit, then draw it cap-height centered vertically.

    Banner slogans are short lines in tight vertical boxes; aligning on the
    visible glyph center instead of the font metrics middle keeps Latin and
    CJK slogans at the same optical center.
    """

    for candidate_size in range(size, minimum_size - 1, -1):
        if draw.text_width(text, candidate_size, weight) <= max_width:
            draw.cap_centered_text(
                position,
                text,
                size=candidate_size,
                weight=weight,
                fill=fill,
                anchor=anchor,
            )
            return

    draw.cap_centered_text(
        position,
        text,
        size=minimum_size,
        weight=weight,
        fill=fill,
        anchor=anchor,
    )


def _draw_chip_background(
    draw: _Canvas,
    *,
    left: float,
    top: float,
    right: float,
    bottom: float,
    fill: int,
) -> None:
    """Draw a small-radius chip without turning it into a pill."""

    draw.draw.rounded_rectangle(
        (_s(left), _s(top), _s(right) - 1, _s(bottom) - 1),
        radius=max(1, _s(_CHIP_RADIUS)),
        fill=fill,
    )


def _draw_chip(
    draw: _Canvas,
    *,
    text: str,
    left: float,
    middle: float,
    size: int = 9,
    pad_x: int = 5,
    pad_y: int = 2,
) -> None:
    """Draw a compact white-on-black metadata chip."""

    text_width = draw.text_width(text, size, "bold")
    top = middle - size / 2 - pad_y
    bottom = middle + size / 2 + pad_y
    right = left + text_width + 2 * pad_x
    _draw_chip_background(
        draw,
        left=left,
        top=top,
        right=right,
        bottom=bottom,
        fill=0,
    )
    draw.text(
        (left + pad_x, middle),
        text,
        size=size,
        weight="bold",
        fill=255,
        anchor="lm",
    )


def _format_reset_in(reset_in: Any, *, max_units: int = 2) -> str:
    """Normalize a duration string to compact uppercase form.

    Keeps the original dense format ('6D19H') so reset lines stay compact
    while still being rendered at the larger 11px size for readability.
    """

    text = (
        str(reset_in).strip().upper()
        if isinstance(reset_in, str) and reset_in.strip()
        else ""
    )
    if not text:
        return "N/A"
    parts = re.findall(r"(\d+)([DHM][A-Z]*)", text)
    if not parts:
        return text
    return "".join(
        f"{value}{unit}"
        for value, unit in parts[:max_units]
    )


def _draw_progress(
    draw: ImageDraw.ImageDraw,
    *,
    left: int,
    right: int,
    top: int,
    label: str,
    percent: Any,
    reset_in: Any,
) -> None:
    percent_text = _whole_number(percent, "%")

    _draw_text(
        draw,
        (left, top),
        label,
        size=10,
        weight="bold",
    )
    _draw_text(
        draw,
        (left, top + 14),
        percent_text,
        size=22,
        weight="black",
    )

    _fit_text(
        draw,
        (right, top + 22),
        f"RESET {_format_reset_in(reset_in)}",
        max_width=82,
        size=11,
        minimum_size=10,
        weight="bold",
        anchor="ra",
    )

    bar_top = top + 51
    bar_bottom = bar_top + 8
    _draw_bar_box(
        draw,
        left=left,
        top=bar_top,
        right=right,
        bottom=bar_bottom,
        percent=percent,
        fg=0,
    )


def _draw_gpt(
    draw: ImageDraw.ImageDraw,
    usage: Mapping[str, Any] | None,
) -> None:
    _draw_text(
        draw,
        (14, 54),
        "GPT",
        size=14,
        weight="black",
    )

    if not isinstance(usage, Mapping):
        _draw_text(
            draw,
            (200, 105),
            "UNAVAILABLE",
            size=13,
            weight="black",
            anchor="mm",
        )
        return

    plan = usage.get("user_level")
    plan_text = (
        str(plan).strip().upper()
        if isinstance(plan, str) and plan.strip()
        else "PLUS"
    )
    title_width = draw.text_width("GPT", 14, "black")
    _draw_chip(
        draw,
        text=plan_text,
        left=14 + title_width + 7,
        middle=60,
    )

    _draw_text(
        draw,
        (386, 57),
        "RATE LIMIT",
        size=9,
        weight="bold",
        anchor="ra",
    )

    _draw_progress(
        draw,
        left=14,
        right=190,
        top=_GPT_PROGRESS_TOP,
        label="5 HOUR",
        percent=_remaining_quota_percent(usage, "5h"),
        reset_in=_nested(usage, "5h", "reset_in"),
    )
    _draw_progress(
        draw,
        left=210,
        right=386,
        top=_GPT_PROGRESS_TOP,
        label="WEEK",
        percent=_remaining_quota_percent(usage, "week"),
        reset_in=_nested(usage, "week", "reset_in"),
    )


def _draw_deepseek_metric(
    draw: ImageDraw.ImageDraw,
    *,
    left: int,
    right: int,
    top: int,
    label: str,
    value: str,
    detail: str,
) -> None:
    _draw_text(
        draw,
        (left, top),
        label,
        size=9,
        weight="bold",
    )
    _fit_text(
        draw,
        (left, top + 20),
        value,
        max_width=right - left,
        size=_DEEPSEEK_VALUE_SIZE,
        minimum_size=_DEEPSEEK_VALUE_MINIMUM_SIZE,
        weight="black",
    )
    _draw_text(
        draw,
        (left, top + _DEEPSEEK_DETAIL_OFFSET),
        detail,
        size=11,
        weight="bold",
    )


def _draw_deepseek(
    draw: ImageDraw.ImageDraw,
    usage: Mapping[str, Any] | None,
) -> None:
    title_width = draw.text_width("DEEPSEEK", 14, "black")
    _draw_text(
        draw,
        (14, _DEEPSEEK_TOP),
        "DEEPSEEK",
        size=14,
        weight="black",
    )
    _draw_chip(
        draw,
        text="API",
        left=14 + title_width + 7,
        middle=_DEEPSEEK_TOP + 6,
    )
    _draw_text(
        draw,
        (386, _DEEPSEEK_TOP + 3),
        "TOKENS · SPEND",
        size=11,
        weight="bold",
        anchor="ra",
    )

    if not isinstance(usage, Mapping):
        _draw_text(
            draw,
            (200, _DEEPSEEK_METRIC_TOP + 35),
            "UNAVAILABLE",
            size=13,
            weight="black",
            anchor="mm",
        )
        return

    _draw_deepseek_metric(
        draw,
        left=14,
        right=128,
        top=_DEEPSEEK_METRIC_TOP,
        label="THIS MONTH",
        value=(
            str(_nested(usage, "month", "tokens")).upper()
            if _nested(usage, "month", "tokens") is not None
            else "N/A"
        ),
        detail=(
            f"CNY {_decimal_with_space(_nested(usage, 'month', 'cost_cny'))}"
        ),
    )
    draw.line(
        (
            _s(137),
            _s(_DEEPSEEK_SEPARATOR_TOP),
            _s(137),
            _s(_DEEPSEEK_SEPARATOR_BOTTOM),
        ),
        fill=0,
        width=_s(2),
    )
    _draw_deepseek_metric(
        draw,
        left=151,
        right=264,
        top=_DEEPSEEK_METRIC_TOP,
        label="TODAY",
        value=(
            str(_nested(usage, "today", "tokens")).upper()
            if _nested(usage, "today", "tokens") is not None
            else "N/A"
        ),
        detail=(
            f"CNY {_decimal_with_space(_nested(usage, 'today', 'cost_cny'))}"
        ),
    )
    draw.line(
        (
            _s(273),
            _s(_DEEPSEEK_SEPARATOR_TOP),
            _s(273),
            _s(_DEEPSEEK_SEPARATOR_BOTTOM),
        ),
        fill=0,
        width=_s(2),
    )
    _draw_deepseek_metric(
        draw,
        left=287,
        right=386,
        top=_DEEPSEEK_METRIC_TOP,
        label="CACHE HIT",
        value=_one_decimal(
            _nested(usage, "3d", "cache_hit_percent"),
            "%",
        ),
        detail="LAST 3 DAYS",
    )


def _draw_v2_chip(
    draw: _Canvas,
    *,
    text: str,
    middle: float,
    left: float | None = None,
    right: float | None = None,
    size: int = 9,
    pad_x: int = 6,
    pad_y: int = 3,
) -> None:
    """Draw a cap-height-aligned white-on-black metadata chip."""

    if (left is None) == (right is None):
        raise ValueError("pass exactly one of left or right")
    scaled_size = max(1, round(size * _LAYOUT_SCALE))
    font = _font(scaled_size, weight="bold")
    cap_box = draw.draw.textbbox((0, 0), text, font=font, anchor="ls")
    cap_height = (cap_box[3] - cap_box[1]) / _LAYOUT_SCALE
    text_width = draw.text_width(text, size, "bold")
    if left is None:
        left = right - text_width - 2 * pad_x
    top = middle - cap_height / 2 - pad_y
    bottom = middle + cap_height / 2 + pad_y
    _draw_chip_background(
        draw,
        left=left,
        top=top,
        right=left + text_width + 2 * pad_x,
        bottom=bottom,
        fill=0,
    )
    draw.cap_centered_text(
        (left + pad_x, middle),
        text,
        size=size,
        weight="bold",
        fill=255,
        anchor="lm",
    )


def _draw_v2_unavailable(
    draw: _Canvas,
    *,
    center: tuple[float, float],
) -> None:
    text = "UNAVAILABLE"
    size = 11
    pad_x, pad_y = 12, 7
    text_width = draw.text_width(text, size, "black")
    half_width = text_width / 2 + pad_x
    half_height = size / 2 + pad_y
    draw.outline_rect(
        _s(center[0] - half_width),
        _s(center[1] - half_height),
        _s(center[0] + half_width),
        _s(center[1] + half_height),
        outline=0,
        width=_s(2),
    )
    draw.text(
        center,
        text,
        size=size,
        weight="black",
        anchor="mm",
    )


def _draw_v2_gauge(
    draw: _Canvas,
    *,
    center_x: float,
    label: str,
    percent: Any,
    reset_in: Any,
) -> None:
    """Draw a ring gauge for the second visual design."""

    center_y = _V2_GAUGE_CENTER_Y
    radius = _V2_GAUGE_RADIUS
    box = (
        _s(center_x - radius),
        _s(center_y - radius),
        _s(center_x + radius),
        _s(center_y + radius),
    )
    draw.draw.ellipse(box, outline=0, width=_s(2))

    value = _number(percent)
    if value is None:
        draw.cap_centered_text(
            (center_x, center_y - 12),
            "N/A",
            size=14,
            weight="black",
            anchor="mm",
        )
    else:
        bounded = max(Decimal("0"), min(Decimal("100"), value))
        if bounded > 0:
            draw.draw.arc(
                box,
                -90,
                -90 + float(bounded) * 3.6,
                fill=0,
                width=_s(_V2_GAUGE_ARC_WIDTH),
            )
        number_text = f"{float(bounded):.0f}"
        number_width = draw.text_width(number_text, 24, "black")
        unit_width = draw.text_width("%", 11, "black")
        start_x = center_x - (number_width + 2 + unit_width) / 2
        draw.cap_centered_text(
            (start_x, center_y - 12),
            number_text,
            size=24,
            weight="black",
            anchor="lm",
        )
        draw.cap_centered_text(
            (start_x + number_width + 2, center_y - 16),
            "%",
            size=11,
            weight="black",
            anchor="lm",
        )

    draw.cap_centered_text(
        (center_x, center_y + 9),
        label,
        size=9,
        weight="bold",
        anchor="mm",
    )
    draw.cap_centered_text(
        (center_x, center_y + 22),
        f"RESET {_format_reset_in(reset_in)}",
        size=9,
        weight="bold",
        anchor="mm",
    )


def _draw_v2_header(
    draw: _Canvas,
    gpt_usage: Mapping[str, Any] | None,
) -> None:
    row_middle = 20
    x = float(_V2_MARGIN)
    draw.cap_centered_text(
        (x, row_middle),
        "GPT",
        size=13,
        weight="black",
        anchor="lm",
    )
    x += draw.text_width("GPT", 13, "black") + 8
    if isinstance(gpt_usage, Mapping):
        plan = gpt_usage.get("user_level")
        plan_text = (
            str(plan).strip().upper()
            if isinstance(plan, str) and plan.strip()
            else "PLUS"
        )
        _draw_v2_chip(
            draw,
            left=x,
            middle=row_middle,
            text=plan_text,
        )

    draw.cap_centered_text(
        (_V2_CONTENT_RIGHT, row_middle),
        "RATE LIMIT",
        size=10,
        weight="bold",
        anchor="rm",
    )
    draw.line(
        (_s(_V2_MARGIN), _s(34), _s(_V2_CONTENT_RIGHT), _s(34)),
        fill=0,
        width=_s(2),
    )


def _draw_v2_gpt(
    draw: _Canvas,
    usage: Mapping[str, Any] | None,
) -> None:
    if not isinstance(usage, Mapping):
        _draw_v2_unavailable(
            draw,
            center=(_LOGICAL_WIDTH / 2, _V2_GAUGE_CENTER_Y),
        )
        return

    _draw_v2_gauge(
        draw,
        center_x=105,
        label="5 HOUR",
        percent=_remaining_quota_percent(usage, "5h"),
        reset_in=_nested(usage, "5h", "reset_in"),
    )
    _draw_v2_gauge(
        draw,
        center_x=295,
        label="WEEK",
        percent=_remaining_quota_percent(usage, "week"),
        reset_in=_nested(usage, "week", "reset_in"),
    )


def _draw_v2_deepseek_metric(
    draw: _Canvas,
    *,
    left: int,
    label: str,
    value: str,
    detail: str,
) -> None:
    draw.cap_centered_text(
        (left, 228),
        label,
        size=10,
        weight="bold",
        anchor="lm",
    )
    draw.cap_centered_text(
        (left, 250),
        value,
        size=18,
        weight="black",
        anchor="lm",
    )
    draw.cap_centered_text(
        (left, 277),
        detail,
        size=11,
        weight="bold",
        anchor="lm",
    )


def _draw_v2_banner(
    draw: _Canvas,
    current: datetime,
    slogan: str,
) -> None:
    top, bottom = 156, 180
    middle = (top + bottom) / 2
    draw.fill_rect(
        0,
        _s(top),
        _s(_LOGICAL_WIDTH),
        _s(bottom),
        fill=0,
    )
    timestamp = (
        f"{current.day:02d} {_MONTH_NAMES[current.month - 1]} "
        f"{current.hour:02d}\u2009:\u2009{current.minute:02d}"
    )
    draw.cap_centered_text(
        (_V2_MARGIN, middle),
        timestamp,
        size=10,
        weight="bold",
        fill=255,
        anchor="lm",
    )
    _fit_cap_centered_text(
        draw,
        (_V2_CONTENT_RIGHT, middle),
        slogan,
        max_width=240,
        size=13,
        minimum_size=11,
        weight=_slogan_weight(slogan),
        fill=255,
        anchor="rm",
    )


def _draw_v2_deepseek(
    draw: _Canvas,
    usage: Mapping[str, Any] | None,
) -> None:
    title_middle = 198
    x = float(_V2_MARGIN)
    draw.cap_centered_text(
        (x, title_middle),
        "DEEPSEEK",
        size=11,
        weight="black",
        anchor="lm",
    )
    x += draw.text_width("DEEPSEEK", 11, "black") + 6
    _draw_v2_chip(
        draw,
        left=x,
        middle=title_middle,
        text="API",
    )
    draw.cap_centered_text(
        (_V2_CONTENT_RIGHT, title_middle),
        "TOKENS · SPEND",
        size=11,
        weight="bold",
        anchor="rm",
    )
    draw.line(
        (_s(_V2_MARGIN), _s(214), _s(_V2_CONTENT_RIGHT), _s(214)),
        fill=0,
        width=_s(2),
    )

    if not isinstance(usage, Mapping):
        _draw_v2_unavailable(draw, center=(_LOGICAL_WIDTH / 2, 254))
        return

    _draw_v2_deepseek_metric(
        draw,
        left=14,
        label="THIS MONTH",
        value=(
            str(_nested(usage, "month", "tokens")).upper()
            if _nested(usage, "month", "tokens") is not None
            else "N/A"
        ),
        detail=f"CNY {_decimal_with_space(_nested(usage, 'month', 'cost_cny'))}",
    )
    _draw_v2_deepseek_metric(
        draw,
        left=143,
        label="TODAY",
        value=(
            str(_nested(usage, "today", "tokens")).upper()
            if _nested(usage, "today", "tokens") is not None
            else "N/A"
        ),
        detail=f"CNY {_decimal_with_space(_nested(usage, 'today', 'cost_cny'))}",
    )
    _draw_v2_deepseek_metric(
        draw,
        left=271,
        label="CACHE HIT",
        value=_one_decimal(
            _nested(usage, "3d", "cache_hit_percent"),
            "%",
        ),
        detail="LAST 3 DAYS",
    )
    for divider_x in (136, 264):
        draw.line(
            (_s(divider_x), _s(241), _s(divider_x), _s(259)),
            fill=0,
            width=_s(2),
        )


def _render_ring_gauge(context: RenderContext) -> bytes:
    """Render the worktree's ring-gauge design as version 2."""

    draw = _Canvas(context.width, context.height)
    _draw_v2_header(draw, context.gpt)
    _draw_v2_gpt(draw, context.gpt)
    _draw_v2_banner(draw, context.updated_at, context.slogan)
    _draw_v2_deepseek(draw, context.deepseek)

    flattened = draw.finalize()
    output = io.BytesIO()
    flattened.save(output, format="PNG", optimize=True)
    return output.getvalue()


def _v3_reset_text(reset_in: Any) -> str:
    return _format_reset_in(reset_in)


def _v3_cap_height(
    draw: _Canvas,
    text: str,
    size: int,
    weight: str,
) -> float:
    scaled_size = max(1, round(size * _LAYOUT_SCALE))
    box = draw.draw.textbbox(
        (0, 0),
        text,
        font=_font(scaled_size, weight=weight),
        anchor="ls",
    )
    return (box[3] - box[1]) / _LAYOUT_SCALE


def _draw_v3_number_with_unit(
    draw: _Canvas,
    *,
    x: float,
    baseline: float,
    number_text: str,
    number_size: int,
    unit_text: str = "%",
    unit_size: int = 20,
    weight: str = "black",
) -> None:
    """Draw a dominant number with a smaller unit aligned to its cap top."""

    draw.text(
        (x, baseline),
        number_text,
        size=number_size,
        weight=weight,
        anchor="ls",
    )
    number_width = draw.text_width(number_text, number_size, weight)
    number_cap = _v3_cap_height(draw, number_text, number_size, weight)
    unit_cap = _v3_cap_height(draw, unit_text, unit_size, weight)
    draw.text(
        (x + number_width + 4, baseline - (number_cap - unit_cap)),
        unit_text,
        size=unit_size,
        weight=weight,
        anchor="ls",
    )


def _draw_fitted_number_with_unit(
    draw: _Canvas,
    *,
    x: float,
    baseline: float,
    number_text: str,
    max_width: float,
    number_size: int,
    minimum_number_size: int,
    unit_size: int,
    unit_text: str = "%",
    weight: str = "black",
) -> None:
    """Draw a dominant number + unit, shrinking slightly when 3 digits ('100')."""

    chosen_number_size = minimum_number_size
    for candidate in range(number_size, minimum_number_size - 1, -2):
        scaled_unit = max(10, round(unit_size * candidate / number_size))
        total_width = (
            draw.text_width(number_text, candidate, weight)
            + 4
            + draw.text_width(unit_text, scaled_unit, weight)
        )
        if total_width <= max_width:
            chosen_number_size = candidate
            break

    chosen_unit_size = max(
        10,
        round(unit_size * chosen_number_size / number_size),
    )
    _draw_v3_number_with_unit(
        draw,
        x=x,
        baseline=baseline,
        number_text=number_text,
        number_size=chosen_number_size,
        unit_text=unit_text,
        unit_size=chosen_unit_size,
        weight=weight,
    )


def _draw_v3_header(
    draw: _Canvas,
    current: datetime,
    slogan: str,
) -> None:
    _fit_cap_centered_text(
        draw,
        (14, _V3_HEADER_MIDDLE),
        slogan,
        max_width=282,
        size=13,
        minimum_size=11,
        weight=_slogan_weight(slogan),
        anchor="lm",
    )
    timestamp = (
        f"{current.day:02d} {_MONTH_NAMES[current.month - 1]} "
        f"{current.hour:02d}\u2009:\u2009{current.minute:02d}"
    )
    draw.cap_centered_text(
        (386, _V3_HEADER_MIDDLE),
        timestamp,
        size=10,
        weight="bold",
        anchor="rm",
    )
    draw.line(
        (
            _s(14),
            _s(_V3_HEADER_RULE_Y),
            _s(386),
            _s(_V3_HEADER_RULE_Y),
        ),
        fill=0,
        width=_s(2),
    )


def _v3_cap_middle(
    draw: _Canvas,
    text: str,
    *,
    top: float,
    size: int,
    weight: str,
) -> float:
    """Vertical center of visible glyphs drawn with the default top anchor."""

    scaled_size = max(1, round(size * _LAYOUT_SCALE))
    box = draw.draw.textbbox(
        (0, 0),
        text,
        font=_font(scaled_size, weight=weight),
        anchor="la",
    )
    return top + (box[1] + box[3]) / 2 / _LAYOUT_SCALE


_AGY_GEMINI_LOGO_PX = 21


def _render_gemini_star(px: int, *, inverted: bool = False) -> Image.Image:
    """Pixel-exact four-point Gemini sparkle with 1px spikes.

    Sampled straight at the target pixel grid (|x|^p + |y|^p <= 1, p=0.5 for
    deeply concave sides) and kept at 0/255 so the later resize/threshold
    cannot round the spikes off into a diamond.
    """

    ss, p, coverage = 8, 0.5, 60
    big = px * ss
    c = big / 2
    mask = Image.new("L", (big, big), 0)
    pixels = mask.load()
    for y in range(big):
        for x in range(big):
            dx = abs((x + 0.5 - c) / c)
            dy = abs((y + 0.5 - c) / c)
            if dx**p + dy**p <= 1:
                pixels[x, y] = 255
    cells = mask.resize((px, px), Image.Resampling.BOX)
    cells = cells.point(lambda v: 255 if v >= coverage else 0)
    # Nearest-upscale by an integer factor so the later LANCZOS resize back to
    # ``px`` lands exactly on the pixel grid.
    cells = cells.resize((px * 10, px * 10), Image.Resampling.NEAREST)
    ink, paper = (255, 0) if inverted else (0, 255)
    return Image.composite(
        Image.new("L", cells.size, ink),
        Image.new("L", cells.size, paper),
        cells,
    )


def _render_agy_logo(kind: str, *, inverted: bool = False) -> Image.Image:
    """Draw a chunky Gemini/Claude mark that survives 1-bit downscaling.

    The bundled 64px PNGs have hairline details that turn into noise after
    LANCZOS downscale + hard threshold at ~15px, so the AGY page draws its marks
    procedurally with strokes thick enough for the 1-bit panel.
    """

    if kind == "gemini":
        return _render_gemini_star(_AGY_GEMINI_LOGO_PX, inverted=inverted)

    size = 256
    big = size * 4  # supersample for smooth edges before the downscale
    mask = Image.new("L", (big, big), 0)
    draw = ImageDraw.Draw(mask)
    c = big / 2
    # Claude spark: 8 thick rays of alternating length around a hub.
    rays = 8
    width = big * 0.15
    for i in range(rays):
        angle = 2 * math.pi * i / rays - math.pi / 2
        length = big * (0.5 if i % 2 == 0 else 0.42)
        ex = c + math.cos(angle) * (length - width / 2)
        ey = c + math.sin(angle) * (length - width / 2)
        draw.line((c, c, ex, ey), fill=255, width=round(width))
        draw.ellipse(
            (ex - width / 2, ey - width / 2, ex + width / 2, ey + width / 2),
            fill=255,
        )
    hub = big * 0.14
    draw.ellipse((c - hub, c - hub, c + hub, c + hub), fill=255)
    mask = mask.resize((size, size), Image.Resampling.LANCZOS)
    ink, paper = (255, 0) if inverted else (0, 255)
    return Image.composite(
        Image.new("L", (size, size), ink),
        Image.new("L", (size, size), paper),
        mask,
    )


def _load_v3_logo(
    path: Path,
    *,
    silhouette: bool = False,
    inverted: bool = False,
) -> Image.Image | None:
    """Load a provider logo as an opaque grayscale image."""

    try:
        logo = Image.open(path).convert("RGBA")
    except OSError:
        return None
    bbox = logo.getchannel("A").getbbox()
    if bbox:
        logo = logo.crop(bbox)
    bg_color = (0, 0, 0, 255) if inverted else (255, 255, 255, 255)
    fg_color = (255, 255, 255, 255) if inverted else (0, 0, 0, 255)
    background = Image.new("RGBA", logo.size, bg_color)
    if silhouette or inverted:
        ink = Image.new("RGBA", logo.size, fg_color)
        logo = Image.composite(ink, background, logo.getchannel("A"))
    else:
        logo = Image.alpha_composite(background, logo)
    return logo.convert("L")


def _paste_v3_logo(
    draw: _Canvas,
    logo: Image.Image | None,
    *,
    x: float,
    middle: float,
    size: float,
) -> None:
    """Paste a grayscale logo, vertically centered on ``middle``."""

    if logo is None:
        return
    target = max(1, round(size * _LAYOUT_SCALE * _RENDER_SCALE))
    width, height = logo.size
    scaled = logo.resize(
        (target, max(1, round(target * height / width))),
        Image.Resampling.LANCZOS,
    )
    visible_height = size * height / width
    draw.image.paste(scaled, (_s(x), _s(middle - visible_height / 2)))


def _draw_v3_credit(
    draw: _Canvas,
    *,
    deepseek_logo: Image.Image | None,
    gpt_logo: Image.Image | None,
) -> None:
    """Place the provider branding below the 5 HOUR quota."""

    if deepseek_logo is None and gpt_logo is None:
        return
    if gpt_logo is not None and deepseek_logo is None:
        caption = "ChatGPT"
        size, gap = 13, 6
        width = _V3_GPT_LOGO_SIZE + gap + draw.text_width(caption, size, "bold")
        x = (_V3_RIGHT_COLUMN_X + _V2_CONTENT_RIGHT - width) / 2
        middle = (_V3_GPT_BAR_TOP + _V3_GPT_BAR_BOTTOM) / 2
        _paste_v3_logo(
            draw,
            gpt_logo,
            x=x,
            middle=middle,
            size=_V3_GPT_LOGO_SIZE,
        )
        draw.cap_centered_text(
            (x + _V3_GPT_LOGO_SIZE + gap, middle),
            caption,
            size=size,
            weight="bold",
        )
        return

    caption = "Powered by"
    caption_size = _V3_CREDIT_TEXT_SIZE
    logo_size = _V3_CREDIT_LOGO_SIZE
    middle = _V3_CREDIT_MIDDLE
    logo_items: list[tuple[Image.Image, float]] = []
    if gpt_logo is not None:
        logo_items.append((gpt_logo, logo_size))
    if deepseek_logo is not None:
        logo_items.append((deepseek_logo, logo_size + 4))

    caption_width = draw.text_width(caption, caption_size, "credit")
    logo_width = sum(size for _, size in logo_items)
    gap_width = _V3_CREDIT_TEXT_LOGO_GAP + max(
        0,
        len(logo_items) - 1,
    ) * _V3_CREDIT_LOGO_GAP
    total_width = caption_width + gap_width + logo_width
    column_left = float(_V3_RIGHT_COLUMN_X)
    column_right = float(_V2_CONTENT_RIGHT)
    column_center = (
        (column_left + column_right) / 2 + _V3_CREDIT_X_BIAS
    )
    x = column_center - total_width / 2
    middle += _V3_CREDIT_Y_BIAS
    draw.cap_centered_text(
        (x, middle),
        caption,
        size=caption_size,
        weight="credit",
        fill=_V3_CREDIT_FILL,
        anchor="lm",
    )
    x += (
        caption_width
        + _V3_CREDIT_TEXT_LOGO_GAP
        + _V3_CREDIT_LOGO_X_BIAS
    )
    for index, (logo, size) in enumerate(logo_items):
        _paste_v3_logo(draw, logo, x=x, middle=middle, size=size)
        x += size
        if index < len(logo_items) - 1:
            x += _V3_CREDIT_LOGO_GAP


def _draw_v3_light_chip(
    draw: _Canvas,
    *,
    text: str,
    middle: float,
    left: float | None = None,
    right: float | None = None,
    size: int = 9,
    pad_x: int = 5,
    pad_y: int = 3,
) -> None:
    """Draw an inverted black-on-white chip for the dark metrics band."""

    if (left is None) == (right is None):
        raise ValueError("pass exactly one of left or right")
    scaled_size = max(1, round(size * _LAYOUT_SCALE))
    font = _font(scaled_size, weight="bold")
    cap_box = draw.draw.textbbox((0, 0), text, font=font, anchor="ls")
    cap_height = (cap_box[3] - cap_box[1]) / _LAYOUT_SCALE
    text_width = draw.text_width(text, size, "bold")
    if left is None:
        left = right - text_width - 2 * pad_x
    top = middle - cap_height / 2 - pad_y
    bottom = middle + cap_height / 2 + pad_y
    _draw_chip_background(
        draw,
        left=left,
        top=top,
        right=left + text_width + 2 * pad_x,
        bottom=bottom,
        fill=255,
    )
    draw.cap_centered_text(
        (left + pad_x, middle),
        text,
        size=size,
        weight="bold",
        fill=0,
        anchor="lm",
    )


def _draw_v3_gpt(
    draw: _Canvas,
    usage: Mapping[str, Any] | None,
    *,
    deepseek_logo: Image.Image | None = None,
    gpt_logo: Image.Image | None = None,
) -> None:
    label_left = "GPT"
    label_right = "WEEK"
    gap = 6
    dot_size = 2
    _draw_text(
        draw,
        (14, _V3_GPT_LABEL_TOP),
        label_left,
        size=12,
        weight="bold",
    )
    left_width = draw.text_width(label_left, 12, "bold")
    label_middle = _v3_cap_middle(
        draw,
        label_left,
        top=_V3_GPT_LABEL_TOP,
        size=12,
        weight="bold",
    )
    dot_x = 14 + left_width + gap
    dot_y = round(label_middle) - 1
    draw.fill_rect(
        dot_x,
        dot_y,
        dot_x + dot_size,
        dot_y + dot_size,
        fill=0,
    )
    _draw_text(
        draw,
        (dot_x + dot_size + gap, _V3_GPT_LABEL_TOP),
        label_right,
        size=12,
        weight="bold",
    )
    _draw_text(
        draw,
        (_V3_RIGHT_COLUMN_X, _V3_GPT_LABEL_TOP),
        "5 HOUR",
        size=12,
        weight="bold",
    )
    draw.line(
        (
            _s(_V3_DIVIDER_X),
            _s(_V3_DIVIDER_TOP),
            _s(_V3_DIVIDER_X),
            _s(_V3_DIVIDER_BOTTOM),
        ),
        fill=0,
        width=_s(2),
    )

    if not isinstance(usage, Mapping):
        _draw_v2_unavailable(
            draw,
            center=(_LOGICAL_WIDTH / 2, 120),
        )
        return

    # Plan chip anchors the top-right corner of the GPT block, cap-aligned
    # with the section labels.
    plan = usage.get("user_level")
    plan_text = (
        str(plan).strip().upper()
        if isinstance(plan, str) and plan.strip()
        else "PLUS"
    )
    _draw_v2_chip(
        draw,
        text=plan_text,
        right=386,
        middle=label_middle,
        size=9,
        pad_x=5,
        pad_y=3,
    )

    week_percent = _remaining_quota_percent(usage, "week")
    if week_percent is None:
        _draw_text(
            draw,
            (14, 118),
            "N/A",
            size=30,
            weight="black",
        )
    else:
        _draw_fitted_number_with_unit(
            draw,
            x=10,
            baseline=_V3_GPT_NUMBER_BASELINE,
            number_text=_whole_number(week_percent),
            max_width=215,
            number_size=115,
            minimum_number_size=84,
            unit_size=22,
        )

    draw.outline_rect(
        _s(_V3_GPT_BAR_LEFT),
        _s(_V3_GPT_BAR_TOP),
        _s(_V3_GPT_BAR_RIGHT),
        _s(_V3_GPT_BAR_BOTTOM),
        outline=0,
        width=_s(2),
    )
    if week_percent is not None:
        bounded = max(Decimal("0"), min(Decimal("100"), week_percent))
        fill_width = round(
            float(bounded / Decimal("100"))
            * (_V3_GPT_BAR_RIGHT - _V3_GPT_BAR_LEFT)
        )
        if fill_width > 0:
            draw.fill_rect(
                _s(_V3_GPT_BAR_LEFT),
                _s(_V3_GPT_BAR_TOP),
                _s(_V3_GPT_BAR_LEFT + fill_width),
                _s(_V3_GPT_BAR_BOTTOM),
                fill=0,
            )
    _draw_text(
        draw,
        (14, _V3_GPT_CAPTION_TOP),
        f"RESET {_v3_reset_text(_nested(usage, 'week', 'reset_in'))}",
        size=11,
        weight="bold",
    )

    five_hour_percent = _remaining_quota_percent(usage, "5h")
    if five_hour_percent is None:
        _draw_text(
            draw,
            (_V3_RIGHT_COLUMN_X, 93),
            "N/A",
            size=24,
            weight="black",
        )
    else:
        _draw_fitted_number_with_unit(
            draw,
            x=_V3_RIGHT_COLUMN_X,
            baseline=119,
            number_text=_whole_number(five_hour_percent),
            max_width=136,
            number_size=56,
            minimum_number_size=32,
            unit_size=16,
            weight="black",
        )
    _draw_bar_box(
        draw,
        left=_V3_RIGHT_COLUMN_X,
        top=129,
        right=386,
        bottom=139,
        percent=five_hour_percent,
    )
    _draw_text(
        draw,
        (_V3_RIGHT_COLUMN_X, 145),
        "RESET "
        f"{_v3_reset_text(_nested(usage, '5h', 'reset_in'))}",
        size=11,
        weight="bold",
    )
    _draw_v3_credit(
        draw,
        deepseek_logo=deepseek_logo,
        gpt_logo=gpt_logo,
    )


def _draw_v3_deepseek_metric(
    draw: _Canvas,
    *,
    left: int,
    label: str,
    value: str,
    detail: str,
) -> None:
    _draw_text(
        draw,
        (left, _V3_DEEPSEEK_LABEL_TOP),
        label,
        size=9,
        weight="bold",
        fill=255,
    )
    _fit_text(
        draw,
        (left, _V3_DEEPSEEK_VALUE_TOP),
        value,
        max_width=118,
        size=20,
        minimum_size=14,
        weight="black",
        fill=255,
    )
    _draw_text(
        draw,
        (left, _V3_DEEPSEEK_DETAIL_TOP),
        detail,
        size=11,
        weight="bold",
        fill=255,
    )


def _draw_v3_deepseek(
    draw: _Canvas,
    usage: Mapping[str, Any] | None,
) -> None:
    draw.fill_rect(
        0,
        _s(_V3_METRICS_BAND_TOP),
        _s(_LOGICAL_WIDTH),
        _s(_LOGICAL_HEIGHT),
        fill=0,
    )
    _draw_text(
        draw,
        (14, _V3_DEEPSEEK_TITLE_TOP),
        "DEEPSEEK",
        size=11,
        weight="black",
        fill=255,
    )
    title_middle = _v3_cap_middle(
        draw,
        "DEEPSEEK",
        top=_V3_DEEPSEEK_TITLE_TOP,
        size=11,
        weight="black",
    )
    _draw_v3_light_chip(
        draw,
        text="API",
        left=14 + draw.text_width("DEEPSEEK", 11, "black") + 6,
        middle=title_middle,
    )
    _draw_text(
        draw,
        (386, _V3_DEEPSEEK_TITLE_TOP + 2),
        "TOKENS · SPEND",
        size=11,
        weight="bold",
        fill=255,
        anchor="ra",
    )

    if not isinstance(usage, Mapping):
        _draw_text(
            draw,
            (_LOGICAL_WIDTH / 2, 258),
            "UNAVAILABLE",
            size=13,
            weight="black",
            fill=255,
            anchor="mm",
        )
        return

    _draw_v3_deepseek_metric(
        draw,
        left=14,
        label="THIS MONTH",
        value=(
            str(_nested(usage, "month", "tokens")).upper()
            if _nested(usage, "month", "tokens") is not None
            else "N/A"
        ),
        detail=f"CNY {_decimal_with_space(_nested(usage, 'month', 'cost_cny'))}",
    )
    _draw_v3_deepseek_metric(
        draw,
        left=151,
        label="TODAY",
        value=(
            str(_nested(usage, "today", "tokens")).upper()
            if _nested(usage, "today", "tokens") is not None
            else "N/A"
        ),
        detail=f"CNY {_decimal_with_space(_nested(usage, 'today', 'cost_cny'))}",
    )
    _draw_v3_deepseek_metric(
        draw,
        left=287,
        label="CACHE HIT",
        value=_one_decimal(
            _nested(usage, "3d", "cache_hit_percent"),
            "%",
        ),
        detail="LAST 3 DAYS",
    )
    for divider_x in (137, 273):
        draw.line(
            (
                _s(divider_x),
                _s(_V3_DEEPSEEK_SEPARATOR_TOP),
                _s(divider_x),
                _s(_V3_DEEPSEEK_SEPARATOR_BOTTOM),
            ),
            fill=255,
            width=_s(2),
        )


def _usd_estimate(value: Any) -> str:
    amount = _number(value)
    if amount is None or not amount.is_finite():
        return "N/A"
    if 0 < amount < Decimal("0.01"):
        return "<$0.01"
    return f"${amount:,.2f}"


def _draw_v3_cpa_metrics(
    draw: _Canvas,
    metrics: Mapping[str, Any] | None,
    updated_at: datetime,
) -> None:
    draw.fill_rect(
        0, _s(_V3_METRICS_BAND_TOP), _s(_LOGICAL_WIDTH), _s(_LOGICAL_HEIGHT), fill=0
    )
    draw.line((_s(_V3_DIVIDER_X), _s(216), _s(_V3_DIVIDER_X), _s(288)), fill=255)
    draw.cap_centered_text((14, 220), "CPA TODAY", size=11, weight="black", fill=255)
    draw.cap_centered_text(
        (222, 220), "USD EST.", size=9, weight="bold", fill=255, anchor="rm"
    )

    data = metrics or {}
    for x, label, value in (
        (14, "TOTAL SPEND", _usd_estimate(data.get("cost_usd"))),
        (126, "CACHE HIT", _one_decimal(data.get("cache_hit_percent"), "%")),
    ):
        _fit_cap_centered_text(
            draw, (x, 249), value, max_width=100, size=26, minimum_size=12,
            weight="black", fill=255,
        )
        draw.cap_centered_text((x, 274), label, size=10, weight="bold", fill=255)

    left = _V3_RIGHT_COLUMN_X
    right = _V2_CONTENT_RIGHT
    draw.cap_centered_text((left, 220), "BY KEY", size=11, weight="black", fill=255)
    keys = data.get("keys") or []
    views = max(1, (len(keys) + _V3_KEYS_PER_VIEW - 1) // _V3_KEYS_PER_VIEW)
    view = int(updated_at.timestamp() // _V3_KEY_VIEW_SECONDS) % views
    if views > 1:
        draw.cap_centered_text(
            (right, 220), f"{view + 1}/{views}",
            size=9, weight="bold", fill=255, anchor="rm",
        )

    start = view * _V3_KEYS_PER_VIEW
    visible = keys[start : start + _V3_KEYS_PER_VIEW]
    if not visible:
        draw.cap_centered_text(
            (left, 261), "USAGE UNAVAILABLE" if metrics is None else "NO KEY USAGE",
            size=10, weight="bold", fill=255,
        )
        return

    row_spacing = 20 if len(visible) <= 2 else 16
    first_row = 261 - row_spacing * (len(visible) - 1) / 2
    for index, key in enumerate(visible):
        y = first_row + index * row_spacing
        amount = _usd_estimate(key.get("cost_usd"))
        label = str(key["label"])
        amount_width = min(64, draw.text_width(amount, 13, "black"))
        label_width = right - left - amount_width - 9
        if draw.text_width(label, 12, "bold") > label_width:
            while label and draw.text_width(label + "…", 12, "bold") > label_width:
                label = label[:-1]
            label += "…"
        draw.cap_centered_text((left, y), label, size=12, weight="bold", fill=255)
        _fit_cap_centered_text(
            draw, (right, y), amount, max_width=64, size=13, minimum_size=9,
            weight="black", fill=255, anchor="rm",
        )


def _render_big(context: RenderContext) -> bytes:
    """Render the GPT quotas and CPA daily usage, with a DeepSeek-only fallback."""

    draw = _Canvas(context.width, context.height)
    _draw_v3_header(draw, context.updated_at, context.slogan)
    deepseek_only = (
        context.gpt is None
        and context.gpt_metrics is None
        and context.deepseek is not None
    )
    _draw_v3_gpt(
        draw,
        context.gpt,
        deepseek_logo=(
            _load_v3_logo(_V3_DEEPSEEK_LOGO_FILE, silhouette=True)
            if deepseek_only
            else None
        ),
        gpt_logo=_load_v3_logo(_V3_GPT_LOGO_FILE),
    )
    if deepseek_only:
        _draw_v3_deepseek(draw, context.deepseek)
    else:
        _draw_v3_cpa_metrics(draw, context.gpt_metrics, context.updated_at)

    flattened = draw.finalize()
    output = io.BytesIO()
    flattened.save(output, format="PNG", optimize=True)
    return output.getvalue()


def _render_daily_grid(context: RenderContext) -> bytes:
    """Render the current black-and-white grid design."""

    current = context.updated_at
    draw = _Canvas(context.width, context.height)

    draw.fill_rect(
        0,
        0,
        _s(_LOGICAL_WIDTH),
        _s(_BANNER_HEIGHT),
        fill=0,
    )
    _fit_cap_centered_text(
        draw,
        (14, _BANNER_HEIGHT / 2),
        context.slogan,
        max_width=282,
        size=_SLOGAN_SIZE,
        minimum_size=_SLOGAN_MINIMUM_SIZE,
        weight=_slogan_weight(context.slogan),
        fill=255,
        anchor="lm",
    )
    timestamp = (
        f"{current.day:02d} {_MONTH_NAMES[current.month - 1]} "
        f"{current.hour:02d}\u2009:\u2009{current.minute:02d}"
    )
    draw.cap_centered_text(
        (386, _BANNER_HEIGHT / 2),
        timestamp,
        size=10,
        weight="bold",
        fill=255,
        anchor="rm",
    )

    draw.line(
        (_s(14), _s(_SECTION_DIVIDER_Y), _s(386), _s(_SECTION_DIVIDER_Y)),
        fill=0,
        width=_s(2),
    )
    _draw_gpt(draw, context.gpt)
    _draw_deepseek(draw, context.deepseek)

    flattened = draw.finalize()
    output = io.BytesIO()
    flattened.save(output, format="PNG", optimize=True)
    return output.getvalue()


def _draw_bar_box(
    draw: _Canvas,
    *,
    left: int,
    top: int,
    right: int,
    bottom: int,
    percent: Any,
    fg: int = 0,
) -> None:
    draw.outline_rect(
        _s(left),
        _s(top),
        _s(right),
        _s(bottom),
        outline=fg,
        width=_s(2),
    )
    value = _number(percent)
    if value is None:
        return
    bounded = max(Decimal("0"), min(Decimal("100"), value))
    inner_left = left + 2
    inner_right = right - 2
    inner_top = top + 2
    inner_bottom = bottom - 2
    fill_width = round(
        float(bounded / Decimal("100")) * (inner_right - inner_left)
    )
    if fill_width > 0:
        draw.fill_rect(
            _s(inner_left),
            _s(inner_top),
            _s(inner_left + fill_width),
            _s(inner_bottom),
            fill=fg,
        )


def _draw_agy_section_header(
    draw: _Canvas,
    *,
    logo: Image.Image | None,
    title: str,
    title_size: int,
    chip_text: str | None = None,
    chip_size: int = 9,
    chip_pad_x: int = 6,
    chip_pad_y: int = 3,
    chip_right: float | None = None,
    plan_text: str | None = None,
    plan_size: int = 13,
    right_label: str | None = None,
    right_label_size: int = 10,
    top: int,
    fg: int = 0,
) -> None:
    title_mid = _v3_cap_middle(
        draw,
        title,
        top=top,
        size=title_size,
        weight="black",
    )
    x = 14.0
    if logo is not None:
        logo_size = title_size + (_AGY_GEMINI_LOGO_PX - 14 if fg == 0 else 3)
        _paste_v3_logo(draw, logo, x=x, middle=title_mid, size=logo_size)
        x += logo_size + 5
    _draw_text(
        draw,
        (x, top),
        title,
        size=title_size,
        weight="black",
        fill=fg,
    )
    if chip_text:
        chip_left = x + draw.text_width(title, title_size, "black") + 6
        if fg == 0:
            if chip_right is not None:
                _draw_v2_chip(
                    draw,
                    text=chip_text,
                    right=chip_right,
                    middle=title_mid,
                    size=chip_size,
                    pad_x=chip_pad_x,
                    pad_y=chip_pad_y,
                )
            else:
                _draw_v2_chip(
                    draw,
                    text=chip_text,
                    left=chip_left,
                    middle=title_mid,
                    size=chip_size,
                    pad_x=chip_pad_x,
                    pad_y=chip_pad_y,
                )
        else:
            if chip_right is not None:
                _draw_v3_light_chip(
                    draw,
                    text=chip_text,
                    right=chip_right,
                    middle=title_mid,
                    size=chip_size,
                    pad_x=chip_pad_x,
                    pad_y=chip_pad_y,
                )
            else:
                _draw_v3_light_chip(
                    draw,
                    text=chip_text,
                    left=chip_left,
                    middle=title_mid,
                    size=chip_size,
                    pad_x=chip_pad_x,
                    pad_y=chip_pad_y,
                )
    if plan_text:
        plan_left = x + draw.text_width(title, title_size, "black") + 8
        plan_kwargs = dict(
            text=plan_text,
            left=plan_left,
            middle=title_mid,
            size=plan_size,
            pad_x=chip_pad_x + 1,
            pad_y=chip_pad_y + 1,
        )
        if fg == 0:
            _draw_v2_chip(draw, **plan_kwargs)
        else:
            _draw_v3_light_chip(draw, **plan_kwargs)
    if right_label:
        draw.cap_centered_text(
            (386, title_mid),
            right_label,
            size=right_label_size,
            weight="bold",
            fill=fg,
            anchor="rm",
        )


def _draw_agy_claude_metric(
    draw: _Canvas,
    *,
    left: int,
    right: int,
    top: int,
    label: str,
    percent: Any,
    reset_in: Any,
    fg: int = 255,
) -> None:
    _draw_text(
        draw,
        (left, top),
        label,
        size=9,
        weight="bold",
        fill=fg,
    )
    _fit_text(
        draw,
        (right, top + 1),
        f"RESET {_format_reset_in(reset_in)}",
        max_width=92,
        size=9,
        minimum_size=8,
        weight="bold",
        fill=fg,
        anchor="ra",
    )
    pct_text = _whole_number(percent, "%")
    _draw_text(
        draw,
        (left, top + 16),
        pct_text,
        size=21,
        weight="black",
        fill=fg,
    )
    bar_left = left + 66
    _draw_bar_box(
        draw,
        left=bar_left,
        top=top + 24,
        right=right,
        bottom=top + 34,
        percent=percent,
        fg=fg,
    )


def _agy_plan_text(usage: Mapping[str, Any]) -> str | None:
    plan = usage.get("plan")
    if isinstance(plan, str) and plan.strip():
        return plan.strip().upper()
    return None


def _render_agy(context: RenderContext) -> bytes:
    """Render Antigravity CLI /usage quotas with dominant Gemini 4 and compact Claude band."""

    current = context.updated_at
    draw = _Canvas(context.width, context.height)
    _draw_v3_header(draw, current, context.slogan)

    usage = context.agy
    if not isinstance(usage, Mapping):
        _draw_text(
            draw,
            (_LOGICAL_WIDTH / 2, 166),
            "UNAVAILABLE",
            size=16,
            weight="black",
            anchor="mm",
        )
        flattened = draw.finalize()
        output = io.BytesIO()
        flattened.save(output, format="PNG", optimize=True)
        return output.getvalue()

    gemini_logo = _render_agy_logo("gemini")
    claude_logo = _render_agy_logo("claude", inverted=True)

    # Primary upper white section: Gemini 4 (WEEK dominant hero + 5 HOUR burst column)
    gemini = (
        usage.get("gemini")
        if isinstance(usage.get("gemini"), Mapping)
        else {}
    )
    _draw_agy_section_header(
        draw,
        logo=gemini_logo,
        title="GEMINI 4",
        title_size=14,
        chip_text="CARBON · NEON · HYDROGEN",
        chip_size=10,
        chip_pad_x=6,
        chip_pad_y=2,
        chip_right=386,
        plan_text=_agy_plan_text(usage),
        top=42,
        fg=0,
    )

    _draw_text(
        draw,
        (14, 66),
        "WEEK",
        size=11,
        weight="bold",
    )
    _draw_text(
        draw,
        (250, 66),
        "5 HOUR",
        size=11,
        weight="bold",
    )
    draw.line(
        (_s(237), _s(68), _s(237), _s(195)),
        fill=0,
        width=_s(2),
    )

    week_remaining = _number(_nested(gemini, "week", "remaining_percent"))
    if week_remaining is None:
        _draw_text(
            draw,
            (14, 118),
            "N/A",
            size=30,
            weight="black",
        )
    else:
        _draw_fitted_number_with_unit(
            draw,
            x=11,
            baseline=164,
            number_text=_whole_number(week_remaining),
            max_width=214,
            number_size=100,
            minimum_number_size=82,
            unit_size=21,
        )

    _draw_bar_box(
        draw,
        left=14,
        top=174,
        right=222,
        bottom=184,
        percent=week_remaining,
        fg=0,
    )
    _fit_text(
        draw,
        (14, 189),
        f"RESET {_format_reset_in(_nested(gemini, 'week', 'reset_in'))}",
        max_width=210,
        size=11,
        minimum_size=9,
        weight="bold",
    )

    five_hour_remaining = _number(_nested(gemini, "5h", "remaining_percent"))
    if five_hour_remaining is None:
        _draw_text(
            draw,
            (250, 102),
            "N/A",
            size=24,
            weight="black",
        )
    else:
        _draw_fitted_number_with_unit(
            draw,
            x=250,
            baseline=132,
            number_text=_whole_number(five_hour_remaining),
            max_width=136,
            number_size=46,
            minimum_number_size=38,
            unit_size=15,
        )

    _draw_bar_box(
        draw,
        left=250,
        top=146,
        right=386,
        bottom=156,
        percent=five_hour_remaining,
        fg=0,
    )
    _fit_text(
        draw,
        (250, 165),
        f"RESET {_format_reset_in(_nested(gemini, '5h', 'reset_in'))}",
        max_width=136,
        size=11,
        minimum_size=9,
        weight="bold",
    )

    # Secondary bottom solid black band: Claude and GPT models (5H + WEEK)
    claude_gpt = (
        usage.get("claude_gpt")
        if isinstance(usage.get("claude_gpt"), Mapping)
        else {}
    )
    draw.fill_rect(0, _s(205), _s(_LOGICAL_WIDTH), _s(_LOGICAL_HEIGHT), fill=0)
    _draw_agy_section_header(
        draw,
        logo=claude_logo,
        title="CLAUDE",
        title_size=13,
        chip_text="OPUS · SONNET",
        chip_size=10,
        chip_pad_x=6,
        chip_pad_y=2,
        chip_right=386,
        top=214,
        fg=255,
    )
    _draw_agy_claude_metric(
        draw,
        left=14,
        right=186,
        top=242,
        label="5 HOUR",
        percent=_nested(claude_gpt, "5h", "remaining_percent"),
        reset_in=_nested(claude_gpt, "5h", "reset_in"),
        fg=255,
    )
    draw.line(
        (_s(200), _s(244), _s(200), _s(284)),
        fill=255,
        width=_s(2),
    )
    _draw_agy_claude_metric(
        draw,
        left=214,
        right=386,
        top=242,
        label="WEEK",
        percent=_nested(claude_gpt, "week", "remaining_percent"),
        reset_in=_nested(claude_gpt, "week", "reset_in"),
        fg=255,
    )

    flattened = draw.finalize()
    output = io.BytesIO()
    flattened.save(output, format="PNG", optimize=True)
    return output.getvalue()


register_design(
    "daily-grid",
    _render_daily_grid,
    description="Current banner, GPT quota, and DeepSeek metrics layout",
)
register_design(
    "ring-gauge",
    _render_ring_gauge,
    description="Version 2 ring gauges with a black section banner",
)
register_design(
    "big",
    _render_big,
    description="GPT quotas, daily CPA spend by key, and overall cache hit rate",
    auto_rotate=False,
)
register_design(
    "agy",
    _render_agy,
    description="Antigravity CLI quota dashboard for Gemini 4 and Claude/GPT",
    auto_rotate=False,
)


def render_usage_image(
    gpt_usage: Mapping[str, Any] | None,
    deepseek_usage: Mapping[str, Any] | None,
    *,
    agy_usage: Mapping[str, Any] | None = None,
    gpt_metrics: Mapping[str, Any] | None = None,
    updated_at: datetime | None = None,
    design: str = "rotate",
) -> bytes:
    """Return a deterministic 400x300 1-bit PNG.

    ``design='rotate'`` selects a design using the UTC+8 calendar day.
    Passing a registered name pins the output to that design.
    """

    current = updated_at or datetime.now(_DISPLAY_TIMEZONE)
    if current.tzinfo is None:
        raise ValueError("updated_at must be timezone-aware")
    current = current.astimezone(_DISPLAY_TIMEZONE)
    selected_name = resolve_design_name(design, current)
    selected = _DESIGNS[selected_name]
    context = RenderContext(
        gpt=gpt_usage,
        deepseek=deepseek_usage,
        agy=agy_usage,
        gpt_metrics=gpt_metrics,
        updated_at=current,
        slogan=daily_slogan(current),
    )
    return selected.render(context)


def generate_usage_image(
    provider: str = "both",
    *,
    timeout: float = 10.0,
    gpt_api_key: str | None = None,
    cpa_mgmt_key_file: str | Path = CPA_MGMT_KEY_FILE,
    deepseek_dashboard_token: str | None = None,
    agy_bin: str | None = None,
    updated_at: datetime | None = None,
    design: str = "rotate",
) -> tuple[bytes, UsageCollection]:
    """Collect current usage and return its rendered PNG and source status."""

    current = updated_at or datetime.now(_DISPLAY_TIMEZONE)
    if current.tzinfo is None:
        raise ValueError("updated_at must be timezone-aware")
    resolved_design = resolve_design_name(design, current.astimezone(_DISPLAY_TIMEZONE))
    effective_provider = (
        "agy" if resolved_design == "agy" and provider == "both" else provider
    )

    collection = collect_usage(
        effective_provider,
        timeout=timeout,
        gpt_api_key=gpt_api_key,
        cpa_mgmt_key_file=cpa_mgmt_key_file,
        include_gpt_metrics=resolved_design == "big",
        deepseek_dashboard_token=deepseek_dashboard_token,
        agy_bin=agy_bin,
    )
    if not collection.has_data:
        details = "; ".join(
            f"{name}: {message}"
            for name, message in sorted(collection.errors.items())
        )
        raise UsageImageError(
            f"No usage provider returned data{': ' + details if details else ''}"
        )

    image = render_usage_image(
        collection.gpt,
        collection.deepseek,
        agy_usage=collection.agy,
        gpt_metrics=collection.gpt_metrics,
        updated_at=updated_at,
        design=design,
    )
    return image, collection


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Render GPT, DeepSeek, or AGY usage as a 400x300 PNG.",
    )
    parser.add_argument(
        "--design",
        default=os.getenv("USAGE_IMAGE_DESIGN", "rotate"),
        help=(
            "Visual design name, or rotate for automatic daily rotation "
            "(default: rotate)"
        ),
    )
    parser.add_argument(
        "--list-designs",
        action="store_true",
        help="List registered visual designs and exit",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("api_usage.png"),
        help="PNG output path (default: api_usage.png)",
    )
    parser.add_argument(
        "--provider",
        choices=("both", "gpt", "deepseek", "agy"),
        default="both",
        help="Usage provider to query (default: both)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=10.0,
        help="Per-request timeout in seconds (default: 10)",
    )
    parser.add_argument(
        "--cpa-mgmt-key-file",
        default=os.getenv(
            "CPA_MGMT_KEY_FILE",
            CPA_MGMT_KEY_FILE,
        ),
        help="Fallback CPA management key file",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.list_designs:
        for design in list_designs():
            description = f"\t{design.description}" if design.description else ""
            print(f"{design.name}{description}")
        return 0
    try:
        image, collection = generate_usage_image(
            args.provider,
            timeout=args.timeout,
            cpa_mgmt_key_file=args.cpa_mgmt_key_file,
            design=args.design,
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(image)
    except (OSError, UsageImageError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    for name, message in sorted(collection.errors.items()):
        print(f"warning: {name} unavailable: {message}", file=sys.stderr)
    print(
        f"Rendered {args.output} "
        f"({IMAGE_WIDTH}x{IMAGE_HEIGHT}, {len(image)} bytes)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
