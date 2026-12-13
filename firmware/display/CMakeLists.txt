cmake_minimum_required(VERSION 3.16)

set(SDKCONFIG "${CMAKE_CURRENT_LIST_DIR}/../../data/display_sdkconfig.conf")
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(roost_display)
