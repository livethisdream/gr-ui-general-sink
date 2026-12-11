# Copyright 2026 Neil Rogers
# SPDX-License-Identifier: GPL-3.0-or-later
"""
gr-ui-general-sink: a signal analyzer-style GUI sink with flexible input
interpretation, a general X axis, editable labels and markers.

Importing the package does not load Qt; GeneralPlot (the Qt widget) is
imported on first use.
"""

__version__ = "0.3.0"

from .general_sink import general_sink
from .processing import TraceProcessor
from .view_model import ViewModel

# Backward-compatible alias for the block's original name
labeled_time_sink = general_sink

__all__ = ["__version__", "general_sink", "GeneralPlot", "TraceProcessor",
           "ViewModel", "labeled_time_sink"]


def __getattr__(name):
    if name == "GeneralPlot":
        from .plot_widget import GeneralPlot
        return GeneralPlot
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
