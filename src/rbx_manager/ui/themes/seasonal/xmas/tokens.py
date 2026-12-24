"""Christmas ("Holiday") skin color palette and dark-mode overrides."""

from __future__ import annotations

XMAS_RED = "#B8323A"
XMAS_RED_HOVER = "#9E2930"
XMAS_BURGUNDY = "#8E2A35"
XMAS_BURGUNDY_HOVER = "#78222C"
XMAS_GOLD = "#C9963B"
XMAS_GOLD_HOVER = "#B58430"
XMAS_GOLD_TEXT = "#141A17"
XMAS_SEG_BG = "#1B2B25"
XMAS_GREEN = "#2E7D52"
XMAS_GREEN_HOVER = "#266B46"
XMAS_ICE = "#2F5266"
XMAS_ICE_HOVER = "#274557"
XMAS_ICE_FG = "#BFE3F2"
SNOW = "#F7FBFF"
SNOW_SHADE = "#D9E6EE"
XMAS_CHIP_RUN_BORDER = "#22C55E"
XMAS_CHIP_IDL_BORDER = "#3B6475"
XMAS_CHIP_LCH_BORDER = "#C9963B"
XMAS_CHIP_ERR_BORDER = "#B8323A"

XMAS_DARK_OVERRIDES: dict[str, str] = {
    "BG": "#0F1916",
    "SIDE": "#0F1916",
    "CARD": "#14221D",
    "CARD_2": "#1A2B25",
    "HOVER": "#20362E",
    "BORDER": "#2B4239",
    "TEXT": "#F1F5F2",
    "TEXT_DIM": "#9FB5AA",
    "TIME_TEXT": "#7C978B",
    "CHIP_BLUE_BG": "#163042",
    "CHIP_CYAN_BG": "#15303F",
    "CHIP_PURPLE_BG": "#261E3C",
    "CHIP_TEAL_BG": "#123228",
    "CHIP_RUN_BG": "#123A25",
    "CHIP_RUN_FG": "#4ADE80",
    "CHIP_LCH_BG": "#3A2A10",
    "CHIP_LCH_FG": "#F2B33D",
    "CHIP_ERR_BG": "#3A1515",
    "CHIP_ERR_FG": "#F87171",
    "CHIP_IDL_BG": "#1C3340",
    "CHIP_IDL_FG": "#BFE3F2",
}

XMAS_ACCENTS: dict[str, str] = {
    "primary": XMAS_RED,
    "danger": XMAS_RED,
    "launch": XMAS_GREEN,
    "rejoin": XMAS_ICE,
    "hop": XMAS_BURGUNDY,
    "segment_selected": XMAS_GOLD,
    "segment_selected_text": XMAS_GOLD_TEXT,
    "nav_active": XMAS_RED,
}

XMAS_ACCENT_HOVERS: dict[str, str] = {
    "primary": XMAS_RED_HOVER,
    "danger": XMAS_RED_HOVER,
    "launch": XMAS_GREEN_HOVER,
    "rejoin": XMAS_ICE_HOVER,
    "hop": XMAS_BURGUNDY_HOVER,
    "segment_selected": XMAS_GOLD_HOVER,
    "nav_active": XMAS_RED_HOVER,
}

XMAS_EXTRA_TOKENS: dict[str, str] = {
    "seg_bg": XMAS_SEG_BG,
    "gold_text": XMAS_GOLD_TEXT,
    "gold": XMAS_GOLD,
    "ice": XMAS_ICE,
    "ice_hover": XMAS_ICE_HOVER,
    "ice_fg": XMAS_ICE_FG,
    "burgundy": XMAS_BURGUNDY,
    "burgundy_hover": XMAS_BURGUNDY_HOVER,
    "red": XMAS_RED,
    "red_hover": XMAS_RED_HOVER,
    "snow": SNOW,
    "chip_run_border": XMAS_CHIP_RUN_BORDER,
    "chip_lch_border": XMAS_CHIP_LCH_BORDER,
    "chip_err_border": XMAS_CHIP_ERR_BORDER,
    "chip_idl_border": XMAS_CHIP_IDL_BORDER,
    "launch_divider": "#236140",
    "add_border": "#CE4B53",
    "rejoin_border": "#46728A",
    "hop_border": "#A8444B",
    "table_hdr_bg": "#1A2C26",
}
