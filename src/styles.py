"""CSS styles for bar-gtk GUI and live Wayland bars."""
import re

from constants import THEME_PALETTES

GUI_CSS = """
:root {
    --semantic-green: #30d158;
    --semantic-yellow: #ffd60a;
    --semantic-red: #ed1c24;
    --arch-sidebar-bg: color-mix(in srgb, var(--window-bg-color) 98%, var(--window-fg-color));
    --cpu-badge-fg: #4cc9f0;
    --cpu-badge-bg: rgba(76, 201, 240, 0.14);
    --gpu-badge-fg: #c77dff;
    --gpu-badge-bg: rgba(199, 125, 255, 0.14);
    --thermal-badge-fg: #ff9f0a;
    --thermal-badge-bg: rgba(255, 159, 10, 0.14);
    --voltage-badge-fg: #ffd60a;
    --voltage-badge-bg: rgba(255, 214, 10, 0.14);
    --live-badge-fg: #30d158;
    --live-badge-bg: rgba(48, 209, 88, 0.14);
    --memory-badge-fg: #5ac8fa;
    --memory-badge-bg: rgba(90, 200, 250, 0.14);
}

/* Window & Background */
window.bar-gtk-win {
    background-color: var(--window-bg-color);
}

/* Header bar */
.main-header,
.sidebar-header {
    background-color: transparent;
    box-shadow: none;
    border-bottom: none;
}

/* Hero Banner */
.hero-box {
    padding: 24px;
    margin-bottom: 16px;
    background: radial-gradient(
        circle at top center,
        color-mix(in srgb, var(--accent-bg-color) 18%, transparent) 0%,
        color-mix(in srgb, var(--accent-bg-color) 5%, transparent) 40%,
        transparent 100%
    );
    border-radius: 24px;
    border: 1px solid color-mix(in srgb, var(--accent-bg-color) 15%, transparent);
}

.hero-icon {
    color: var(--accent-color);
    -gtk-icon-shadow: 0 0 20px color-mix(in srgb, var(--accent-bg-color) 50%, transparent);
}

.hero-title {
    font-size: 30px;
    font-weight: 900;
    letter-spacing: -1.2px;
    color: var(--window-fg-color);
    text-shadow: 0 2px 4px rgba(0, 0, 0, 0.15);
}

.hero-subtitle {
    font-size: 13px;
    font-weight: 700;
    color: color-mix(in srgb, var(--window-fg-color) 62%, transparent);
}

.live-status-pill {
    background-color: color-mix(in srgb, var(--semantic-green) 20%, transparent);
    color: var(--semantic-green);
    border: 1px solid color-mix(in srgb, var(--semantic-green) 40%, transparent);
    border-radius: 14px;
    padding: 4px 12px;
    font-size: 11px;
    font-weight: bold;
    letter-spacing: 0.5px;
    text-transform: uppercase;
}

.live-status-pill.off {
    background-color: color-mix(in srgb, var(--window-fg-color) 8%, transparent);
    color: color-mix(in srgb, var(--window-fg-color) 55%, transparent);
    border-color: color-mix(in srgb, var(--window-fg-color) 16%, transparent);
}

.live-status-pill.failed {
    background-color: color-mix(in srgb, var(--semantic-red) 18%, transparent);
    color: var(--semantic-red);
    border-color: color-mix(in srgb, var(--semantic-red) 40%, transparent);
}

.live-status-pill.warn {
    background-color: color-mix(in srgb, var(--semantic-yellow) 16%, transparent);
    color: var(--semantic-yellow);
    border-color: color-mix(in srgb, var(--semantic-yellow) 38%, transparent);
}

/* Filter & Zone Pills */
.filter-pill {
    border-radius: 16px;
    padding: 4px 12px;
    min-height: 28px;
    font-size: 12px;
    font-weight: 700;
    background-color: color-mix(in srgb, var(--window-fg-color) 5%, transparent);
    color: color-mix(in srgb, var(--window-fg-color) 75%, transparent);
    border: 1px solid color-mix(in srgb, var(--window-fg-color) 10%, transparent);
    transition: all 0.2s ease;
}

.filter-pill:hover {
    background-color: color-mix(in srgb, var(--accent-bg-color) 12%, transparent);
    border-color: color-mix(in srgb, var(--accent-bg-color) 30%, transparent);
}

.filter-pill:checked {
    background-color: color-mix(in srgb, var(--accent-bg-color) 20%, transparent);
    border-color: var(--accent-bg-color);
    color: var(--accent-color);
}

.net-action-btn {
    padding: 4px 14px;
    font-size: 12px;
    font-weight: 700;
    background-color: color-mix(in srgb, var(--window-fg-color) 7%, transparent);
    border: 1px solid color-mix(in srgb, var(--window-fg-color) 10%, transparent);
    transition: all 0.2s ease;
}

.net-action-btn:hover {
    background-color: color-mix(in srgb, var(--accent-bg-color) 16%, transparent);
    border-color: color-mix(in srgb, var(--accent-bg-color) 35%, transparent);
    color: var(--accent-color);
}

.info-chip {
    background-color: color-mix(in srgb, var(--window-fg-color) 5%, transparent);
    color: color-mix(in srgb, var(--window-fg-color) 75%, transparent);
    border: 1px solid color-mix(in srgb, var(--window-fg-color) 8%, transparent);
    border-radius: 10px;
    padding: 4px 10px;
    font-size: 12px;
    font-weight: 600;
    font-variant-numeric: tabular-nums;
}

.dep-warn-chip {
    background-color: color-mix(in srgb, var(--semantic-yellow) 16%, transparent);
    color: var(--semantic-yellow);
    border: 1px solid color-mix(in srgb, var(--semantic-yellow) 38%, transparent);
    border-radius: 10px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 700;
}

.bar-preview-strip {
    background-color: color-mix(in srgb, var(--window-fg-color) 4%, transparent);
    border: 1px solid color-mix(in srgb, var(--window-fg-color) 10%, transparent);
    border-radius: 16px;
    padding: 10px 14px;
    margin-top: 12px;
}

.bar-preview-pill {
    background-color: color-mix(in srgb, var(--accent-bg-color) 14%, transparent);
    color: var(--window-fg-color);
    border: 1px solid color-mix(in srgb, var(--accent-bg-color) 28%, transparent);
    border-radius: 8px;
    padding: 3px 8px;
    font-size: 11.5px;
    font-weight: 700;
}

.log-view {
    font-family: monospace;
    font-size: 12px;
    background-color: color-mix(in srgb, var(--window-fg-color) 2%, transparent);
    color: var(--window-fg-color);
}

.log-view text {
    background-color: transparent;
    color: var(--window-fg-color);
}

/* Category Section Headers */
.section-title-box {
    margin-top: 24px;
    margin-bottom: 12px;
    padding: 0 4px;
}

.section-title-box:first-child {
    margin-top: 0;
}

.section-title-label {
    font-size: 15px;
    font-weight: bold;
    color: var(--window-fg-color);
}

.category-icon {
    color: var(--accent-color);
    margin-right: 8px;
    -gtk-icon-size: 18px;
}

/* Glassmorphic Monitor & Preset Cards */
.monitor-card {
    background-color: color-mix(in srgb, var(--window-fg-color) 3%, transparent);
    background-image: linear-gradient(
        145deg,
        color-mix(in srgb, var(--window-fg-color) 2%, transparent),
        transparent
    );
    border: 1px solid color-mix(in srgb, var(--window-fg-color) 8%, transparent);
    border-radius: 20px;
    padding: 16px;
    transition: all 0.25s cubic-bezier(0.16, 1, 0.3, 1);
    box-shadow: 0 2px 4px rgba(0, 0, 0, 0.03);
}

.monitor-card:hover {
    background-color: color-mix(in srgb, var(--window-fg-color) 6%, transparent);
    border-color: color-mix(in srgb, var(--accent-bg-color) 35%, transparent);
    transform: translateY(-4px);
    box-shadow: 0 8px 16px rgba(0, 0, 0, 0.08);
}

.monitor-name-label {
    font-size: 11px;
    font-weight: 800;
    letter-spacing: 0.5px;
    text-transform: uppercase;
    color: color-mix(in srgb, var(--window-fg-color) 62%, transparent);
}

.monitor-tag-badge {
    font-size: 9.5px;
    font-weight: bold;
    border-radius: 8px;
    padding: 2px 6px;
}

.monitor-tag-badge.system,
.monitor-tag-badge.cpu {
    color: var(--cpu-badge-fg);
    background-color: var(--cpu-badge-bg);
    border: 1px solid color-mix(in srgb, var(--cpu-badge-fg) 40%, transparent);
}

.monitor-tag-badge.perf,
.monitor-tag-badge.gpu {
    color: var(--gpu-badge-fg);
    background-color: var(--gpu-badge-bg);
    border: 1px solid color-mix(in srgb, var(--gpu-badge-fg) 40%, transparent);
}

.monitor-tag-badge.live {
    color: var(--live-badge-fg);
    background-color: var(--live-badge-bg);
    border: 1px solid color-mix(in srgb, var(--live-badge-fg) 40%, transparent);
}

.monitor-value-label {
    font-size: 24px;
    font-weight: 900;
    color: var(--accent-color);
    font-variant-numeric: tabular-nums;
}

.monitor-unit-label {
    font-size: 12px;
    font-weight: bold;
    color: color-mix(in srgb, var(--window-fg-color) 58%, transparent);
    margin-bottom: 3px;
}

.monitor-icon {
    color: color-mix(in srgb, var(--window-fg-color) 58%, transparent);
    margin-right: 6px;
    -gtk-icon-size: 16px;
}

.preset-card-btn {
    border-radius: 16px;
    padding: 14px 16px;
    background-color: color-mix(in srgb, var(--window-fg-color) 3%, transparent);
    border: 1px solid color-mix(in srgb, var(--window-fg-color) 8%, transparent);
    transition: all 0.2s ease;
}

.preset-card-btn:hover {
    background-color: color-mix(in srgb, var(--accent-bg-color) 10%, transparent);
    border-color: color-mix(in srgb, var(--accent-bg-color) 45%, transparent);
}

.preset-card-btn:disabled {
    opacity: 0.52;
}

/* Visual Mini Desktop Canvas */
.tile-canvas-frame {
    background-color: color-mix(in srgb, var(--window-fg-color) 3%, transparent);
    border: 1px solid color-mix(in srgb, var(--window-fg-color) 10%, transparent);
    border-radius: 20px;
    padding: 14px;
}

.tile-canvas-area {
    border-radius: 14px;
    border: 1px solid color-mix(in srgb, var(--window-fg-color) 12%, transparent);
}

.tile-canvas-toolbar {
    background-color: color-mix(in srgb, var(--window-fg-color) 4%, transparent);
    border: 1px solid color-mix(in srgb, var(--window-fg-color) 8%, transparent);
    border-radius: 16px;
    padding: 12px 14px;
}

.shape-pill-btn {
    border-radius: 12px;
    padding: 6px 12px;
    font-size: 12px;
    font-weight: 700;
    background-color: color-mix(in srgb, var(--window-fg-color) 6%, transparent);
    border: 1px solid color-mix(in srgb, var(--window-fg-color) 10%, transparent);
    transition: all 0.16s ease;
}

.shape-pill-btn:hover {
    background-color: color-mix(in srgb, var(--accent-bg-color) 12%, transparent);
    border-color: color-mix(in srgb, var(--accent-bg-color) 45%, transparent);
}

.shape-pill-btn:checked {
    background-color: color-mix(in srgb, var(--accent-bg-color) 20%, transparent);
    border-color: var(--accent-bg-color);
    color: var(--accent-color);
}

.ws-pin-pill {
    border-radius: 12px;
    padding: 5px 10px;
    min-width: 36px;
    min-height: 30px;
    font-size: 12px;
    font-weight: 700;
    font-variant-numeric: tabular-nums;
    background-color: color-mix(in srgb, var(--window-fg-color) 6%, transparent);
    border: 1px solid color-mix(in srgb, var(--window-fg-color) 10%, transparent);
    transition: all 0.16s ease;
}

.ws-pin-pill:hover {
    background-color: color-mix(in srgb, var(--accent-bg-color) 12%, transparent);
    border-color: color-mix(in srgb, var(--accent-bg-color) 45%, transparent);
}

.ws-pin-pill:checked {
    background-color: color-mix(in srgb, var(--accent-bg-color) 20%, transparent);
    border-color: var(--accent-bg-color);
    color: var(--accent-color);
}

/* Navigation & Sidebar */
.sidebar-pane {
    background-color: var(--arch-sidebar-bg);
    border-right: 1px solid color-mix(in srgb, var(--window-fg-color) 5%, transparent);
}

.sidebar-search-wrap {
    padding: 4px 10px 8px 10px;
}

.sidebar-search-wrap entry {
    min-height: 32px;
    border-radius: 10px;
    font-size: 13px;
}

.sidebar-nav-list {
    padding: 2px 8px 8px 8px;
}

.sidebar-section-sep {
    background-color: color-mix(in srgb, var(--window-fg-color) 7%, transparent);
    margin: 6px 6px;
}

.sidebar-nav-btn,
.sidebar-cat-btn {
    border-radius: 10px;
    padding: 8px 10px;
    font-size: 13.5px;
    font-weight: 700;
    transition: all 0.2s ease;
}

.sidebar-nav-btn:hover,
.sidebar-cat-btn:hover {
    background-color: color-mix(in srgb, var(--accent-bg-color) 9%, transparent);
    color: var(--accent-color);
}

.sidebar-nav-btn:hover .sidebar-row-icon,
.sidebar-cat-btn:hover .sidebar-cat-icon {
    color: var(--accent-color);
    opacity: 1.0;
}

.sidebar-nav-btn.active {
    background-color: color-mix(in srgb, var(--accent-bg-color) 14%, transparent);
    color: var(--accent-color);
}

.sidebar-nav-btn.active .sidebar-row-icon {
    color: var(--accent-color);
    opacity: 1.0;
}

.sidebar-row-icon {
    -gtk-icon-size: 18px;
    opacity: 0.78;
}

.sidebar-cat-btn {
    margin-top: 2px;
    color: color-mix(in srgb, var(--window-fg-color) 88%, transparent);
}

.sidebar-cat-btn.has-active {
    color: var(--accent-color);
}

.sidebar-cat-icon {
    -gtk-icon-size: 18px;
    color: var(--accent-color);
    opacity: 0.85;
}

.sidebar-cat-label {
    font-size: 13.5px;
    font-weight: 800;
}

.sidebar-cat-dot {
    min-width: 6px;
    min-height: 6px;
    border-radius: 50%;
    background-color: var(--accent-bg-color);
}

.sidebar-chevron {
    -gtk-icon-size: 14px;
    opacity: 0.55;
}

.sidebar-children-box {
    margin-left: 14px;
    padding-left: 8px;
    margin-top: 2px;
    margin-bottom: 4px;
    border-left: 1px solid color-mix(in srgb, var(--window-fg-color) 9%, transparent);
}

.sidebar-child-btn {
    padding: 6px 10px;
    font-size: 13px;
    font-weight: 600;
}

.sidebar-footer-sep {
    background-color: color-mix(in srgb, var(--window-fg-color) 7%, transparent);
    margin: 4px 12px;
}

.sidebar-pinned-btn {
    border-radius: 10px;
    margin: 4px 8px 10px 8px;
    padding: 8px 10px;
    font-size: 13.5px;
    font-weight: 700;
    transition: all 0.2s ease;
}

.sidebar-pinned-btn:hover {
    background-color: color-mix(in srgb, var(--accent-bg-color) 9%, transparent);
    color: var(--accent-color);
}

.sidebar-pinned-btn:hover .sidebar-row-icon {
    color: var(--accent-color);
    opacity: 1.0;
}

.sidebar-pinned-btn.active {
    background-color: color-mix(in srgb, var(--accent-bg-color) 14%, transparent);
    color: var(--accent-color);
}

.sidebar-pinned-btn.active .sidebar-row-icon {
    color: var(--accent-color);
    opacity: 1.0;
}

.sidebar-pinned-btn.search-match {
    background-color: color-mix(in srgb, var(--accent-bg-color) 16%, transparent);
    border: 1px solid color-mix(in srgb, var(--accent-bg-color) 42%, transparent);
    color: var(--accent-color);
}

.sidebar-pinned-btn.search-match .sidebar-row-icon {
    color: var(--accent-color);
    opacity: 1.0;
}

/* Action Buttons (Floating Pill Feel) */
.preset-btn {
    border-radius: 28px;
    padding: 10px 28px;
    font-weight: 900;
    font-size: 15px;
    transition: all 0.25s cubic-bezier(0.16, 1, 0.3, 1);
    min-height: 44px;
    border: 1px solid transparent;
}

.preset-btn:hover {
    transform: translateY(-2px);
    box-shadow: 0 8px 20px rgba(0, 0, 0, 0.16);
}

.btn-power-saving {
    background-color: color-mix(in srgb, var(--semantic-green) 18%, transparent);
    color: var(--semantic-green);
    border-color: color-mix(in srgb, var(--semantic-green) 40%, transparent);
}

.preset-btn.btn-power-saving:hover {
    background-color: color-mix(in srgb, var(--semantic-green) 30%, transparent);
    border-color: var(--semantic-green);
}

.btn-balance {
    background-color: color-mix(in srgb, var(--semantic-yellow) 18%, transparent);
    color: var(--semantic-yellow);
    border-color: color-mix(in srgb, var(--semantic-yellow) 40%, transparent);
}

.preset-btn.btn-balance:hover {
    background-color: color-mix(in srgb, var(--semantic-yellow) 30%, transparent);
    border-color: var(--semantic-yellow);
}

.btn-max-performance {
    background-color: color-mix(in srgb, var(--semantic-red) 18%, transparent);
    color: var(--semantic-red);
    border-color: color-mix(in srgb, var(--semantic-red) 40%, transparent);
}

.preset-btn.btn-max-performance:hover {
    background-color: color-mix(in srgb, var(--semantic-red) 30%, transparent);
    border-color: var(--semantic-red);
}

.apply-btn {
    background-color: var(--accent-bg-color);
    color: var(--accent-fg-color);
    border-radius: 28px;
    padding: 10px 32px;
    font-weight: 900;
    font-size: 15px;
    min-height: 44px;
    transition: all 0.3s cubic-bezier(0.16, 1, 0.3, 1);
    box-shadow: 0 6px 16px color-mix(in srgb, var(--accent-bg-color) 35%, transparent);
}

.apply-btn:hover {
    background-color: color-mix(in srgb, var(--accent-bg-color) 85%, white);
    transform: translateY(-2px);
    box-shadow: 0 10px 24px color-mix(in srgb, var(--accent-bg-color) 48%, transparent);
}
"""


