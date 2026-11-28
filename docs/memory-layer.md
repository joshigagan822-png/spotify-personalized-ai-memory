# Governed memory extension

The existing frontend, Spotify catalog/playback, recommendation scoring and workspace document remain authoritative. No synthetic or seeded listener dataset is included. The extension projects only explicitly selected artists and up to 100 recent item-feedback entries into a subject-scoped temporal graph in the same SQLite database. It does not ingest raw search terms, inferred mood or completed playback. All projection writes are additive; the original schema version stays unchanged.

## Data model and provenance

- Existing workspace is the subject node. `memory_nodes` stores scoped artist/track/episode/playlist entities; `memory_edges` stores preference relationships, stable active memory IDs, source, observed time, confidence, policy class, and valid-from/valid-to timestamps.
- Existing facts are first observed when projected. Their original historical timestamps are unavailable and are not invented. Source-event values identify the workspace revision and whether it was observed through a live update, MCP update or snapshot.
- Explicit choices carry confidence 1.0 as evidence of the user's choice, not a statistical prediction.
- Corrections close old edges and erase their labels, fact keys and vectors. Clear or pause removes the projection; pause leaves the original preferences intact and blocks tools until resumed. Content-free edge history and audit are bounded by count, not time-based retention.
- `memory_vectors` links active memory IDs to versioned, 512-dimensional sparse normalized feature-hash embeddings. Cosine retrieval is lexical, not pretrained semantic embedding. No private memory is sent to an external model.
- Context composition returns up to ten facts with provenance and a UTF-8 JSON byte budget. It is not injected into an LLM or into the existing recommendation path.
- MCP calls reconcile with the current workspace before reading. Existing memory actions also update the projection. If the optional projection fails, normal routes continue; tool reads require successful reconciliation.

## MCP

Install the official Python SDK separately: `python -m pip install -r requirements-mcp.txt`.
Run `python mcp_server.py` as a local stdio MCP server from a trusted client. Set `SPOTIFY_MEMORY_URL` to the app origin (HTTPS except loopback) and `SPOTIFY_MEMORY_TOKEN` to your own current lm_session bearer token, obtained from an authorized login response. Treat it like a password, do not commit it or share it, and sign out to revoke it. Existing tokens expire after a day. No public unauthenticated MCP service or arbitrary database access is exposed. Remote live access requires deployment of the API bridge.

The bridge sends JSON to POST /v1/mcp-memory, with `tool` and `arguments`. Existing server authentication binds tools to the caller's workspace; a second subject cannot be selected. Existing workspace rate limiting applies. Successful calls have bounded metadata-only audit records.

| Tool | Arguments |
|---|---|
| search_memory | query, limit (1–10) |
| add_explicit_preference | artist (same three-artist limit) |
| correct_memory | memory_id, replacement (artist only) |
| delete_memory | memory_id (artist or item feedback) |
| explain_memory_use | memory_id |
| compose_context | query, limit, max_bytes (256–8000) |

Writes should only follow an explicit user instruction; the authenticated client is responsible for obtaining confirmation. No LLM calls or autonomous writes are added. The graph is a relational representation in SQLite, not Neo4j/Graphiti. The lexical vector baseline is not full semantic retrieval, and the original app ranking does not consume these results. Expiry/retention policy, hybrid ranking, LLM integration, separate graph service, and full AlmaBetter release gates remain outside this update.

## Safe rollout

Run existing regression tests plus the memory-layer tests before deploying. The free Render filesystem is ephemeral; preserve an authorized SQLite backup or configure persistent storage before replacing an instance if existing user records matter. A code merge is not proof of production deployment or data preservation. No real user data belongs in GitHub.
