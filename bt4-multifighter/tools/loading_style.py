"""Loading screen: animated (the Ki Storm, the default) or plain (setting loading_screen_style).

The Ki Storm cover is one picture (background, the fighters' portraits and names: packet A and the entrance slices)
plus an animation descriptor the guest emitters draw every frame (loading_protocol.encode_lights): the swirling ki
ribbons and their sparks, the storm (two orbs, bolts, the seam, ring, flash and chevrons), the rotating tick rings,
the banner sheens, the loading dots, the entrance fade and the progress gauge. 'plain' keeps the picture, the
entrance, the fade and the progress gauge with its digits, and leaves out every moving light, so the screen is a
still picture whose gauge fills. Only the descriptor changes: the packets, the guest code and the arena reserve are the
same, and the preference is read for every descriptor (a saved change applies from the next cover).
"""
import time

KEY = 'loading_screen_style'
STYLES = ('animated', 'plain')
PLAIN_KEEP = ('fade', 'gauge')
_cache = ['animated', 0.0]


def preference():
    """The saved style; a settings problem must never cost the cover (animated, as before)."""
    now = time.monotonic()
    if now < _cache[1]:
        return _cache[0]
    try:
        import mod_settings
        value = mod_settings.load_settings().get(KEY, 'animated')
    except Exception:  # noqa: BLE001
        value = 'animated'
    _cache[:] = [value if value in STYLES else 'animated', now+0.5]
    return _cache[0]


def plain(plan):
    """The descriptor plan of the plain screen: the same picture and entrance, no moving lights."""
    lights = plan.get('lights') or {}
    return dict(plan, lights={k: lights[k] for k in PLAIN_KEEP if lights.get(k)})


def applied(plan, style=None):
    style = preference() if style is None else style
    return plain(plan) if style == 'plain' and plan.get('lights') else plan
