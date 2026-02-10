"""FacetSet base class for crunchy-facets."""

import logging
import os

from django.db.models import Case, F, IntegerField, Q, Value, When
from django.db.models.functions import Cast, Coalesce, NullIf

logger = logging.getLogger("crunchy_facets")

# Rust extension configuration
# Set CRUNCHY_FACETS_DISABLE_RUST=1 to force Python fallback
_RUST_DISABLED = os.environ.get("CRUNCHY_FACETS_DISABLE_RUST", "").lower() in ("1", "true", "yes")
_RUST_AVAILABLE = False
_rust_build_nested_tree = None

if not _RUST_DISABLED:
    try:
        from crunchy_facets_rs import build_nested_tree as _rust_build_nested_tree

        _RUST_AVAILABLE = True
        logger.info("crunchy-facets: Rust extension loaded (crunchy_facets_rs)")
    except ImportError:
        logger.info("crunchy-facets: Rust extension not installed, using Python fallback")
else:
    logger.info("crunchy-facets: Rust extension disabled via CRUNCHY_FACETS_DISABLE_RUST")


def get_backend_info() -> dict:
    """Get information about the current backend configuration."""
    return {
        "rust_available": _RUST_AVAILABLE,
        "rust_disabled": _RUST_DISABLED,
        "active_backend": "rust" if _RUST_AVAILABLE and not _RUST_DISABLED else "python",
    }


class FacetSetMeta(type):
    """Metaclass that auto-registers FacetSet subclasses."""

    def __new__(mcs, name, bases, namespace):
        cls = super().__new__(mcs, name, bases, namespace)

        # Skip registration for the base FacetSet class
        if name != "FacetSet" and hasattr(cls, "Meta"):
            from .registry import register

            register(cls)

        return cls


