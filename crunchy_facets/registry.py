"""FacetSet registry for crunchy-facets."""

_registry: dict[str, type] = {}


def register(facetset_class: type, ref: str | None = None) -> type:
    """Register a FacetSet class."""
    facet_ref = ref or getattr(facetset_class.Meta, "facet_ref", None)
    if not facet_ref:
        msg = f"FacetSet {facetset_class.__name__} must have a facet_ref"
        raise ValueError(msg)
    _registry[facet_ref] = facetset_class
    return facetset_class


def get_facetset(ref: str) -> type:
    """Get a FacetSet class by ref."""
    if ref not in _registry:
        msg = f"FacetSet '{ref}' is not registered"
        raise LookupError(msg)
    return _registry[ref]


def clear_registry() -> None:
    """Clear the registry. Used in tests."""
    _registry.clear()
