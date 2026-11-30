# Runs once when the Pico powers up (unplug and replug after changing it).
# Makes the Pico appear to the PC as a USB keyboard + absolute mouse, and opens a
# second serial port ("data") that the bot uses to send commands.
import usb_cdc
import usb_hid

# An absolute-position mouse: the PC sends exact coordinates (0..32767 on each axis,
# spanning the primary monitor), so clicks land precisely regardless of mouse
# acceleration. A normal mouse only reports relative movement.
ABS_MOUSE_DESCRIPTOR = bytes((
    0x05, 0x01,        # Usage Page (Generic Desktop)
    0x09, 0x02,        # Usage (Mouse)
    0xA1, 0x01,        # Collection (Application)
    0x85, 0x0B,        #   Report ID (11)
    0x09, 0x01,        #   Usage (Pointer)
    0xA1, 0x00,        #   Collection (Physical)
    0x05, 0x09,        #     Usage Page (Button)
    0x19, 0x01,        #     Usage Minimum (1)
    0x29, 0x03,        #     Usage Maximum (3)
    0x15, 0x00,        #     Logical Minimum (0)
    0x25, 0x01,        #     Logical Maximum (1)
    0x95, 0x03,        #     Report Count (3)
    0x75, 0x01,        #     Report Size (1)
    0x81, 0x02,        #     Input (Data, Variable, Absolute)   3 button bits
    0x95, 0x01,        #     Report Count (1)
    0x75, 0x05,        #     Report Size (5)
    0x81, 0x03,        #     Input (Constant)                   5 padding bits
    0x05, 0x01,        #     Usage Page (Generic Desktop)
    0x09, 0x30,        #     Usage (X)
    0x09, 0x31,        #     Usage (Y)
    0x15, 0x00,        #     Logical Minimum (0)
    0x26, 0xFF, 0x7F,  #     Logical Maximum (32767)
    0x75, 0x10,        #     Report Size (16)
    0x95, 0x02,        #     Report Count (2)
    0x81, 0x02,        #     Input (Data, Variable, Absolute)   X and Y
    0xC0,              #   End Collection
    0xC0,              # End Collection
))

absolute_mouse = usb_hid.Device(
    report_descriptor=ABS_MOUSE_DESCRIPTOR,
    usage_page=0x01,
    usage=0x02,
    report_ids=(11,),
    in_report_lengths=(5,),  # 1 byte buttons + 2 bytes X + 2 bytes Y
    out_report_lengths=(0,),
)

usb_hid.enable((usb_hid.Device.KEYBOARD, absolute_mouse))
usb_cdc.enable(console=True, data=True)
