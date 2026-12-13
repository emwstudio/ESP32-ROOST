cmake_minimum_required(VERSION 3.16)

set(SDKCONFIG "${CMAKE_CURRENT_LIST_DIR}/../../data/camera_sdkconfig.conf")
set(EXTRA_COMPONENT_DIRS "${CMAKE_CURRENT_LIST_DIR}/../../third_party/ESP32-S3-CAM-OVxxxx/examples/ESP-IDF-v5.5.1/04_dvp_camera_display/components/espressif__esp32-camera")

include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(roost_camera)
