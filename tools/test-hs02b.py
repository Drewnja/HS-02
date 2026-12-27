"""Run the real B conversion code on a host, substituting RAM for stock flash."""
from pathlib import Path
import subprocess
import tempfile

core = Path(__file__).resolve().parents[1] / "source/Core"
board = core / "BSP/Fnirsi"
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    for name in ("Setup.h", "Settings.h", "Utils.hpp", "main.hpp", "power.hpp"):
        (root / name).touch()
    (root / "Types.h").write_text("#include <stdint.h>\nusing TemperatureType_t = int32_t;\n")
    (root / "BSP.h").write_text("""
#pragma once
#include <stdint.h>
static uint32_t flash[128], offset;
static uint16_t raw, handle;
enum class SettingsOptions { CalibrationOffset };
uint32_t getSettingValue(SettingsOptions) { return offset; }
uint16_t getTipRawTemp(bool) { return raw; }
uint16_t getHandleTemperature(bool) { return handle; }
extern "C" uint32_t *hs02TestPage() { return flash; }
uint32_t *hs02StockPageBegin() { return flash; }
void hs02StockPageCommit() {}
""")
    model = (board / "ThermoModel.cpp").read_text()
    (root / "check.cpp").write_text((core / "Drivers/TipThermoModel.cpp").read_text() + "\n" + model + r"""
#include <cassert>
#include <cstdlib>
static_assert(MAX_TEMP_C == 400 && HARDWARE_MAX_WATTAGE_X10 == 650 && TIP_RESISTANCE == 20, "B limits");
void check(int count, int temp) {
  raw = count * 8;
  assert(abs(TipThermoModel::getTipInCx10() - temp * 10) <= 10);
}
void nominal() {
  factoryCalChecked = factoryCalValid = false;
  check(68, 140);
  check(117, 240);
  check(190, 340);
  check(263, 440);
  assert(!factoryCalValid);
}
int main() {
  handle = 420;
  offset = 900;
  flash[0] = 0xffffffff;
  nominal();
  flash[0] = 20;
  flash[22] = flash[23] = flash[24] = 0x8000;
  nominal();
  flash[23] = 0xffff;
  nominal();
  assert(!hs02WriteTipCal(223,393,572));
  assert(!hs02WriteTipCal(68,68,190));
  assert(hs02WriteTipCal(70,120,195));
  assert(flash[22] == 0x7fbc + 70 && flash[23] == 0x7f8b + 120 && flash[24] == 0x7f42 + 195);
  check(70,165);
  check(120,265);
  check(195,365);
  hs02ResetTipCal();
  for (offset = 0; offset <= 1800; offset += 900) {
    handle = 300 + offset / 10;
    nominal();
    int last = 0;
    for (raw = 0; raw < ADC_MAX_READING; ++raw) {
      int t = TipThermoModel::getTipInCx10();
      assert(t >= last);
      last = t;
    }
  }
}
""")
    subprocess.run(["c++", "-std=c++14", "-DMODEL_HS02B", "-DHS02_HOST_TEST", "-I", tmp, "-I", board,
                    "-I", core / "Drivers", "check.cpp", "-o", "check"], cwd=root, check=True)
    subprocess.run([root / "check"], check=True)
print("HS-02B conversion tests passed")

