"""
AbletonWebRemote — Ableton Live 12 MIDI Remote Script

Install folder:
  ~/Music/Ableton/User Library/Remote Scripts/AbletonWebRemote/

Then select "AbletonWebRemote" under:
  Ableton Live -> Settings -> Link, Tempo & MIDI -> Control Surface
"""

from .version import VERSION
from .web_remote_surface import AbletonWebRemoteSurface

__version__ = VERSION


def create_instance(c_instance):
    return AbletonWebRemoteSurface(c_instance)
