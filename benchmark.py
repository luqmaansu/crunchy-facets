#!/usr/bin/env python
"""
Crunchy-Facets Benchmark Script

Benchmarks tree-building algorithm with synthetic data (no database required).
For production database benchmarks, use the Django management command:

    uv run python manage.py crunchy_benchmark --detailed
    uv run python manage.py crunchy_benchmark --list  # Show available FacetSets

This package-level benchmark is useful for:
- Testing Rust vs Python tree building performance
- Profiling algorithm at different data scales
- CI/CD performance regression tests
"""

import json
import os
import sys
import time
import tracemalloc
from collections import defaultdict
from dataclasses import dataclass
from functools import wraps
from statistics import mean, stdev
from typing import Any, Callable

# Setup Django before imports
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "vector4.settings")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "vector"))

import django

django.setup()

from django.db import connection, reset_queries
from django.test.utils import override_settings

# Check if Rust extension is available
try:
    from crunchy_facets_rs import build_nested_tree as rust_build_nested_tree
    RUST_AVAILABLE = True
except ImportError:
    RUST_AVAILABLE = False
    rust_build_nested_tree = None


@dataclass
class BenchmarkResult:
    """Result from a single benchmark run."""

    name: str
    iterations: int
    total_time_ms: float
    mean_time_ms: float
    std_dev_ms: float
    min_time_ms: float
    max_time_ms: float
    memory_peak_mb: float
    extra: dict[str, Any] | None = None

    def __str__(self) -> str:
        return (
            f"{self.name}:\n"
            f"  Iterations: {self.iterations}\n"
            f"  Mean: {self.mean_time_ms:.2f}ms (±{self.std_dev_ms:.2f}ms)\n"
            f"  Min/Max: {self.min_time_ms:.2f}ms / {self.max_time_ms:.2f}ms\n"
            f"  Memory Peak: {self.memory_peak_mb:.2f}MB"
        )


def benchmark(iterations: int = 10, warmup: int = 2):
    """Decorator to benchmark a function."""

    def decorator(func: Callable):
        @wraps(func)
        def wrapper(*args, **kwargs) -> BenchmarkResult:
            # Warmup runs
            for _ in range(warmup):
                func(*args, **kwargs)

            # Actual benchmark runs
            times = []
            tracemalloc.start()

            for _ in range(iterations):
                start = time.perf_counter()
                result = func(*args, **kwargs)
                end = time.perf_counter()
                times.append((end - start) * 1000)  # Convert to ms

            current, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()

            times_ms = times
            return BenchmarkResult(
                name=func.__name__,
                iterations=iterations,
                total_time_ms=sum(times_ms),
                mean_time_ms=mean(times_ms),
                std_dev_ms=stdev(times_ms) if len(times_ms) > 1 else 0,
                min_time_ms=min(times_ms),
                max_time_ms=max(times_ms),
                memory_peak_mb=peak / 1024 / 1024,
                extra=result if isinstance(result, dict) else None,
            )

        return wrapper

    return decorator


