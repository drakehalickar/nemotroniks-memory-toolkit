# Reproducibility and limitations

## Test suite
On Python 3.12.10 (Windows), 171/171 named unittest cases passed. This includes parameterized tests that use different sizes, topology, signal decay, corruption masks, input references and versions, plus direct CLI/JSON-lines integration, provenance, quarantine, write protection, and context budgets. These are synthetic correctness checks, not 171 natural-language evaluations. Run `python -m unittest discover -s tests -v`.

## Synthetic scale pilot
Run `python -m benchmarks.scale`. No private or external data is read; all entries are generated into temporary databases that are removed afterward. 50 seeded exact queries at each size, six broader queries (with no exact identifier), one unknown ID check per size. Timing uses the local CPU/SQLite, includes retrieval logic and indexed reads; synthetic queries, not GPU inference.

| Records | Index build | DB size | Exact IDs correct | Median exact | p95 exact | Median broad |
|---:|---:|---:|---:|---:|---:|---:|
| 100 | 0.40 s | 1.75 MiB | 50/50 | 1.16 ms | 1.29 ms | 2.86 ms |
| 1,000 | 6.15 s | 8.08 MiB | 50/50 | 1.58 ms | 1.66 ms | 16.80 ms |
| 10,000 | 86.28 s | 72.65 MiB | 50/50 | 6.17 ms | 6.58 ms | 178.76 ms |

All three unknown ID checks abstained. The 10,000-record broad p95 was 325.07 ms; six broad samples are insufficient for a stable percentile estimate. The broad queries are latency probes, not an accuracy benchmark. Individual inserts use transactions and checks; batch ingest, better ranking/indexing and large-corpus comparisons need work. This scale pilot does not validate 100k–1M+ production corpora or large graphs. The results were recorded while developing the bridge; CPU load and concurrent development work can affect timings.

Graph pilot: 1,000 nodes, 3,000 synthetic directed edges, 30 bounded searches, median 0.359 ms, max visits 40, no budget exhaustion. A sparse graph with few reachable vertices is not a stress test of dense, high-degree or dynamic graphs. See `benchmarks/scale-results.json`.

## Local agent-call smoke
Synthetic demo, one atomic question. Tested with local GPT-OSS 20B and Qwen3.5 4B via Ollama. Both initially selected ask_fact, but modified the question; the narrow parser safely refused. Preserving the original operator question in the host adapter yielded the exact stored value `31 kg` and source `F1` from both models. Results saved in `benchmarks/ollama-*-bound.json`; initial negative outputs are retained. These are connectivity/contract checks, not general model accuracy tests. The direct Python/CLI lookup can perform this example without calling a model. No weights changed.

## Next experiments
- Larger and more varied synthetic and authorized real corpora, privacy-preserving corpus evaluation and independent holdout queries; no private corpora in this repository.
- Compare against nearest prototype, FTS/BM25, modern vector retrieval, GraphRAG/Graphiti, and raw long-context prompting at matched input budget.
- Offline incremental ingest, index memory, latency distribution, true precision/recall, ambiguous queries, conflicts, deletion/revocation and crash recovery.
- Multiple independently adapting networks exchanging representations; modality encoders and compatibility across versions; don't confuse explicit associations/cue graph with learned abstraction.
- Improve multilingual query parsing without trading wrong concrete answers for convenience. Treat untrusted text, provenance and authority separately.
- All repository examples and benchmark inputs are fictional. No user documents, Omni source, model weights, keys, credentials or live databases are included.

## Existing research / prior art
- Hopfield, 1982, associative dynamics: https://doi.org/10.1073/pnas.79.8.2554
- Kanerva sparse distributed memory, NASA prototype description: https://ntrs.nasa.gov/archive/nasa/casi.ntrs.nasa.gov/19890004606.pdf
- Memorizing Transformers: https://arxiv.org/abs/2203.08913
- MemGPT: https://arxiv.org/abs/2310.08560
- Microsoft GraphRAG: https://microsoft.github.io/graphrag/
- Graphiti/Zep temporal knowledge graph: https://help.getzep.com/v2/understanding-the-graph
- W3C SHACL: https://www.w3.org/TR/shacl/

This toolkit is an independent engineering prototype using established ideas. We have not demonstrated novelty, superiority or generalization at production scales. Feedback and independent verification are welcome.

Version 0.1.1 adds explicit UTF-8 JSON-lines input/output and a Windows legacy-code-page regression test. The initial private tag 0.1.0 could safely abstain on Cyrillic pipe input instead of resolving it; fixed before public release.
