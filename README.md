# django-crunchy-facets

Declarative faceted search and multi-dimensional aggregation framework for Django.

## Philosophy

**Define once in Python, get REST APIs automatically.**

One FacetSet definition powers filter panels, analytics dashboards, and drill-down views.

## Installation

```bash
pip install django-crunchy-facets
```

Add to your Django project:

```python
# urls.py
from django.urls import include, path

urlpatterns = [
    path("facets/", include("crunchy_facets.urls")),
]
```

## Quick Start

```python
from django.db.models import Count, Sum
from crunchy_facets import FacetSet

class ProductFacets(FacetSet):
    class Meta:
        facet_ref = "products"
        model = Product
        dimensions = {
            "category": {"label": "Category"},
            "brand": {"label": "Brand"},
        }
        measures = {
            "product": Count("pk"),
            "revenue": Sum("price"),
        }
```

That's it. You get three endpoints automatically:

```
GET /facets/products/                    # All dimensions, all measures
GET /facets/products/brand/              # Single dimension with search/pagination
GET /facets/products/category/product/   # Nested drill-down analytics
```

## API Endpoints

### 1. Flat Endpoint: `GET /{facet_ref}/`

Returns all dimensions with all measures as siblings. Ideal for filter panels.

```json
{
  "facets": {
    "category": {
      "label": "Category",
      "data": [
        {"value": "Electronics", "product": 150, "revenue": 45000},
        {"value": "Clothing", "product": 80, "revenue": 12000}
      ]
    },
    "brand": {
      "label": "Brand",
      "data": [
        {"value": "Sony", "product": 45, "revenue": 18000},
        {"value": "Nike", "product": 30, "revenue": 6000}
      ]
    }
  }
}
```

**Self-exclusion:** When filtering by `category=Electronics`, the category facet still shows all categories (so user can change selection), but brand only shows Electronics brands.

```
GET /facets/products/?filters={"category": ["Electronics"]}
```

### 2. Per-Dimension Endpoint: `GET /{facet_ref}/{dimension}/`

Returns a single dimension with search and pagination support.

```
GET /facets/products/brand/?search=s&limit=10&offset=0
```

```json
{
  "dimension": "brand",
  "label": "Brand",
  "data": [
    {"value": "Samsung", "product": 25, "revenue": 12500},
    {"value": "Sony", "product": 45, "revenue": 18000}
  ],
  "has_more": true
}
```

### 3. Nested Endpoint: `GET /{facet_ref}/{dimension}/{measure}/`

Returns aggregated data for drill-down analytics.

```
GET /facets/products/category/product/
```

```json
{
  "measure": "product",
  "total": 230,
  "facets": {
    "category": {
      "label": "Category",
      "data": [
        {"value": "Electronics", "product": 150},
        {"value": "Clothing", "product": 80}
      ]
    }
  }
}
```

**With breakdown:**

```
GET /facets/products/category/product/brand/
```

```json
{
  "measure": "product",
  "total": 230,
  "facets": {
    "category": {
      "label": "Category",
      "data": [
        {
          "value": "Electronics",
          "product": 150,
          "facets": {
            "brand": {
              "label": "Brand",
              "data": [
                {"value": "Sony", "product": 45},
                {"value": "Samsung", "product": 25}
              ]
            }
          }
        }
      ]
    }
  }
}
```

## Features

### FK Dimension Field

Use ForeignKey traversal for dimensions:

```python
class ProductFacets(FacetSet):
    class Meta:
        facet_ref = "products"
        model = Product
        dimensions = {
            "brand": {
                "label": "Brand",
                "field": "brand__name",  # FK traversal to Brand.name
            },
        }
        measures = {"product": Count("pk")}
```

The `field` config supports Django's double-underscore FK traversal syntax. Search automatically uses this field path.

### ID in Response (pk_field)

For drill-down filtering, you often need the ID of each facet value. FK dimensions automatically include the foreign key ID:

```python
dimensions = {
    "brand": {
        "label": "Brand",
        "field": "brand__name",  # Auto-includes brand_id as "id"
    },
}
```

Response:
```json
{"data": [{"id": 42, "value": "Sony", "product": 2}]}
```

For non-FK dimensions, use explicit `pk_field`:

```python
dimensions = {
    "status": {
        "label": "Status",
        "pk_field": "status_code",  # Include status_code as "id"
    },
}
```

To disable auto-detection for FK dimensions:

```python
dimensions = {
    "brand": {
        "label": "Brand",
        "field": "brand__name",
        "pk_field": None,  # Don't include ID
    },
}
```

### Selected Values Pinning

When filtering, selected values are automatically pinned to the top of their facet:

```
GET /facets/products/?filters={"category": ["Clothing"]}
```

Even if "Clothing" has fewer items than "Electronics", it appears first in the category facet because it's the selected filter value. This improves UX by keeping the user's selection visible.

### Custom Search Field

Search a different field than the dimension:

