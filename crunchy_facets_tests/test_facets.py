"""
crunchy-facets API contract tests.

Tests grouped by endpoint, simple to complex within each group:
1. Flat endpoint: GET /{ref}/ - all dimensions as siblings
2. Per-dimension endpoint: GET /{ref}/{dimension}/ - single dimension values
3. Nested endpoint: GET /{ref}/{dimension}/{measure}/ - drill-down analytics
"""

import pytest
from django.db import models
from django.db.models import Count, Sum

from crunchy_facets import FacetSet


# Test model
class Product(models.Model):
    name = models.CharField(max_length=100)
    category = models.CharField(max_length=50)
    brand = models.CharField(max_length=50, blank=True, null=True)
    price = models.DecimalField(max_digits=10, decimal_places=2)

    class Meta:
        app_label = "crunchy_facets"


# Test FacetSets
class ProductFacets(FacetSet):
    class Meta:
        facet_ref = "product_facets"
        model = Product
        dimensions = {
            "category": {"label": "Category"},
            "brand": {"label": "Brand"},
        }
        measures = {"product": Count("pk")}


class ProductMultiMeasureFacets(FacetSet):
    class Meta:
        facet_ref = "product_multi"
        model = Product
        dimensions = {
            "category": {"label": "Category"},
        }
        measures = {
            "product": Count("pk"),
            "total_price": Sum("price"),
        }


# =============================================================================
# 1. Flat endpoint: GET /{ref}/
# =============================================================================


@pytest.mark.django_db
def test_flat_all_dimensions(client):
    """GET /facets/{facet_ref}/ returns all dimensions as siblings."""
    Product.objects.create(name="A", category="Electronics", brand="Sony", price=100)
    Product.objects.create(name="B", category="Electronics", brand="LG", price=150)
    Product.objects.create(name="C", category="Clothing", brand="Nike", price=50)

    response = client.get("/facets/product_facets/")

    assert response.status_code == 200
    assert response.json() == {
        "facets": {
            "category": {
                "label": "Category",
                "data": [
                    {"value": "Electronics", "product": 2},
                    {"value": "Clothing", "product": 1},
                ],
            },
            "brand": {
                "label": "Brand",
                "data": [
                    {"value": "LG", "product": 1},
                    {"value": "Nike", "product": 1},
                    {"value": "Sony", "product": 1},
                ],
            },
        },
    }


@pytest.mark.django_db
def test_flat_multiple_measures(client):
    """GET /facets/{facet_ref}/ returns all defined measures."""
    from crunchy_facets import register

    register(ProductMultiMeasureFacets)

    Product.objects.create(name="A", category="Electronics", brand="Sony", price=100)
    Product.objects.create(name="B", category="Electronics", brand="LG", price=150)
    Product.objects.create(name="C", category="Clothing", brand="Nike", price=50)

    response = client.get("/facets/product_multi/")

    assert response.status_code == 200
    assert response.json() == {
        "facets": {
            "category": {
                "label": "Category",
                "data": [
                    {"value": "Electronics", "product": 2, "total_price": 250},
                    {"value": "Clothing", "product": 1, "total_price": 50},
                ],
            },
        },
    }


@pytest.mark.django_db
def test_flat_self_exclusion(client):
    """
    Flat facet pane: own filter is excluded, cross-filters apply.

    User selects category=Electronics. Expected:
    - Category: STILL shows all options (can change mind) - SELF-EXCLUSION
    - Brand: Only shows Electronics brands - CROSS-FILTER APPLIED
    """
    Product.objects.create(name="A", category="Electronics", brand="Sony", price=100)
    Product.objects.create(name="B", category="Electronics", brand="LG", price=150)
    Product.objects.create(name="C", category="Clothing", brand="Nike", price=50)

    response = client.get(
        "/facets/product_facets/",
        {"filters": '{"category": ["Electronics"]}'},
    )

    assert response.status_code == 200
    assert response.json() == {
        "facets": {
            # Category: self-exclusion - shows ALL categories with ORIGINAL counts
            "category": {
                "label": "Category",
                "data": [
                    {"value": "Electronics", "product": 2},
                    {"value": "Clothing", "product": 1},
                ],
            },
            # Brand: cross-filter applied - only Electronics brands
            "brand": {
                "label": "Brand",
                "data": [
                    {"value": "LG", "product": 1},
                    {"value": "Sony", "product": 1},
                ],
            },
        },
    }


# =============================================================================
# 2. Per-dimension endpoint: GET /{ref}/{dimension}/
# =============================================================================


@pytest.mark.django_db
def test_dimension_values(client):
    """GET /facets/{facet_ref}/{dimension}/ returns one dimension with all measures."""
    Product.objects.create(name="A", category="Electronics", brand="Sony", price=100)
    Product.objects.create(name="B", category="Electronics", brand="LG", price=150)
    Product.objects.create(name="C", category="Clothing", brand="Nike", price=50)

    response = client.get("/facets/product_facets/category/")

    assert response.status_code == 200
    assert response.json() == {
        "dimension": "category",
        "label": "Category",
        "data": [
            {"value": "Electronics", "product": 2},
            {"value": "Clothing", "product": 1},
        ],
    }


@pytest.mark.django_db
def test_dimension_search(client):
    """GET with ?search= filters values by text (case-insensitive)."""
    Product.objects.create(name="A", category="Electronics", brand="Sony", price=100)
    Product.objects.create(name="B", category="Electronics", brand="Samsung", price=200)
    Product.objects.create(name="C", category="Electronics", brand="LG", price=150)
    Product.objects.create(name="D", category="Clothing", brand="Nike", price=50)

    response = client.get("/facets/product_facets/brand/", {"search": "s"})

    assert response.status_code == 200
    assert response.json() == {
        "dimension": "brand",
        "label": "Brand",
        "data": [
            {"value": "Samsung", "product": 1},
            {"value": "Sony", "product": 1},
        ],
    }


