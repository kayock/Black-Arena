"""Black Arena — AI-versus-AI adversarial research playground.

Meridian is the arena engine; Black Arena is the application identity.
Pure Python standard library implementation: no third-party runtime dependencies.
"""

import os as _os
with open(_os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "VERSION.txt")) as _vf:
    __version__ = _vf.read().strip()
APP_NAME = "Black Arena"
ENGINE_NAME = "Meridian"
