# Phase 3 retrieval benchmark

43 sections from approved documents, small enough that the task is easy. Answerable queries: 16 development, 12 calibration. Queries and relevance labels were written by the same author as the corpus and have not been checked by a person. Locked queries were not used.

| Chunking / retriever | Dev R@5 | Dev MRR | Cal R@3 | Cal R@5 | Cal R@5 paraphrase | Cal MRR | Cal precision@5 | Words in top 5 |
|---|---|---|---|---|---|---|---|---|
| section / keyword | 0.78 | 0.60 | 0.75 | 0.75 | 0.50 | 0.69 | 0.15 | 202 |
| section / vector | 1.00 | 0.86 | 0.92 | 1.00 | 1.00 | 0.85 | 0.20 | 180 |
| section / hybrid | 0.88 | 0.82 | 0.75 | 0.83 | 0.67 | 0.78 | 0.17 | 191 |
| window-60 / keyword | 0.72 | 0.65 | 0.75 | 0.92 | 0.83 | 0.70 | 0.28 | 284 |
| window-60 / vector | 1.00 | 0.89 | 1.00 | 1.00 | 1.00 | 0.88 | 0.33 | 270 |
| window-60 / hybrid | 0.81 | 0.83 | 0.83 | 0.83 | 0.67 | 0.76 | 0.27 | 282 |
| window-120 / keyword | 0.81 | 0.62 | 0.83 | 0.83 | 0.67 | 0.72 | 0.28 | 563 |
| window-120 / vector | 1.00 | 0.84 | 0.92 | 0.92 | 0.83 | 0.75 | 0.27 | 524 |
| window-120 / hybrid | 0.94 | 0.80 | 0.83 | 0.83 | 0.67 | 0.78 | 0.25 | 543 |
| section / hybrid + LLM rerank | 0.94 | 0.94 | 0.92 | 0.92 | | 0.92 | 0.75 | 51 |

Reranking (`gpt-5.4-mini`) cost an estimated $0.0326 for all queries and adds p95 1315 ms per search. It returned nothing for 4/4 development and 3/3 calibration questions that have no answer.

The service uses section chunks and vector search, chosen on development queries. There, 12 of 12 calibration queries had a relevant passage in the top 5 (95% CI 0.76–1.00).

## Abstention

The service answers only if the best passage has similarity of at least 0.341 (development data suggests 0.341).

| Split | Answerable queries answered | Unanswerable queries refused |
|---|---|---|
| development | 14/16 | 2/4 |
| calibration | 10/12 | 3/3 |

Results from another tenant: 0.
