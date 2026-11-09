# MultiFox dark design system (2026-11-09 premium redesign).
#
# Dark theme is the default. One accent — fox orange, brightened so it
# reads on dark surfaces — is used only on things you can press. State
# is carried by tinted inks (violet = live, green = ok, red = error,
# amber = warning), each with a dark wash for fills. Text stays light
# neutral; surfaces step down in lightness: page < raised card <
# elevated popover < sunk well. Every key here is referenced by the
# desktop UI and mirrored by the web panel's :root tokens in
# src/web/index.html — keep the two in sync.
COLORS = {
    # Page and surfaces (dark)
    "bg": "#0D1117",
    "card_bg": "#151B23",
    "paper_sunk": "#0A0E13",
    "surface_hover": "#1C242F",
    "surface_elevated": "#1E2733",
    "card_border": "#26303D",
    "rule_strong": "#3B4757",
    "border": "#26303D",
    # Text
    "text_main": "#E8EDF3",
    "text_sub": "#A6B0BF",
    "text_dim": "#7B8694",
    "input_bg": "#1A212B",
    # Sidebar (deeper than the page, green-black)
    "sidebar": "#0A0E12",
    "cover_deep": "#06090C",
    "cover_ink": "#E8EDF3",
    "cover_muted": "#8B96A5",
    "log_bg": "#06090C",
    # Action: fox orange (brightened for dark surfaces)
    "accent": "#ED5F14",
    "accent_hover": "#C94E0C",
    "accent_soft": "#33200F",
    "accent_text": "#FF8A4C",
    # Stop: raised neutral, not red — stopping is routine, not destructive.
    "ink_button": "#2B3442",
    # State inks and washes
    "live": "#A78BFA",
    "card_hover": "#241D3D",
    "card_selected_bg": "#1B2531",
    "card_selected_border": "#4A5A6E",
    "success": "#34D399",
    "success_tint": "#0F2A1E",
    "error": "#F87171",
    "error_tint": "#33161A",
    "delete_hover": "#DC2626",
    "warning": "#FBBF24",
    "warn_tint": "#2A2110",
    "warn_text": "#FCD34D",
    "cover_line": "#232D3A",
    "scrollbar_bg": "#0D1117",
    "scrollbar_grab": "#3B4757",
    # Component helpers
    "chip_bg": "#1E2733",
    "focus_ring": "#ED5F14",
    "chrome": "#5EC99A",
}

# Families registered in configure_page; Flutter needs one file per weight.
FONT = "Be Vietnam Pro"
FONT_MEDIUM = "Be Vietnam Pro Medium"
FONT_SEMIBOLD = "Be Vietnam Pro SemiBold"
FONT_BOLD = "Be Vietnam Pro Bold"
FONT_DATA = "JetBrains Mono"

# Spacing scale (px) — use these, not one-off numbers, in components.
SPACING = {"xs": 4, "sm": 8, "md": 12, "lg": 16, "xl": 24, "xxl": 32}

# Corner radii (px) by surface size.
RADII = {"chip": 6, "control": 10, "card": 12, "dialog": 16, "pill": 999}

# Type scale: (size px, weight, line height). Mono is for machine values
# (proxy, IP, timezone, locale, keys, hashes); sans for human language.
TYPE = {
    "headline": (26, "bold"),
    "title": (19, "bold"),
    "section": (15, "semibold"),
    "body": (14, "regular"),
    "body_strong": (14, "semibold"),
    "label": (12.5, "semibold"),
    "caption": (12, "regular"),
    "data": (12.5, "mono"),
    "data_minor": (11.5, "mono"),
}
