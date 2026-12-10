GR_PYTHON_INSTALL(
    FILES
    __init__.py
    labeled_time_sink.py
    DESTINATION ${GR_PYTHON_DIR}/gnuradio/ui_general_sink
)

# QA tests (run with `ctest` from the build dir; Qt runs headless)
include(GrTest)
set(GR_TEST_ENVIRONS "QT_QPA_PLATFORM=offscreen")
set(GR_TEST_PYTHON_DIRS ${CMAKE_CURRENT_SOURCE_DIR}/..)
GR_ADD_TEST(qa_labeled_time_sink ${PYTHON_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/qa_labeled_time_sink.py)
