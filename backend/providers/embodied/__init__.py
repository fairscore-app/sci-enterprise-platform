"""providers/embodied — embodied carbon providers."""
from .base import EmbodiedCarbonProvider
from .boavizta import BoaviztaProvider

__all__ = [
    "EmbodiedCarbonProvider",
    "BoaviztaProvider",
]
