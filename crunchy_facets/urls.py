"""URL routing for crunchy-facets."""

from django.urls import path, re_path

from .views import AllFacetsView, BackendInfoView, DimensionView, NestedFacetView

urlpatterns = [
    # Debug endpoint - must be before <str:facet_ref>/ to avoid being captured
    path(
        "_debug/",
        BackendInfoView.as_view(),
        name="facet_debug",
    ),
    path(
        "<str:facet_ref>/",
        AllFacetsView.as_view(),
        name="facet_all",
    ),
    path(
        "<str:facet_ref>/<str:dimension>/",
        DimensionView.as_view(),
        name="facet_dimension",
    ),
    # Nested facets with unlimited dimensions:
    # /facets/{ref}/{measure}/{dim1}/
    # /facets/{ref}/{measure}/{dim1}/{dim2}/
    # /facets/{ref}/{measure}/{dim1}/{dim2}/{dim3}/{dim4}/...
    re_path(
        r"^(?P<facet_ref>[^/]+)/(?P<measure>[^/]+)/(?P<dimensions>.+)$",
        NestedFacetView.as_view(),
        name="facet_nested",
    ),
]