_HEX_RE = re.compile(r"^#?(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


def _sanitize_hex(color: str | None, fallback: str) -> str:
    s = str(color or "").strip()
    if _HEX_RE.match(s):
        return s if s.startswith("#") else f"#{s}"
    return fallback


def _sanitize_font_family(font_family: str | None) -> str:
    return re.sub(r'["\'{};\\\r\n]', "", str(font_family or "")).strip()


def _contrast_fg(hex_color: str) -> str:
    s = _sanitize_hex(hex_color, "#3584e4").lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    channels = []
    for i in (0, 2, 4):
        c = int(s[i : i + 2], 16) / 255.0
        channels.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    lum = 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]
    return "#111111" if lum > 0.32 else "#ffffff"


def _hex_to_rgba(hex_str: str, alpha: float) -> str:
    s = (hex_str or "#1a1b26").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) != 6:
        return f"rgba(26, 27, 38, {alpha:.2f})"
    try:
        r = int(s[0:2], 16)
        g = int(s[2:4], 16)
        b = int(s[4:6], 16)
        return f"rgba({r}, {g}, {b}, {alpha:.2f})"
    except ValueError:
        return f"rgba(26, 27, 38, {alpha:.2f})"


def _slug_id(raw: str | None, fallback: str) -> str:
    cleaned = "".join(c if c.isalnum() or c in ("-", "_") else "-" for c in str(raw or fallback))
    return cleaned or fallback


