"""
gr-ui-general-sink: Qt GUI sinks with editable axis labels and a general X axis.
"""

from .general_sink import general_sink

# Backward-compatible alias for the block's original name
labeled_time_sink = general_sink

__all__ = ["general_sink", "labeled_time_sink"]
