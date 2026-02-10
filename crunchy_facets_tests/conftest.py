"""Pytest configuration for crunchy_facets tests."""

import pytest
from django.db import connection


@pytest.fixture(autouse=True)
def setup_facet_registry():
    """Clear registry and re-register test FacetSets."""
    from crunchy_facets import clear_registry, register
    from crunchy_facets_tests.test_facets import ProductFacets

    clear_registry()
    register(ProductFacets)
    yield
    clear_registry()


@pytest.fixture(scope="session")
def django_db_setup(django_db_setup, django_db_blocker):
    """Create tables for test models defined in test files."""
    with django_db_blocker.unblock():
        with connection.schema_editor() as schema_editor:
            from crunchy_facets_tests.test_facets import (
                Brand,
                Department,
                Employee,
                Product,
                ProductWithFK,
                Team,
            )

            # Create the test model tables
            schema_editor.create_model(Product)
            schema_editor.create_model(Brand)
            schema_editor.create_model(ProductWithFK)
            # Models for nested FK testing
            schema_editor.create_model(Department)
            schema_editor.create_model(Team)
            schema_editor.create_model(Employee)
