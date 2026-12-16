# gyro_test.py - find which MPU6050 gyro axis moves when the fan switch is clicked
# run:  python -m mpremote connect COM7 run gyro_test.py   (15 s)
import struct, time
from machine import I2C, Pin
i2c = I2C(0, scl=Pin(9), sda=Pin(8))
i2c.writeto_mem(0x68, 0x6B, b"\x00")
print("15 s: click the fan switch ON (right) and OFF (left), slowly, a few times")
end = time.ticks_add(time.ticks_ms(), 15000)
while time.ticks_diff(end, time.ticks_ms()) > 0:
    mx = [0.0, 0.0, 0.0]          # value with the biggest size per axis (deg/s)
    t0 = time.ticks_ms()
    while time.ticks_diff(time.ticks_ms(), t0) < 200:
        g = struct.unpack(">hhh", i2c.readfrom_mem(0x68, 0x43, 6))
        for i in range(3):
            v = g[i] / 131
            if abs(v) > abs(mx[i]):
                mx[i] = v
        time.sleep_ms(5)
    if max(abs(v) for v in mx) > 30:
        print("x %6.0f   y %6.0f   z %6.0f" % (mx[0], mx[1], mx[2]))
print("done")
