"""Grabbing the game's pixels.

dxcam uses the Desktop Duplication API, which is fast and sees DirectX games.
mss (GDI) is the fallback; it can return black frames for exclusive-fullscreen
games, so run AoE2 in borderless/windowed mode.
"""
import time

import numpy as np


class ScreenCapture:
    def __init__(self):
        self._dxcam = None
        self._mss = None
        try:
            import dxcam
            self._dxcam = dxcam.create(output_color="BGR")  # primary monitor
        except Exception as exc:
            print(f"dxcam unavailable ({exc}); falling back to mss")
            import mss
            self._mss = mss.mss()

    def grab(self, left: int, top: int, width: int, height: int) -> np.ndarray:
        """A BGR image (height x width x 3) of that screen rectangle."""
        if self._dxcam is not None:
            region = (left, top, left + width, top + height)
            for _ in range(25):
                # new_frame_only=False: return the latest frame even if the screen is static.
                frame = self._dxcam.grab(region=region, new_frame_only=False)
                if frame is not None:
                    return frame
                time.sleep(0.02)
            raise RuntimeError("dxcam returned no frame; is the game on the primary monitor?")
        shot = self._mss.grab({"left": left, "top": top, "width": width, "height": height})
        return np.ascontiguousarray(np.array(shot)[:, :, :3])  # BGRA -> BGR
