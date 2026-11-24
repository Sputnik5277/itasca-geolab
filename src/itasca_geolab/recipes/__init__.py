"""Per-case render recipes.

Each case lives in its own module so that editing one case cannot change the
reviewed pins of another. ``gui_diag_recipes`` re-exports everything from here
for backward compatibility with the registered render entries.
"""
from . import common, rockslide, buttress, slidingwedge, pullout, arraystrength, shearpull, restitution, granulometry

__all__ = [
    "common", "rockslide", "buttress", "slidingwedge", "pullout",
    "arraystrength", "shearpull", "restitution", "granulometry",
]
