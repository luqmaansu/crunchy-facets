"""Benchmark command for crunchy-facets performance analysis.

Usage:
    # Detailed per-dimension breakdown (diagnose slow endpoints)
    uv run python manage.py crunchy_benchmark --detailed

    # Quick benchmark with Rust comparison
    uv run python manage.py crunchy_benchmark --quick

    # Full benchmark suite
    uv run python manage.py crunchy_benchmark

    # Test specific FacetSet
    uv run python manage.py crunchy_benchmark --facet-ref bearings --detailed

    # Show SQL queries
    uv run python manage.py crunchy_benchmark --sql

    # Force run on production (skips confirmation)
    uv run python manage.py crunchy_benchmark --force
"""

import time
from statistics import mean, stdev

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import connection, reset_queries
from django.test.utils import override_settings

from crunchy_facets import get_facetset
from crunchy_facets.registry import _registry

# Check if Rust extension is available
try:
    from crunchy_facets_rs import build_nested_tree as rust_build_nested_tree

    RUST_AVAILABLE = True
except ImportError:
    RUST_AVAILABLE = False
    rust_build_nested_tree = None


class Command(BaseCommand):
    help = "Benchmark crunchy-facets performance (read-only queries)"

    def add_arguments(self, parser):
        parser.add_argument(
            "--facet-ref",
            help="FacetSet reference to benchmark (default: first registered)",
        )
        parser.add_argument(
            "--detailed",
            action="store_true",
            help="Per-dimension breakdown for get_all_facets (diagnose slow endpoints)",
        )
        parser.add_argument(
            "--quick",
            action="store_true",
            help="Quick benchmark (just essentials)",
        )
        parser.add_argument(
            "--sql",
            action="store_true",
            help="Show SQL query analysis",
        )
        parser.add_argument(
            "--iterations",
            type=int,
            default=5,
            help="Number of benchmark iterations (default: 5)",
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="Skip production database confirmation",
        )
        parser.add_argument(
            "--list",
            action="store_true",
            dest="list_facetsets",
            help="List all registered FacetSets",
        )

    def handle(self, *args, **options):
        # List mode
        if options["list_facetsets"]:
            self._list_facetsets()
            return

        # Production safety check
        if not self._check_production_safety(options):
            return

        # Determine facet_ref
        facet_ref = options.get("facet_ref")
        if not facet_ref:
            # Use first registered FacetSet
            if not _registry:
                self.stderr.write(
                    self.style.ERROR("No FacetSets registered. Register one first.")
                )
                return
            facet_ref = next(iter(_registry.keys()))

        self.iterations = options["iterations"]

        self.stdout.write("\n" + "=" * 60)
        self.stdout.write("CRUNCHY-FACETS BENCHMARK")
        self.stdout.write("=" * 60)

        # Load FacetSet
        try:
            facetset_class = get_facetset(facet_ref)
        except KeyError:
            self.stderr.write(self.style.ERROR(f"Unknown FacetSet: {facet_ref}"))
            self.stderr.write(f"Available: {', '.join(_registry.keys())}")
            return

        self.facetset = facetset_class()
        self.stdout.write(f"\n[OK] FacetSet: {facet_ref}")

        # Database info
        db_name = connection.settings_dict.get("NAME", "unknown")
        db_host = connection.settings_dict.get("HOST", "localhost")
        self.stdout.write(f"[OK] Database: {db_name} @ {db_host}")

        # Rust status
        if RUST_AVAILABLE:
            self.stdout.write("[OK] Rust extension: INSTALLED")
        else:
            self.stdout.write("[--] Rust extension: NOT INSTALLED (Python fallback)")

        # Dataset stats
        qs = self.facetset.get_queryset()
        total_count = qs.count()
        self.stdout.write(f"[OK] Total records: {total_count:,}")

        dimensions = list(self.facetset.Meta.dimensions.keys())
        self.stdout.write(f"[OK] Dimensions: {len(dimensions)}")

        if options["detailed"]:
            self.bench_detailed()
        elif options["quick"]:
            self.bench_quick()
        else:
            self.bench_full()
            if options["sql"]:
                self.analyze_sql()

    def _check_production_safety(self, options) -> bool:
        """Check if running against production and warn user."""
        if options.get("force"):
            return True

        # Check if this looks like production
        is_debug = getattr(settings, "DEBUG", True)
        db_name = connection.settings_dict.get("NAME", "")
        db_host = connection.settings_dict.get("HOST", "localhost")

        # Heuristics for production detection
        is_production = (
            not is_debug
            or "prod" in db_name.lower()
            or "prod" in db_host.lower()
            or (db_host not in ("localhost", "127.0.0.1", "") and "dev" not in db_host.lower())
        )

        if is_production:
            self.stdout.write("")
            self.stdout.write(self.style.WARNING("=" * 60))
            self.stdout.write(self.style.WARNING("  WARNING: PRODUCTION DATABASE DETECTED"))
            self.stdout.write(self.style.WARNING("=" * 60))
            self.stdout.write(f"\n  Database: {db_name}")
            self.stdout.write(f"  Host: {db_host}")
            self.stdout.write(f"  DEBUG: {is_debug}")
            self.stdout.write("\n  This benchmark runs READ-ONLY queries but may")
            self.stdout.write("  temporarily impact database performance.")
            self.stdout.write("\n  Use --force to proceed, or run against a replica.")
            self.stdout.write("")
            return False

        return True

    def _list_facetsets(self):
        """List all registered FacetSets."""
        self.stdout.write("\nRegistered FacetSets:")
        self.stdout.write("-" * 40)

        if not _registry:
            self.stdout.write("  (none)")
            return

        for ref, cls in _registry.items():
            model = cls.Meta.model.__name__
            dims = len(cls.Meta.dimensions)
            self.stdout.write(f"  {ref}: {cls.__name__} ({model}, {dims} dimensions)")

    def bench_detailed(self):
        """Per-dimension breakdown for diagnosing slow get_all_facets."""
        from django.db.models import F, Value
        from django.db.models.functions import Coalesce, NullIf

        self.stdout.write("\n" + "=" * 60)
        self.stdout.write("DETAILED get_all_facets() BREAKDOWN")
        self.stdout.write("=" * 60)

        dimensions = list(self.facetset.Meta.dimensions.items())
        results = []
        total_queries = 0
        total_time_ms = 0

        with override_settings(DEBUG=True):
            connection.force_debug_cursor = True

            for dim_name, dim_config in dimensions:
                reset_queries()

                start = time.perf_counter()

                # Replicate exactly what get_all_facets does for each dimension
                qs = self.facetset.get_queryset()

                # Get field path and extra fields
                field = self.facetset._get_dimension_field(dim_name)
                extra_fields = self.facetset._get_extra_fields(dim_name)

                # Coalesce NULL/empty to "(empty)"
                display_value = Coalesce(NullIf(F(field), Value("")), Value("(empty)"))
                qs = qs.annotate(_display_value=display_value)

                # Build aggregations
                aggregations = {
                    name: agg for name, agg in self.facetset.Meta.measures.items()
                }

                # Values fields
                values_fields = ["_display_value"]
                for field_path in extra_fields.values():
                    values_fields.append(field_path)

                # Execute query
                rows = list(
                    qs.values(*values_fields)
                    .annotate(**aggregations)
                    .order_by("-count")[:100]
                )

                end = time.perf_counter()
                elapsed_ms = (end - start) * 1000

                queries = connection.queries
                query_count = len(queries)
                query_time_ms = sum(float(q.get("time", 0)) * 1000 for q in queries)

                total_queries += query_count
                total_time_ms += elapsed_ms

                # Status indicator
                if elapsed_ms > 500:
                    status = self.style.ERROR("SLOW")
                elif elapsed_ms > 100:
                    status = self.style.WARNING("MODERATE")
                else:
                    status = self.style.SUCCESS("OK")

                self.stdout.write(f"\n  {dim_name}:")
                self.stdout.write(f"    Time: {elapsed_ms:.1f}ms [{status}]")
                self.stdout.write(f"    Queries: {query_count}")
                self.stdout.write(f"    DB time: {query_time_ms:.1f}ms")
                self.stdout.write(f"    Rows: {len(rows)}")

                # Show SQL for slow queries
                if elapsed_ms > 200 and queries:
                    sql = queries[-1]["sql"]
                    if len(sql) > 300:
                        sql = sql[:300] + "..."
                    self.stdout.write(f"    SQL: {sql}")

                results.append(
                    {
                        "dimension": dim_name,
                        "time_ms": elapsed_ms,
                        "queries": query_count,
                        "db_time_ms": query_time_ms,
                        "rows": len(rows),
                    }
                )

            connection.force_debug_cursor = False

        # Summary
        self.stdout.write("\n" + "-" * 60)
        self.stdout.write("SUMMARY")
        self.stdout.write("-" * 60)
        self.stdout.write(f"  Total dimensions: {len(dimensions)}")
        self.stdout.write(f"  Total queries: {total_queries}")
        self.stdout.write(f"  Total time: {total_time_ms:.1f}ms")
        self.stdout.write(
            f"  Avg per dimension: {total_time_ms / len(dimensions):.1f}ms"
        )

        # Bottlenecks
        slow_dims = [r for r in results if r["time_ms"] > 200]
        if slow_dims:
            self.stdout.write(
                self.style.WARNING(f"\n  BOTTLENECK DIMENSIONS ({len(slow_dims)}):")
            )
            for r in sorted(slow_dims, key=lambda x: -x["time_ms"]):
                self.stdout.write(f"    - {r['dimension']}: {r['time_ms']:.1f}ms")

        # Recommendations
        self.stdout.write("\n" + "-" * 60)
        self.stdout.write("RECOMMENDATIONS")
        self.stdout.write("-" * 60)

        if total_queries > len(dimensions) * 2:
            self.stdout.write(
                self.style.WARNING(
                    f"  [!] {total_queries} queries for {len(dimensions)} dimensions"
                )
            )
            self.stdout.write(
                "      Consider adding select_related() to get_queryset()"
            )

        if slow_dims:
            subquery_dims = [
                d
                for d in slow_dims
                if "severity" in d["dimension"] or "status" in d["dimension"]
            ]
            if subquery_dims:
                self.stdout.write(
                    self.style.WARNING("  [!] Slow Subquery dimensions detected")
                )
                self.stdout.write(
                    "      Consider denormalizing these fields to the model"
                )

    def bench_quick(self):
        """Quick benchmark - just the essentials."""
        self.stdout.write("\n" + "-" * 60)
        self.stdout.write("QUICK BENCHMARK")
        self.stdout.write("-" * 60)

        # Benchmark get_all_facets
        times = []
        for _ in range(self.iterations):
            start = time.perf_counter()
            result = self.facetset.get_all_facets(filters=None)
            end = time.perf_counter()
            times.append((end - start) * 1000)

        total_values = sum(len(d["data"]) for d in result.values())

        self.stdout.write("\nget_all_facets():")
        self.stdout.write(f"  Mean: {mean(times):.1f}ms (+/- {stdev(times):.1f}ms)")
        self.stdout.write(f"  Min/Max: {min(times):.1f}ms / {max(times):.1f}ms")
        self.stdout.write(f"  Dimensions: {len(result)}")
        self.stdout.write(f"  Total values: {total_values}")

        # Rust vs Python comparison
        self._compare_rust_python()

    def bench_full(self):
        """Full benchmark suite."""
        from django.db.models import Count

        self.stdout.write("\n" + "-" * 60)
        self.stdout.write("FULL BENCHMARK SUITE")
        self.stdout.write("-" * 60)

        # Use first 4 dimensions or fewer
        all_dims = list(self.facetset.Meta.dimensions.keys())
        dimensions = all_dims[:4]
        measure = "count"

        # 1. Full nested query
        self.stdout.write("\n1. Full nested query (get_facets):")
        times = []
        for _ in range(self.iterations):
            start = time.perf_counter()
            result = self.facetset.get_facets(
                dimensions=dimensions, measure=measure, filters=None
            )
            end = time.perf_counter()
            times.append((end - start) * 1000)

        self.stdout.write(f"   Mean: {mean(times):.1f}ms (+/- {stdev(times):.1f}ms)")
        nested_mean = mean(times)

        # 2. Query only (no tree building)
        self.stdout.write("\n2. Query only (database I/O):")
        aggregation = Count("pk")
        times = []
        for _ in range(self.iterations):
            start = time.perf_counter()
            for depth in range(len(dimensions)):
                dims_for_query = dimensions[: depth + 1]
                rows = self.facetset._query_dimension_level(
                    dims_for_query, measure, aggregation, None
                )
            end = time.perf_counter()
            times.append((end - start) * 1000)

        query_mean = mean(times)
        self.stdout.write(f"   Mean: {query_mean:.1f}ms (+/- {stdev(times):.1f}ms)")

        # 3. Tree building only
        self.stdout.write("\n3. Tree building only (CPU):")
        # Pre-fetch data
        level_results = []
        for depth in range(len(dimensions)):
            dims_for_query = dimensions[: depth + 1]
            rows = self.facetset._query_dimension_level(
                dims_for_query, measure, aggregation, None
            )
            level_results.append(rows)

        total_rows = sum(len(r) for r in level_results)
        self.stdout.write(f"   (Pre-fetched {total_rows:,} rows)")

        times = []
        for _ in range(self.iterations * 2):  # More iterations for CPU-bound
            start = time.perf_counter()
            self.facetset._build_nested_tree(dimensions, measure, level_results)
            end = time.perf_counter()
            times.append((end - start) * 1000)

        tree_mean = mean(times)
        backend = "Rust" if RUST_AVAILABLE else "Python"
        self.stdout.write(
            f"   Mean: {tree_mean:.1f}ms (+/- {stdev(times):.1f}ms) [{backend}]"
        )

        # 4. get_all_facets (the slow endpoint)
        self.stdout.write("\n4. get_all_facets (flat facet pane):")
        times = []
        for _ in range(self.iterations):
            start = time.perf_counter()
            result = self.facetset.get_all_facets(filters=None)
            end = time.perf_counter()
            times.append((end - start) * 1000)

        all_facets_mean = mean(times)
        self.stdout.write(
            f"   Mean: {all_facets_mean:.1f}ms (+/- {stdev(times):.1f}ms)"
        )
        self.stdout.write(f"   Dimensions: {len(result)}")

        # Summary
        self.stdout.write("\n" + "-" * 60)
        self.stdout.write("TIME BREAKDOWN (nested query)")
        self.stdout.write("-" * 60)
        query_pct = (query_mean / nested_mean) * 100 if nested_mean > 0 else 0
        tree_pct = (tree_mean / nested_mean) * 100 if nested_mean > 0 else 0
        overhead_pct = 100 - query_pct - tree_pct

        self.stdout.write(f"  Database: {query_mean:.1f}ms ({query_pct:.1f}%)")
        self.stdout.write(f"  Tree building: {tree_mean:.1f}ms ({tree_pct:.1f}%)")
        self.stdout.write(
            f"  Overhead: {nested_mean - query_mean - tree_mean:.1f}ms ({overhead_pct:.1f}%)"
        )

        # Rust assessment
        self.stdout.write("\n" + "-" * 60)
        self.stdout.write("RUST OPTIMIZATION ASSESSMENT")
        self.stdout.write("-" * 60)

        if tree_mean > 50:
            self.stdout.write(
                self.style.WARNING("  [!] Tree building >50ms - Rust would help")
            )
        elif tree_mean > 20:
            self.stdout.write("  [~] Tree building 20-50ms - Rust marginal benefit")
        else:
            self.stdout.write(
                self.style.SUCCESS("  [OK] Tree building <20ms - Rust NOT needed")
            )

        if query_pct > 70:
            self.stdout.write(
                self.style.WARNING("  [DB] Database is bottleneck - optimize queries")
            )
            self.stdout.write("      -> Add indexes, select_related, caching")

        # Rust comparison
        self._compare_rust_python()

    def _compare_rust_python(self):
        """Compare Rust vs Python tree building."""
        if not RUST_AVAILABLE:
            self.stdout.write("\n  [--] Rust not available for comparison")
            return

        from django.db.models import Count

        self.stdout.write("\n" + "-" * 60)
        self.stdout.write("RUST vs PYTHON COMPARISON")
        self.stdout.write("-" * 60)

        # Use first 4 dimensions
        all_dims = list(self.facetset.Meta.dimensions.keys())
        dimensions = all_dims[:4]
        measure = "count"
        aggregation = Count("pk")

        # Pre-fetch data
        level_results = []
        for depth in range(len(dimensions)):
            dims_for_query = dimensions[: depth + 1]
            rows = self.facetset._query_dimension_level(
                dims_for_query, measure, aggregation, None
            )
            level_results.append(rows)

        total_rows = sum(len(r) for r in level_results)
        dim_configs = {
            dim: {"label": cfg.get("label", dim.title())}
            for dim, cfg in self.facetset.Meta.dimensions.items()
        }

        iterations = 10

        # Python benchmark
        import crunchy_facets.facets as facets_module

        original = facets_module._RUST_AVAILABLE
        facets_module._RUST_AVAILABLE = False

        python_times = []
        for _ in range(iterations):
            start = time.perf_counter()
            self.facetset._build_nested_tree(dimensions, measure, level_results)
            end = time.perf_counter()
            python_times.append((end - start) * 1000)

        facets_module._RUST_AVAILABLE = original

        # Rust benchmark
        rust_times = []
        for _ in range(iterations):
            start = time.perf_counter()
            rust_build_nested_tree(dimensions, measure, level_results, dim_configs)
            end = time.perf_counter()
            rust_times.append((end - start) * 1000)

        python_mean = mean(python_times)
        rust_mean = mean(rust_times)
        speedup = python_mean / rust_mean if rust_mean > 0 else 0

        self.stdout.write(f"  Rows: {total_rows:,}")
        self.stdout.write(f"  Python: {python_mean:.2f}ms")
        self.stdout.write(f"  Rust:   {rust_mean:.2f}ms")
        self.stdout.write(self.style.SUCCESS(f"  Speedup: {speedup:.1f}x faster"))

    def analyze_sql(self):
        """Show SQL queries generated."""
        self.stdout.write("\n" + "=" * 60)
        self.stdout.write("SQL QUERY ANALYSIS")
        self.stdout.write("=" * 60)

        # Use first 4 dimensions
        all_dims = list(self.facetset.Meta.dimensions.keys())
        dimensions = all_dims[:4]
        measure = "count"

        reset_queries()

        with override_settings(DEBUG=True):
            connection.force_debug_cursor = True

            self.facetset.get_facets(
                dimensions=dimensions, measure=measure, filters=None
            )

            queries = connection.queries
            self.stdout.write(f"\nTotal queries: {len(queries)}")

            for i, q in enumerate(queries, 1):
                self.stdout.write(f"\n--- Query {i} ({q['time']}s) ---")
                sql = q["sql"]
                if len(sql) > 500:
                    sql = sql[:500] + "..."
                self.stdout.write(sql)

            connection.force_debug_cursor = False
