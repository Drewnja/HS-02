# Reference notes from bugparty/IronOS

Extracted from [the PR #13 source notes](https://github.com/bugparty/IronOS/blob/644dc37ab4e49e4c84b4227874aca4cf17695e44/CLAUDE.md).
Paths, measurements and controller settings below refer to that project. For this
port see [DEVELOPMENT.md](../DEVELOPMENT.md).

## HS-02A vs HS-02B build targets

Same PCB, different tip: **HS-02A takes F245 cartridges, HS-02B takes F210** (FNIRSI's own
designations, ≈ JBC C245/C210 form factors; the two tips are NOT interchangeable). Confirmed
same board by diffing `APP_HS_02A_V1.8` against `APP_HS_02B_V1.8` (same version, one day
apart): peripheral reference counts match item for item (GPIOA 17/17, GPIOB 8/8, RCC 11/11,
TIM3 3/3, TIM4 3/3). So the whole BSP transfers unchanged; only tip-dependent parameters vary.

- `make model=HS02` → HS-02A (name kept for backwards compatibility) → `HS02_EN_firmware.bin`
- `make model=HS02B` → HS-02B → `HS02B_EN_firmware.bin`
- `MODEL=HS02B ./build-hs02.sh` for the one-shot script.
- **`MODEL_HS02` is the FAMILY define, set for BOTH variants** — every existing
  `#ifdef MODEL_HS02` (`Pins.h`, `I2CBB1.cpp`, `Font.h`, `MOVThread.cpp`, `PIDThread.cpp`)
  is a shared-PCB concern and applies to both. `MODEL_HS02A` / `MODEL_HS02B` select only
  the tip parameters in `configuration.h`, with an `#error` enforcing exactly one.

⚠️ **HS-02B is UNVALIDATED — nobody on this fork owns the hardware.** Its parameters are
deliberately conservative guesses, not tuned values: KP 40→20, KI 700→150, KD 8000→3000,
integral clamp 30→10, power 100 W→65 W, max temp 450→400 °C. Rationale: F210 is the smaller
cartridge, so less thermal mass → higher plant gain → controller gains must come down, which
is also the safe direction (an under-tuned PID is sluggish rather than overshooting).
`TIP_RESISTANCE` stays 25: F210's real value is unpublished (checked FNIRSI docs, manuals,
reviews, IronOS discussion #1935) and is bounded to ≤4 Ω by the 100 W-at-20 V rating. It
matters less than it looks — R only scales watts→PWM, giving
`P_delivered = P_requested × (R_assumed / R_true)`, a pure gain on the controller output that
is mathematically indistinguishable from scaling KP/KI/KD together. **Retuning absorbs any
error in it, so do not "correct" it in isolation** — that would silently rescale loop gain.

**HS-02B temperature model (stock RE, V1.8):** the B's thermocouple signal at the ADC is
**~3.2× smaller** than the A's. The stock temperature function (`0x08007408` on A,
`0x080073ec` on B) is otherwise identical. Only the calibration biases differ, and they
encode the nominal counts at 140/240/340 °C: A `0x7F21/0x7E77/0x7DC4` = 223/393/572,
B `0x7FBC/0x7F8B/0x7F42` = 68/117/190 (count = word − bias; bias = 0x8000 − nominal).
Running the A's curve on a B therefore read a real ~540 °C as 200 °C, which a PR #10
tester saw as a red-hot tip at a displayed 200. `ThermoModel.cpp` uses the B biases, and
an uncalibrated B (0x8000 placeholder or erased page) runs on the B nominal curve, never
the A's measured fallback. Other stock A/B differences in that path: A has a fourth
anchor (770 counts at 440 °C) while B extrapolates its 240–340 segment; A averages 40
samples and B 20; the ADC sample time is 0 (A) vs 5 (B), but IronOS uses 239.5 cycles on
every channel. The V2.x dumps (B 2.0.1, A 2.1.1) don't contain this
function: their app region is PanKleszcz's MSD dumper, not stock (see Full-flash dumps). The B nominal curve has not been checked with a thermometer. On the A, the
nominal curve over-reads by 25–30 %, so if the B behaves the same, the error is on the
safe side.

