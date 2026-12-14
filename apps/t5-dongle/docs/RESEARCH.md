# LilyGo T-Dongle C5 — firmware survey and APA102 patch

Hardware (authoritative, from Xinyuan-LilyGO/T-Dongle-C5): ESP32-C5HR8, 16 MB flash,
8 MB PSRAM, 0.96" ST7735 80x160 SPI TFT, one APA102 RGB LED, microSD, BOOT on GPIO28,
USB-A native USB-Serial/JTAG.

```
GPIO 2  LCD_MOSI / SD_CMD      GPIO 5  LED_DI (APA102 data)
GPIO 6  LCD_SCK  / SD_CLK      GPIO 4  LED_CI (APA102 clock)
GPIO 7  LCD_MISO | SD_D0       GPIO 23 SD_CS
GPIO 10 LCD_CS   GPIO 3 LCD_DC   GPIO 1 LCD_RST   GPIO 0 LCD_BL (active-low)
```

The LED is on dedicated pins 5/4. It does not share the LCD/SD SPI bus.

## Firmware matrix (what actually drives all three)

| firmware | screen | LED | SD | notes |
|---|---|---|---|---|
| GhostESP v2.2.3-pre4 | LVGL menu | ✗ shipped / ✓ patched (this repo) | ✓ after NVS reset | suite + WebUI |
| Marauder v1.21.1 | stats dashboard only | ✗ wired to wrong pins (2/6) | ✓ with FAT32 card | no `HAS_SCREEN` on this target |
| Bruce | ✗ | ✗ | ✗ | no T-Dongle C5 env or board file |
| flock-you (ltrademark) | alerts | ✓ 5/4 | ✓ FAT32 CSV | flock detector only |
| LilyGo factory examples | ✓ | ✓ | ✓ | not a suite |

Bruce check: `platformio.ini` C5 envs are `esp32-c5`, `esp32-c5-tft*`, `lilygo-t-display-c5`,
`nm-cyd-c5`, `waveshare-c5-tft/35` — no dongle. Hardware table has no T-Dongle row.

Marauder check: `configs.h` for `MARAUDER_T_DONGLE_C5` defines `HAS_T_DONGLE_DISPLAY` but not
`HAS_SCREEN`, so no menu exists on this board. Its `T_DONGLE_LED_DATA_PIN 2` /
`T_DONGLE_LED_CLOCK_PIN 6` are the LCD MOSI/SCK, not the LED — the source of the upstream
"shared LED bus" corruption fixes (#1536). Correct values are 5 / 4.

## GhostESP screen/SD conflict: root cause

`main/managers/sd_card_manager.c` initialises the SD pin struct from `CONFIG_SD_SPI_*`
(CS 23 / CLK 6 / MISO 7 / MOSI 2) and then **overwrites it from NVS**
(`nvs_get_i32` on `spi_cs`, `spi_clk`, `spi_miso`, `spi_mosi`). If NVS holds pins from an
earlier image, `display_sd_spi_pins_match()` returns false, `display_spi_requires_rebind_for_sd()`
becomes true, the code tears down/re-inits SPI2, and SD mount fails with:

```
E spi_common: spi_bus_initialize(907): SPI bus already initialized
W gpio: conflict found for GPIO[23]
W SD_Card_Manager: No SD card detected after 3 attempts (ESP_FAIL)
```

Fix: erase NVS so the build defaults apply.

```
esptool -p /dev/ttyACM0 --before usb-reset --after watchdog-reset --chip esp32c5 erase-region 0x9000 0x5000
```

## APA102 patch (this repo's `patches/ghostesp-tdonglec5-apa102.patch`)

GhostESP's LED stack is `led_strip` (WS2812/SK6812 one-wire) with no APA102 support
(`CONFIG_USE_NEOPIXEL` unset, `CONFIG_NUM_LEDS=0`, no APA102 file anywhere in the tree).
The patch adds:

- `main/managers/apa102.c/.h` — bit-bang APA102 driver (data + clock, ~500 kHz).
- `main/Kconfig.projbuild` — `USE_APA102`, `APA102_DATA_PIN` (default 5), `APA102_CLOCK_PIN` (default 4).
- `main/managers/rgb_manager.c` — APA102 backend in `rgb_manager_init()` and
  `rgb_manager_set_color()`; stealth mode still forces the LED off.
- `main/main.c` — take the LED init path when APA102 is enabled.
- `configs/sdkconfig.TDongleC5` — `CONFIG_USE_APA102=y`, pins 5/4, `CONFIG_NUM_LEDS=1`.

Because the LED has its own pins, this introduces no bus contention with the display or SD.

## Build

ESP-IDF **v6.1** (their CI clones `-b v6.1 --recursive`; `build.py` pins the same).

```
git clone -b v6.1 --depth 1 --recursive https://github.com/espressif/esp-idf.git ~/esp-idf
~/esp-idf/install.sh esp32c5
. ~/esp-idf/export.sh
cd GhostESP && python build.py --board TDongleC5      # or idf.py with SDKCONFIG_DEFAULTS=configs/sdkconfig.TDongleC5
```

Flash: `merged.bin` at 0x0 (C5/RISC-V layout), `--before usb-reset --after watchdog-reset`.
GhostESP partition layout on this board: nvs 0x9000/0x5000, otadata 0x10000, coredump 0x20000,
napps 0x400000, app 0x500000.

## Verify

1. `sd status` -> `SD:STATUS:mounted=true` (card formatted FAT32).
2. Screen shows the LVGL UI (not a white panel).
3. LED follows firmware state (idle/scanning/attack colours) — `led` / `rgb` CLI commands also exercise it.

## Verified on hardware (2026-12-14, this unit)

- **Screen**: LVGL UI up, `ST7735S initialization` + `Display orientation: LANDSCAPE`, status view rendered.
- **LED**: boot self-test red -> green -> blue -> amber observed. APA102 backend works on GPIO5/GPIO4.
  Root cause of the earlier "RGB not initialized" was the CLI guards in `cmd_rgb.c`, not the driver.
- **SD**: firmware stack verified end to end — shared-SPI suspend, `formatting drive, allocation unit size=4096`,
  `SD mount result: ESP_OK`, `SD:STATUS:mounted=true`, `capacity_mb=3884`, `free_mb=3876`.
  File I/O then fails on the card itself: `sdmmc_read_sectors: error 0x107 reading blocks 15631+[0..0]`
  (ESP_ERR_TIMEOUT, ~7.6 MB into the volume, same block every time) -> failing/counterfeit media.
- Opening `/dev/ttyACM*` on this board does NOT reset the chip; boot logs must be captured with the
  usbfs bridge plus a replug, or the session tail is all you see.
- `sd write` takes base64 payload: `sd write /mnt/file.b64 <base64>`; `sd list /mnt` shows the volume.
