set(JPEGDEC_DIR "${CMAKE_CURRENT_LIST_DIR}/../../../third_party/JPEGDEC/src")

idf_component_register(
    SRCS
        "app_main.cpp"
        "audio_player.cpp"
        "network.cpp"
        "jpeg_display.cpp"
        "ui.cpp"
        "../../common/rtp_jpeg_reassemble.c"
        "${JPEGDEC_DIR}/JPEGDEC.cpp"
        "${JPEGDEC_DIR}/s3_simd_dequant.S"
        "${JPEGDEC_DIR}/s3_simd_420.S"
        "${JPEGDEC_DIR}/s3_simd_444.S"
    INCLUDE_DIRS
        "."
        "compat"
        "../../common"
        "${JPEGDEC_DIR}"
    REQUIRES
        esp_new_jpeg
        esp_event
        esp_netif
        esp_timer
        esp_wifi
        json
        nvs_flash
)

target_compile_definitions(${COMPONENT_LIB} PRIVATE
    ESP_PLATFORM=1
    ARDUINO_ARCH_ESP32=1
    ARDUINO_ESP32S3_DEV=1
)