@pytest.mark.django_db
def test_dimension_search_custom_field(client):
    """search_field config allows searching a different field."""
    from crunchy_facets import register

    # FacetSet with custom search_field - search by product name, group by category
    class CustomSearchFacets(FacetSet):
        class Meta:
            facet_ref = "custom_search"
            model = Product
            dimensions = {
                "category": {"label": "Category", "search_field": "name"},
            }
            measures = {"product": Count("pk")}

    register(CustomSearchFacets)

    Product.objects.create(name="iPhone", category="Electronics", brand="Apple", price=999)
    Product.objects.create(name="Galaxy", category="Electronics", brand="Samsung", price=899)
    Product.objects.create(name="T-Shirt", category="Clothing", brand="Nike", price=50)

    # Search "iP" matches "iPhone" which is in Electronics
    response = client.get("/facets/custom_search/category/", {"search": "iP"})

    assert response.status_code == 200
    assert response.json() == {
        "dimension": "category",
        "label": "Category",
        "data": [
            {"value": "Electronics", "product": 1},
        ],
    }


@pytest.mark.django_db
def test_dimension_empty_values(client):
    """Null/blank dimension values display as '(empty)'."""
    Product.objects.create(name="A", category="Electronics", brand="Sony", price=100)
    Product.objects.create(name="B", category="Electronics", brand="", price=150)
    Product.objects.create(name="C", category="Electronics", brand=None, price=200)

    response = client.get("/facets/product_facets/brand/")

    assert response.status_code == 200
    assert response.json() == {
        "dimension": "brand",
        "label": "Brand",
        "data": [
            {"value": "(empty)", "product": 2},
            {"value": "Sony", "product": 1},
        ],
    }


@pytest.mark.django_db
def test_dimension_invalid_returns_404(client):
    """GET with invalid dimension returns 404."""
    response = client.get("/facets/product_facets/invalid_dimension/")

    assert response.status_code == 404
    assert response.json() == {"error": "Unknown dimension 'invalid_dimension'"}


@pytest.mark.django_db
def test_dimension_sort_ascending(client):
    """sort_order config controls result ordering."""
    from crunchy_facets import register

    class SortedFacets(FacetSet):
        class Meta:
            facet_ref = "sorted_facets"
            model = Product
            dimensions = {
                "brand": {"label": "Brand", "sort_order": "asc"},
            }
            measures = {"product": Count("pk")}

    register(SortedFacets)

    # Zebra has highest count (3), Alpha has lowest (1)
    # Default (desc by count): Zebra, Beta, Alpha
    # With sort_order=asc: Alpha, Beta, Zebra (alphabetical)
    Product.objects.create(name="A", category="Electronics", brand="Zebra", price=100)
    Product.objects.create(name="B", category="Electronics", brand="Zebra", price=100)
    Product.objects.create(name="C", category="Electronics", brand="Zebra", price=100)
    Product.objects.create(name="D", category="Electronics", brand="Beta", price=100)
    Product.objects.create(name="E", category="Electronics", brand="Beta", price=100)
    Product.objects.create(name="F", category="Electronics", brand="Alpha", price=100)

    response = client.get("/facets/sorted_facets/brand/")

    assert response.status_code == 200
    # Ascending alphabetical order instead of default descending by count
    assert [d["value"] for d in response.json()["data"]] == ["Alpha", "Beta", "Zebra"]


@pytest.mark.django_db
def test_dimension_pagination(client):
    """GET with ?limit= and ?offset= paginates results."""
    # Create 5 brands
    Product.objects.create(name="A", category="Electronics", brand="Alpha", price=100)
    Product.objects.create(name="B", category="Electronics", brand="Beta", price=100)
    Product.objects.create(name="C", category="Electronics", brand="Gamma", price=100)
    Product.objects.create(name="D", category="Electronics", brand="Delta", price=100)
    Product.objects.create(name="E", category="Electronics", brand="Epsilon", price=100)

    # First page: limit=2
    response = client.get("/facets/product_facets/brand/", {"limit": "2"})

    assert response.status_code == 200
    result = response.json()
    assert result["dimension"] == "brand"
    assert len(result["data"]) == 2
    assert result["has_more"] is True

    # Second page: limit=2, offset=2
    response = client.get("/facets/product_facets/brand/", {"limit": "2", "offset": "2"})

    result = response.json()
    assert len(result["data"]) == 2
    assert result["has_more"] is True

    # Last page: limit=2, offset=4
    response = client.get("/facets/product_facets/brand/", {"limit": "2", "offset": "4"})

    result = response.json()
    assert len(result["data"]) == 1
    assert result["has_more"] is False


@pytest.mark.django_db
def test_dimension_filters_cross_filter(client):
    """GET /facets/{facet_ref}/{dimension}/ with ?filters= applies cross-filtering.

    When filtering by category, brand dimension should show only brands
    from that category (with counts updated).
    """
    Product.objects.create(name="A", category="Electronics", brand="Sony", price=100)
    Product.objects.create(name="B", category="Electronics", brand="Sony", price=150)
    Product.objects.create(name="C", category="Electronics", brand="LG", price=200)
    Product.objects.create(name="D", category="Clothing", brand="Nike", price=50)
    Product.objects.create(name="E", category="Clothing", brand="Nike", price=60)

    # Filter by category=Electronics, get brand dimension
    response = client.get(
        "/facets/product_facets/brand/",
        {"filters": '{"category": ["Electronics"]}'},
    )

    assert response.status_code == 200
    result = response.json()

    # Should only show brands from Electronics
    brand_data = {d["value"]: d["product"] for d in result["data"]}
    assert brand_data == {
        "Sony": 2,
        "LG": 1,
    }
    # Nike (Clothing only) should NOT appear


