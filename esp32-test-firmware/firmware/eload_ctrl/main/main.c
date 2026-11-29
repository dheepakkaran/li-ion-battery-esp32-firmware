// e-load controller firmware for the Freenove ESP32-S3-WROOM (N8R8).
// Boot sequence: chip info -> self-tests (CAN loopback, camera I2C, microSD) -> 1 kHz control-loop benchmark ->
// HPPC test on the 4S pack model. Every result is one "RESULT {json}" console line (scripts/capture.py reads them).
#include <stdio.h>

#include "esp_chip_info.h"
#include "esp_flash.h"
#include "esp_psram.h"
#include "esp_system.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "hppc.h"
#include "selftest.h"

static void run(void *arg) {
    vTaskDelay(pdMS_TO_TICKS(1500));   // give the host time to open the port after reset
    esp_chip_info_t ci;
    esp_chip_info(&ci);
    uint32_t flash = 0;
    esp_flash_get_size(NULL, &flash);
    printf("RESULT {\"test\":\"chip\",\"model\":\"ESP32-S3\",\"cores\":%d,\"revision\":%d,\"flash_mb\":%lu,\"psram_mb\":%u,"
           "\"idf\":\"%s\"}\n",
           ci.cores, ci.revision, (unsigned long)(flash >> 20), (unsigned)(esp_psram_get_size() >> 20), esp_get_idf_version());
    int pass = 0;
    pass += selftest_twai();
    pass += selftest_camera();
    pass += selftest_sd();
    rt_loop_bench(10, 20.0f);
    hppc_run();
    printf("RESULT {\"test\":\"done\",\"selftests_passed\":%d,\"of\":3}\n", pass);
    for (;;) {
        printf("DONE\n");
        vTaskDelay(pdMS_TO_TICKS(5000));
    }
}

void app_main(void) { xTaskCreatePinnedToCore(run, "eload", 16384, NULL, 10, NULL, 1); }
