"""Building blocks every operator shares."""

from solantis_operators.shared.fill import fill
from solantis_operators.shared.fill_mask import build_fill_mask

__all__ = ['build_fill_mask', 'fill']