@pytest.mark.django_db
def test_dimension_filters_self_exclusion(client):
    """Dimension endpoint ignores its own filter (self-exclusion).

    User is browsing brand facet with brand=Sony selected. Should still see
    all brands so they can change their selection.
    """
    Product.objects.create(name="A", category="Electronics", brand="Sony", price=100)
    Product.objects.create(name="B", category="Electronics", brand="LG", price=150)
    Product.objects.create(name="C", category="Electronics", brand="Samsung", price=200)

    # Filter by brand=Sony, get brand dimension
    response = client.get(
        "/facets/product_facets/brand/",
        {"filters": '{"brand": ["Sony"]}'},
    )

    assert response.status_code == 200
    result = response.json()

    # Self-exclusion: should see ALL brands, not just Sony
    brand_values = [d["value"] for d in result["data"]]
    assert set(brand_values) == {"Sony", "LG", "Samsung"}


@pytest.mark.django_db
def test_dimension_filters_with_empty(client):
    """Dimension endpoint handles (empty) in filter values.

    Filter brand=(empty) should match products with NULL/blank brand.
    """
    Product.objects.create(name="A", category="Electronics", brand="Sony", price=100)
    Product.objects.create(name="B", category="Electronics", brand=None, price=150)
    Product.objects.create(name="C", category="Electronics", brand="", price=200)
    Product.objects.create(name="D", category="Clothing", brand="Nike", price=50)

    # Filter by brand=(empty), get category dimension
    response = client.get(
        "/facets/product_facets/category/",
        {"filters": '{"brand": ["(empty)"]}'},
    )

    assert response.status_code == 200
    result = response.json()

    # Should only show categories from products with NULL/blank brand
    # Both NULL and "" brand products are in Electronics
    category_data = {d["value"]: d["product"] for d in result["data"]}
    assert category_data == {
        "Electronics": 2,
    }


@pytest.mark.django_db
def test_dimension_search_with_pagination(client):
    """Search and pagination work together."""
    # Create brands starting with S
    Product.objects.create(name="A", category="Electronics", brand="Sony", price=100)
    Product.objects.create(name="B", category="Electronics", brand="Samsung", price=150)
    Product.objects.create(name="C", category="Electronics", brand="Sharp", price=200)
    Product.objects.create(name="D", category="Electronics", brand="Sanyo", price=250)
    # Non-S brands
    Product.objects.create(name="E", category="Electronics", brand="LG", price=300)

    # Search for 'S' with limit=2
    response = client.get(
        "/facets/product_facets/brand/",
        {"search": "S", "limit": "2"},
    )

    assert response.status_code == 200
    result = response.json()

    # Should return 2 S-brands with has_more=True
    assert len(result["data"]) == 2
    assert result["has_more"] is True
    # All returned brands should start with S
    for item in result["data"]:
        assert item["value"].startswith("S")


@pytest.mark.django_db
def test_dimension_total_count(client):
    """Response includes total count for 'X of Y' display.

    When paginating, need total to show "showing 2 of 5".
    """
    # Create 5 brands
    Product.objects.create(name="A", category="Electronics", brand="Alpha", price=100)
    Product.objects.create(name="B", category="Electronics", brand="Beta", price=150)
    Product.objects.create(name="C", category="Electronics", brand="Gamma", price=200)
    Product.objects.create(name="D", category="Electronics", brand="Delta", price=250)
    Product.objects.create(name="E", category="Electronics", brand="Epsilon", price=300)

    # Get first page with limit=2
    response = client.get("/facets/product_facets/brand/", {"limit": "2"})

    assert response.status_code == 200
    result = response.json()

    # Should include total count
    assert "total" in result
    assert result["total"] == 5
    assert len(result["data"]) == 2
    assert result["has_more"] is True


# =============================================================================
# 3. Nested endpoint: GET /{ref}/{measure}/{dim1}/{dim2}/...
# =============================================================================


@pytest.mark.django_db
def test_nested_single_dimension(client):
    """GET /facets/{facet_ref}/{measure}/{dimension}/ returns one dimension."""
    Product.objects.create(name="A", category="Electronics", brand="Sony", price=100)
    Product.objects.create(name="B", category="Clothing", brand="Nike", price=50)

    response = client.get("/facets/product_facets/product/category/")

    assert response.status_code == 200
    # Sorted by count desc, then alphabetical: Clothing before Electronics
    assert response.json() == {
        "measure": "product",
        "dimensions": ["category"],
        "total": 2,
        "facets": {
            "category": {
                "label": "Category",
                "data": [
                    {"value": "Clothing", "product": 1},
                    {"value": "Electronics", "product": 1},
                ],
            }
        },
    }


@pytest.mark.django_db
def test_nested_breakdown(client):
    """GET /facets/{facet_ref}/{measure}/{dim1}/{dim2}/ returns nested facets."""
    # Setup: 3 Electronics (2 Sony, 1 LG), 2 Clothing (2 Nike)
    Product.objects.create(name="A", category="Electronics", brand="Sony", price=100)
    Product.objects.create(name="B", category="Electronics", brand="Sony", price=200)
    Product.objects.create(name="C", category="Electronics", brand="LG", price=150)
    Product.objects.create(name="D", category="Clothing", brand="Nike", price=50)
    Product.objects.create(name="E", category="Clothing", brand="Nike", price=75)

    response = client.get("/facets/product_facets/product/category/brand/")

    assert response.status_code == 200
    assert response.json() == {
        "measure": "product",
        "dimensions": ["category", "brand"],
        "total": 5,
        "facets": {
            "category": {
                "label": "Category",
                "data": [
                    {
                        "value": "Electronics",
                        "product": 3,
                        "facets": {
                            "brand": {
                                "label": "Brand",
                                "data": [
                                    {"value": "Sony", "product": 2},
                                    {"value": "LG", "product": 1},
                                ],
                            }
                        },
                    },
                    {
                        "value": "Clothing",
                        "product": 2,
                        "facets": {
                            "brand": {
                                "label": "Brand",
                                "data": [
                                    {"value": "Nike", "product": 2},
                                ],
                            }
                        },
                    },
                ],
            }
        },
    }


