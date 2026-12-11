# Copyright 2026 Neil Rogers
# SPDX-License-Identifier: GPL-3.0-or-later

GR_PYTHON_INSTALL(
    FILES
    __init__.py
    general_sink.py
    plot_widget.py
    processing.py
    view_model.py
    themes.py
    web_protocol.py
    web_server.py
    trigger.py
    DESTINATION ${GR_PYTHON_DIR}/gnuradio/ui_general_sink
)

# web front end: static page, styles and vendored uPlot (MIT)
install(FILES
    web/index.html
    web/app.js
    web/style.css
    DESTINATION ${GR_PYTHON_DIR}/gnuradio/ui_general_sink/web
)
install(FILES
    web/vendor/uPlot.iife.min.js
    web/vendor/uPlot.min.css
    web/vendor/uPlot-LICENSE.txt
    DESTINATION ${GR_PYTHON_DIR}/gnuradio/ui_general_sink/web/vendor
)

# QA tests (run with `ctest` from the build dir; Qt runs headless)
include(GrTest)
set(GR_TEST_ENVIRONS "QT_QPA_PLATFORM=offscreen")
set(GR_TEST_PYTHON_DIRS ${CMAKE_CURRENT_SOURCE_DIR}/..)
GR_ADD_TEST(qa_general_sink ${PYTHON_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/qa_general_sink.py)
