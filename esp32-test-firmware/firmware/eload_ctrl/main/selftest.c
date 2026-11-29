#include "selftest.h"

#include <stdio.h>
#include <string.h>
#include <sys/stat.h>

#include "driver/gpio.h"
#include "driver/i2c_master.h"
#include "driver/ledc.h"
#include "driver/sdmmc_host.h"
#include "driver/twai.h"
#include "esp_rom_gpio.h"
#include "soc/gpio_sig_map.h"
#include <unistd.h>
#include "esp_timer.h"
#include "esp_vfs_fat.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "sdmmc_cmd.h"

// Freenove ESP32-S3-WROOM (FNK0085) pins
#define CAN_GPIO 21          // free pin; TX and RX share it, so frames loop back inside the chip
#define CAM_XCLK 15
#define CAM_SIOD 4
#define CAM_SIOC 5
#define SD_CMD 38
#define SD_CLK 39
#define SD_D0 40

// ---------------------------------------------------------------- CAN (TWAI)
bool selftest_twai(void) {
    twai_general_config_t g = TWAI_GENERAL_CONFIG_DEFAULT(CAN_GPIO, CAN_GPIO, TWAI_MODE_NO_ACK);
    g.tx_queue_len = 8;
    g.rx_queue_len = 16;
    twai_timing_config_t t = TWAI_TIMING_CONFIG_500KBITS();
    twai_filter_config_t f = TWAI_FILTER_CONFIG_ACCEPT_ALL();
    esp_err_t e = twai_driver_install(&g, &t, &f);
    if (e != ESP_OK) {
        printf("RESULT {\"test\":\"twai\",\"pass\":false,\"err\":\"install %s\"}\n", esp_err_to_name(e));
        return false;
    }
    // one pin as both TX output and RX input
    gpio_set_direction(CAN_GPIO, GPIO_MODE_INPUT_OUTPUT);
    esp_rom_gpio_connect_out_signal(CAN_GPIO, TWAI_TX_IDX, false, false);
    esp_rom_gpio_connect_in_signal(CAN_GPIO, TWAI_RX_IDX, false);
    twai_start();

    const int N = 200;
    int ok = 0, bad = 0;
    int64_t t0 = esp_timer_get_time();
    for (int n = 0; n < N; n++) {
        twai_message_t tx = {0};
        tx.identifier = 0x100 + (n & 0x7F);    // e-load status frame IDs
        tx.data_length_code = 8;
        tx.self = 1;
        for (int b = 0; b < 8; b++) tx.data[b] = (uint8_t)(n * 7 + b);
        if (twai_transmit(&tx, pdMS_TO_TICKS(20)) != ESP_OK) { bad++; continue; }
        twai_message_t rx;
        if (twai_receive(&rx, pdMS_TO_TICKS(20)) != ESP_OK) { bad++; continue; }
        if (rx.identifier == tx.identifier && rx.data_length_code == 8 && memcmp(rx.data, tx.data, 8) == 0) ok++;
        else bad++;
    }
    int64_t us = esp_timer_get_time() - t0;
    twai_status_info_t st;
    twai_get_status_info(&st);
    twai_stop();
    twai_driver_uninstall();
    bool pass = ok == N;
    printf("RESULT {\"test\":\"twai\",\"pass\":%s,\"bitrate\":500000,\"frames\":%d,\"ok\":%d,\"bad\":%d,"
           "\"us_per_frame\":%.1f,\"tx_err\":%lu,\"rx_err\":%lu,\"bus_err\":%lu}\n",
           pass ? "true" : "false", N, ok, bad, (double)us / N, (unsigned long)st.tx_error_counter,
           (unsigned long)st.rx_error_counter, (unsigned long)st.bus_error_count);
    return pass;
}

// ---------------------------------------------------------------- camera SCCB (I2C)
static void xclk_start(void) {
    ledc_timer_config_t tc = {.speed_mode = LEDC_LOW_SPEED_MODE, .duty_resolution = LEDC_TIMER_1_BIT,
                              .timer_num = LEDC_TIMER_0, .freq_hz = 20000000, .clk_cfg = LEDC_AUTO_CLK};
    ledc_timer_config(&tc);
    ledc_channel_config_t cc = {.gpio_num = CAM_XCLK, .speed_mode = LEDC_LOW_SPEED_MODE, .channel = LEDC_CHANNEL_0,
                                .timer_sel = LEDC_TIMER_0, .duty = 1, .hpoint = 0};
    ledc_channel_config(&cc);
}

