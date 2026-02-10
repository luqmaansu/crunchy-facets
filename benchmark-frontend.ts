/**
 * Crunchy-Facets Frontend Benchmark
 *
 * Measures client-side performance for hierarchy transformations and D3 layouts.
 * Run in browser console on the nested-facets page or import in tests.
 *
 * Usage:
 *   1. Open /insights/nested-facets/ in browser
 *   2. Open DevTools Console
 *   3. Copy-paste this script and run benchmarkAll()
 */

import * as d3 from 'd3';

// ============================================================================
// TYPES
// ============================================================================

interface FacetItem {
  value: string;
  [measure: string]: string | number | FacetData | undefined;
  facets?: FacetData;
}

interface FacetDimension {
  label: string;
  data: FacetItem[];
}

interface FacetData {
  [dimension: string]: FacetDimension;
}

interface HierarchyNode {
  name: string;
  value?: number;
  children?: HierarchyNode[];
  dimension?: string;
  depth?: number;
}

interface BenchmarkResult {
  name: string;
  iterations: number;
  meanMs: number;
  stdDevMs: number;
  minMs: number;
  maxMs: number;
  dataSize?: number;
  extra?: Record<string, unknown>;
}

// ============================================================================
// BENCHMARK UTILITIES
// ============================================================================

function benchmark(
  name: string,
  fn: () => unknown,
  iterations: number = 100,
  warmup: number = 10
): BenchmarkResult {
  // Warmup
  for (let i = 0; i < warmup; i++) {
    fn();
  }

  // Actual runs
  const times: number[] = [];
  for (let i = 0; i < iterations; i++) {
    const start = performance.now();
    fn();
    const end = performance.now();
    times.push(end - start);
  }

  const mean = times.reduce((a, b) => a + b, 0) / times.length;
  const variance =
    times.reduce((sum, t) => sum + Math.pow(t - mean, 2), 0) / times.length;
  const stdDev = Math.sqrt(variance);

  return {
    name,
    iterations,
    meanMs: mean,
    stdDevMs: stdDev,
    minMs: Math.min(...times),
    maxMs: Math.max(...times),
  };
}

function formatResult(r: BenchmarkResult): string {
  return `${r.name}:
  Mean: ${r.meanMs.toFixed(3)}ms (±${r.stdDevMs.toFixed(3)}ms)
  Min/Max: ${r.minMs.toFixed(3)}ms / ${r.maxMs.toFixed(3)}ms
  ${r.dataSize ? `Data size: ${r.dataSize.toLocaleString()} nodes` : ''}`;
}

// ============================================================================
// HIERARCHY TRANSFORMATION (mirrors NestedFacetTreemap.tsx)
// ============================================================================

function transformToHierarchy(
  data: FacetData,
  measure: string,
  rootName: string = 'ROOT'
): HierarchyNode {
  const transform = (item: FacetItem, depth: number): HierarchyNode => {
    const node: HierarchyNode = {
      name: item.value,
      depth,
    };

    if (item.facets && Object.keys(item.facets).length > 0) {
      const [dimension, facetData] = Object.entries(item.facets)[0];
      node.children = facetData.data.map((child) => transform(child, depth + 1));
      node.dimension = dimension;
    } else {
      node.value = item[measure] as number;
    }

    return node;
  };

  const [rootDimension, rootData] = Object.entries(data)[0];

  return {
    name: rootName,
    dimension: rootDimension,
    depth: -1,
    children: rootData.data.map((item) => transform(item, 0)),
  };
}

// ============================================================================
// D3 LAYOUT FUNCTIONS
// ============================================================================

function computeTreemapLayout(
  hierarchy: HierarchyNode,
  width: number,
  height: number
): d3.HierarchyRectangularNode<HierarchyNode> {
  const root = d3
    .hierarchy(hierarchy)
    .sum((d) => d.value ?? 0)
    .sort((a, b) => (b.value ?? 0) - (a.value ?? 0));

  const treemap = d3
    .treemap<HierarchyNode>()
    .size([width, height])
    .paddingOuter(8)
    .paddingTop(28)
    .paddingInner(4)
    .round(true);

  return treemap(root);
}

function computeSunburstLayout(
  hierarchy: HierarchyNode,
  radius: number
): d3.HierarchyRectangularNode<HierarchyNode> {
  const root = d3
    .hierarchy(hierarchy)
    .sum((d) => d.value ?? 0)
    .sort((a, b) => (b.value ?? 0) - (a.value ?? 0));

  const partition = d3.partition<HierarchyNode>().size([2 * Math.PI, radius]);

  return partition(root);
}