class CrunchyFacetsBenchmark:
    """Benchmark suite for crunchy-facets operations."""

    def __init__(self, facet_ref: str = "components"):
        self.facet_ref = facet_ref
        self.facetset = None
        self.dimensions = ["directory", "component_type", "manufacturer", "model_number"]
        self.measure = "count"

    def setup(self):
        """Initialize the FacetSet."""
        from crunchy_facets import get_facetset

        facetset_class = get_facetset(self.facet_ref)
        self.facetset = facetset_class()
        print(f"[OK] Loaded FacetSet: {self.facet_ref}")

        # Show Rust status
        if RUST_AVAILABLE:
            print("[OK] Rust extension: INSTALLED (crunchy_facets_rs)")
        else:
            print("[--] Rust extension: NOT INSTALLED (using Python fallback)")
            print("     Install with: cd packages/crunchy-facets-rs && maturin develop --release")

        # Get dataset stats
        qs = self.facetset.get_queryset()
        total_count = qs.count()
        print(f"[OK] Total records: {total_count:,}")

        # Count unique values per dimension
        for dim in self.dimensions:
            field = self.facetset._get_dimension_field(dim)
            unique = qs.values(field).distinct().count()
            print(f"  - {dim}: {unique:,} unique values")

        return {"total_records": total_count}

    @benchmark(iterations=5)
    def bench_full_nested_query(self) -> dict:
        """Benchmark complete get_facets() call (query + tree building)."""
        result = self.facetset.get_facets(
            dimensions=self.dimensions,
            measure=self.measure,
            filters=None,
        )
        # Count total nodes in result
        node_count = self._count_nodes(result)
        return {"node_count": node_count}

    @benchmark(iterations=10)
    def bench_query_only(self) -> dict:
        """Benchmark just the database queries (no tree building)."""
        from django.db.models import Count

        aggregation = Count("pk")
        level_results = []

        for depth in range(len(self.dimensions)):
            dims_for_query = self.dimensions[: depth + 1]
            rows = self.facetset._query_dimension_level(
                dims_for_query, self.measure, aggregation, None
            )
            level_results.append(rows)

        total_rows = sum(len(r) for r in level_results)
        return {"total_rows": total_rows, "levels": len(level_results)}

    def bench_tree_building_only(self) -> BenchmarkResult:
        """Benchmark just the tree building algorithm (pre-fetched data)."""
        from django.db.models import Count

        # Pre-fetch data ONCE before benchmark loop
        aggregation = Count("pk")
        level_results = []
        for depth in range(len(self.dimensions)):
            dims_for_query = self.dimensions[: depth + 1]
            rows = self.facetset._query_dimension_level(
                dims_for_query, self.measure, aggregation, None
            )
            level_results.append(rows)

        total_rows = sum(len(r) for r in level_results)
        print(f"  (Pre-fetched {total_rows:,} rows across {len(level_results)} levels)")

        # Now benchmark ONLY the tree building (no DB access)
        iterations = 20
        warmup = 2

        # Warmup
        for _ in range(warmup):
            self.facetset._build_nested_tree(self.dimensions, self.measure, level_results)

        # Benchmark
        times = []
        tracemalloc.start()
        for _ in range(iterations):
            start = time.perf_counter()
            result = self.facetset._build_nested_tree(
                self.dimensions, self.measure, level_results
            )
            end = time.perf_counter()
            times.append((end - start) * 1000)

        current, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        node_count = self._count_nodes(result)

        backend = "Rust" if RUST_AVAILABLE else "Python"
        return BenchmarkResult(
            name=f"bench_tree_building_only ({backend})",
            iterations=iterations,
            total_time_ms=sum(times),
            mean_time_ms=mean(times),
            std_dev_ms=stdev(times) if len(times) > 1 else 0,
            min_time_ms=min(times),
            max_time_ms=max(times),
            memory_peak_mb=peak / 1024 / 1024,
            extra={"node_count": node_count, "total_rows": total_rows, "backend": backend},
        )

    def bench_rust_vs_python(self) -> dict | None:
        """Compare Rust vs Python tree building (only if Rust is available)."""
        if not RUST_AVAILABLE:
            return None

        from django.db.models import Count

        # Pre-fetch data
        aggregation = Count("pk")
        level_results = []
        for depth in range(len(self.dimensions)):
            dims_for_query = self.dimensions[: depth + 1]
            rows = self.facetset._query_dimension_level(
                dims_for_query, self.measure, aggregation, None
            )
            level_results.append(rows)

        total_rows = sum(len(r) for r in level_results)
        dim_configs = {
            dim: {"label": cfg.get("label", dim.title())}
            for dim, cfg in self.facetset.Meta.dimensions.items()
        }

        iterations = 10
        warmup = 2

        # Benchmark Python (force fallback by calling internal method)
        def python_build():
            # Temporarily disable Rust
            import crunchy_facets.facets as facets_module
            original = facets_module._RUST_AVAILABLE
            facets_module._RUST_AVAILABLE = False
            try:
                return self.facetset._build_nested_tree(
                    self.dimensions, self.measure, level_results
                )
            finally:
                facets_module._RUST_AVAILABLE = original

        # Warmup Python
        for _ in range(warmup):
            python_build()

        python_times = []
        for _ in range(iterations):
            start = time.perf_counter()
            python_build()
            end = time.perf_counter()
            python_times.append((end - start) * 1000)

        # Benchmark Rust
        for _ in range(warmup):
            rust_build_nested_tree(
                self.dimensions, self.measure, level_results, dim_configs
            )

        rust_times = []
        for _ in range(iterations):
            start = time.perf_counter()
            rust_build_nested_tree(
                self.dimensions, self.measure, level_results, dim_configs
            )
            end = time.perf_counter()
            rust_times.append((end - start) * 1000)

        python_mean = mean(python_times)
        rust_mean = mean(rust_times)
        speedup = python_mean / rust_mean if rust_mean > 0 else 0

        print(f"\n  RUST vs PYTHON COMPARISON ({total_rows:,} rows):")
        print(f"    Python: {python_mean:.2f}ms")
        print(f"    Rust:   {rust_mean:.2f}ms")
        print(f"    Speedup: {speedup:.1f}x faster")

        return {
            "python_ms": python_mean,
            "rust_ms": rust_mean,
            "speedup": speedup,
            "total_rows": total_rows,
        }

    @benchmark(iterations=10)
    def bench_serialization(self) -> dict:
        """Benchmark JSON serialization of results (legacy - includes query time)."""
        result = self.facetset.get_facets(
            dimensions=self.dimensions,
            measure=self.measure,
            filters=None,
        )
        json_str = json.dumps(result)
        return {"json_size_kb": len(json_str) / 1024}

    def bench_serialization_isolated(self) -> dict:
        """Benchmark ONLY JSON serialization (pre-fetched data).

        Compares stdlib json vs msgspec (if installed).
        This isolates serialization time from query time.
        """
        # Pre-fetch data ONCE
        print("\n  Pre-fetching data for serialization benchmark...")
        nested_result = self.facetset.get_facets(
            dimensions=self.dimensions,
            measure=self.measure,
            filters=None,
        )
        flat_result = self.facetset.get_all_facets(filters=None)

        json_size_nested = len(json.dumps(nested_result))
        json_size_flat = len(json.dumps(flat_result))
        print(f"  Nested result: {json_size_nested / 1024:.1f}KB")
        print(f"  Flat result: {json_size_flat / 1024:.1f}KB")

        iterations = 50
        warmup = 5
        results = {}

        # Benchmark stdlib json
        print("\n  Benchmarking stdlib json...")
        for _ in range(warmup):
            json.dumps(nested_result)

        times = []
        for _ in range(iterations):
            start = time.perf_counter()
            json.dumps(nested_result)
            end = time.perf_counter()
            times.append((end - start) * 1000)

        results["json_nested_ms"] = mean(times)
        results["json_nested_std"] = stdev(times) if len(times) > 1 else 0

        # Flat result
        times = []
        for _ in range(iterations):
            start = time.perf_counter()
            json.dumps(flat_result)
            end = time.perf_counter()
            times.append((end - start) * 1000)

        results["json_flat_ms"] = mean(times)
        results["json_flat_std"] = stdev(times) if len(times) > 1 else 0

        # Try msgspec if available
        try:
            import msgspec.json as msgspec_json

            print("  Benchmarking msgspec...")

            for _ in range(warmup):
                msgspec_json.encode(nested_result)

            times = []
            for _ in range(iterations):
                start = time.perf_counter()
                msgspec_json.encode(nested_result)
                end = time.perf_counter()
                times.append((end - start) * 1000)

            results["msgspec_nested_ms"] = mean(times)
            results["msgspec_nested_std"] = stdev(times) if len(times) > 1 else 0
            results["msgspec_available"] = True

            # Flat result
            times = []
            for _ in range(iterations):
                start = time.perf_counter()
                msgspec_json.encode(flat_result)
                end = time.perf_counter()
                times.append((end - start) * 1000)

            results["msgspec_flat_ms"] = mean(times)
            results["msgspec_flat_std"] = stdev(times) if len(times) > 1 else 0

            # Calculate speedup
            results["speedup_nested"] = results["json_nested_ms"] / results["msgspec_nested_ms"]
            results["speedup_flat"] = results["json_flat_ms"] / results["msgspec_flat_ms"]

        except ImportError:
            results["msgspec_available"] = False
            print("  msgspec not installed - install with: uv add msgspec")

        # Try orjson if available
        try:
            import orjson

            print("  Benchmarking orjson...")

            for _ in range(warmup):
                orjson.dumps(nested_result)

            times = []
            for _ in range(iterations):
                start = time.perf_counter()
                orjson.dumps(nested_result)
                end = time.perf_counter()
                times.append((end - start) * 1000)

            results["orjson_nested_ms"] = mean(times)
            results["orjson_available"] = True

            # Flat result
            times = []
            for _ in range(iterations):
                start = time.perf_counter()
                orjson.dumps(flat_result)
                end = time.perf_counter()
                times.append((end - start) * 1000)

            results["orjson_flat_ms"] = mean(times)
            results["orjson_speedup_nested"] = results["json_nested_ms"] / results["orjson_nested_ms"]
            results["orjson_speedup_flat"] = results["json_flat_ms"] / results["orjson_flat_ms"]

        except ImportError:
            results["orjson_available"] = False

        # Print summary
        print("\n  " + "-" * 50)
        print("  SERIALIZATION BENCHMARK RESULTS")
        print("  " + "-" * 50)
        print(f"\n  Data sizes:")
        print(f"    Nested (get_facets): {json_size_nested / 1024:.1f}KB")
        print(f"    Flat (get_all_facets): {json_size_flat / 1024:.1f}KB")

        print(f"\n  stdlib json:")
        print(f"    Nested: {results['json_nested_ms']:.2f}ms (±{results['json_nested_std']:.2f})")
        print(f"    Flat:   {results['json_flat_ms']:.2f}ms (±{results['json_flat_std']:.2f})")

        if results.get("msgspec_available"):
            print(f"\n  msgspec:")
            print(f"    Nested: {results['msgspec_nested_ms']:.2f}ms ({results['speedup_nested']:.1f}x faster)")
            print(f"    Flat:   {results['msgspec_flat_ms']:.2f}ms ({results['speedup_flat']:.1f}x faster)")

        if results.get("orjson_available"):
            print(f"\n  orjson:")
            print(f"    Nested: {results['orjson_nested_ms']:.2f}ms ({results['orjson_speedup_nested']:.1f}x faster)")
            print(f"    Flat:   {results['orjson_flat_ms']:.2f}ms ({results['orjson_speedup_flat']:.1f}x faster)")

        if not results.get("msgspec_available") and not results.get("orjson_available"):
            print("\n  To compare fast serializers, install one:")
            print("    uv add msgspec  # Recommended - fastest, low memory")
            print("    uv add orjson   # Also excellent")

        return results

    @benchmark(iterations=5)
    def bench_get_all_facets(self) -> dict:
        """Benchmark get_all_facets() for flat facet pane data."""
        result = self.facetset.get_all_facets(filters=None)
        total_values = sum(len(d["data"]) for d in result.values())
        return {"dimensions": len(result), "total_values": total_values}

    def bench_get_all_facets_detailed(self) -> dict:
        """Detailed per-dimension breakdown for get_all_facets().

        This is the key diagnostic for the slow /facets/{ref}/ endpoint.
        Shows exactly which dimensions are slow and why.
        """
        from django.db import connection, reset_queries
        from django.test.utils import override_settings

        print("\n" + "=" * 60)
        print("DETAILED get_all_facets() BREAKDOWN")
        print("=" * 60)
        print(f"\nFacetSet: {self.facet_ref}")
        print(f"Dimensions: {len(self.facetset.Meta.dimensions)}")

        # Get dimension configs
        dimensions = list(self.facetset.Meta.dimensions.items())

        results = []
        total_queries = 0
        total_time_ms = 0

        with override_settings(DEBUG=True):
            connection.force_debug_cursor = True

            for dim_name, dim_config in dimensions:
                reset_queries()

                # Time this single dimension
                start = time.perf_counter()

                # Call internal method for single dimension
                # (get_all_facets calls this in a loop)
                from django.db.models import Count
                qs = self.facetset.get_queryset()
                field = self.facetset._get_dimension_field(dim_name)

                # Apply annotations like get_all_facets does
                qs = self.facetset._annotate_dimension(qs, dim_name, dim_config)

                # Execute query
                rows = list(
                    qs.values(f"{dim_name}_display_value")
                    .annotate(count=Count("pk"))
                    .order_by("-count")[:100]  # Limit for safety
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
                    status = "🔴 SLOW"
                elif elapsed_ms > 100:
                    status = "🟡 MODERATE"
                else:
                    status = "🟢 OK"

                print(f"\n  {dim_name}:")
                print(f"    Time: {elapsed_ms:.1f}ms {status}")
                print(f"    Queries: {query_count}")
                print(f"    DB time: {query_time_ms:.1f}ms")
                print(f"    Rows: {len(rows)}")

                # Show slow query SQL if concerning
                if elapsed_ms > 200 and queries:
                    sql = queries[-1]["sql"]
                    if len(sql) > 200:
                        sql = sql[:200] + "..."
                    print(f"    SQL: {sql}")

                results.append({
                    "dimension": dim_name,
                    "time_ms": elapsed_ms,
                    "queries": query_count,
                    "db_time_ms": query_time_ms,
                    "rows": len(rows),
                })

            connection.force_debug_cursor = False

        # Summary
        print("\n" + "-" * 60)
        print("SUMMARY")
        print("-" * 60)
        print(f"  Total dimensions: {len(dimensions)}")
        print(f"  Total queries: {total_queries}")
        print(f"  Total time: {total_time_ms:.1f}ms")
        print(f"  Avg per dimension: {total_time_ms / len(dimensions):.1f}ms")

        # Identify bottlenecks
        slow_dims = [r for r in results if r["time_ms"] > 200]
        if slow_dims:
            print(f"\n  ⚠️  BOTTLENECK DIMENSIONS ({len(slow_dims)}):")
            for r in sorted(slow_dims, key=lambda x: -x["time_ms"]):
                print(f"    - {r['dimension']}: {r['time_ms']:.1f}ms")

        return {
            "dimensions": results,
            "total_queries": total_queries,
            "total_time_ms": total_time_ms,
        }

    @benchmark(iterations=5)
    def bench_filtered_query(self) -> dict:
        """Benchmark nested query with cross-filters applied."""
        # Get some real values to filter on
        result = self.facetset.get_facets(
            dimensions=self.dimensions[:1],
            measure=self.measure,
            filters=None,
        )
        first_dim = self.dimensions[0]
        first_value = result[first_dim]["data"][0]["value"]

        # Get the actual field path for filtering (not the dimension name)
        field_path = self.facetset._get_dimension_field(first_dim)

        # Now benchmark with filter using actual field path
        filters = {field_path: first_value}
        result = self.facetset.get_facets(
            dimensions=self.dimensions,
            measure=self.measure,
            filters=filters,
        )
        node_count = self._count_nodes(result)
        return {"node_count": node_count, "filter": {first_dim: first_value}}

    def _count_nodes(self, data: dict, count: int = 0) -> int:
        """Count total nodes in nested facet structure."""
        for key, value in data.items():
            if isinstance(value, dict):
                if "data" in value:
                    count += len(value["data"])
                    for item in value["data"]:
                        if "facets" in item:
                            count = self._count_nodes(item["facets"], count)
        return count

    def run_sql_analysis(self):
        """Analyze actual SQL queries generated."""
        print("\n" + "=" * 60)
        print("SQL QUERY ANALYSIS")
        print("=" * 60)

        reset_queries()

        with override_settings(DEBUG=True):
            # Re-enable query logging
            from django.db import connection

            connection.force_debug_cursor = True

            self.facetset.get_facets(
                dimensions=self.dimensions,
                measure=self.measure,
                filters=None,
            )

            queries = connection.queries
            print(f"\nTotal queries executed: {len(queries)}")

            for i, q in enumerate(queries, 1):
                print(f"\n--- Query {i} ({q['time']}s) ---")
                # Truncate long queries
                sql = q["sql"]
                if len(sql) > 500:
                    sql = sql[:500] + "..."
                print(sql)

            connection.force_debug_cursor = False

    def run_all(self):
        """Run complete benchmark suite."""
        print("\n" + "=" * 60)
        print("CRUNCHY-FACETS BENCHMARK SUITE")
        print("=" * 60)

        stats = self.setup()

        print("\n" + "-" * 60)
        print("BENCHMARKS")
        print("-" * 60)

        results = []

        # Run benchmarks
        r = self.bench_full_nested_query()
        print(f"\n{r}")
        results.append(r)

        r = self.bench_query_only()
        print(f"\n{r}")
        results.append(r)

        r = self.bench_tree_building_only()
        print(f"\n{r}")
        results.append(r)

        # Rust vs Python comparison (only if Rust available)
        comparison = self.bench_rust_vs_python()

        r = self.bench_serialization()
        print(f"\n{r}")
        results.append(r)

        r = self.bench_get_all_facets()
        print(f"\n{r}")
        results.append(r)

        r = self.bench_filtered_query()
        print(f"\n{r}")
        results.append(r)

        # Summary and recommendations
        print("\n" + "=" * 60)
        print("ANALYSIS & RUST OPTIMIZATION RECOMMENDATIONS")
        print("=" * 60)

        query_time = next(r for r in results if r.name == "bench_query_only")
        tree_time = next(r for r in results if r.name.startswith("bench_tree_building_only"))
        total_time = next(r for r in results if r.name == "bench_full_nested_query")

        query_pct = (query_time.mean_time_ms / total_time.mean_time_ms) * 100
        tree_pct = (tree_time.mean_time_ms / total_time.mean_time_ms) * 100
        overhead_pct = 100 - query_pct - tree_pct

        print(f"\nTime Breakdown:")
        print(f"  Database Queries: {query_time.mean_time_ms:.1f}ms ({query_pct:.1f}%)")
        print(f"  Tree Building:    {tree_time.mean_time_ms:.1f}ms ({tree_pct:.1f}%)")
        print(f"  Other Overhead:   {total_time.mean_time_ms - query_time.mean_time_ms - tree_time.mean_time_ms:.1f}ms ({overhead_pct:.1f}%)")

        print(f"\nRust Optimization Assessment:")
        if tree_time.mean_time_ms > 50:
            print("  [!] Tree building >50ms - GOOD CANDIDATE for Rust/PyO3")
            print(f"     Expected speedup: 5-20x -> {tree_time.mean_time_ms/10:.1f}ms")
        elif tree_time.mean_time_ms > 20:
            print("  [~] Tree building 20-50ms - MARGINAL benefit from Rust")
        else:
            print("  [OK] Tree building <20ms - Rust optimization NOT NEEDED")

        if query_pct > 70:
            print("  [DB] Database is the bottleneck - optimize queries first")
            print("     Consider: indexes, query caching, materialized views")

        if stats["total_records"] < 10000:
            print(f"\n  [i] Dataset size ({stats['total_records']:,}) is small")
            print("     Rust benefits increase significantly at >50k records")

        return results


class TreeBuildingMicrobenchmark:
    """Micro-benchmark specifically for _build_nested_tree algorithm."""

    def __init__(self):
        self.dimensions = ["dim1", "dim2", "dim3", "dim4"]
        self.measure = "count"

    def generate_test_data(self, rows_per_level: list[int]) -> list[list[dict]]:
        """Generate synthetic level results for benchmarking."""
        level_results = []

        for depth, num_rows in enumerate(rows_per_level):
            rows = []
            for i in range(num_rows):
                # Create dimension path
                dims = []
                remaining = i
                for d in range(depth + 1):
                    cardinality = rows_per_level[d] // max(1, (10 ** d))
                    val_idx = remaining % max(1, cardinality)
                    dims.append({
                        "dimension": f"dim{d+1}",
                        "value": f"Value_{d}_{val_idx}",
                    })
                    remaining //= max(1, cardinality)

                rows.append({
                    "_dimensions": dims,
                    self.measure: 100 - i % 100,
                })
            level_results.append(rows)

        return level_results

    def bench_tree_sizes(self):
        """Benchmark tree building with various data sizes."""
        print("\n" + "=" * 60)
        print("TREE BUILDING MICRO-BENCHMARK")
        print("=" * 60)

        # Test configurations: (level1_rows, level2_rows, level3_rows, level4_rows)
        configs = [
            ("Small", [10, 50, 200, 500]),
            ("Medium", [20, 200, 2000, 5000]),
            ("Large", [50, 500, 5000, 20000]),
            ("XLarge", [100, 1000, 10000, 50000]),
        ]

        # Create a mock facetset for tree building
        from crunchy_facets import FacetSet

        class MockFacetSet(FacetSet):
            class Meta:
                facet_ref = "mock"
                model = None
                dimensions = {
                    "dim1": {"label": "Dimension 1"},
                    "dim2": {"label": "Dimension 2"},
                    "dim3": {"label": "Dimension 3"},
                    "dim4": {"label": "Dimension 4"},
                }
                measures = {}

        facetset = MockFacetSet()

        results = []
        for name, row_counts in configs:
            total_rows = sum(row_counts)
            print(f"\n{name} ({total_rows:,} total rows):")

            level_results = self.generate_test_data(row_counts)

            # Warmup
            for _ in range(2):
                facetset._build_nested_tree(self.dimensions, self.measure, level_results)

            # Benchmark
            times = []
            tracemalloc.start()
            for _ in range(10):
                start = time.perf_counter()
                result = facetset._build_nested_tree(
                    self.dimensions, self.measure, level_results
                )
                end = time.perf_counter()
                times.append((end - start) * 1000)

            current, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()

            mean_ms = mean(times)
            std_ms = stdev(times) if len(times) > 1 else 0

            print(f"  Time: {mean_ms:.2f}ms (±{std_ms:.2f}ms)")
            print(f"  Memory: {peak / 1024 / 1024:.2f}MB")
            print(f"  Throughput: {total_rows / mean_ms * 1000:.0f} rows/sec")

            results.append({
                "name": name,
                "total_rows": total_rows,
                "mean_ms": mean_ms,
                "memory_mb": peak / 1024 / 1024,
            })

        # Rust projection
        print("\n" + "-" * 60)
        print("PROJECTED RUST SPEEDUP")
        print("-" * 60)
        for r in results:
            rust_projected = r["mean_ms"] / 10  # Conservative 10x estimate
            print(f"  {r['name']}: {r['mean_ms']:.1f}ms → ~{rust_projected:.1f}ms (Rust)")

        return results


def main():
    """Run benchmark suite."""
    import argparse

    parser = argparse.ArgumentParser(
        description="Benchmark crunchy-facets tree building algorithm",
        epilog="""
For production database benchmarks, use the Django management command:
    uv run python manage.py crunchy_benchmark --detailed
        """,
    )
    parser.add_argument(
        "--db",
        action="store_true",
        help="Run database benchmarks (requires Django settings)",
    )
    parser.add_argument(
        "--facet-ref",
        default="components",
        help="FacetSet reference for --db mode (default: components)",
    )
    parser.add_argument(
        "--sql",
        action="store_true",
        help="Show SQL query analysis (requires --db)",
    )
    parser.add_argument(
        "--serialization",
        action="store_true",
        help="Run isolated serialization benchmark (compares json vs msgspec/orjson)",
    )
    args = parser.parse_args()

    if args.serialization:
        # Serialization benchmark only
        print("Running isolated serialization benchmark...")
        bench = CrunchyFacetsBenchmark(facet_ref=args.facet_ref)
        bench.setup()
        bench.bench_serialization_isolated()
    elif args.db:
        # Database benchmarks (requires Django)
        print("Running database benchmarks...")
        print("For detailed diagnostics, prefer: manage.py crunchy_benchmark --detailed")
        bench = CrunchyFacetsBenchmark(facet_ref=args.facet_ref)
        bench.run_all()
        if args.sql:
            bench.run_sql_analysis()
    else:
        # Default: synthetic data benchmarks (no database needed)
        micro = TreeBuildingMicrobenchmark()
        micro.bench_tree_sizes()


if __name__ == "__main__":
    main()
