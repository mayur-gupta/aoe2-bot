# Turns text commands from the PC into USB keyboard/mouse reports.
#
# One command per line:
#   kd NAME    key down   (NAME is an adafruit_hid Keycode name, e.g. H, PERIOD, LEFT_CONTROL)
#   ku NAME    key up
#   mv X Y     move the mouse to X, Y (0..32767 across the primary monitor)
#   md B       mouse button down (1 = left, 2 = right, 4 = middle)
#   mu B       mouse button up
#   ra         release every key and button
import struct

import usb_cdc
import usb_hid
from adafruit_hid.keyboard import Keyboard
from adafruit_hid.keycode import Keycode

serial = usb_cdc.data
if serial is None:
    raise RuntimeError("The data serial port is off: copy boot.py to the Pico, then unplug and replug it")

keyboard = Keyboard(usb_hid.devices)
mouse = None
for device in usb_hid.devices:
    if device.usage_page == 0x01 and device.usage == 0x02:
        mouse = device

buttons = 0
x = 0
y = 0


def send_mouse():
    mouse.send_report(struct.pack("<BHH", buttons, x, y))


def handle(line):
    global buttons, x, y
    parts = line.split()
    if not parts:
        return
    cmd, args = parts[0], parts[1:]
    if cmd == "kd":
        keyboard.press(getattr(Keycode, args[0]))
    elif cmd == "ku":
        keyboard.release(getattr(Keycode, args[0]))
    elif cmd == "mv":
        x, y = int(args[0]), int(args[1])
        send_mouse()
    elif cmd == "md":
        buttons |= int(args[0])
        send_mouse()
    elif cmd == "mu":
        buttons &= ~int(args[0])
        send_mouse()
    elif cmd == "ra":
        keyboard.release_all()
        buttons = 0
        send_mouse()
    else:
        print("unknown command:", line)


buffer = b""
while True:
    waiting = serial.in_waiting
    if waiting:
        buffer += serial.read(waiting)
        while b"\n" in buffer:
            line, buffer = buffer.split(b"\n", 1)
            try:
                handle(line.decode().strip())
            except Exception as error:
                print("bad command", line, error)