function computeCirclePackLayout(
  hierarchy: HierarchyNode,
  size: number
): d3.HierarchyCircularNode<HierarchyNode> {
  const root = d3
    .hierarchy(hierarchy)
    .sum((d) => d.value ?? 0)
    .sort((a, b) => (b.value ?? 0) - (a.value ?? 0));

  const pack = d3.pack<HierarchyNode>().size([size, size]).padding(4);

  return pack(root);
}

// ============================================================================
// SYNTHETIC DATA GENERATOR
// ============================================================================

function generateSyntheticData(config: {
  dimensions: number;
  valuesPerDimension: number;
  measure: string;
}): FacetData {
  const { dimensions, valuesPerDimension, measure } = config;

  function generateLevel(depth: number, path: string): FacetItem[] {
    const items: FacetItem[] = [];
    for (let i = 0; i < valuesPerDimension; i++) {
      const value = `${path}Value_${depth}_${i}`;
      const item: FacetItem = {
        value,
        [measure]: Math.floor(Math.random() * 1000) + 1,
      };

      if (depth < dimensions - 1) {
        const childDim = `dimension_${depth + 1}`;
        item.facets = {
          [childDim]: {
            label: `Dimension ${depth + 1}`,
            data: generateLevel(depth + 1, `${value}/`),
          },
        };
      }

      items.push(item);
    }
    return items;
  }

  return {
    dimension_0: {
      label: 'Dimension 0',
      data: generateLevel(0, ''),
    },
  };
}

function countNodes(data: FacetData): number {
  let count = 0;

  function traverse(items: FacetItem[]) {
    for (const item of items) {
      count++;
      if (item.facets) {
        for (const dim of Object.values(item.facets)) {
          traverse(dim.data);
        }
      }
    }
  }

  for (const dim of Object.values(data)) {
    traverse(dim.data);
  }

  return count;
}

// ============================================================================
// BENCHMARK SUITE
// ============================================================================

interface BenchmarkConfig {
  dimensions: number;
  valuesPerDimension: number;
  width: number;
  height: number;
}

export function runBenchmarkSuite(
  config: BenchmarkConfig = {
    dimensions: 4,
    valuesPerDimension: 10,
    width: 900,
    height: 550,
  }
): BenchmarkResult[] {
  const measure = 'count';
  const results: BenchmarkResult[] = [];

  console.log('Generating synthetic data...');
  const data = generateSyntheticData({
    dimensions: config.dimensions,
    valuesPerDimension: config.valuesPerDimension,
    measure,
  });
  const nodeCount = countNodes(data);
  console.log(`Generated ${nodeCount.toLocaleString()} nodes`);

  // Benchmark hierarchy transformation
  console.log('\nBenchmarking hierarchy transformation...');
  let hierarchy: HierarchyNode;
  const transformResult = benchmark(
    'transformToHierarchy',
    () => {
      hierarchy = transformToHierarchy(data, measure);
    },
    100
  );
  transformResult.dataSize = nodeCount;
  results.push(transformResult);
  console.log(formatResult(transformResult));

  // Ensure hierarchy is defined
  hierarchy = transformToHierarchy(data, measure);

  // Benchmark treemap layout
  console.log('\nBenchmarking treemap layout...');
  const treemapResult = benchmark(
    'computeTreemapLayout',
    () => {
      computeTreemapLayout(hierarchy, config.width, config.height);
    },
    100
  );
  treemapResult.dataSize = nodeCount;
  results.push(treemapResult);
  console.log(formatResult(treemapResult));

  // Benchmark sunburst layout
  console.log('\nBenchmarking sunburst layout...');
  const sunburstResult = benchmark(
    'computeSunburstLayout',
    () => {
      computeSunburstLayout(hierarchy, 325);
    },
    100
  );
  sunburstResult.dataSize = nodeCount;
  results.push(sunburstResult);
  console.log(formatResult(sunburstResult));

  // Benchmark circle pack layout
  console.log('\nBenchmarking circle pack layout...');
  const circlePackResult = benchmark(
    'computeCirclePackLayout',
    () => {
      computeCirclePackLayout(hierarchy, 700);
    },
    100
  );
  circlePackResult.dataSize = nodeCount;
  results.push(circlePackResult);
  console.log(formatResult(circlePackResult));

  // Combined: transform + layout (real user experience)
  console.log('\nBenchmarking full pipeline (transform + treemap)...');
  const fullResult = benchmark(
    'fullPipeline',
    () => {
      const h = transformToHierarchy(data, measure);
      computeTreemapLayout(h, config.width, config.height);
    },
    50
  );
  fullResult.dataSize = nodeCount;
  results.push(fullResult);
  console.log(formatResult(fullResult));

  return results;
}