_CSS_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_CSS_BLOCK_RE = re.compile(r"([^{}@]+)\{([^{}]*)\}")
_CSS_PROP_RE = re.compile(r"([a-zA-Z-]+)\s*:")
_BAR_ID_RE = re.compile(r"\.bar-id-([A-Za-z0-9_-]+)")
_TILE_ID_RE = re.compile(r"\.tile-id-([A-Za-z0-9_-]+)")
_SPECIFIC_MOD_SEL_RE = re.compile(
    r"\.(?:widget-id-|bar-clock-btn|bar-ws-btn|bar-window-lbl|bar-power-btn|bar-tray-btn|bar-task-btn|bar-dnd-active|bar-muted|bar-low|bar-charging)"
)
_INTERACTIVE_PSEUDO_RE = re.compile(r":(?:hover|active|focus|focus-visible|checked|disabled|backdrop)\b")
_BG_PROPS = {"background", "background-color", "background-image"}
_BORDER_COLOR_PROPS = {"border", "border-color"}
_BORDER_WIDTH_PROPS = {"border", "border-width"}
_RADIUS_PROPS = {
    "border-radius",
    "border-top-left-radius", "border-top-right-radius",
    "border-bottom-left-radius", "border-bottom-right-radius",
}
_PADDING_ALL_PROPS = {"padding", "padding-top", "padding-bottom", "padding-left", "padding-right"}
_PADDING_H_PROPS = {"padding", "padding-left", "padding-right"}
_PADDING_V_PROPS = {"padding", "padding-top", "padding-bottom"}


