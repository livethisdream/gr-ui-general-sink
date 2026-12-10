# Copyright 2026 Neil Rogers
# SPDX-License-Identifier: GPL-3.0-or-later

cmake_minimum_required(VERSION 3.8)
project(gr-ui_general_sink VERSION 0.1.0 LANGUAGES CXX C)

# Python-only OOT module: GNU Radio supplies GrPython (GR_PYTHON_DIR etc.)
find_package(Gnuradio "3.10" REQUIRED)
include(GrPython)

enable_testing()

add_subdirectory(python/ui_general_sink)
add_subdirectory(grc)