export function runScalabilityTest(): void {
  console.log('\n' + '='.repeat(60));
  console.log('SCALABILITY TEST');
  console.log('='.repeat(60));

  const configs = [
    { name: 'Small', dimensions: 3, valuesPerDimension: 5 }, // ~155 nodes
    { name: 'Medium', dimensions: 4, valuesPerDimension: 8 }, // ~4681 nodes
    { name: 'Large', dimensions: 4, valuesPerDimension: 12 }, // ~22621 nodes
    { name: 'XLarge', dimensions: 5, valuesPerDimension: 8 }, // ~37449 nodes
  ];

  const measure = 'count';

  for (const cfg of configs) {
    console.log(`\n--- ${cfg.name} ---`);
    const data = generateSyntheticData({
      dimensions: cfg.dimensions,
      valuesPerDimension: cfg.valuesPerDimension,
      measure,
    });
    const nodeCount = countNodes(data);
    console.log(`Nodes: ${nodeCount.toLocaleString()}`);

    // Transform benchmark
    const transformResult = benchmark(
      'transform',
      () => transformToHierarchy(data, measure),
      50
    );

    // Layout benchmark
    const hierarchy = transformToHierarchy(data, measure);
    const layoutResult = benchmark(
      'treemap',
      () => computeTreemapLayout(hierarchy, 900, 550),
      50
    );

    console.log(
      `  Transform: ${transformResult.meanMs.toFixed(2)}ms ` +
        `(${(nodeCount / transformResult.meanMs).toFixed(0)} nodes/ms)`
    );
    console.log(
      `  Treemap:   ${layoutResult.meanMs.toFixed(2)}ms ` +
        `(${(nodeCount / layoutResult.meanMs).toFixed(0)} nodes/ms)`
    );

    // Rust projection (conservative 10x speedup)
    if (transformResult.meanMs > 5 || layoutResult.meanMs > 5) {
      console.log(
        `  → Rust projection: ~${(transformResult.meanMs / 10).toFixed(2)}ms transform, ` +
          `~${(layoutResult.meanMs / 10).toFixed(2)}ms layout`
      );
    }
  }

  console.log('\n' + '='.repeat(60));
  console.log('WASM OPTIMIZATION RECOMMENDATIONS');
  console.log('='.repeat(60));
  console.log(`
If transform + layout exceeds 16ms (60fps frame budget):
  ✅ WASM optimization recommended

If operations are <5ms each:
  ❌ JavaScript is fast enough, WASM overhead not worth it

Key insight: D3 layouts are already highly optimized C-style JS.
WASM benefits mainly come from:
  1. Eliminating GC pauses during animation
  2. SIMD for parallel layout computation
  3. More predictable performance for large datasets
`);
}

// ============================================================================
// BROWSER CONSOLE ENTRY POINT
// ============================================================================

// Make functions available globally for console usage
declare global {
  interface Window {
    benchmarkFacets: typeof runBenchmarkSuite;
    benchmarkScalability: typeof runScalabilityTest;
  }
}

if (typeof window !== 'undefined') {
  window.benchmarkFacets = runBenchmarkSuite;
  window.benchmarkScalability = runScalabilityTest;

  console.log(`
╔════════════════════════════════════════════════════════════╗
║         CRUNCHY-FACETS FRONTEND BENCHMARK                  ║
╠════════════════════════════════════════════════════════════╣
║  Run benchmarks:                                           ║
║    benchmarkFacets()        - Standard benchmark suite     ║
║    benchmarkScalability()   - Test different data sizes    ║
║                                                            ║
║  Custom config:                                            ║
║    benchmarkFacets({                                       ║
║      dimensions: 4,                                        ║
║      valuesPerDimension: 10,                               ║
║      width: 900,                                           ║
║      height: 550                                           ║
║    })                                                      ║
╚════════════════════════════════════════════════════════════╝
`);
}

export {
  transformToHierarchy,
  computeTreemapLayout,
  computeSunburstLayout,
  computeCirclePackLayout,
  generateSyntheticData,
  countNodes,
  benchmark,
};