def analyze_custom_css_conflicts(
    custom_css: str | None,
    bar_id: str | None = None,
    tile_id: str | None = None,
    island_mode: bool = False,
    is_vertical: bool = False,
) -> dict[str, set[str]]:
    """Detect which bar, tile, and preset GUI controls are overridden by active Custom CSS."""
    result: dict[str, set[str]] = {
        "bar": set(),
        "tile": set(),
        "global": set(),
    }
    raw = str(custom_css or "")
    if not raw.strip():
        return result

    clean = _CSS_COMMENT_RE.sub("", raw)
    target_bar_slug = _slug_id(bar_id, "main") if bar_id is not None else None
    target_tile_slug = _slug_id(tile_id, "tile") if tile_id is not None else None

    for m in _CSS_BLOCK_RE.finditer(clean):
        sel_group = m.group(1)
        body = m.group(2)
        props = {pm.group(1).strip().lower() for pm in _CSS_PROP_RE.finditer(body)}
        if not props:
            continue

        for sel in (s.strip() for s in sel_group.split(",") if s.strip()):
            parts = [p for p in re.split(r"[\s>+~]+", sel) if p]
            if not parts:
                continue
            subject = parts[-1]
            # Interactive state rules (e.g. :hover) do not override base Studio properties
            if _INTERACTIVE_PSEUDO_RE.search(subject):
                continue

            # Check bar scoped selectors
            bar_ids_in_sel = _BAR_ID_RE.findall(sel)
            bar_matches = (not bar_ids_in_sel) or (target_bar_slug is None) or (target_bar_slug in bar_ids_in_sel)

            if bar_matches:
                is_popover_contents = "bar-popover" in sel and (subject == "contents" or "bar-popover" in subject)
                is_popover_action = "bar-power-action" in subject
                is_popover = is_popover_contents or is_popover_action
                is_specific_mod = bool(_SPECIFIC_MOD_SEL_RE.search(subject))
                is_bar_shell = (
                    ".bar-shell" in subject
                    or "window.bar-gtk-surface" in subject
                    or (bool(_BAR_ID_RE.search(subject)) and not is_popover and not is_specific_mod)
                )
                is_bar_mod = ".bar-module" in subject and not is_specific_mod and not is_popover
                pad_axis_props = _PADDING_V_PROPS if is_vertical else _PADDING_H_PROPS

                if is_bar_shell:
                    if props & _BG_PROPS:
                        result["bar"].update({"bg_color", "opacity", "color_schemes", "bar_presets"})
                        if not bar_ids_in_sel:
                            result["global"].add("bar_presets")
                    if "opacity" in props:
                        result["bar"].add("opacity")
                    if "color" in props:
                        result["bar"].update({"fg_color", "color_schemes"})
                    if props & _BORDER_COLOR_PROPS:
                        result["bar"].update({"border_color", "border_opacity"})
                    if props & _BORDER_WIDTH_PROPS:
                        result["bar"].add("border_width")
                    if props & _RADIUS_PROPS:
                        result["bar"].add("border_radius")
                    if "box-shadow" in props:
                        result["bar"].add("shadow")
                    if props & pad_axis_props:
                        result["bar"].add("padding_x")
                    if props & {"font", "font-family"}:
                        result["bar"].add("font_family")
                    if props & {"font", "font-size"}:
                        result["bar"].add("font_size")
                    if props & {"font", "font-weight"}:
                        result["bar"].add("font_weight")

                if is_bar_mod:
                    if props & _BG_PROPS:
                        if island_mode:
                            result["bar"].update({"bg_color", "opacity", "color_schemes"})
                        else:
                            result["bar"].update({"module_bg_color", "module_opacity"})
                    if "opacity" in props:
                        result["bar"].add("opacity" if island_mode else "module_opacity")
                    if island_mode:
                        if props & _BORDER_COLOR_PROPS:
                            result["bar"].update({"border_color", "border_opacity"})
                        if props & _BORDER_WIDTH_PROPS:
                            result["bar"].add("border_width")
                        if "box-shadow" in props:
                            result["bar"].add("shadow")
                    if props & _RADIUS_PROPS:
                        result["bar"].add("module_radius")
                    if "color" in props:
                        result["bar"].add("fg_color")

                if is_popover:
                    if is_popover_contents:
                        if props & {"min-width", "width"}:
                            result["bar"].add("menu_width")
                        if props & _PADDING_ALL_PROPS:
                            result["bar"].add("menu_padding")
                        if props & _RADIUS_PROPS:
                            result["bar"].add("menu_radius")
                        if props & {"font", "font-size"}:
                            result["bar"].add("menu_font_size")
                    if is_popover_action and (props & _PADDING_ALL_PROPS):
                        result["bar"].add("menu_item_padding")

            # Check tile scoped selectors (subject must be the tile root card itself)
            tile_ids_in_sel = _TILE_ID_RE.findall(sel)
            tile_matches = (not tile_ids_in_sel) or (target_tile_slug is None) or (target_tile_slug in tile_ids_in_sel)
            is_tile_root = ".tile-card" in subject or (bool(_TILE_ID_RE.search(subject)) and "window." not in subject)

            if tile_matches and is_tile_root:
                if props & _BG_PROPS:
                    result["tile"].update({"bg_color", "opacity", "use_accent_bg", "tile_presets"})
                    if not tile_ids_in_sel:
                        result["global"].add("tile_presets")
                if "opacity" in props:
                    result["tile"].add("opacity")
                if "color" in props:
                    result["tile"].add("fg_color")
                if props & _BORDER_COLOR_PROPS:
                    result["tile"].update({"border_color", "border_opacity"})
                if props & _BORDER_WIDTH_PROPS:
                    result["tile"].add("border_width")
                if props & _RADIUS_PROPS:
                    result["tile"].add("border_radius")
                if "box-shadow" in props:
                    result["tile"].add("shadow")

    return result


