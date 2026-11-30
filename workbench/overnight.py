"""Request that Windows stays awake for unattended jobs while respecting explicit user sleep."""
import ctypes
import os

from . import store as st


def keep_awake(enabled):
    if os.name!="nt":
        return
    # This thread owns the request. No power plan, lock screen or display settings are changed.
    flags=0x80000000 | (1 if enabled else 0)
    success=ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint32(flags))
    st.configure("awake",("active" if enabled else "off") if success else "unavailable")
