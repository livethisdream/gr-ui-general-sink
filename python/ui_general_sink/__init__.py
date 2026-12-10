"""
gr-ui-general-sink: a signal analyzer-style Qt GUI sink with flexible input
interpretation, a general X axis, editable labels and markers.
"""

from .plot_widget import GeneralPlot
from .general_sink import general_sink
from .processing import TraceProcessor

# Backward-compatible alias for the block's original name
labeled_time_sink = general_sink

__all__ = ["general_sink", "GeneralPlot", "TraceProcessor", "labeled_time_sink"]