def build_theme_css(theme_key: str) -> str:
    palette = THEME_PALETTES.get(theme_key, THEME_PALETTES["default"])
    accent = palette["accent"]

    root_vars = [
        f"--cpu-badge-fg: {palette['cpu_fg']};",
        f"--cpu-badge-bg: {palette['cpu_bg']};",
        f"--gpu-badge-fg: {palette['gpu_fg']};",
        f"--gpu-badge-bg: {palette['gpu_bg']};",
        f"--thermal-badge-fg: {palette['thermal_fg']};",
        f"--thermal-badge-bg: {palette['thermal_bg']};",
        f"--voltage-badge-fg: {palette['voltage_fg']};",
        f"--voltage-badge-bg: {palette['voltage_bg']};",
        f"--live-badge-fg: {palette['live_fg']};",
        f"--live-badge-bg: {palette['live_bg']};",
        f"--memory-badge-fg: {palette['memory_fg']};",
        f"--memory-badge-bg: {palette['memory_bg']};",
    ]
    extra_rules = []
    if theme_key != "default" and accent:
        accent_fg = palette.get("accent_fg", "#ffffff")
        accent_text = palette.get("accent_text") or accent
        root_vars.extend([
            f"--accent-bg-color: {accent};",
            f"--accent-fg-color: {accent_fg};",
            f"--accent-color: {accent_text};",
        ])
        extra_rules.extend([
            ".suggested-action { background-color: var(--accent-bg-color); color: var(--accent-fg-color); }",
            "selection { background-color: var(--accent-bg-color); color: var(--accent-fg-color); }",
        ])
    return ":root {\n    " + "\n    ".join(root_vars) + "\n}\n" + "\n".join(extra_rules)


