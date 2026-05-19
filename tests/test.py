import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import time

from alpaca.focuser import Focuser
from config import config


foc = Focuser(f"{config.server.host}:{config.server.port}", 0)

print(f"  Name:   {foc.Name}")
print(f"  Driver: {foc.DriverVersion}\n")

# Connect
print("Connecting...")
foc.Connected = True
print(f"  Connected: {foc.Connected}")

# Read parameters
print(f"  Absolute:           {foc.Absolute}")
print(f"  MaxStep:            {foc.MaxStep}")
print(f"  MaxIncrement:       {foc.MaxIncrement}")
print(f"  Position:           {foc.Position}")
print(f"  TempCompAvailable:  {foc.TempCompAvailable}")
print(f"  TempComp:           {foc.TempComp}")

# Cycle through a few positions across the range, parking at the far stop
# (MaxStep) at the end. Astromechanics encoder counts aren't 14-bit mapped
# like Birger; pick targets evenly across [0, MaxStep] so we exercise both
# halves of the calibrated range.
max_step = foc.MaxStep
for target in [
    max_step // 4,
    max_step // 2,
    3 * max_step // 4,
    0,
    max_step,
]:
    print(f"\nMoving to position {target}...")
    foc.Move(target)
    t0 = time.time()
    while foc.IsMoving:
        time.sleep(0.5)
        if (time.time() - t0) > 60:
            print("  Timed out waiting for move")
            break
    print(f"  Position: {foc.Position}")
    time.sleep(1)

# Disconnect
print("\nDisconnecting...")
foc.Connected = False
print(f"  Connected: {foc.Connected}")
print()