@pytest.mark.django_db
def test_nested_invalid_measure_returns_404(client):
    """GET with invalid measure returns 404."""
    response = client.get("/facets/product_facets/invalid_measure/category/")

    assert response.status_code == 404
    assert response.json() == {"error": "Unknown measure 'invalid_measure'"}


@pytest.mark.django_db
def test_nested_with_filters(client):
    """GET with ?filters= narrows the data."""
    Product.objects.create(name="A", category="Electronics", brand="Sony", price=100)
    Product.objects.create(name="B", category="Electronics", brand="LG", price=150)
    Product.objects.create(name="C", category="Clothing", brand="Nike", price=50)

    response = client.get(
        "/facets/product_facets/product/brand/",
        {"filters": '{"category": "Electronics"}'},
    )

    assert response.status_code == 200
    # Sorted by count desc, then alphabetical: LG before Sony
    assert response.json() == {
        "measure": "product",
        "dimensions": ["brand"],
        "total": 2,
        "facets": {
            "brand": {
                "label": "Brand",
                "data": [
                    {"value": "LG", "product": 1},
                    {"value": "Sony", "product": 1},
                ],
            }
        },
    }


# =============================================================================
# 4. FK dimension support
# =============================================================================


class Brand(models.Model):
    """Related model for FK dimension testing."""

    name = models.CharField(max_length=50)
    country = models.CharField(max_length=50)

    class Meta:
        app_label = "crunchy_facets"


class ProductWithFK(models.Model):
    """Product with FK to Brand for testing FK dimensions."""

    name = models.CharField(max_length=100)
    category = models.CharField(max_length=50)
    brand = models.ForeignKey(Brand, on_delete=models.CASCADE, null=True, blank=True)
    price = models.DecimalField(max_digits=10, decimal_places=2)

    class Meta:
        app_label = "crunchy_facets"


# Models for nested FK testing (two-level deep: Employee → Team → Department)
class Department(models.Model):
    """Top-level model for nested FK testing."""

    name = models.CharField(max_length=50)

    class Meta:
        app_label = "crunchy_facets"


class Team(models.Model):
    """Middle model with FK to Department."""

    name = models.CharField(max_length=50)
    department = models.ForeignKey(Department, on_delete=models.CASCADE)

    class Meta:
        app_label = "crunchy_facets"


class Employee(models.Model):
    """Leaf model with FK to Team (for testing nested FK traversal)."""

    name = models.CharField(max_length=100)
    team = models.ForeignKey(Team, on_delete=models.CASCADE)
    salary = models.DecimalField(max_digits=10, decimal_places=2)

    class Meta:
        app_label = "crunchy_facets"


@pytest.mark.django_db
def test_dimension_fk_field(client):
    """Dimension with field config uses FK traversal for grouping."""
    from crunchy_facets import register

    class ProductFKFacets(FacetSet):
        class Meta:
            facet_ref = "product_fk"
            model = ProductWithFK
            dimensions = {
                "brand": {
                    "label": "Brand",
                    "field": "brand__name",  # FK traversal
                },
            }
            measures = {"product": Count("pk")}

    register(ProductFKFacets)

    # Create brands
    sony = Brand.objects.create(name="Sony", country="Japan")
    lg = Brand.objects.create(name="LG", country="Korea")

    # Create products with FK
    ProductWithFK.objects.create(name="TV", category="Electronics", brand=sony, price=500)
    ProductWithFK.objects.create(name="Camera", category="Electronics", brand=sony, price=300)
    ProductWithFK.objects.create(name="Fridge", category="Appliances", brand=lg, price=800)

    response = client.get("/facets/product_fk/brand/")

    assert response.status_code == 200
    # FK dimensions auto-include the FK ID
    assert response.json() == {
        "dimension": "brand",
        "label": "Brand",
        "data": [
            {"id": sony.pk, "value": "Sony", "product": 2},
            {"id": lg.pk, "value": "LG", "product": 1},
        ],
    }


# =============================================================================
# 5. Selected values pinning
# =============================================================================


@pytest.mark.django_db
def test_flat_selected_values_pinned(client):
    """Selected filter values are pinned to top of their dimension's data.

    When user filters by category=Clothing (count 1), Clothing should appear
    first in the category facet, even though Electronics has higher count (2).
    """
    Product.objects.create(name="A", category="Electronics", brand="Sony", price=100)
    Product.objects.create(name="B", category="Electronics", brand="LG", price=150)
    Product.objects.create(name="C", category="Clothing", brand="Nike", price=50)

    response = client.get(
        "/facets/product_facets/",
        {"filters": '{"category": ["Clothing"]}'},
    )

    assert response.status_code == 200
    result = response.json()

    # Category facet: Clothing should be FIRST (pinned), then Electronics
    category_values = [d["value"] for d in result["facets"]["category"]["data"]]
    assert category_values == ["Clothing", "Electronics"]

    # Brand facet: only Nike (from Clothing) - normal cross-filter
    assert result["facets"]["brand"]["data"] == [{"value": "Nike", "product": 1}]


@pytest.mark.django_db
def test_flat_filter_by_empty_with_cross_filter(client):
    """Filter by (empty) value combined with another dimension filter.

    User selects brand=(empty) AND category=Electronics.
    Expected: Only Electronics products with NULL/blank brand.
    """
    # Electronics with brands
    Product.objects.create(name="A", category="Electronics", brand="Sony", price=100)
    Product.objects.create(name="B", category="Electronics", brand="LG", price=150)
    # Electronics with empty brand (NULL and blank)
    Product.objects.create(name="C", category="Electronics", brand=None, price=200)
    Product.objects.create(name="D", category="Electronics", brand="", price=250)
    # Clothing with empty brand
    Product.objects.create(name="E", category="Clothing", brand=None, price=50)

    # Filter: brand=(empty) - should match NULL and blank brands
    response = client.get(
        "/facets/product_facets/",
        {"filters": '{"brand": ["(empty)"]}'},
    )

    assert response.status_code == 200
    result = response.json()

    # Brand facet: self-exclusion, shows ALL brands with original counts
    brand_values = {d["value"]: d["product"] for d in result["facets"]["brand"]["data"]}
    assert brand_values == {
        "(empty)": 3,  # 2 Electronics + 1 Clothing with NULL/blank brand
        "LG": 1,
        "Sony": 1,
    }

    # Category facet: cross-filter applied - only categories with empty brand
    category_data = result["facets"]["category"]["data"]
    category_values = {d["value"]: d["product"] for d in category_data}
    assert category_values == {
        "Electronics": 2,  # 2 Electronics with NULL/blank brand
        "Clothing": 1,  # 1 Clothing with NULL brand
    }