**The stock curve takes RAW counts — do not feed it offset-corrected µV.** Stock does one
ADC conversion (`0x080096a4` on B) and goes straight into the curve; nothing removes a zero
offset. IronOS subtracts the "CJC offset" setting (`CalibrationOffset`, debug page "Tip O")
before it calls `convertuVToDegCx10()`. Its default is 900 µV = 64 stock counts: almost the
B's whole 68-count signal at 140 °C, and 29 % of the A's. The first B test build did that,
so a displayed 300 °C regulated where stock would show ~388 °C, and two testers disagreed
by 80 °C (PR #13). `stockRawTipuV()` in `ThermoModel.cpp` adds the offset back for the
stock-curve path on both models; the A's measured fallback curve was fitted to
offset-corrected µV and still uses them. CJC calibration is not automatic (default off), so
"Tip O" is 900 unless the owner ran it.

**Stock tip temperature = curve + a constant 25 °C.** The curve gives 0 °C at 0 counts; the
stock runtime init stores `25.0` next to the measured value, and the PID error, the display
value and the over-temperature check all use curve + 25. So the three calibration points
are tip temperatures of 165/265/365 °C, not 140/240/340. `ThermoModel.cpp` adds the same
25 °C (`stockCurveOffsetCx10`) **only when a real stock calibration is in use**, because
that calibration was done with the 25 °C included.

**An uncalibrated HS-02B deliberately reads 25 °C below stock.** It runs the nominal curve
without the constant. Field data (@Humayung, PR #13, 2026-10-11, build cf88503e, cold
"Tip R" 0): 60/40 solder just melts at a curve value of 190–200 °C, so stock itself would
show 215–225 °C there, i.e. the nominal B curve over-reads like the A's does. This is a
one-unit, one-temperature fit. The MCU die sensor (`getHandleTemperature`, ~41–43 °C) is
the only "handle temperature" on this board, there is no NTC, and using it instead of the
constant would read higher still. Replace the fit when someone measures a B against a
thermometer.

**`tools/hs02-stock-emu/` runs the stock V1.8 images in Unicorn** (boot from reset,
hand-fired timer interrupt, ADC read replaced by a chosen count). `stock_emu.py IMAGE`
prints the stock temperature per ADC count; `compare.py FIRMWARE_DIR` builds the real
`ThermoModel.cpp` for the host and checks it against both stock images for every count
(B within 0.74 °C, A within 0.31 °C; for the uncalibrated B it expects the 25 °C gap
above). Run `compare.py` after touching the stock-curve
path. Prefer asking the emulator over reading disassembly: it found the 25 °C constant,
confirmed nothing rewrites it, and caught a stock A glitch (a count exactly equal to the
240 °C point reads ~10 °C high) that hand-reading had missed. It answers "what does stock
compute", never "is stock right for a real tip".

**Build hygiene gotcha (fixed, but know why):** `Core/Gen/` holds generated sources
(`macros.txt`, `Translation.*.cpp`) derived from the *model's* `configuration.h`, but unlike
`Objects/` it is shared across models, and `macros.txt` used to depend only on `Makefile`.
Building B after A therefore linked A's translation data into B's image. Now stamped with the
model name so switching regenerates. This affected any two models in one tree (e.g. TS100 then
TS80), so it is upstream-worthy, not Fnirsi-specific.
### Full-flash dumps (`FLASH.BIN` 128K @`0x08000000` + `RAM.BIN` 24K + `SYSOPT.BIN` 20B)

Two community dumps live under `firmwares/`: `Flash+Ram+Sysopt.HS02A.2.1.1/` and
`hs202b-dump/` (the app region carries stock `HS-02B` / `V2.0.1` strings). They are the only
source of the **bootloader** (first `0x5800`) and the stock settings page.

- **They were made with @PanKleszcz's MSD dumper, not a stock feature.** It is his
  "HS-02 USB MSD v0.0.x" tool: he posted v0.0.1 in Ralim/IronOS#2173 (2026-01-30) to recover
  his bootloader, and these dumps show `v0.0.7` (A) / `v0.0.6` @`0x08008b8c` (B). It exposes a
  FAT16 volume `HS-02 MEM` with `FLASH.BIN`/`RAM.BIN`/`SYSOPT.BIN` (VID `0x19F5` Nations). The
  dumps' app region is **his tool**, not a pristine stock image. Both have the same vector
  table (SP `0x20006000`, reset `0x08005f2d`), and it matches no stock `APP_*.bin`. It still
  contains stock code and strings (`FNIRSI` / `HS-02x` / `V2.x.x`), so it looks built on top
  of each model's stock firmware.
  - **Trust:** the bootloader (`0x0000-0x5800`), the stock settings page (`0x0801F800`) and
    `SYSOPT.BIN`. Flashing an app image does not rewrite them.
  - **Don't treat as stock:** anything read from the app region (`0x5800-0x1F000`) or
    `RAM.BIN`. That includes the V2.0.1 PID constants below (probably stock, not proven).
    An earlier "2.1.0→2.1.1 is an official full recompile" conclusion compared stock 2.1.0
    against this tool. Its forensics were LCP 0, 9.6 % aligned identity, and 52.8 % of 64 B
    chunks relocated. It is void. The stock V1.8 temperature function (`ThermoModel.cpp`
    header) also can't be found in these dumps, for the same reason.
- **Bootloaders are one source base with a per-model magic constant** — see the case-sensitive
  `bin`/`BIN` gotcha above. Otherwise the first ~15 KB is near-identical (a dozen data
  pointers shifted `0x20`); real code divergence is confined to `0x4000-0x5000` (the MSD
  flash-write path). `SYSOPT.BIN` is byte-identical across models (RDP off).
- **Neither dumped unit had ever been user-calibrated**: the three cal words at `0x0801F858`
  read `0x8000 0x8000 0x8000` on both — the placeholder our `ThermoModel` rejects.
- **`RAM.BIN` says nothing about stock RAM use.** It was captured while the MSD dumper was
  running. Only the low ~8 KB holds live data; from `0x20002000` up, entropy is 7.8–7.95
  bits/byte. `SP=0x20006000` is the dumper's stack top, not a usage figure.
