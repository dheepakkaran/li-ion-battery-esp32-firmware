idf_component_register(SRCS "main.c" "pack.c" "selftest.c" "hppc.c"
                       INCLUDE_DIRS "."
                       REQUIRES driver esp_timer fatfs sdmmc vfs esp_psram spi_flash)
