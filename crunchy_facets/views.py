"""API views for crunchy-facets."""

from rest_framework.response import Response
from rest_framework.views import APIView

from .facets import get_backend_info
from .registry import get_facetset


class BackendInfoView(APIView):
    """
    GET /facets/_debug/

    Returns backend configuration info (Rust vs Python).
    Useful for verifying production deployment.
    """

    def get(self, request):
        return Response(get_backend_info())


class AllFacetsView(APIView):
    """
    GET /facets/{facet_ref}/

    Returns all dimensions with all measures as flat siblings.
    """

    def get(self, request, facet_ref):
        try:
            facetset_class = get_facetset(facet_ref)
        except LookupError as e:
            return Response({"error": str(e)}, status=404)

        # Parse filters from query params
        filters = None
        if "filters" in request.GET:
            import json

            filters = json.loads(request.GET["filters"])

        # Toggle UNION optimization: ?union=0 to disable, ?union=1 to force enable
        # Default: auto (UNION when no filters, sequential when filters)
        use_union = None  # Auto
        if "union" in request.GET:
            use_union = request.GET["union"] == "1"

        facetset = facetset_class()
        facets_data = facetset.get_all_facets(filters=filters, use_union=use_union)

        return Response({"facets": facets_data})


class DimensionView(APIView):
    """
    GET /facets/{facet_ref}/{dimension}/

    Returns a single dimension with all measures.
    Supports search and pagination for large value sets.
    """

    def get(self, request, facet_ref, dimension):
        try:
            facetset_class = get_facetset(facet_ref)
        except LookupError as e:
            return Response({"error": str(e)}, status=404)

        # Parse filters from query params
        filters = None
        if "filters" in request.GET:
            import json

            filters = json.loads(request.GET["filters"])

        # Get search param (support both 'search' and 'q' for compatibility)
        search = request.GET.get("search") or request.GET.get("q")

        # Get pagination params
        limit = request.GET.get("limit")
        offset = request.GET.get("offset", "0")

        facetset = facetset_class()
        try:
            result = facetset.get_dimension(
                dimension,
                filters=filters,
                search=search,
                limit=int(limit) if limit else None,
                offset=int(offset),
            )
        except LookupError as e:
            return Response({"error": str(e)}, status=404)

        return Response(result)


class NestedFacetView(APIView):
    """
    GET /facets/{facet_ref}/{measure}/{dim1}/{dim2}/{dim3}/...

    Returns recursive nested facets with unlimited dimension depth.
    Dimensions are parsed from the URL path after the measure.

    Examples:
        /facets/components/count/directory/
        /facets/components/count/directory/component_type/
        /facets/components/count/directory/component_type/manufacturer/model_number/
    """

    def get(self, request, facet_ref, measure, dimensions):
        # Get the FacetSet class
        try:
            facetset_class = get_facetset(facet_ref)
        except LookupError as e:
            return Response({"error": str(e)}, status=404)

        # Parse dimensions from URL path (split by /, filter empty strings)
        dimension_list = [d for d in dimensions.split("/") if d]

        if not dimension_list:
            return Response({"error": "At least one dimension required"}, status=400)

        # Parse filters from query params
        filters = None
        if "filters" in request.GET:
            import json

            filters = json.loads(request.GET["filters"])

        # Get data
        facetset = facetset_class()
        try:
            facets_data = facetset.get_facets(
                dimensions=dimension_list,
                measure=measure,
                filters=filters,
            )
        except LookupError as e:
            return Response({"error": str(e)}, status=404)

        # Calculate total from top-level data
        top_dimension = list(facets_data.keys())[0]
        total = sum(item[measure] for item in facets_data[top_dimension]["data"])

        # Build response
        return Response(
            {
                "measure": measure,
                "dimensions": dimension_list,
                "total": total,
                "facets": facets_data,
            }
        )
