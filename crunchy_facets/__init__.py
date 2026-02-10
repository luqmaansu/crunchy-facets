"""
crunchy-facets: Declarative faceted search framework for Django.

Define facets in Python, get counts and breakdowns via API.
"""

__version__ = "0.1.0"

from .facets import FacetSet
from .registry import clear_registry, get_facetset, register

__all__ = ["FacetSet", "register", "get_facetset", "clear_registry"]