@pytest.mark.django_db
def test_flat_filter_by_empty_and_value(client):
    """Filter by (empty) combined with regular value in same dimension.

    User selects brand=[(empty), Sony] - products with no brand OR Sony brand.
    """
    Product.objects.create(name="A", category="Electronics", brand="Sony", price=100)
    Product.objects.create(name="B", category="Electronics", brand="LG", price=150)
    Product.objects.create(name="C", category="Electronics", brand=None, price=200)
    Product.objects.create(name="D", category="Clothing", brand="Nike", price=50)

    # Filter: brand=(empty) OR brand=Sony
    response = client.get(
        "/facets/product_facets/",
        {"filters": '{"brand": ["(empty)", "Sony"]}'},
    )

    assert response.status_code == 200
    result = response.json()

    # Category facet: cross-filter - only categories with empty OR Sony brand
    category_data = result["facets"]["category"]["data"]
    # Electronics: Sony (1) + empty (1) = 2, Clothing: 0
    assert category_data == [{"value": "Electronics", "product": 2}]


# =============================================================================
# 6. pk_field support - include ID in response for drill-down filtering
# =============================================================================


@pytest.mark.django_db
def test_dimension_pk_field_auto_fk(client):
    """FK dimensions auto-include the FK ID in response.

    When field uses FK traversal (brand__name), the FK field (brand_id)
    is automatically included as "id" in response.
    """
    from crunchy_facets import register

    class ProductFKWithPK(FacetSet):
        class Meta:
            facet_ref = "product_fk_pk"
            model = ProductWithFK
            dimensions = {
                "brand": {
                    "label": "Brand",
                    "field": "brand__name",  # FK traversal triggers auto pk_field
                },
            }
            measures = {"product": Count("pk")}

    register(ProductFKWithPK)

    sony = Brand.objects.create(name="Sony", country="Japan")
    lg = Brand.objects.create(name="LG", country="Korea")

    ProductWithFK.objects.create(name="TV", category="Electronics", brand=sony, price=500)
    ProductWithFK.objects.create(name="Camera", category="Electronics", brand=sony, price=300)
    ProductWithFK.objects.create(name="Fridge", category="Appliances", brand=lg, price=800)

    response = client.get("/facets/product_fk_pk/brand/")

    assert response.status_code == 200
    # Response should include "id" (the FK id) automatically
    assert response.json() == {
        "dimension": "brand",
        "label": "Brand",
        "data": [
            {"id": sony.pk, "value": "Sony", "product": 2},
            {"id": lg.pk, "value": "LG", "product": 1},
        ],
    }


@pytest.mark.django_db
def test_dimension_pk_field_explicit(client):
    """Explicit pk_field config includes specified field as ID."""
    from crunchy_facets import register

    class ProductExplicitPK(FacetSet):
        class Meta:
            facet_ref = "product_explicit_pk"
            model = Product
            dimensions = {
                "category": {
                    "label": "Category",
                    "pk_field": "category",  # Use category value as its own ID
                },
            }
            measures = {"product": Count("pk")}

    register(ProductExplicitPK)

    Product.objects.create(name="A", category="Electronics", brand="Sony", price=100)
    Product.objects.create(name="B", category="Clothing", brand="Nike", price=50)

    response = client.get("/facets/product_explicit_pk/category/")

    assert response.status_code == 200
    # With equal counts, alphabetical order puts Clothing before Electronics
    assert response.json() == {
        "dimension": "category",
        "label": "Category",
        "data": [
            {"id": "Clothing", "value": "Clothing", "product": 1},
            {"id": "Electronics", "value": "Electronics", "product": 1},
        ],
    }


@pytest.mark.django_db
def test_flat_pk_field_auto_fk(client):
    """Flat endpoint also includes auto-detected FK IDs."""
    from crunchy_facets import register

    class ProductFlatFK(FacetSet):
        class Meta:
            facet_ref = "product_flat_fk"
            model = ProductWithFK
            dimensions = {
                "brand": {
                    "label": "Brand",
                    "field": "brand__name",
                },
                "category": {"label": "Category"},  # No pk_field, no FK
            }
            measures = {"product": Count("pk")}

    register(ProductFlatFK)

    sony = Brand.objects.create(name="Sony", country="Japan")
    ProductWithFK.objects.create(name="TV", category="Electronics", brand=sony, price=500)

    response = client.get("/facets/product_flat_fk/")

    assert response.status_code == 200
    result = response.json()

    # brand dimension has FK field -> includes id
    assert result["facets"]["brand"]["data"] == [
        {"id": sony.pk, "value": "Sony", "product": 1}
    ]

    # category dimension has no pk_field -> no id
    assert result["facets"]["category"]["data"] == [
        {"value": "Electronics", "product": 1}
    ]


@pytest.mark.django_db
def test_dimension_pk_field_none_disables(client):
    """pk_field=None explicitly disables auto FK ID detection."""
    from crunchy_facets import register

    class ProductNoAutoFK(FacetSet):
        class Meta:
            facet_ref = "product_no_auto_fk"
            model = ProductWithFK
            dimensions = {
                "brand": {
                    "label": "Brand",
                    "field": "brand__name",
                    "pk_field": None,  # Explicitly disable auto-detection
                },
            }
            measures = {"product": Count("pk")}

    register(ProductNoAutoFK)

    sony = Brand.objects.create(name="Sony", country="Japan")
    ProductWithFK.objects.create(name="TV", category="Electronics", brand=sony, price=500)

    response = client.get("/facets/product_no_auto_fk/brand/")

    assert response.status_code == 200
    # No "id" field because pk_field=None
    assert response.json() == {
        "dimension": "brand",
        "label": "Brand",
        "data": [
            {"value": "Sony", "product": 1},
        ],
    }