bool selftest_camera(void) {
    xclk_start();
    vTaskDelay(pdMS_TO_TICKS(50));
    i2c_master_bus_config_t bc = {.i2c_port = I2C_NUM_0, .sda_io_num = CAM_SIOD, .scl_io_num = CAM_SIOC,
                                  .clk_source = I2C_CLK_SRC_DEFAULT, .glitch_ignore_cnt = 7,
                                  .flags.enable_internal_pullup = true};
    i2c_master_bus_handle_t bus;
    if (i2c_new_master_bus(&bc, &bus) != ESP_OK) {
        printf("RESULT {\"test\":\"camera_i2c\",\"pass\":false,\"err\":\"bus\"}\n");
        return false;
    }
    char found[64] = "";
    int n_found = 0;
    for (int a = 0x08; a < 0x78; a++) {
        if (i2c_master_probe(bus, a, 20) == ESP_OK) {
            n_found++;
            char s[8];
            snprintf(s, sizeof s, "%s\"0x%02x\"", n_found > 1 ? "," : "", a);
            strncat(found, s, sizeof found - strlen(found) - 1);
        }
    }
    const char *model = "unknown";
    unsigned pid = 0;
    i2c_master_dev_handle_t dev;
    i2c_device_config_t dc = {.dev_addr_length = I2C_ADDR_BIT_LEN_7, .scl_speed_hz = 100000};
    dc.device_address = 0x30;   // OV2640: 8-bit registers, bank select 0xFF=1 then PID 0x0A/0x0B
    if (i2c_master_probe(bus, 0x30, 20) == ESP_OK && i2c_master_bus_add_device(bus, &dc, &dev) == ESP_OK) {
        uint8_t bank[2] = {0xFF, 0x01}, r = 0x0A, h = 0, l = 0;
        i2c_master_transmit(dev, bank, 2, 50);
        i2c_master_transmit_receive(dev, &r, 1, &h, 1, 50);
        r = 0x0B;
        i2c_master_transmit_receive(dev, &r, 1, &l, 1, 50);
        pid = (h << 8) | l;
        if (pid == 0x2642 || pid == 0x2641) model = "OV2640";
        i2c_master_bus_rm_device(dev);
    }
    dc.device_address = 0x3C;   // OV3660 / OV5640: 16-bit registers, chip ID at 0x300A/0x300B
    if (pid == 0 && i2c_master_probe(bus, 0x3C, 20) == ESP_OK && i2c_master_bus_add_device(bus, &dc, &dev) == ESP_OK) {
        uint8_t reg[2] = {0x30, 0x0A}, id[2] = {0};
        i2c_master_transmit_receive(dev, reg, 2, id, 2, 50);
        pid = (id[0] << 8) | id[1];
        model = pid == 0x3660 ? "OV3660" : pid == 0x5640 ? "OV5640" : "unknown";
        i2c_master_bus_rm_device(dev);
    }
    i2c_del_master_bus(bus);
    ledc_stop(LEDC_LOW_SPEED_MODE, LEDC_CHANNEL_0, 0);
    bool pass = pid != 0 && strcmp(model, "unknown") != 0;
    printf("RESULT {\"test\":\"camera_i2c\",\"pass\":%s,\"addresses\":[%s],\"model\":\"%s\",\"pid\":\"0x%04x\"}\n",
           pass ? "true" : "false", found, model, pid);
    return pass;
}

// ---------------------------------------------------------------- microSD
static bool s_sd = false;
bool sd_mounted(void) { return s_sd; }

bool selftest_sd(void) {
    sdmmc_host_t host = SDMMC_HOST_DEFAULT();
    sdmmc_slot_config_t slot = SDMMC_SLOT_CONFIG_DEFAULT();
    slot.width = 1;
    slot.clk = SD_CLK;
    slot.cmd = SD_CMD;
    slot.d0 = SD_D0;
    slot.flags |= SDMMC_SLOT_FLAG_INTERNAL_PULLUP;
    esp_vfs_fat_sdmmc_mount_config_t mc = {.format_if_mount_failed = false, .max_files = 4, .allocation_unit_size = 16 * 1024};
    sdmmc_card_t *card;
    esp_err_t e = esp_vfs_fat_sdmmc_mount("/sd", &host, &slot, &mc, &card);
    if (e != ESP_OK) {
        printf("RESULT {\"test\":\"sd\",\"pass\":false,\"err\":\"mount %s (no card?)\"}\n", esp_err_to_name(e));
        return false;
    }
    s_sd = true;
    static uint8_t buf[4096];
    const int blocks = 256;   // 1 MiB
    FILE *f = fopen("/sd/SPEED.BIN", "wb");
    if (!f) {
        printf("RESULT {\"test\":\"sd\",\"pass\":false,\"err\":\"open\"}\n");
        return false;
    }
    int64_t t0 = esp_timer_get_time();
    for (int b = 0; b < blocks; b++) {
        for (int k = 0; k < (int)sizeof buf; k++) buf[k] = (uint8_t)(b + k);
        fwrite(buf, 1, sizeof buf, f);
    }
    fflush(f);
    fsync(fileno(f));
    fclose(f);
    int64_t tw = esp_timer_get_time() - t0;
    f = fopen("/sd/SPEED.BIN", "rb");
    int errors = 0;
    t0 = esp_timer_get_time();
    for (int b = 0; b < blocks; b++) {
        if (fread(buf, 1, sizeof buf, f) != sizeof buf) { errors++; break; }
        for (int k = 0; k < (int)sizeof buf; k++) if (buf[k] != (uint8_t)(b + k)) { errors++; break; }
    }
    int64_t tr = esp_timer_get_time() - t0;
    fclose(f);
    remove("/sd/SPEED.BIN");
    double mb = blocks * sizeof buf / 1048576.0;
    bool pass = errors == 0;
    printf("RESULT {\"test\":\"sd\",\"pass\":%s,\"card\":\"%s\",\"size_mb\":%llu,\"bus_khz\":%d,\"write_kbs\":%.0f,"
           "\"read_kbs\":%.0f,\"verify_errors\":%d}\n",
           pass ? "true" : "false", card->cid.name,
           (unsigned long long)card->csd.capacity * card->csd.sector_size / (1024 * 1024), (int)card->max_freq_khz,
           mb * 1024 / (tw / 1e6), mb * 1024 / (tr / 1e6), errors);
    return pass;
}