class FacetSet(metaclass=FacetSetMeta):
    """
    Base class for defining faceted search on a Django model.

    Usage:
        class ProductFacets(FacetSet):
            class Meta:
                facet_ref = "product_facets"
                model = Product
                dimensions = ["category", "brand"]
    """

    # Subclasses must define their own Meta class with:
    #   facet_ref: str - unique identifier
    #   model: type - Django model class
    #   dimensions: list[str] - fields to group by
    #   measures: dict - named aggregations, e.g. {"product": Count("pk")}

    def get_queryset(self):
        """Get the base queryset for this facet set."""
        return self.Meta.model.objects.all()

    def get_facets(
        self,
        dimensions: list[str],
        measure: str,
        filters: dict | None = None,
    ) -> dict:
        """
        Get nested facets for given dimensions using batch queries.

        Uses O(D) queries where D = number of dimensions, regardless of data cardinality.
        Each dimension level is queried once with cumulative GROUP BY, then assembled
        into a nested tree structure in Python.

        Args:
            dimensions: List of dimension names to nest (first is top-level)
            measure: The aggregation measure name
            filters: Optional filters to apply

        Returns:
            Dict with dimension name as key, containing label, data with nested facets
        """
        if not dimensions:
            return {}

        aggregation = self._get_measure_aggregation(measure)

        # Step 1: Run one query per dimension level (batch approach)
        # Each query groups by all dimensions up to that level
        level_results = []
        for depth in range(len(dimensions)):
            dims_for_query = dimensions[: depth + 1]
            rows = self._query_dimension_level(
                dims_for_query, measure, aggregation, filters
            )
            level_results.append(rows)

        # Step 2: Build nested tree from flat results
        return self._build_nested_tree(dimensions, measure, level_results)

    def _query_dimension_level(
        self,
        dimensions: list[str],
        measure: str,
        aggregation,
        filters: dict | None,
    ) -> list[dict]:
        """
        Query a single dimension level with GROUP BY on all dimensions up to this level.

        For dimensions [A, B, C], this returns rows grouped by (A, B, C) with the measure.
        """
        qs = self.get_queryset()
        if filters:
            for filter_dim, filter_values in filters.items():
                if filter_dim not in self.Meta.dimensions:
                    continue  # Skip unknown filter keys
                if filter_values:
                    qs = self._apply_filter(qs, filter_dim, filter_values)

        # Build annotations and values for all dimensions in this level
        values_fields = []
        annotations = {}

        for i, dimension in enumerate(dimensions):
            field = self._get_dimension_field(dimension)
            display_key = f"_dim{i}_value"
            extra_fields = self._get_extra_fields(dimension)

            # Coalesce NULL and empty string to "(empty)" for display
            annotations[display_key] = Coalesce(NullIf(F(field), Value("")), Value("(empty)"))
            values_fields.append(display_key)

            # Include extra_fields (like id) for each dimension
            for output_key, field_path in extra_fields.items():
                values_fields.append(field_path)

        # Apply annotations and run query
        qs = qs.annotate(**annotations)
        rows = list(
            qs.values(*values_fields)
            .annotate(**{measure: aggregation})
            .order_by(*[f"-{measure}"] + [f"_dim{i}_value" for i in range(len(dimensions))])
        )

        # Post-process rows to include dimension metadata
        processed = []
        for row in rows:
            item = {"_dimensions": []}
            for i, dimension in enumerate(dimensions):
                extra_fields = self._get_extra_fields(dimension)
                dim_data = {
                    "dimension": dimension,
                    "value": row[f"_dim{i}_value"],
                }
                # Add extra fields
                for output_key, field_path in extra_fields.items():
                    dim_data[output_key] = row.get(field_path)
                item["_dimensions"].append(dim_data)
            item[measure] = row[measure]
            processed.append(item)

        return processed

    def _build_nested_tree(
        self,
        dimensions: list[str],
        measure: str,
        level_results: list[list[dict]],
    ) -> dict:
        """
        Build nested tree structure from flat query results.

        level_results[0] = rows grouped by dim1
        level_results[1] = rows grouped by dim1, dim2
        level_results[2] = rows grouped by dim1, dim2, dim3
        etc.

        Uses Rust extension if available (10-20x faster), otherwise falls back to Python.
        If Rust fails at runtime, logs error and falls back to Python.
        """
        if not dimensions:
            return {}

        # Use Rust implementation if available
        if _RUST_AVAILABLE and _rust_build_nested_tree is not None:
            dim_configs = {
                dim: {"label": cfg.get("label", dim.title())}
                for dim, cfg in self.Meta.dimensions.items()
            }
            try:
                return _rust_build_nested_tree(
                    dimensions, measure, level_results, dim_configs
                )
            except Exception as e:
                # Log error and fall back to Python - don't crash in production!
                logger.error(
                    f"crunchy-facets: Rust extension failed, falling back to Python: {e}",
                    exc_info=True,
                )

        # Python fallback implementation
        top_dimension = dimensions[0]
        dim_config = self.Meta.dimensions.get(top_dimension, {})

        def build_level(depth: int, parent_path: list[str]) -> list[dict]:
            """Build data for a specific level, filtered by parent path."""
            current_rows = level_results[depth]

            # Filter rows matching parent path
            matching_rows = []
            for row in current_rows:
                matches = True
                for i, parent_val in enumerate(parent_path):
                    if row["_dimensions"][i]["value"] != parent_val:
                        matches = False
                        break
                if matches:
                    matching_rows.append(row)

            # Deduplicate by current dimension value (we want unique values at this level)
            seen = set()
            unique_rows = []
            for row in matching_rows:
                val = row["_dimensions"][depth]["value"]
                if val not in seen:
                    seen.add(val)
                    unique_rows.append(row)

            # Build output items
            items = []
            for row in unique_rows:
                dim_data = row["_dimensions"][depth]
                item = {}

                # Add extra fields (id, etc.)
                for key, val in dim_data.items():
                    if key not in ("dimension", "value"):
                        item[key] = val

                item["value"] = dim_data["value"]
                item[measure] = row[measure]

                # Recursively build children if more dimensions
                if depth + 1 < len(dimensions):
                    child_path = parent_path + [dim_data["value"]]
                    child_data = build_level(depth + 1, child_path)
                    child_dim = dimensions[depth + 1]
                    child_config = self.Meta.dimensions.get(child_dim, {})
                    item["facets"] = {
                        child_dim: {
                            "label": child_config.get("label", child_dim.title()),
                            "data": child_data,
                        }
                    }

                items.append(item)

            return items

        # Build from root
        root_data = build_level(0, [])

        return {
            top_dimension: {
                "label": dim_config.get("label", top_dimension.title()),
                "data": root_data,
            }
        }

    def get_all_facets(
        self,
        filters: dict[str, list] | None = None,
        use_union: bool | None = None,
    ) -> dict:
        """
        Get all dimensions with all measures as flat siblings.

        Implements SELF-EXCLUSION for facet pane UX:
        - Each dimension ignores its own filter (so user can change selection)
        - Cross-filters from other dimensions ARE applied

        Args:
            filters: Dict mapping dimension names to lists of values.
                     Example: {"category": ["Electronics"], "brand": ["Sony", "LG"]}
            use_union: Force UNION (True) or sequential (False) query strategy.
                       None = auto: UNION when no filters, sequential when filters.
                       Useful for A/B testing performance.

        Returns:
            Dict with each dimension as key, containing label and data with all measures.
        """
        # Determine query strategy
        if use_union is True:
            # Forced UNION (for benchmarking - note: ignores filters!)
            return self._get_all_facets_union()
        elif use_union is False:
            # Forced sequential
            return self._get_all_facets_sequential(filters)
        else:
            # Auto: UNION when no filters AND no extra_fields
            # UNION requires identical columns across sub-queries, so extra_fields
            # (which vary per dimension) force sequential mode.
            if not filters:
                has_extra = any(
                    self._get_extra_fields(dim) for dim in self.Meta.dimensions
                )
                if not has_extra:
                    return self._get_all_facets_union()
            # Fall back to sequential when filters or extra_fields present
            return self._get_all_facets_sequential(filters)

    def _get_all_facets_sequential(self, filters: dict[str, list] | None) -> dict:
        """
        Get all facets using one query per dimension (original implementation).

        Used when filters require self-exclusion (each dimension ignores its own filter).
        """
        result = {}
        for dimension, dim_config in self.Meta.dimensions.items():
            # Start fresh for each dimension
            qs = self.get_queryset()
            extra_fields = self._get_extra_fields(dimension)

            # Apply cross-filters (EXCLUDE own dimension's filter)
            if filters:
                for filter_dim, filter_values in filters.items():
                    if filter_dim == dimension:
                        continue  # SELF-EXCLUSION: skip own filter
                    if filter_dim not in self.Meta.dimensions:
                        continue  # Skip unknown filter keys
                    if filter_values:
                        qs = self._apply_filter(qs, filter_dim, filter_values)

            # Build aggregations for all measures
            aggregations = {
                name: agg for name, agg in self.Meta.measures.items()
            }

            # Get the actual field path (supports FK traversal via 'field' config)
            field = self._get_dimension_field(dimension)

            # Coalesce NULL and empty string to "(empty)" for display
            display_value = Coalesce(NullIf(F(field), Value("")), Value("(empty)"))

            # Check if this dimension has selected values to pin
            selected_values = filters.get(dimension, []) if filters else []

            # Determine sort order and type
            sort_order = dim_config.get("sort_order", "desc")
            sort_type = dim_config.get("sort_type")  # "numeric" for integer sorting

            # Build the query with annotations
            qs = qs.annotate(_display_value=display_value)

            # Add numeric sort key if needed
            sort_field = "_display_value"
            if sort_type == "numeric":
                qs = qs.annotate(_sort_key=Cast("_display_value", IntegerField()))
                sort_field = "_sort_key"

            if sort_order == "asc":
                base_order = [sort_field]
            else:
                base_order = [*[f"-{name}" for name in self.Meta.measures], sort_field]

            # Pin selected values to top using Case/When
            if selected_values:
                pin_annotation = Case(
                    When(_display_value__in=selected_values, then=Value(0)),
                    default=Value(1),
                )
                qs = qs.annotate(_is_selected=pin_annotation)
                order_by = ["_is_selected", *base_order]
            else:
                order_by = base_order

            # Include extra_fields in values
            values_fields = ["_display_value"]
            for field_path in extra_fields.values():
                values_fields.append(field_path)

            rows = (
                qs.values(*values_fields)
                .annotate(**aggregations)
                .order_by(*order_by)
            )

            data = []
            for row in rows:
                item = {}
                # Add extra fields first (id, parent, etc.)
                for output_key, field_path in extra_fields.items():
                    item[output_key] = row[field_path]
                item["value"] = row["_display_value"]
                for measure_name in self.Meta.measures:
                    item[measure_name] = row[measure_name]
                data.append(item)

            result[dimension] = {
                "label": dim_config.get("label", dimension.title()),
                "data": data,
            }

        return result

    def _get_all_facets_union(self) -> dict:
        """
        Get all facets using a single UNION query (optimized for no filters).

        Instead of N queries (one per dimension), executes 1 query with UNION ALL.
        This eliminates N-1 network round-trips, typically 3-4x faster for remote DBs.

        Note: extra_fields (like IDs) are not included in UNION to ensure all
        sub-queries have the same column count. For most facet panel UX, the
        value and count are sufficient.

        Returns:
            Dict with each dimension as key, containing label and data with all measures.
        """
        from django.db.models import CharField

        base_qs = self.get_queryset()
        union_queries = []
        dimension_meta = {}  # Store metadata for post-processing

        # Build one sub-query per dimension, all with SAME column structure
        # Columns: _dimension, _display_value, [measures...]
        for dimension, dim_config in self.Meta.dimensions.items():
            field = self._get_dimension_field(dimension)

            # Store metadata for later
            dimension_meta[dimension] = {
                "config": dim_config,
            }

            # Coalesce NULL and empty string to "(empty)" for display
            display_value = Coalesce(NullIf(F(field), Value("")), Value("(empty)"))

            # Build aggregations for all measures
            aggregations = {name: agg for name, agg in self.Meta.measures.items()}

            # Annotate with dimension name and display value
            qs = base_qs.annotate(
                _dimension=Value(dimension, output_field=CharField()),
                _display_value=display_value,
            )

            # UNION requires same columns - only include dimension, value, measures
            # (extra_fields like IDs vary per dimension, so we skip them here)
            values_fields = ["_dimension", "_display_value"]

            # Group by dimension + display value
            qs = qs.values(*values_fields).annotate(**aggregations)

            union_queries.append(qs)

        # Execute single UNION ALL query
        if not union_queries:
            return {}

        combined_qs = union_queries[0]
        for qs in union_queries[1:]:
            combined_qs = combined_qs.union(qs, all=True)

        # Fetch all results in one query
        all_rows = list(combined_qs)

        # Group results by dimension and build response structure
        result = {}
        rows_by_dimension = {}
        for row in all_rows:
            dim_name = row["_dimension"]
            if dim_name not in rows_by_dimension:
                rows_by_dimension[dim_name] = []
            rows_by_dimension[dim_name].append(row)

        # Build result dict with proper sorting and structure
        for dimension, dim_config in self.Meta.dimensions.items():
            config = dimension_meta[dimension]["config"]
            rows = rows_by_dimension.get(dimension, [])

            # Sort by measure (descending) then value
            measure_names = list(self.Meta.measures.keys())
            if measure_names:
                primary_measure = measure_names[0]
                sort_order = config.get("sort_order", "desc")
                sort_type = config.get("sort_type")

                if sort_type == "numeric":
                    # Numeric sort
                    def sort_key(r):
                        try:
                            return (-(r.get(primary_measure) or 0), int(r["_display_value"]))
                        except (ValueError, TypeError):
                            return (-(r.get(primary_measure) or 0), r["_display_value"])
                elif sort_order == "asc":
                    sort_key = lambda r: (r["_display_value"],)
                else:
                    sort_key = lambda r: (-(r.get(primary_measure) or 0), r["_display_value"])

                rows = sorted(rows, key=sort_key)

            # Build data list (no extra_fields in UNION path)
            data = []
            for row in rows:
                item = {"value": row["_display_value"]}
                for measure_name in self.Meta.measures:
                    item[measure_name] = row.get(measure_name)
                data.append(item)

            result[dimension] = {
                "label": config.get("label", dimension.title()),
                "data": data,
            }

        return result

    def get_dimension(
        self,
        dimension: str,
        filters: dict[str, list] | None = None,
        search: str | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> dict:
        """
        Get a single dimension with all measures.

        Implements SELF-EXCLUSION: the dimension's own filter is ignored,
        but cross-filters from other dimensions are applied.

        Args:
            dimension: The dimension name to query
            filters: Optional cross-filters to apply
            search: Optional text to filter dimension values (case-insensitive)
            limit: Optional max number of values to return
            offset: Starting position (default 0)

        Returns:
            Dict with dimension, label, data, and has_more (if limit specified).
        """
        # Validate dimension exists
        if dimension not in self.Meta.dimensions:
            raise LookupError(f"Unknown dimension '{dimension}'")

        dim_config = self.Meta.dimensions.get(dimension, {})
        extra_fields = self._get_extra_fields(dimension)
        qs = self.get_queryset()

        # Apply cross-filters (EXCLUDE own dimension's filter)
        if filters:
            for filter_dim, filter_values in filters.items():
                if filter_dim == dimension:
                    continue  # SELF-EXCLUSION
                if filter_dim not in self.Meta.dimensions:
                    continue  # Skip unknown filter keys
                if filter_values:
                    qs = self._apply_filter(qs, filter_dim, filter_values)

        # Apply search filter on dimension values
        if search:
            qs = qs.filter(self.get_search_filter(dimension, search))

        # Build aggregations for all measures
        aggregations = {name: agg for name, agg in self.Meta.measures.items()}

        # Get the actual field path (supports FK traversal via 'field' config)
        field = self._get_dimension_field(dimension)

        # Coalesce NULL and empty string to "(empty)" for display
        # NullIf converts '' to NULL, then Coalesce converts NULL to "(empty)"
        display_value = Coalesce(NullIf(F(field), Value("")), Value("(empty)"))

        # Check if this dimension has selected values to pin
        selected_values = filters.get(dimension, []) if filters else []

        # Determine sort order and type
        sort_order = dim_config.get("sort_order", "desc")
        sort_type = dim_config.get("sort_type")  # "numeric" for integer sorting

        # Build the query with annotations
        qs = qs.annotate(_display_value=display_value)

        # Add numeric sort key if needed
        sort_field = "_display_value"
        if sort_type == "numeric":
            qs = qs.annotate(_sort_key=Cast("_display_value", IntegerField()))
            sort_field = "_sort_key"

        if sort_order == "asc":
            base_order = [sort_field]
        else:
            # Default: descending by measure, then alphabetical
            base_order = [*[f"-{name}" for name in self.Meta.measures], sort_field]

        # Pin selected values to top using Case/When
        if selected_values:
            pin_annotation = Case(
                When(_display_value__in=selected_values, then=Value(0)),
                default=Value(1),
            )
            qs = qs.annotate(_is_selected=pin_annotation)
            order_by = ["_is_selected", *base_order]
        else:
            order_by = base_order

        # Include extra_fields in values
        values_fields = ["_display_value"]
        for field_path in extra_fields.values():
            values_fields.append(field_path)

        rows = (
            qs.values(*values_fields)
            .annotate(**aggregations)
            .order_by(*order_by)
        )

        # Get total count before pagination (only if limit specified)
        total = None
        if limit is not None:
            total = rows.count()
            # Apply pagination: fetch one extra to determine has_more
            rows = rows[offset : offset + limit + 1]

        data = []
        for row in rows:
            item = {}
            # Add extra fields first (id, parent, etc.)
            for output_key, field_path in extra_fields.items():
                item[output_key] = row[field_path]
            item["value"] = row["_display_value"]
            for measure_name in self.Meta.measures:
                item[measure_name] = row[measure_name]
            data.append(item)

        result = {
            "dimension": dimension,
            "label": dim_config.get("label", dimension.title()),
        }

        # If paginated, add total, has_more and trim data
        if limit is not None:
            has_more = len(data) > limit
            result["data"] = data[:limit]
            result["has_more"] = has_more
            result["total"] = total
        else:
            result["data"] = data

        return result

    def get_search_filter(self, dimension: str, search: str) -> Q:
        """
        Build a Q object for searching dimension values.

        Override this method for custom search logic (e.g., FK traversal,
        searching multiple fields).

        Args:
            dimension: The dimension being searched
            search: The search text

        Returns:
            Q object for filtering

        Example override for FK:
            def get_search_filter(self, dimension, search):
                if dimension == "brand":
                    return Q(brand__name__icontains=search)
                return super().get_search_filter(dimension, search)
        """
        dim_config = self.Meta.dimensions.get(dimension, {})
        # search_field overrides field, which overrides dimension key
        field = dim_config.get("field", dimension)
        search_field = dim_config.get("search_field", field)
        return Q(**{f"{search_field}__icontains": search})

    def _get_measure_aggregation(self, measure: str):
        """Get the Django aggregation for a measure name."""
        if not hasattr(self.Meta, "measures") or measure not in self.Meta.measures:
            raise LookupError(f"Unknown measure '{measure}'")
        return self.Meta.measures[measure]

    def _get_dimension_field(self, dimension: str) -> str:
        """Get the field path for a dimension (supports FK traversal via 'field' config)."""
        dim_config = self.Meta.dimensions.get(dimension, {})
        return dim_config.get("field", dimension)

    def _apply_filter(self, qs, dimension: str, values: list) -> "QuerySet":
        """Apply filter for a dimension, handling (empty) specially.

        (empty) represents NULL or empty string values in the database.
        """
        field = self._get_dimension_field(dimension)

        # Separate (empty) from regular values
        has_empty = "(empty)" in values
        regular_values = [v for v in values if v != "(empty)"]

        if has_empty and regular_values:
            # Both (empty) and regular values: use OR
            qs = qs.filter(
                Q(**{f"{field}__in": regular_values})
                | Q(**{f"{field}__isnull": True})
                | Q(**{field: ""})
            )
        elif has_empty:
            # Only (empty): filter for NULL or empty string
            qs = qs.filter(Q(**{f"{field}__isnull": True}) | Q(**{field: ""}))
        else:
            # Only regular values: standard __in filter
            qs = qs.filter(**{f"{field}__in": regular_values})

        return qs

    def _get_extra_fields(self, dimension: str) -> dict[str, str]:
        """
        Get extra fields for a dimension (for including additional fields in response).

        Logic:
        1. If extra_fields is explicitly set (including {}), use that value
        2. Else if pk_field is set (backward compat), convert to {"id": pk_field}
        3. Else if field uses FK traversal (contains __), auto-detect {"id": "fk_id"}
        4. Otherwise return empty dict (no extra fields)

        Returns:
            Dict mapping output JSON key -> database field path
            Example: {"id": "brand_id", "country": "brand__country"}
        """
        dim_config = self.Meta.dimensions.get(dimension, {})

        # Explicit extra_fields takes precedence (including {} to disable)
        if "extra_fields" in dim_config:
            return dim_config["extra_fields"] or {}

        # Backward compat: pk_field -> extra_fields
        if "pk_field" in dim_config:
            pk_field = dim_config["pk_field"]
            return {"id": pk_field} if pk_field else {}

        # Auto-detect from FK traversal
        field = dim_config.get("field", dimension)
        if "__" in field:
            # field="brand__name" -> extra_fields={"id": "brand_id"}
            # field="team__department__name" -> extra_fields={"id": "team__department_id"}
            parts = field.split("__")
            fk_path = "__".join(parts[:-1])  # All except last (the field name)
            return {"id": f"{fk_path}_id"}

        return {}

    def _get_pk_field(self, dimension: str) -> str | None:
        """
        Get the pk_field for a dimension (for including ID in response).

        DEPRECATED: Use _get_extra_fields() instead. Kept for backward compatibility.

        Logic:
        1. If pk_field is explicitly set (including None), use that value
        2. If field uses FK traversal (contains __), auto-detect the FK id field
        3. Otherwise return None (no ID in response)

        Returns:
            Field path for the ID, or None if no ID should be included
        """
        dim_config = self.Meta.dimensions.get(dimension, {})

        # Explicit pk_field takes precedence (including None to disable)
        if "pk_field" in dim_config:
            return dim_config["pk_field"]

        # Auto-detect from FK traversal
        field = dim_config.get("field", dimension)
        if "__" in field:
            # field="brand__name" -> pk_field="brand_id"
            fk_base = field.split("__")[0]
            return f"{fk_base}_id"

        return None