# =============================================================================
# 7. extra_fields - include multiple extra fields in response
# =============================================================================


@pytest.mark.django_db
def test_extra_fields_single(client):
    """extra_fields config adds specified fields to response."""
    from crunchy_facets import register

    class ProductExtraFields(FacetSet):
        class Meta:
            facet_ref = "product_extra_single"
            model = ProductWithFK
            dimensions = {
                "brand": {
                    "label": "Brand",
                    "field": "brand__name",
                    "extra_fields": {
                        "id": "brand_id",
                    },
                },
            }
            measures = {"product": Count("pk")}

    register(ProductExtraFields)

    sony = Brand.objects.create(name="Sony", country="Japan")
    lg = Brand.objects.create(name="LG", country="Korea")
    ProductWithFK.objects.create(name="TV", category="Electronics", brand=sony, price=500)
    ProductWithFK.objects.create(name="Fridge", category="Appliances", brand=lg, price=800)

    response = client.get("/facets/product_extra_single/brand/")

    assert response.status_code == 200
    # Sorted alphabetically when counts equal: LG before Sony
    assert response.json() == {
        "dimension": "brand",
        "label": "Brand",
        "data": [
            {"id": lg.pk, "value": "LG", "product": 1},
            {"id": sony.pk, "value": "Sony", "product": 1},
        ],
    }


@pytest.mark.django_db
def test_extra_fields_multiple(client):
    """extra_fields can include multiple fields (id, parent, code, etc.)."""
    from crunchy_facets import register

    class ProductExtraMultiple(FacetSet):
        class Meta:
            facet_ref = "product_extra_multiple"
            model = ProductWithFK
            dimensions = {
                "brand": {
                    "label": "Brand",
                    "field": "brand__name",
                    "extra_fields": {
                        "id": "brand_id",
                        "country": "brand__country",
                    },
                },
            }
            measures = {"product": Count("pk")}

    register(ProductExtraMultiple)

    sony = Brand.objects.create(name="Sony", country="Japan")
    lg = Brand.objects.create(name="LG", country="Korea")
    ProductWithFK.objects.create(name="TV", category="Electronics", brand=sony, price=500)
    ProductWithFK.objects.create(name="Fridge", category="Appliances", brand=lg, price=800)

    response = client.get("/facets/product_extra_multiple/brand/")

    assert response.status_code == 200
    # Sorted alphabetically when counts equal: LG before Sony
    assert response.json() == {
        "dimension": "brand",
        "label": "Brand",
        "data": [
            {"id": lg.pk, "country": "Korea", "value": "LG", "product": 1},
            {"id": sony.pk, "country": "Japan", "value": "Sony", "product": 1},
        ],
    }


@pytest.mark.django_db
def test_extra_fields_auto_fk_detection(client):
    """FK field auto-detects id when no extra_fields specified.

    When field uses FK traversal (brand__name) and no extra_fields config,
    automatically include the FK id field as "id".
    """
    from crunchy_facets import register

    class ProductAutoFK(FacetSet):
        class Meta:
            facet_ref = "product_auto_fk_extra"
            model = ProductWithFK
            dimensions = {
                "brand": {
                    "label": "Brand",
                    "field": "brand__name",  # FK traversal, no extra_fields -> auto-detect
                },
            }
            measures = {"product": Count("pk")}

    register(ProductAutoFK)

    sony = Brand.objects.create(name="Sony", country="Japan")
    ProductWithFK.objects.create(name="TV", category="Electronics", brand=sony, price=500)

    response = client.get("/facets/product_auto_fk_extra/brand/")

    assert response.status_code == 200
    # Auto-detected "id" from FK field
    assert response.json()["data"] == [
        {"id": sony.pk, "value": "Sony", "product": 1},
    ]


@pytest.mark.django_db
def test_extra_fields_empty_disables_auto(client):
    """extra_fields={} explicitly disables auto FK detection."""
    from crunchy_facets import register

    class ProductNoExtra(FacetSet):
        class Meta:
            facet_ref = "product_no_extra"
            model = ProductWithFK
            dimensions = {
                "brand": {
                    "label": "Brand",
                    "field": "brand__name",
                    "extra_fields": {},  # Explicitly disable auto-detection
                },
            }
            measures = {"product": Count("pk")}

    register(ProductNoExtra)

    sony = Brand.objects.create(name="Sony", country="Japan")
    ProductWithFK.objects.create(name="TV", category="Electronics", brand=sony, price=500)

    response = client.get("/facets/product_no_extra/brand/")

    assert response.status_code == 200
    # No extra fields because extra_fields={}
    assert response.json()["data"] == [
        {"value": "Sony", "product": 1},
    ]


@pytest.mark.django_db
def test_extra_fields_flat_endpoint(client):
    """Flat endpoint also includes extra_fields."""
    from crunchy_facets import register

    class ProductFlatExtra(FacetSet):
        class Meta:
            facet_ref = "product_flat_extra"
            model = ProductWithFK
            dimensions = {
                "brand": {
                    "label": "Brand",
                    "field": "brand__name",
                    "extra_fields": {
                        "id": "brand_id",
                        "country": "brand__country",
                    },
                },
                "category": {"label": "Category"},  # No extra_fields
            }
            measures = {"product": Count("pk")}

    register(ProductFlatExtra)

    sony = Brand.objects.create(name="Sony", country="Japan")
    ProductWithFK.objects.create(name="TV", category="Electronics", brand=sony, price=500)

    response = client.get("/facets/product_flat_extra/")

    assert response.status_code == 200
    result = response.json()

    # brand dimension has extra_fields -> includes id and country
    assert result["facets"]["brand"]["data"] == [
        {"id": sony.pk, "country": "Japan", "value": "Sony", "product": 1}
    ]

    # category dimension has no extra_fields -> no extra fields
    assert result["facets"]["category"]["data"] == [
        {"value": "Electronics", "product": 1}
    ]