def build_bar_css(bar: dict, theme_key: str = "default") -> str:
    """Generate scoped GTK4 CSS for one live Wayland bar window."""
    bar_id = _slug_id(bar.get("id"), "main")
    scope = f"window.bar-id-{bar_id}"

    opacity = max(0.0, min(1.0, float(bar.get("opacity", 0.90))))
    mod_opacity = max(0.0, min(1.0, float(bar.get("module_opacity", 0.06))))
    border_opacity = max(0.0, min(1.0, float(bar.get("border_opacity", 0.14))))
    bg_rgba = _hex_to_rgba(bar.get("bg_color", "#1a1b26"), opacity)
    mod_bg_rgba = _hex_to_rgba(bar.get("module_bg_color", "#ffffff"), mod_opacity)
    fg_color = _sanitize_hex(bar.get("fg_color"), "#eceff4")
    border_rgba = _hex_to_rgba(bar.get("border_color", "#ffffff"), border_opacity)
    border_w = max(0, int(bar.get("border_width", 1)))
    radius = max(0, int(bar.get("border_radius", 14)))
    mod_radius = max(0, int(bar.get("module_radius", 10)))
    font_size = max(9, int(bar.get("font_size", 13)))
    font_weight = max(400, min(900, int(bar.get("font_weight", 700))))
    icon_size = max(12, int(bar.get("icon_size", 16)))
    menu_width = max(160, min(420, int(bar.get("menu_width", 220))))
    menu_padding = max(6, min(28, int(bar.get("menu_padding", 14))))
    menu_radius = max(0, min(32, int(bar.get("menu_radius", 16))))
    menu_font_size = max(10, min(20, int(bar.get("menu_font_size", 13))))
    menu_item_pad = max(4, min(16, int(bar.get("menu_item_padding", 8))))
    padding_x = max(0, int(bar.get("padding_x", 12)))
    island_mode = bool(bar.get("island_mode", False))
    shadow_on = bool(bar.get("shadow", True))
    font_family = _sanitize_font_family(bar.get("font_family"))

    if bar.get("sync_accent", True):
        pal = THEME_PALETTES.get(theme_key, THEME_PALETTES["default"])
        accent = pal["accent"] or "var(--accent-bg-color, #3584e4)"
        accent_fg = pal.get("accent_fg") or "var(--accent-fg-color, #ffffff)"
    else:
        accent = _sanitize_hex(bar.get("custom_accent"), "#3584e4")
        accent_fg = _contrast_fg(accent)

    is_vertical = str(bar.get("edge", "top")).lower() in ("left", "right")
    shell_pad = f"{padding_x}px 3px" if is_vertical else f"3px {padding_x}px"

    font_rule = f'font-family: "{font_family}", sans-serif;' if font_family else ""
    shadow_rule = "0 4px 16px rgba(0, 0, 0, 0.28)" if shadow_on else "none"

    if island_mode:
        shell_bg = "transparent"
        shell_border = "none"
        shell_shadow = "none"
        mod_bg = bg_rgba
        mod_border = f"{border_w}px solid {border_rgba}" if border_w > 0 else "none"
        mod_shadow = shadow_rule
        btn_hover_bg = f"color-mix(in srgb, {fg_color} 14%, {bg_rgba})"
        power_hover_bg = f"color-mix(in srgb, #ff3b30 22%, {bg_rgba})"
    else:
        shell_bg = bg_rgba
        shell_border = f"{border_w}px solid {border_rgba}" if border_w > 0 else "none"
        shell_shadow = shadow_rule
        mod_bg = mod_bg_rgba if mod_opacity > 0.0 else "transparent"
        mod_border = "none"
        mod_shadow = "none"
        btn_hover_bg = f"color-mix(in srgb, {fg_color} 14%, transparent)"
        power_hover_bg = "rgba(255, 59, 48, 0.16)"

    css = f"""
{scope} {{
    background-color: transparent;
    color: {fg_color};
    font-size: {font_size}px;
    font-weight: {font_weight};
    {font_rule}
}}

{scope} .bar-shell {{
    background-color: {shell_bg};
    border: {shell_border};
    border-radius: {radius}px;
    box-shadow: {shell_shadow};
    padding: {shell_pad};
}}

{scope} .bar-module {{
    background-color: {mod_bg};
    border: {mod_border};
    border-radius: {mod_radius}px;
    box-shadow: {mod_shadow};
    padding: 2px 9px;
    color: inherit;
    font-variant-numeric: tabular-nums;
}}

{scope} .bar-module image {{
    -gtk-icon-size: {icon_size}px;
}}

{scope} .bar-btn {{
    background-color: {mod_bg};
    border: {mod_border};
    color: inherit;
    border-radius: {mod_radius}px;
    box-shadow: {mod_shadow};
    outline: none;
    padding: 3px 9px;
    min-height: 22px;
    min-width: 22px;
    font-weight: inherit;
    transition: all 0.16s ease;
}}

{scope} .bar-btn:hover {{
    background-color: {btn_hover_bg};
}}

{scope} menubutton.bar-btn > button,
{scope} menubutton.bar-btn > button:hover,
{scope} menubutton.bar-btn > button:active,
{scope} menubutton.bar-btn > button:checked,
{scope} menubutton.bar-btn > button:focus {{
    background: none;
    background-color: transparent;
    border: none;
    box-shadow: none;
    outline: none;
    padding: 0;
    margin: 0;
    min-height: 0;
    min-width: 0;
    color: inherit;
}}

{scope} .bar-ws-box {{
    padding: 2px 4px;
}}

{scope} .bar-ws-btn {{
    background-color: transparent;
    color: inherit;
    opacity: 0.62;
    border: none;
    border-radius: {max(6, mod_radius - 2)}px;
    padding: 2px 9px;
    min-height: 22px;
    min-width: 24px;
    font-weight: 800;
    font-variant-numeric: tabular-nums;
    transition: all 0.16s ease;
}}

{scope} .bar-ws-btn:hover {{
    background-color: color-mix(in srgb, {fg_color} 12%, transparent);
    color: inherit;
    opacity: 1.0;
}}

{scope} .bar-ws-btn.occupied {{
    color: inherit;
    opacity: 1.0;
}}

{scope} .bar-ws-btn.active {{
    background-color: {accent};
    color: {accent_fg};
    opacity: 1.0;
}}

{scope} .bar-ws-btn.urgent {{
    background-color: #ff3b30;
    color: #ffffff;
    opacity: 1.0;
}}

{scope} .bar-clock-btn {{
    font-weight: 800;
    font-variant-numeric: tabular-nums;
    outline: none;
}}

{scope} .bar-window-lbl {{
    font-weight: 600;
    color: inherit;
    opacity: 0.88;
}}

{scope} .bar-muted {{
    color: #ff3b30;
}}

{scope} .bar-low {{
    color: #ff3b30;
}}

{scope} .bar-charging {{
    color: #30d158;
}}

{scope} separator.bar-separator {{
    background-color: color-mix(in srgb, {fg_color} 22%, transparent);
    min-width: 1px;
    min-height: 1px;
}}

{scope} .bar-power-btn:hover {{
    color: #ff3b30;
    background-color: {power_hover_bg};
}}

{scope} .bar-tray-box {{
    padding: 2px 4px;
}}

{scope} .bar-tray-btn {{
    background-color: transparent;
    border: none;
    box-shadow: none;
    padding: 3px 6px;
    min-height: 24px;
    min-width: 28px;
}}

{scope} .bar-tray-btn:hover {{
    background-color: color-mix(in srgb, {fg_color} 14%, transparent);
}}

{scope} .bar-tray-mono {{
    filter: grayscale(100%) contrast(1.1);
}}

{scope} .bar-dnd-active {{
    color: {accent};
}}

{scope} .bar-task-box {{
    padding: 2px 4px;
}}

{scope} .bar-task-btn {{
    background-color: transparent;
    border: none;
    box-shadow: none;
    padding: 2px 7px;
    min-height: 22px;
    min-width: 24px;
    border-radius: {max(6, mod_radius - 2)}px;
}}

{scope} .bar-task-btn:hover {{
    background-color: color-mix(in srgb, {fg_color} 14%, transparent);
}}

{scope} .bar-task-btn.active {{
    background-color: color-mix(in srgb, {accent} 24%, transparent);
    border-bottom: 2px solid {accent};
}}

{scope} popover.bar-popover contents {{
    background-color: var(--popover-bg-color, #242424);
    color: var(--popover-fg-color, #ffffff);
    border-radius: {menu_radius}px;
    padding: {menu_padding}px;
    min-width: {menu_width}px;
    font-size: {menu_font_size}px;
    border: 1px solid color-mix(in srgb, currentColor 10%, transparent);
}}

{scope} .bar-popover-title {{
    font-size: {menu_font_size + 1}px;
    font-weight: 800;
    margin-bottom: 6px;
}}

{scope} .bar-popover-sub {{
    font-size: {max(10, menu_font_size - 1)}px;
    opacity: 0.68;
}}

{scope} .bar-power-action {{
    border-radius: {max(6, menu_radius - 6)}px;
    padding: {menu_item_pad}px {menu_item_pad + 4}px;
    font-size: {menu_font_size}px;
    font-weight: 700;
}}

{scope} .bar-power-action.destructive:hover {{
    background-color: rgba(255, 59, 48, 0.18);
    color: #ff3b30;
}}

{scope} .qs-tile-btn {{
    border-radius: {max(10, menu_radius - 2)}px;
    padding: {menu_item_pad + 2}px {menu_item_pad + 4}px;
    background-color: color-mix(in srgb, currentColor 8%, transparent);
    border: 1px solid color-mix(in srgb, currentColor 8%, transparent);
    font-size: {menu_font_size}px;
    font-weight: 700;
    transition: all 0.16s ease;
}}

{scope} .qs-tile-btn:hover {{
    background-color: color-mix(in srgb, currentColor 14%, transparent);
}}

{scope} .qs-tile-btn:checked {{
    background-color: {accent};
    color: {accent_fg};
    border-color: {accent};
}}

{scope} .qs-header-btn {{
    border-radius: 999px;
    padding: 6px;
    min-width: 30px;
    min-height: 30px;
    background-color: color-mix(in srgb, currentColor 8%, transparent);
}}

{scope} .qs-header-btn:hover {{
    background-color: color-mix(in srgb, currentColor 16%, transparent);
}}

{scope} .qs-header-btn:checked {{
    background-color: {accent};
    color: {accent_fg};
}}

{scope} .qs-slider-row {{
    padding: 2px 0px;
}}

{scope} .qs-sub-lbl {{
    font-size: {max(9, menu_font_size - 2)}px;
    opacity: 0.72;
    font-weight: 600;
}}
"""
    return css