```python
dimensions = {
    "category": {
        "label": "Category",
        "search_field": "name",  # Search product name, group by category
    },
}
```

### Custom Search Logic

Override for complex search (FK traversal, multi-field):

```python
class ProductFacets(FacetSet):
    class Meta:
        facet_ref = "products"
        model = Product
        dimensions = {"brand": {"label": "Brand"}}
        measures = {"product": Count("pk")}

    def get_search_filter(self, dimension, search):
        if dimension == "brand":
            return Q(brand__name__icontains=search) | Q(brand__code__icontains=search)
        return super().get_search_filter(dimension, search)
```

### Permission Filtering

Override `get_queryset` for row-level security:

```python
class ProductFacets(FacetSet):
    class Meta:
        facet_ref = "products"
        model = Product
        dimensions = {"category": {"label": "Category"}}
        measures = {"product": Count("pk")}

    def get_queryset(self):
        qs = super().get_queryset()
        # Apply your permission logic here
        return qs.filter(is_active=True)
```

### Sort Order

Control how dimension values are sorted:

```python
dimensions = {
    "brand": {
        "label": "Brand",
        "sort_order": "asc",  # Alphabetical ascending
    },
}
```

Options:
- `"desc"` (default): Descending by measure count, then alphabetical
- `"asc"`: Alphabetical ascending

### Empty Value Handling

Null and blank string values are automatically coalesced and displayed as `"(empty)"`.

## Error Handling

All errors return 404 with clear messages:

```json
{"error": "Unknown FacetSet 'invalid_ref'"}
{"error": "Unknown dimension 'invalid_dimension'"}
{"error": "Unknown measure 'invalid_measure'"}
```

## Performance Benchmarking

The package includes comprehensive benchmarks to identify optimization opportunities.

### Backend Benchmark (Python)

Measures database query time, tree building, and serialization:

```bash
# From project root (vector)
cd vector
uv run python ../packages/crunchy-facets/benchmark.py

# Options:
uv run python ../packages/crunchy-facets/benchmark.py --facet-ref bearings  # Test specific FacetSet
uv run python ../packages/crunchy-facets/benchmark.py --sql                  # Show SQL queries
uv run python ../packages/crunchy-facets/benchmark.py --micro                # Synthetic data stress test
```

**Sample Output:**
```
CRUNCHY-FACETS BENCHMARK SUITE
============================================================
✓ Loaded FacetSet: components
✓ Total records: 2,847
  - directory: 12 unique values
  - component_type: 8 unique values
  - manufacturer: 156 unique values
  - model_number: 1,203 unique values

BENCHMARKS
------------------------------------------------------------
bench_full_nested_query:
  Mean: 45.23ms (±3.21ms)
  Memory Peak: 2.14MB

bench_query_only:
  Mean: 38.12ms (±2.87ms)

bench_tree_building_only:
  Mean: 6.45ms (±0.42ms)

ANALYSIS & RUST OPTIMIZATION RECOMMENDATIONS
============================================================
Time Breakdown:
  Database Queries: 38.1ms (84.2%)
  Tree Building:    6.5ms (14.3%)
  Other Overhead:   0.6ms (1.5%)

Rust Optimization Assessment:
  ✅ Tree building <20ms - Rust optimization NOT NEEDED
  📊 Database is the bottleneck - optimize queries first
```

### Frontend Benchmark (Browser)

Measures JS hierarchy transformation and D3 layout computation:

```typescript
// 1. Open /insights/nested-facets/ in browser
// 2. Open DevTools Console (F12)
// 3. Run:

benchmarkFacets()          // Standard benchmark
benchmarkScalability()     // Test different data sizes
```

**Sample Output:**
```
SCALABILITY TEST
============================================================
--- Medium (4,681 nodes) ---
  Transform: 2.34ms (2000 nodes/ms)
  Treemap:   8.12ms (576 nodes/ms)

--- Large (22,621 nodes) ---
  Transform: 12.45ms (1817 nodes/ms)
  Treemap:   45.23ms (500 nodes/ms)
  → Rust/WASM projection: ~1.2ms transform, ~4.5ms layout
```

### Interpreting Results

| Metric | Threshold | Action |
|--------|-----------|--------|
| DB Query > 70% | High | Add indexes, denormalize, cache |
| Tree Building > 50ms | High | Consider Rust/PyO3 extension |
| Tree Building 20-50ms | Medium | Profile specific bottleneck |
| Tree Building < 20ms | Low | Python is fine |
| Frontend transform > 16ms | High | Consider WASM |
| Frontend layout > 16ms | High | Pre-compute server-side |

### Rust Optimization Candidates

Based on benchmarks, these areas may benefit from Rust:

1. **`_build_nested_tree()`** - PyO3 extension for large datasets (>50k rows)
2. **D3 layouts** - WASM module for smoother animations
3. **JSON serialization** - Already fast, low priority

See `benchmark.py` for detailed analysis after running on your data.
