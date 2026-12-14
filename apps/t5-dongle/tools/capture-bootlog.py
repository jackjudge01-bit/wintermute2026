import glob, sys, time
import serial

OUT = "/home/enterprise/violin/esp32cap/marauder/bootlog.txt"
TOTAL = 25.0

buf = b""
deadline = time.time() + TOTAL
port = None
resets = 0

def port_now():
    c = glob.glob("/dev/ttyACM*")
    return c[0] if c else None

# First open triggers the core reset; capture from there.
while time.time() < deadline:
    if port is None:
        port = port_now()
        if port is None:
            time.sleep(0.1)
            continue
    try:
        ser = serial.Serial(port, 115200, timeout=0.2)
    except Exception:
        port = None
        time.sleep(0.1)
        continue
    try:
        while time.time() < deadline:
            buf += ser.read(4096)
    except Exception:
        resets += 1
    finally:
        try:
            ser.close()
        except Exception:
            pass
        port = None

open(OUT, "wb").write(buf)
print("bytes:", len(buf), "reconnects:", resets, "->", OUT)
print(buf.decode("utf-8", "replace"))