# Exercise the firmware PID task and power-to-PWM conversion at 20 Hz.
host = Path(__file__).resolve().parent / "hs02-stock-emu/host"
with tempfile.TemporaryDirectory() as tmp:
    exe = Path(tmp) / "pid"
    subprocess.run(["c++", "-std=c++17", "-I", host / "pid_shim", "-I", core / "Inc",
                    "-I", board, "-DMODEL_HS02", "-DMODEL_HS02B", "-o", exe,
                    host / "pid_host.cpp"], check=True)

    def simulate(frames, limit=50, voltage=200, initial=42):
        samples = [(0, initial)] * 32 + frames
        data = "".join(f"{i * 50} {goal} {round(temp * 10)} {voltage} {limit}\n"
                       for i, (goal, temp) in enumerate(samples, 1))
        lines = subprocess.check_output([exe], input=data, text=True).splitlines()
        assert lines[0] == "20 150 2200 10 50 20"
        return list(map(int, lines[34:]))

    for v in (90, 120, 150, 200):
        for limit in (0, 40, 50, 65, 100):
            pwm = simulate([(320, 42)] * 100 + [(0, 42)] * 10 + [(320, 120)] * 40, limit, v)
            assert pwm[0] > 0 and not any(pwm[26:]), (v, limit, pwm)
            assert max(pwm) * (v / 10) ** 2 / 800 <= min(limit or 65, 65) + 0.3
    warmup = [(320, 42 + i * 4) for i in range(70)]
    # The shorter filter allows braking before the ramp ends. At a stable
    # 318 C the controller must still be able to heat.
    assert simulate(warmup + [(320, 318)] * 8)[-1] > 0
    assert not any(simulate(warmup + [(0, 200)] * 20)[-20:])
    assert not any(simulate(warmup + [(320, 340)] * 25)[-15:])
    assert not any(simulate(warmup + [(450, 400)] * 25)[-15:])
    assert not any(simulate(warmup + [(320, 220)] * 70)[-20:])

    # A 3 C sag after reaching target should ask for at least 16 W at
    # 20 V. The same reading during initial warm-up must retain normal gain.
    ready = [(320, 320)] * 60
    assert simulate(ready + [(320, 317)] * 14)[-1] >= 32
    assert simulate([(320, 317)] * 60)[-1] < 20
    # Small contact sags after reaching 280 C, sampled at 20 Hz. At
    # 20 V each PWM tick represents 0.5 W. The floor expires after 20
    # frames and must respect lower user limits and release immediately.
    hot = [(280, 280)] * 63
    sag = hot + [(280, 279)] * 24
    response = simulate(sag, initial=280)[-24:]
    assert response[3:20] == [20] * 17 and max(response[20:]) < 20
    assert simulate(hot + [(280, 278)] * 8, initial=280)[-1] == 40
    assert max(simulate(sag, initial=280, limit=5)) <= 10
    assert simulate(hot + [(280, 279)] * 6 + [(280, 280)], initial=280)[-1] < 20
    assert simulate(hot + [(280, 279)] * 6 + [(0, 279)], initial=280)[-1] == 0
    assert simulate([(280, 279)] * 10, initial=279)[-1] < 20
    assert simulate(hot + [(280, 279.8)] * 8, initial=280)[-1] < 10
    # At 20 V and 2 ohms each PWM tick represents 0.5 W. Four samples
    # of 275.4 C raise the filtered reading in tenths from 275.0 to 275.4.
    dip = [(280, 280)] * 63 + [(280, 275)] * 8
    slow = simulate(dip + [(280, 275.4)] * 4, initial=280)[-5:]
    assert slow == [60, 55, 54, 53, 52], slow
    cold = simulate(dip + [(280, 275.4)] * 4)[-5:]
    assert 0 < cold[0] - cold[1] <= 6, cold
    # A 1 C/frame recovery drops the contact term immediately. Off and
    # over-temperature must never retain residual power after a dip.
    assert simulate(dip + [(280, 279)])[-1] <= 10
    assert simulate(dip + [(0, 275.4)])[-1] == 0
    assert simulate(dip + [(280, 380)])[-1] == 0
    assert simulate(dip + [(280, 275.4)], limit=10)[-1] <= 20
    # A hot iron cooling under load must still cut out on a stuck sensor.
    for stuck in (300, 270, 42):
        samples = ready + [(320, stuck)] * 60
        assert not any(simulate(samples + [(320, 290)] * 20)[-20:])
    # At 50 W each 50 ms frame requests 2.5 J. The first cooling frame
    # is still within the deadband. Frame 35 hits the 85 J contact cutout.
    contact = simulate(ready + [(320, 299 - i) for i in range(40)])[-40:]
    assert contact == [100] * 34 + [0] * 6
    assert simulate([(320, 42)] * 20) == [100] * 16 + [0] * 4
    assert simulate(ready + [(320, 312)] * 14)[-1] == 100
    # Genuine cooling followed by recovery, with over 40 J requested.
    falling = [(320, 320 - i * 2) for i in range(1, 26)]
    rebound = [(320, 270 + i * 2) for i in range(1, 26)]
    trace = simulate(ready + falling + rebound + [(320, 315)] * 25)
    assert max(trace[65:85]) == 100 and trace[-1] > 0
    assert not any(simulate(ready + falling + [(0, 270)] * 10)[-10:])
    for limit in (10, 20, 40, 50, 65):
        assert max(simulate(ready + falling, limit)) <= 2 * limit
print("HS-02B PID tests passed")