@pytest.mark.django_db
def test_extra_fields_nested_endpoint(client):
    """Nested endpoint (get_facets) also includes extra_fields."""
    from crunchy_facets import register

    class ProductNestedExtra(FacetSet):
        class Meta:
            facet_ref = "product_nested_extra"
            model = ProductWithFK
            dimensions = {
                "category": {"label": "Category"},
                "brand": {
                    "label": "Brand",
                    "field": "brand__name",
                    "extra_fields": {
                        "id": "brand_id",
                        "country": "brand__country",
                    },
                },
            }
            measures = {"product": Count("pk")}

    register(ProductNestedExtra)

    sony = Brand.objects.create(name="Sony", country="Japan")
    lg = Brand.objects.create(name="LG", country="Korea")
    ProductWithFK.objects.create(name="TV", category="Electronics", brand=sony, price=500)
    ProductWithFK.objects.create(name="Phone", category="Electronics", brand=lg, price=300)

    # Test single dimension nested endpoint
    response = client.get("/facets/product_nested_extra/product/category/")
    assert response.status_code == 200
    result = response.json()

    # category has no extra_fields -> no id
    assert result["facets"]["category"]["data"] == [
        {"value": "Electronics", "product": 2}
    ]

    # Test breakdown endpoint - brand should have extra_fields
    response = client.get("/facets/product_nested_extra/product/category/brand/")
    assert response.status_code == 200
    result = response.json()

    # category still has no extra_fields
    category_data = result["facets"]["category"]["data"][0]
    assert category_data["value"] == "Electronics"
    assert category_data["product"] == 2
    assert "id" not in category_data

    # brand (nested) should have extra_fields - sorted by count desc, then alphabetical
    brand_data = category_data["facets"]["brand"]["data"]
    # Both have count=1, so alphabetical: LG before Sony
    assert brand_data == [
        {"id": lg.pk, "country": "Korea", "value": "LG", "product": 1},
        {"id": sony.pk, "country": "Japan", "value": "Sony", "product": 1},
    ]


# =============================================================================
# 8. Nested FK auto-detection (two-level deep FK traversal)
# =============================================================================


@pytest.mark.django_db
def test_dimension_pk_field_auto_nested_fk(client):
    """Nested FK dimensions auto-include the correct FK ID.

    When field uses nested FK traversal (team__department__name), the
    auto-detected pk_field should be "team__department_id" not just "team_id".

    Bug scenario: Without fix, field.split("__")[0] returns "team",
    resulting in "team_id" instead of "team__department_id".
    """
    from crunchy_facets import register

    class EmployeeFacets(FacetSet):
        class Meta:
            facet_ref = "employee_nested_fk"
            model = Employee
            dimensions = {
                "department": {
                    "label": "Department",
                    "field": "team__department__name",  # Nested FK traversal
                },
            }
            measures = {"count": Count("pk")}

    register(EmployeeFacets)

    # Create nested structure: Department → Team → Employee
    engineering = Department.objects.create(name="Engineering")
    sales = Department.objects.create(name="Sales")

    backend = Team.objects.create(name="Backend", department=engineering)
    frontend = Team.objects.create(name="Frontend", department=engineering)
    outbound = Team.objects.create(name="Outbound", department=sales)

    # Create employees
    Employee.objects.create(name="Alice", team=backend, salary=100000)
    Employee.objects.create(name="Bob", team=backend, salary=95000)
    Employee.objects.create(name="Charlie", team=frontend, salary=90000)
    Employee.objects.create(name="Diana", team=outbound, salary=85000)

    response = client.get("/facets/employee_nested_fk/department/")

    assert response.status_code == 200
    result = response.json()

    # Key assertion: response should include "id" as the DEPARTMENT id
    # (not team_id, which would be the bug behavior)
    assert result == {
        "dimension": "department",
        "label": "Department",
        "data": [
            {"id": engineering.pk, "value": "Engineering", "count": 3},
            {"id": sales.pk, "value": "Sales", "count": 1},
        ],
    }


# =============================================================================
# 9. Query count tests - investigate query growth with dimensions and records
# =============================================================================


@pytest.mark.django_db
def test_query_count_flat_endpoint(client, django_assert_num_queries):
    """Flat endpoint query count should be O(dimensions), not O(records).

    Each dimension requires one aggregation query. Record count shouldn't
    affect the number of queries.
    """
    # Create 20 products across categories and brands
    for i in range(20):
        Product.objects.create(
            name=f"Product {i}",
            category=f"Cat{i % 5}",  # 5 categories
            brand=f"Brand{i % 4}",  # 4 brands
            price=100 + i,
        )

    # Flat endpoint: should use 1 query per dimension (2 dimensions = 2 queries)
    # Plus potentially 1 for facetset lookup
    with django_assert_num_queries(2):
        response = client.get("/facets/product_facets/")

    assert response.status_code == 200
    # Verify data is correct
    assert len(response.json()["facets"]["category"]["data"]) == 5
    assert len(response.json()["facets"]["brand"]["data"]) == 4


@pytest.mark.django_db
def test_query_count_dimension_endpoint(client, django_assert_num_queries):
    """Dimension endpoint should use constant queries regardless of result size.

    One query for aggregation, optionally one for total count with pagination.
    """
    # Create 50 products with 25 unique brands
    for i in range(50):
        Product.objects.create(
            name=f"Product {i}",
            category="Electronics",
            brand=f"Brand{i % 25}",  # 25 brands
            price=100,
        )

    # Dimension endpoint without pagination: 1 query
    with django_assert_num_queries(1):
        response = client.get("/facets/product_facets/brand/")

    assert response.status_code == 200
    assert len(response.json()["data"]) == 25


