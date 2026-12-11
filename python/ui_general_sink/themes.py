#!/usr/bin/env python3
# Copyright 2026 Neil Rogers
# SPDX-License-Identifier: GPL-3.0-or-later
"""
Color themes shared by every General Sink front end (Qt and web), so both
draw the same colors. Pure data: no GUI toolkit.
"""

THEMES = ("auto", "light", "dark")

# Curve colors follow the stock GNU Radio Qt sinks (blue, red, green, black,
# cyan, magenta, yellow, dark red, dark green, dark blue); the dark theme uses
# brighter versions so they read on black.
THEME = {
    "light": {
        "bg": (255, 255, 255), "fg": (0, 0, 0), "axis": (40, 40, 40),
        "curves": [(0, 0, 255), (255, 0, 0), (0, 128, 0), (0, 0, 0),
                   (0, 160, 160), (190, 0, 190), (200, 170, 0), (128, 0, 0),
                   (0, 100, 0), (0, 0, 128)],
        "markers": [(205, 125, 0), (190, 0, 190), (0, 140, 120), (90, 90, 90)],
        "trigger": (110, 160, 0),
        "traces": [(0, 0, 0), (120, 0, 180), (0, 120, 190), (0, 120, 60)],
        "label_fill": (255, 255, 255, 210), "dot_edge": (255, 255, 255),
        "status": {"stop": "#c02020", "ok": "#1a8a3a", "wait": "#a87000"},
    },
    "dark": {
        "bg": (0, 0, 0), "fg": (220, 220, 220), "axis": (160, 160, 160),
        "curves": [(90, 150, 255), (255, 70, 70), (80, 220, 80), (240, 240, 240),
                   (0, 220, 220), (255, 90, 255), (255, 230, 60), (200, 80, 80),
                   (80, 170, 80), (120, 120, 255)],
        "markers": [(255, 200, 0), (255, 80, 255), (80, 255, 120), (255, 255, 255)],
        "trigger": (180, 255, 0),
        "traces": [(255, 255, 255), (255, 150, 40), (120, 200, 255), (200, 255, 80)],
        "label_fill": (0, 0, 0, 160), "dot_edge": (0, 0, 0),
        "status": {"stop": "#e05050", "ok": "#50d070", "wait": "#e0c040"},
    },
}


def marker_color(theme, n):
    """Color of marker n; marker 0 is the sink's trigger line."""
    th = THEME[theme]
    if n == 0:
        return th["trigger"]
    return th["markers"][(n - 1) % len(th["markers"])]


def trace_color(theme, n):
    th = THEME[theme]
    return th["traces"][(n - 1) % len(th["traces"])]


def curve_color(theme, k):
    c = THEME[theme]["curves"]
    return c[k % len(c)]
