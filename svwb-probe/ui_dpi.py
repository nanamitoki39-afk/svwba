"""Native DPI rendering shared by all assistant windows. Call before creating Tk."""
import os
SCALE = 1.0

def enable():
    global SCALE
    if os.environ.get("SVWB_NO_DPI") == "1":
        SCALE = 1.0
        return SCALE
    try:
        import ctypes
        user = ctypes.windll.user32
        accepted = False
        try:
            # Win10: render window borders/controls at native monitor pixels.
            fn = user.SetProcessDpiAwarenessContext
            fn.argtypes = [ctypes.c_void_p]
            fn.restype = ctypes.c_bool
            accepted = bool(fn(ctypes.c_void_p(-4)))  # PER_MONITOR_AWARE_V2
        except (AttributeError, OSError):
            pass
        if not accepted:
            try:
                # HRESULT failures do not raise; explicitly inspect the result.
                result = ctypes.windll.shcore.SetProcessDpiAwareness(2)
                accepted = result == 0 or (result & 0xffffffff) == 0x80070005
            except (AttributeError, OSError):
                pass
        if not accepted:
            user.SetProcessDPIAware()
        SCALE = float(user.GetDpiForSystem()) / 96.0
    except (AttributeError, OSError):
        SCALE = 1.0
    if not .75 <= SCALE <= 4.0:
        SCALE = 1.0
    return SCALE

def configure_tk(root):
    """Set font pixel density once per interpreter, before any custom fonts."""
    if getattr(root, '_svwb_native_fonts', False):
        return
    dpi = 96.0 * SCALE
    try:
        import ctypes
        fn = ctypes.windll.user32.GetDpiForWindow
        fn.argtypes = [ctypes.c_void_p]
        fn.restype = ctypes.c_uint
        dpi = float(fn(ctypes.c_void_p(root.winfo_id()))) or dpi
    except (AttributeError, OSError):
        pass
    if os.environ.get('SVWB_NO_DPI') == '1':
        return
    root.tk.call('tk', 'scaling', dpi / 72.0)
    import tkinter.font as fonts
    # Cover dialogs/menus that omit an explicit font; preserve individual sizes.
    for name in ('TkDefaultFont','TkTextFont','TkMenuFont','TkHeadingFont',
                 'TkCaptionFont','TkSmallCaptionFont','TkIconFont','TkTooltipFont'):
        try:
            fonts.nametofont(name, root=root).configure(family='Microsoft YaHei UI')
        except Exception:
            pass
    root._svwb_native_fonts = True

def px(value):
    return int(round(float(value) * SCALE))