@pytest.mark.django_db
def test_query_count_dimension_with_pagination(client, django_assert_num_queries):
    """Dimension endpoint with pagination adds a count query."""
    # Create products with many brands
    for i in range(30):
        Product.objects.create(
            name=f"Product {i}",
            category="Electronics",
            brand=f"Brand{i}",  # 30 unique brands
            price=100,
        )

    # With pagination: 2 queries (1 for data + 1 for total count)
    with django_assert_num_queries(2):
        response = client.get("/facets/product_facets/brand/", {"limit": "10"})

    assert response.status_code == 200
    assert len(response.json()["data"]) == 10
    assert response.json()["total"] == 30


@pytest.mark.django_db
def test_query_count_nested_single_dimension(client, django_assert_num_queries):
    """Nested endpoint with single dimension: O(D) queries where D=dimensions."""
    # Create products
    for i in range(20):
        Product.objects.create(
            name=f"Product {i}",
            category=f"Cat{i % 4}",  # 4 categories
            brand=f"Brand{i % 5}",
            price=100,
        )

    # Single dimension nested: 1 query (batch optimization)
    # URL: /facets/{ref}/{measure}/{dim1}/
    with django_assert_num_queries(1):
        response = client.get("/facets/product_facets/product/category/")

    assert response.status_code == 200
    assert len(response.json()["facets"]["category"]["data"]) == 4


@pytest.mark.django_db
def test_query_count_nested_two_dimensions(client, django_assert_num_queries):
    """Nested endpoint with two dimensions: O(D) queries regardless of cardinality.

    Batch query optimization: 1 query per dimension level.
    2 dimensions = 2 queries (not 1 + N like recursive approach).
    """
    # Create products: 3 categories × 4 brands = predictable structure
    categories = ["Electronics", "Clothing", "Food"]
    brands = ["Alpha", "Beta", "Gamma", "Delta"]

    for cat in categories:
        for brand in brands:
            Product.objects.create(name=f"{cat}-{brand}", category=cat, brand=brand, price=100)

    # Two-dimension nested: batch optimization = 2 queries
    # (1 for categories, 1 for category+brand combinations)
    with django_assert_num_queries(2):
        response = client.get("/facets/product_facets/product/category/brand/")

    assert response.status_code == 200
    result = response.json()
    assert len(result["facets"]["category"]["data"]) == 3

    # Each category should have nested brand data
    for cat_item in result["facets"]["category"]["data"]:
        assert "facets" in cat_item
        assert "brand" in cat_item["facets"]


@pytest.mark.django_db
def test_query_count_nested_scaling_with_dimension_values(client, django_assert_num_queries):
    """Query count is O(D) - independent of cardinality in parent dimensions.

    Batch optimization: 10 categories with 2 dimensions still = 2 queries.
    (Old recursive approach would be 1 + 10 = 11 queries)
    """
    # Create 10 categories with 2 brands each = 20 products
    for cat_num in range(10):
        for brand in ["BrandA", "BrandB"]:
            Product.objects.create(
                name=f"Cat{cat_num}-{brand}",
                category=f"Category{cat_num}",
                brand=brand,
                price=100,
            )

    # 10 categories → still just 2 queries with batch optimization!
    with django_assert_num_queries(2):
        response = client.get("/facets/product_facets/product/category/brand/")

    assert response.status_code == 200
    assert len(response.json()["facets"]["category"]["data"]) == 10


@pytest.mark.django_db
def test_query_count_flat_with_filters(client, django_assert_num_queries):
    """Flat endpoint with filters should still be O(dimensions)."""
    # Create diverse data
    for i in range(30):
        Product.objects.create(
            name=f"Product {i}",
            category=f"Cat{i % 3}",
            brand=f"Brand{i % 5}",
            price=100,
        )

    # With filters: still 2 queries (one per dimension)
    # Self-exclusion doesn't add extra queries, just changes the filter
    with django_assert_num_queries(2):
        response = client.get(
            "/facets/product_facets/",
            {"filters": '{"category": ["Cat0"]}'},
        )

    assert response.status_code == 200


@pytest.mark.django_db
def test_query_count_nested_with_filters(client, django_assert_num_queries):
    """Nested endpoint with filters: still O(D) queries with batch optimization."""
    categories = ["A", "B", "C"]
    brands = ["X", "Y"]

    for cat in categories:
        for brand in brands:
            Product.objects.create(name=f"{cat}-{brand}", category=cat, brand=brand, price=100)

    # Filter to category=A: still 2 queries (batch optimization)
    # Filters reduce result set but query count = number of dimensions
    with django_assert_num_queries(2):
        response = client.get(
            "/facets/product_facets/product/category/brand/",
            {"filters": '{"category": "A"}'},
        )

    assert response.status_code == 200
    # Only category A should be in results
    cat_data = response.json()["facets"]["category"]["data"]
    assert len(cat_data) == 1
    assert cat_data[0]["value"] == "A"


@pytest.mark.django_db
def test_query_count_records_dont_affect_queries(client, django_assert_num_queries):
    """Record count doesn't affect query count - only number of dimensions matters.

    100 products with 2 categories uses same queries as 10 products with 2 categories.
    """
    # Create 100 products but only 2 categories and 2 brands
    for i in range(100):
        Product.objects.create(
            name=f"Product {i}",
            category=f"Cat{i % 2}",  # Only 2 categories
            brand=f"Brand{i % 2}",  # Only 2 brands
            price=100,
        )

    # Flat: 2 queries (regardless of 100 records)
    with django_assert_num_queries(2):
        response = client.get("/facets/product_facets/")
    assert response.status_code == 200

    # Nested two-level with batch: 2 queries (regardless of 100 records or cardinality)
    with django_assert_num_queries(2):
        response = client.get("/facets/product_facets/product/category/brand/")
    assert response.status_code == 200