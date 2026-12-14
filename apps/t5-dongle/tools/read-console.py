import sys, time, glob
import serial

port = sys.argv[1] if len(sys.argv) > 1 else '/dev/ttyACM1'
buf = b''
try:
    s = serial.Serial(port, 115200, timeout=0.3)
except Exception as e:
    print("OPEN FAILED:", e); sys.exit(1)

t_end = time.time() + 7
while time.time() < t_end:
    buf += s.read(8192)

if not buf.strip():
    s.write(b"\r")
    time.sleep(1.0)
    t_end = time.time() + 4
    while time.time() < t_end:
        buf += s.read(8192)
s.close()

txt = buf.decode('utf-8', 'replace')
print("BYTES:", len(buf))
print(txt[-4000:])
