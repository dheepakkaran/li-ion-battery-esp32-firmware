#pragma once
#include <stdbool.h>

// Each test prints one "RESULT {json}" line on the console and returns true on pass.
bool selftest_twai(void);     // CAN controller internal loopback (TX and RX on one GPIO, no transceiver)
bool selftest_camera(void);   // camera sensor ID over SCCB (I2C), with XCLK from LEDC
bool selftest_sd(void);       // microSD over SDMMC 1-bit: mount, 1 MB write/read speed; leaves the card mounted at /sd
bool sd_mounted(void);