def build_tile_css(tile: dict, theme_key: str = "default") -> str:
    """Generate scoped GTK4 CSS for one wallpaper widget."""
    tile_id = _slug_id(tile.get("id"), "tile")
    scope = f".tile-card.tile-id-{tile_id}"

    opacity = max(0.0, min(1.0, float(tile.get("opacity", 0.84))))
    border_opacity = max(0.0, min(1.0, float(tile.get("border_opacity", 0.14))))
    fg_color = _sanitize_hex(tile.get("fg_color"), "#eceff4")
    border_rgba = _hex_to_rgba(tile.get("border_color", "#ffffff"), border_opacity)
    border_w = max(0, int(tile.get("border_width", 1)))
    shape = str(tile.get("shape", "square")).lower()
    if shape in ("circle", "pill"):
        radius = 9999
    else:
        radius = max(0, int(tile.get("border_radius", 20)))
    pad_rule = "20px" if shape == "circle" else ("12px 26px" if shape == "pill" else "16px 18px")
    shadow_on = bool(tile.get("shadow", True))
    use_accent_bg = bool(tile.get("use_accent_bg", False))

    if tile.get("sync_accent", True):
        pal = THEME_PALETTES.get(theme_key, THEME_PALETTES["default"])
        accent = pal["accent"] or "var(--accent-bg-color, #3584e4)"
        accent_fg = pal.get("accent_fg") or "var(--accent-fg-color, #ffffff)"
    else:
        accent = _sanitize_hex(tile.get("custom_accent"), "#3584e4")
        accent_fg = _contrast_fg(accent)

    if use_accent_bg:
        if accent.startswith("var("):
            bg_rgba = f"color-mix(in srgb, {accent} {int(round(opacity * 100))}%, transparent)"
        else:
            bg_rgba = _hex_to_rgba(accent, opacity)
        effective_fg = accent_fg
    else:
        bg_rgba = _hex_to_rgba(tile.get("bg_color", "#1a1b26"), opacity)
        effective_fg = fg_color

    accent_or_fg = effective_fg if use_accent_bg else accent
    hosted_active_bg = f"color-mix(in srgb, {effective_fg} 24%, transparent)" if use_accent_bg else accent
    hosted_active_fg = effective_fg if use_accent_bg else accent_fg
    shadow_rule = "0 8px 26px rgba(0, 0, 0, 0.28)" if shadow_on else "none"
    border_rule = f"{border_w}px solid {border_rgba}" if border_w > 0 else "none"
    text_shadow_rule = "\n    text-shadow: 0 1px 4px rgba(0, 0, 0, 0.72);" if opacity <= 0.15 else ""

    css = f"""
window.bar-gtk-tile-surface,
window.bar-gtk-tile-surface.background {{
    background-color: transparent;
    background-image: none;
    box-shadow: none;
}}

{scope} {{
    background-color: {bg_rgba};
    border: {border_rule};
    border-radius: {radius}px;
    box-shadow: {shadow_rule};
    padding: {pad_rule};
    color: {effective_fg};{text_shadow_rule}
    transition: all 0.2s ease;
}}

{scope}.clickable:hover {{
    border-color: color-mix(in srgb, {accent_or_fg} 78%, transparent);
}}

{scope} .tile-header {{
    font-size: 11px;
    font-weight: 800;
    letter-spacing: 0.4px;
    text-transform: uppercase;
    color: inherit;
    opacity: 0.62;
}}

{scope}.shape-circle .tile-header,
{scope}.shape-square .tile-header {{
    font-size: 10.5px;
    letter-spacing: 0.3px;
}}

{scope} .tile-icon {{
    color: {accent_or_fg};
    -gtk-icon-size: 18px;
}}

{scope} .tile-hero-icon {{
    color: {accent_or_fg};
    -gtk-icon-size: 42px;
}}

{scope} .tile-hero-value {{
    font-size: 38px;
    font-weight: 900;
    letter-spacing: -1.2px;
    color: inherit;
    font-variant-numeric: tabular-nums;
}}

{scope}.shape-circle .tile-hero-value {{
    font-size: 30px;
}}

{scope}.shape-pill .tile-hero-value {{
    font-size: 26px;
}}

{scope} .tile-big-value {{
    font-size: 24px;
    font-weight: 900;
    color: inherit;
    font-variant-numeric: tabular-nums;
}}

{scope}.shape-circle .tile-big-value {{
    font-size: 18px;
}}

{scope}.shape-pill .tile-big-value {{
    font-size: 18px;
}}

{scope} .tile-subtitle {{
    font-size: 12.5px;
    font-weight: 600;
    color: inherit;
    opacity: 0.76;
}}

{scope} .tile-note-body {{
    font-size: 13px;
    font-weight: 500;
    color: inherit;
    opacity: 0.90;
}}

{scope} .tile-metric-lbl {{
    font-size: 12px;
    font-weight: 700;
    color: inherit;
    opacity: 0.85;
    font-variant-numeric: tabular-nums;
}}

{scope} progressbar.tile-bar {{
    min-height: 7px;
}}

{scope} progressbar.tile-bar trough {{
    border-radius: 4px;
    min-height: 7px;
    background-color: color-mix(in srgb, {effective_fg} 14%, transparent);
    border: none;
}}

{scope} progressbar.tile-bar progress {{
    border-radius: 4px;
    min-height: 7px;
    background-color: {accent_or_fg};
    border: none;
}}

{scope} progressbar.tile-bar.low progress {{
    background-color: #30d158;
}}

{scope} progressbar.tile-bar.medium progress {{
    background-color: #ffd60a;
}}

{scope} progressbar.tile-bar.high progress {{
    background-color: #ff3b30;
}}

{scope} .tile-action-btn {{
    background-color: color-mix(in srgb, {effective_fg} 12%, transparent);
    color: inherit;
    border: none;
    border-radius: 10px;
    padding: 6px 12px;
    font-weight: 700;
    transition: all 0.16s ease;
}}

{scope} .tile-action-btn:hover {{
    background-color: color-mix(in srgb, {accent_or_fg} 30%, transparent);
}}

/* Hosted Bar Module styling inside wallpaper tiles */
window.tile-id-{tile_id} .bar-module,
window.tile-id-{tile_id} .bar-btn {{
    background-color: color-mix(in srgb, {effective_fg} 8%, transparent);
    color: inherit;
    border: none;
    outline: none;
    border-radius: 10px;
    padding: 4px 10px;
    min-height: 22px;
    min-width: 22px;
    font-weight: 700;
    font-variant-numeric: tabular-nums;
    transition: all 0.16s ease;
}}

window.tile-id-{tile_id} .bar-module image {{
    -gtk-icon-size: 16px;
}}

window.tile-id-{tile_id} .bar-btn:hover {{
    background-color: color-mix(in srgb, {effective_fg} 16%, transparent);
}}

window.tile-id-{tile_id} menubutton.bar-btn > button,
window.tile-id-{tile_id} menubutton.bar-btn > button:hover,
window.tile-id-{tile_id} menubutton.bar-btn > button:active,
window.tile-id-{tile_id} menubutton.bar-btn > button:checked,
window.tile-id-{tile_id} menubutton.bar-btn > button:focus {{
    background: none;
    background-color: transparent;
    border: none;
    box-shadow: none;
    outline: none;
    padding: 0;
    margin: 0;
    min-height: 0;
    min-width: 0;
    color: inherit;
}}

window.tile-id-{tile_id} .bar-ws-box,
window.tile-id-{tile_id} .bar-tray-box,
window.tile-id-{tile_id} .bar-task-box {{
    padding: 2px 4px;
}}

window.tile-id-{tile_id} .bar-ws-btn {{
    background-color: transparent;
    color: inherit;
    opacity: 0.72;
    border: none;
    border-radius: 8px;
    padding: 3px 8px;
    min-height: 22px;
    min-width: 24px;
    font-weight: 800;
}}

window.tile-id-{tile_id} .bar-task-btn,
window.tile-id-{tile_id} .bar-tray-btn {{
    background-color: transparent;
    color: inherit;
    opacity: 1.0;
    border: none;
    border-radius: 8px;
    padding: 3px 8px;
    min-height: 22px;
    min-width: 24px;
    font-weight: 800;
}}

window.tile-id-{tile_id} .bar-clock-btn {{
    font-weight: 800;
    font-variant-numeric: tabular-nums;
    outline: none;
}}

window.tile-id-{tile_id} .bar-window-lbl {{
    font-weight: 600;
    color: inherit;
    opacity: 0.88;
}}

window.tile-id-{tile_id} separator.bar-separator {{
    background-color: color-mix(in srgb, {effective_fg} 22%, transparent);
    min-width: 1px;
    min-height: 1px;
}}

window.tile-id-{tile_id} .bar-power-btn:hover {{
    color: #ff3b30;
    background-color: rgba(255, 59, 48, 0.16);
}}

window.tile-id-{tile_id} .bar-ws-btn:hover,
window.tile-id-{tile_id} .bar-task-btn:hover,
window.tile-id-{tile_id} .bar-tray-btn:hover {{
    background-color: color-mix(in srgb, {effective_fg} 14%, transparent);
    opacity: 1.0;
}}

window.tile-id-{tile_id} .bar-ws-btn.occupied {{
    opacity: 1.0;
}}

window.tile-id-{tile_id} .bar-ws-btn.active,
window.tile-id-{tile_id} .bar-task-btn.active {{
    background-color: {hosted_active_bg};
    color: {hosted_active_fg};
    opacity: 1.0;
}}

window.tile-id-{tile_id} .bar-ws-btn.urgent {{
    background-color: #ff3b30;
    color: #ffffff;
    opacity: 1.0;
}}

window.tile-id-{tile_id} .bar-tray-mono {{
    filter: grayscale(100%) contrast(1.1);
}}

window.tile-id-{tile_id} .bar-dnd-active {{
    color: {accent_or_fg};
}}

window.tile-id-{tile_id} .bar-low,
window.tile-id-{tile_id} .bar-muted {{
    color: #ff3b30;
}}

window.tile-id-{tile_id} .bar-charging {{
    color: #30d158;
}}

window.tile-id-{tile_id} popover.bar-popover contents {{
    background-color: var(--popover-bg-color, #242424);
    color: var(--popover-fg-color, #ffffff);
    border-radius: 14px;
    padding: 12px;
    min-width: 220px;
    border: 1px solid color-mix(in srgb, currentColor 10%, transparent);
}}

window.tile-id-{tile_id} .bar-popover-title {{
    font-size: 14px;
    font-weight: 800;
    margin-bottom: 6px;
}}

window.tile-id-{tile_id} .bar-popover-sub {{
    font-size: 12px;
    opacity: 0.68;
}}

window.tile-id-{tile_id} .bar-power-action {{
    border-radius: 8px;
    padding: 8px 12px;
    font-size: 13px;
    font-weight: 700;
}}

window.tile-id-{tile_id} .bar-power-action.destructive:hover {{
    background-color: rgba(255, 59, 48, 0.18);
    color: #ff3b30;
}}

window.tile-id-{tile_id} .qs-tile-btn {{
    border-radius: 10px;
    padding: 8px 10px;
    background-color: color-mix(in srgb, currentColor 8%, transparent);
    border: 1px solid color-mix(in srgb, currentColor 8%, transparent);
    font-weight: 700;
}}

window.tile-id-{tile_id} .qs-tile-btn:hover {{
    background-color: color-mix(in srgb, currentColor 14%, transparent);
}}

window.tile-id-{tile_id} .qs-tile-btn:checked {{
    background-color: {accent};
    color: {accent_fg};
    border-color: {accent};
}}

window.tile-id-{tile_id} .qs-header-btn {{
    border-radius: 999px;
    padding: 6px;
    min-width: 30px;
    min-height: 30px;
    background-color: color-mix(in srgb, currentColor 8%, transparent);
}}

window.tile-id-{tile_id} .qs-header-btn:hover {{
    background-color: color-mix(in srgb, currentColor 16%, transparent);
}}

window.tile-id-{tile_id} .qs-header-btn:checked {{
    background-color: {accent};
    color: {accent_fg};
}}

window.tile-id-{tile_id} .qs-slider-row {{
    padding: 2px 0px;
}}

window.tile-id-{tile_id} .qs-sub-lbl {{
    font-size: 11px;
    opacity: 0.72;
    font-weight: 600;
}}
"""
    return css
