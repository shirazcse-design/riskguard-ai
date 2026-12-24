# ADR-0004: Local vector store for the MVP

**Status:** Accepted, 2026-12-23

**Decision.** Use a local NumPy cosine index with keyword search behind a `VectorStore` interface. Defer Azure AI Search.

**Why.** The corpus is small and synthetic, no paid provisioning is approved, and tests stay offline and repeatable.

**Trade-off.** No managed scaling or service-level access control. Tenant filtering is enforced in our code and tested.

**Measured.** Vector search beat keyword and hybrid search on development queries, so it is the default; keyword search is the fallback when embeddings are unavailable. See `docs/reports/phase3-retrieval.md`.

**Revisit when** the corpus outgrows memory or a cloud deployment is approved.
