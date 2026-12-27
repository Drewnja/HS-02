# DEVELOPMENT.md — FNIRSI HS-02B port of IronOS

This repo ([MYMDO/IronOS-FNIRSI-HS-02B](https://github.com/MYMDO/IronOS-FNIRSI-HS-02B))
is a fork of [IronOS](https://github.com/Ralim/IronOS) targeting the
**FNIRSI HS-02B** soldering iron (C210 cartridges). It builds on PanKleszcz's
`fnirsi_hs02` port + ok2cm's work, merged into `dev`. The tree still builds
`HS02` / `HS02A` (C245) for compatibility, but all docs here are written for
**HS-02B**. This file documents the non-obvious, HS-02-specific facts needed
to work on it. General IronOS docs live in `Documentation/`.

## Build & flash (HS-02B)

- One-shot manual build: `cd source && make model=HS02B -j$(nproc)` (EN default;
  `make model=HS02B firmware-UK` for Ukrainian). Output to flash is
  `source/Hexfile/HS02B_EN_firmware.bin` (carries the 16-byte `BIN` header the MSD bootloader
  needs — plain `HS02B_EN.bin` will NOT flash).
- `HS02A` and `HS02` use the A curve and lowercase header. `HS02B` uses the B curve.
  This branch is experimental. Do not rely on the display to verify a previously overheated iron.
- Toolchain (Fedora): `arm-none-eabi-gcc-cs arm-none-eabi-gcc-cs-c++ arm-none-eabi-newlib
  arm-none-eabi-binutils-cs` + `pip install bdflib` (translation/font generation).
- **Flashing quirk:** the FNIRSI MSD bootloader mishandles USB write caching. On Linux you
  MUST copy the firmware to the mounted drive **twice**, each followed by `sync`, or the iron
  hangs in the bootloader with a half-written image. `build-hs02.sh --flash` does this.

## Hardware (source: schematic RE + stock-firmware RE)

- **MCU:** Nation **N32L403** (Cortex-M4, 64 MHz). Uses an **STM32F1-style peripheral map**
  (RCC `0x40021000`, GPIOA `0x40010800`, etc.). App is linked at `0x08005800`; the first
  0x5800 is the FNIRSI bootloader (not in the `APP_` images).
- **Display:** 160×80 colour IPS, **ST7735** over SPI @ 16 MHz. Driver: `Core/Drivers/LCD.cpp`
  (`LCD_160x80`), low-level SPI in `Core/BSP/Fnirsi/SPI_Wrapper.cpp`.
  - Panel quirks (learned the hard way doing the boot logo): **column-major** pixel scan
    (the mono UI's `refresh()` sends per-8-row strip, column-major), **INVON** (display
    inversion on — `0x0000` shows white), and the framebuffer/logo colours must be
    **inverted** and sent **RGB** (NOT byte/channel-swapped) to come out true. The source
    logo block also had a 64-pixel header + a trailing junk row.
- **Accelerometer:** Kionix **KXTJ3-1057** on **software (bit-banged) I2C**, PA9=SCL/PA10=SDA,
  addr `0x0E`, INT not wired (polled). Driver `Core/Drivers/KXTJ3.*`.
- **Heater:** AO4407A P-MOSFET driven by PWM on PA8 (`PWR_OUT`); current sense via 10 mΩ
  shunt → PB1 (`I_MEAS`). Tip thermocouple → AD8552 → PA0 (`T_MEAS`), read via ADC+DMA
  (no function pokes the ADC register directly). Amp gain is ambiguous: the KiCad-redrawn
  schematic shows both 48K/1K (=49) and 56K/1K (=57) networks around the two amp channels;
  the port's `OP_AMP_GAIN_STAGE 57` suggests T_SENSE uses 56K/1K. Doesn't matter for
  accuracy — the gain constant cancels in both temperature-model paths (see below).
- **USB-PD:** CH224K sink controller negotiates voltage; MCU sets the voltage tier via
  PB6/PB7 (CFG). This is what caps available wattage.
- **Buttons:** 3 physical — UP=PB4, DOWN=PB5, OK=PB3 (all input-pullup, active low).

## Gotchas / things that bite

- **`LCD` name clash:** `n32l40x.h` defines `LCD` as a peripheral pointer macro. Any file
  that uses the `LCD` **class** after including the Nation headers must `#undef LCD` first
  (see `Core/BSP/Fnirsi/BSP.cpp`).
- **HW I2C is unusable here.** The N32L40x I2C peripheral inherits the classic STM32F1 I2C
  errata (event-timing races needing top-priority IRQ/DMA, corrupt 1–2 byte reads, DMA
  conflicts, glitch sensitivity). Stock firmware and this port both use bit-banged I2C.
- **PWM pipeline width:** `powerPWM` is 395 on this board (> 255). The shared
  `X10WattsToPWM()` / `setTipPWM()` path must be `uint16_t` end to end, otherwise high duty
  wraps mod 256 and output collapses (the "100 W only reaches ~40 W" bug — fixed).

## Temperature control and calibration

Ported from [bugparty/IronOS #13](https://github.com/bugparty/IronOS/pull/13)
at `644dc37`. See [the original analysis](docs/hs02-reference.md) and
[emulator](tools/hs02-stock-emu/README.md). Run `python3 tools/test-hs02b.py` from the root.
The original images for the optional V1.8 comparison are not bundled.

B uses 68/117/190 nominal ADC counts, a 400 °C target ceiling, 50 W default,
65 W software limit and PID 20/150/2200 with integral scale 10. These are estimates.
A retains this fork's PID and measured fallback. Calibration writes use the model's
stock biases and raw ADC samples. A neutral B page uses the nominal curve without
the stock 25 °C addition. The wizard cannot distinguish a calibration that encodes
as three neutral words from an uncalibrated page.

## UI architecture (IronOS)

Two layers, split by concern:
- **Logic** (`Core/Threads/UI/logic/`): screen state machines / navigation / input handling.
  **Shared across all devices**, resolution-independent (e.g. `HomeScreen.cpp`, `Soldering.cpp`,
  `SettingsMenu.cpp`, `TemperatureAdjust.cpp`). Edit here to change behaviour everywhere.
- **Drawing** (`Core/Threads/UI/drawing/<variant>/`): the actual pixel painting, one variant
  per resolution — `mono_96x16`, `mono_128x32`, and ok2cm's `color_160x80` (17 `draw_*.cpp`
  each). HS-02 uses `color_160x80`. Adding a screen = implement its `draw_*` per variant.

So ok2cm did NOT rewrite the UI — he added a `color_160x80` **drawing** variant and reused the
shared logic. Control changes (e.g. the dedicated OK button) live in the logic layer and apply
to all variants automatically.

## HS-02-specific additions in this fork (branches off `dev`)

- `feat/hs02-ok-button` — OK (PB3) wired as a real third button (`BUTTON_OK_SHORT/LONG`,
  one-shot long-press). Short = enter/confirm/select, long = back. Core input in
  `Core/Drivers/Buttons.cpp` (weak `getButtonOK()`, overridden in the Fnirsi BSP); per-screen
  actions in the logic layer.
- `fix/pwm-uint16-upstream` — the uint16 PWM widening (generic, upstream-worthy).
- `fix/hs02-power-100w` — the above + the colour boot logo (`showBootLogo()`,
  `LCD::drawNativeImage()`, `FRToSSPI::fastSend()`, `FnirsiBootLogo.h`).
- `fix/hs02-pid-tuning` — on top of the above: shared-PID conditional anti-windup +
  configurable integral clamp, ARDC→PID switch with field-tuned gains, corrected temperature
  model with stock-calibration auto-adoption, and the debug-menu "Tip Cal" page (see the
  "Temperature control & calibration" section).

## Reverse-engineering notes

Extensive stock-firmware RE (V1.8 vs V2.1) lives under
`Development Resources/firmwares/` (git-untracked): analysis write-up, schematic reading,
button/interaction map, and the extracted boot logo. Key finding: the temperature control
path (calibration, PID, factory defaults) is byte-identical V1.8↔V2.1; the only temp-relevant
change in V2.1 is the accelerometer tilt-angle logic (a new 90° breakpoint affecting
motion-sleep), which is why V2.1 "holds temperature more aggressively".

## HS-02 Modern UI layer (this repository)

- **Colour UI**: everything colour lives in `Core/Threads/UI/drawing/color_160x80/draw_home_gauge.cpp`
  (gauge screens, boot splash, menu, alerts, calibration). Text comes from `Hs02UiStrings.hpp`
  (`HS02_TEXT(name, en, ru)` → `Hs02UiText::name()`), glyphs from the generated `Hs02ModernFont.hpp`
  (`tools/hs02-ui-fonts/gen_modern_font.py`; re-run after editing strings). Language at run time:
  `SettingsOptions::HS02UiLanguage` (0 auto via `TranslationLanguageCode`, 1 RU, 2 EN).
- **Palettes**: the 2bpp frame has 4 colours per *row band* — call `Display::setColorBands()` every
  frame (bands are re-hashed; a palette-only change forces a refresh). Standard bands: status 0-17,
  value 18-49, bar 50-57, footer 58-79; the menu uses one band per 20 px row.
- **Modes added**: `OperatingMode::ModernMenu` (`logic/ModernMenu.cpp`), `TipCalibration`
  (`logic/TipCalibration.cpp`). Both are colour screens (`isColorScreenMode`). Legacy menu is still
  reachable as `SettingsMenu` from *Advanced*.
- **Controls** (`logic/utils/Hs02Controls.*`): `hs02StepTarget`, `hs02NextPreset`, `hs02RepeatMultiplier`
  (rate-limited ~8/s, ×2 after 1 s, ×5 after 2.5 s). Target changes are saved 2 s after the last press
  and on every mode change (`hs02ControlsFlush` in `guiRenderLoop`). Beeps: `utils/Beeper.*`.
- **New settings** (appended, so old saves keep their values): `PresetTemp1..3`, `BuzzerVolume`,
  `PDVoltage`, `HS02UiLanguage`. Upgrading from < `PresetTemp1` also resets SleepTime/step defaults.
- **Stock page 0x0801F800** (`hs02StockPageBegin/Commit` in the Fnirsi BSP): 100-word stock settings
  block. Word 0 = 20 (version), words 0x16-0x18 = calibration (`count + bias`), word 18 = bootloader
  update flag `0x87456321` (RE of APP_HS_02A_V2.1.1, `NVIC_SystemReset` caller at 0x08009504).
  Words 100-102 = our one-time backup of the factory calibration words.
- **Calibration math** A calibrated curve adds 25 °C. Store the thermometer
  reading minus 25 °C when interpolating the stock anchors.
- **Bootloader header**: HS-02A wants `bin`, HS-02B `BIN` (`FNIRSI_HEADER_TAG` in `source/Makefile`).
  Official HS-02A files: `bin\0` + LE length. Short 8.3 names are safest.
- **CH224K**: CFG2/CFG3 = 00 9 V, 01 12 V, 11 15 V, 10 20 V (`applyPDVoltageSetting`).
- **Screenshots**: `tools/hs02-wasm-preview/render_docs.sh` compiles the real drawing code for the host.


## HS-02B bench validation

The power calculation assumes 2.0 ohms as in [the stock controller analysis](https://github.com/bugparty/IronOS/pull/15).
The PID test harness is adapted from that PR. Boot always enters standby on B.
The final PWM command is zero at 400 °C or 20 °C above target, and while off.
After reaching the target, a falling or steady reading gets another 5 W per
degree of error beyond 1 °C, subject to the same power limit. The extra term
tapers during recovery and reaches zero at a rise of 1 °C per 50 ms
or if the current slope would bring the tip within 1 °C of target in 200 ms.
For the first 20 frames below a previously reached target, a sag of at
least 0.5 °C on the second or later frame requests a minimum of 10 W per
degree, capped at 20 W and the configured power limit. This minimum applies
only to flat or falling readings. It expires until the target is reached again.
The display shows a filtered estimate of power, not the instantaneous request.

A separate latch blocks heating until restart after
40 J without a 3 °C response when more than 10 °C below target. Once within
2 °C of a target of at least 200 °C, a drop of 15 to 60 °C can qualify for
up to 85 J total before recovery. Each additional 3 °C fall restarts only
the 40 J response check. A 3 °C rise from the low point marks recovery.
The B tip filter averages four samples (200 ms), the A filter eight.
This assumes a 20 Hz loop and uses command energy, not measured energy.
The threshold is experimental and may trip under sustained load. A restarter
must investigate the fault before applying power again.

Host tests cannot detect a shorted MOSFET, bypassed thermocouple or a damaged tip.
Before release, verify zero heater current in standby and compare the display
against an independent tip thermometer on an instrumented bench with a current
limit and a separate power cutoff. Record the cartridge, its cold resistance,
supply, firmware hash, peak and stable temperatures. Stop on any uncontrolled
heating, implausible readings or supply resets. Do not use a previously glowing
cartridge for validation.
