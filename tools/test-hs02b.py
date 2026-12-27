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
static_assert(MAX_TEMP_C == 400 && HARDWARE_MAX_WATTAGE_X10 == 650 && TIP_RESISTANCE == 25, "B limits");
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
