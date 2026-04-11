# Codebase Concerns

**Analysis Date:** 2026-04-11

## Tech Debt

**Multi-System Support Incomplete:**
- Issue: Two TODO comments indicate multi-system support (multiple IBM i connections) is partially implemented
- Files: `agents/tools/ibmi_cli.py:70`, `agents/tools/builder.py:89`
- Impact: System flag defaults to single hardcoded system. Cannot target specific IBM i systems via `--system` flag. Multi-system agents will fail to select correct target when multiple connections exist.
- Fix approach: Refactor tool execution to accept and resolve `SYSTEM_ID` from agent config. Propagate through `_run_cli()` and inject into MCP server requests. Update builder to multi-system source resolution.

**FilteredMCPTools Legacy Class:**
- Issue: `agents/utils/filtered_mcp_tools.py` (830 LOC) is a legacy implementation kept for backward compatibility but no longer used by default
- Files: `agents/utils/filtered_mcp_tools.py`
- Impact: Dead code path increases maintenance burden. Uses outdated annotation filtering approach. MetaClass hack to spoof AgentOS class name creates confusion.
- Fix approach: Remove after confirming no active code imports it. Move any critical filtering logic to `LazyMCPTools` if still needed. Verify all callers use new `agents/utils/lazy_mcp.py` instead.

**Lazy MCP Stub Registration Pattern:**
- Issue: `agents/utils/lazy_mcp.py` registers placeholder tool stubs at startup with empty schemas, then replaces them at request time. Stub entrypoints are defensive fallbacks that should never execute.
- Files: `agents/utils/lazy_mcp.py:95-134`
- Impact: Stubs are technically functional but represent a fragile pattern. If connection fails during agent run, stub throws RuntimeError instead of graceful degradation. LLM sees empty schemas during planning, potentially confusing tool selection.
- Fix approach: Add explicit startup check that real connection can succeed with test auth. Log warnings if stubs still in use after connect(). Consider requiring auth token before startup for cleaner lifecycle.

**Environment Variable Expansion in Tool Definition:**
- Issue: `agents/tools/builder.py:90-100` injects placeholder env vars (e.g., `${DB2i_HOST}`) into YAML tool definitions with a note that they're expanded by ibmi-mcp-server at tool-execution time, not by Python
- Files: `agents/tools/builder.py`
- Impact: Credential rotation or re-initialization of default sources requires manual YAML file updates. No centralized secret management. If MCP server restarts without env vars, tools fail silently.
- Fix approach: Replace hardcoded placeholders with lookup to `ConnectionsService`. Store source credentials per-connection in database instead. Expand at tool registration, not execution.

## Known Bugs

**In-Memory Rate Limiter State Loss:**
- Symptoms: Rate limit tracking resets when application restarts. Sophisticated attackers can burst requests across container restart boundaries with no penalty.
- Files: `auth/rate_limit.py`
- Trigger: Any container restart clears `RateLimiter._requests` dict. No persistent storage.
- Workaround: Configure reverse proxy rate limiting (nginx/load balancer) as additional layer. Monitor unusual traffic patterns.
- Fix approach: Implement optional Redis backing for `RateLimiter` state. Add drain-on-shutdown to persist counters to database if long-lived containers not expected.

**Bare `except Exception` in RAG API:**
- Symptoms: Generic exception handlers (17+ instances in `services/rag-api/app/main.py` and `retrieval.py`) swallow specific errors, making debugging difficult. Stack traces logged but error categorization lost.
- Files: `services/rag-api/app/main.py:75`, `services/rag-api/app/retrieval.py:83`, and 25+ others
- Trigger: Any exception during embedding generation, OpenSearch queries, or document retrieval
- Workaround: Check application logs for full stack traces. Monitor OpenSearch connectivity separately.
- Fix approach: Create specific exception hierarchy (EmbeddingError, SearchError, RetrievalError) with semantics. Catch specific exceptions and re-raise with context. Log exception type and codes separately for monitoring.

**Silent Decryption Failures in Connection Service:**
- Symptoms: When `decrypt_credential()` fails, function returns `"***"` silently without logging. Admin can't distinguish between missing credential and decryption key mismatch.
- Files: `auth/connections.py:64-67` in `_row_to_dict()`
- Trigger: AUTH_ENCRYPTION_KEY changes or corrupted encrypted values in database
- Workaround: Check database directly for encrypted_user column. Verify AUTH_ENCRYPTION_KEY matches setup.
- Fix approach: Log warning with connection ID and reason when decryption fails. Raise exception in credential-retrieval path (`get_connection_credentials()`) so clients get 5xx instead of 2xx with `***` values. Add metrics for decryption failures.

**Touch-Last-Connected Throttle Not Memory-Bounded:**
- Symptoms: Unbounded dict in `auth/middleware.py:95` (`_last_touch`) can grow without limit if many unique connections are touched
- Files: `auth/middleware.py:95`, comment on line 66 acknowledges max of 1000 entries
- Trigger: Many different connections accessing within 5-minute window. After restart, dict resets but can accumulate again.
- Workaround: Monitor Python memory usage. Restart containers periodically.
- Fix approach: Implement LRU eviction using `functools.lru_cache` or `cachetools.LRUCache`. Prune old entries when dict reaches 1000. Add metrics for throttle hits/misses.

## Security Considerations

**No SSL/TLS for OpenSearch:**
- Risk: `services/rag-api/app/retrieval.py:67` explicitly sets `use_ssl=False, verify_certs=False` with comment "Security disabled for PoC". Document embeddings and queries sent over unencrypted HTTP in production.
- Files: `services/rag-api/app/retrieval.py:64-74`
- Current mitigation: Assumes OpenSearch runs on private network. No authentication configured for OpenSearch client.
- Recommendations: Implement SSL certificates for OpenSearch. Add `verify_certs=True` and CA bundle path. Use HTTPS in production. Configure OpenSearch basic auth credentials in client.

**Credentials in Tool YAML Comments:**
- Risk: `agents/tools/builder.py:90-100` stores database credentials as env var references in YAML files under `~/.ixora/user_tools/`. If user's home directory is world-readable or YAML files are backed up, credentials become visible.
- Files: `agents/tools/builder.py`, `agents/config.py` (USER_TOOLS_DIR path)
- Current mitigation: Credentials stored as environment variables, not plain text in YAML. Encryption at rest relies on OS file permissions.
- Recommendations: Encrypt YAML tool definition files. Store credentials in encrypted database only. Use restricted file permissions (0600) on user_tools directory. Audit who can read ~/.ixora/.

**Auth Token Leakage via Logging:**
- Risk: `agents/utils/lazy_mcp.py` and MCP connection logging may inadvertently log Authorization headers or bearer tokens in debug mode
- Files: `agents/utils/lazy_mcp.py:61-64`, MCP transport layer (external dependency)
- Current mitigation: No explicit logging of headers observed. But future debug logging could expose tokens.
- Recommendations: Implement token redaction in log formatters. Audit all logging statements that touch `mcp_auth_token` contextvar. Add pre-commit hook to prevent logging of "Authorization", "token", "password" fields. Use `logging.Filter` to strip sensitive headers.

**MCP Token Rotation Not Enforced:**
- Risk: `auth/mcp_tokens.py` acquires tokens for system connections. No explicit token lifetime or rotation strategy. Token could be captured and reused indefinitely.
- Files: `auth/mcp_tokens.py`, `agents/utils/multi_system.py:45-51`
- Current mitigation: Tokens are generated fresh per request in some paths but cached in others. No explicit expiration.
- Recommendations: Implement token TTL (e.g., 15 min). Force re-authentication after TTL. Add token version/nonce to prevent replay. Implement token rotation on ConnectionsService updates.

**API Key Storage Not Scoped:**
- Risk: `auth/service.py` stores API keys in database. No column-level encryption if database is compromised. API key scope (what can be accessed) not enforced.
- Files: `auth/service.py`, `auth/middleware.py:102-106`
- Current mitigation: API keys hashed when stored. Only used for authentication, not authorization. Rate limiting applied.
- Recommendations: Add `api_key.scope` column (JSON array) to limit resources per key. Implement scope checking in middleware. Rotate keys regularly. Add audit trail for API key usage.

## Performance Bottlenecks

**RAG Embedding Generation Sequential:**
- Problem: `services/rag-api/app/main.py` generates embeddings one document at a time in loops instead of batching
- Files: `services/rag-api/app/main.py:400-500` (estimated from line count and function names)
- Cause: Each document embedding calls model inference separately. No vectorization.
- Improvement path: Implement batch embedding with configurable batch size (e.g., 32 documents). Use model's native batching support if available. Consider async batching for I/O-bound operations.

**OpenSearch Connection Not Pooled:**
- Problem: `services/rag-api/app/retrieval.py:54-74` creates single client instance but no connection pooling configured
- Files: `services/rag-api/app/retrieval.py`
- Cause: OpenSearch library defaults are conservative. High concurrency will exhaust sockets.
- Improvement path: Configure `pool_connections` and `pool_maxsize` parameters in OpenSearch constructor. Implement connection pool warmup. Monitor socket utilization.

**Rate Limiter Lock Contention:**
- Problem: `auth/rate_limit.py:53` uses single global Lock for all rate limit checks. Under high concurrency, lock becomes bottleneck.
- Files: `auth/rate_limit.py:28-72`
- Cause: Sliding window implementation prunes old entries on every check, holding lock for full dict iteration
- Improvement path: Use per-key sharding to reduce lock contention. Move cleanup to background task instead of inline. Consider lock-free structure or Redis for distributed deployments.

**In-Memory Connection State Cache:**
- Problem: `auth/middleware.py:95` maintains unbounded in-memory dict of connection last-touched times. At scale (1000+ connections), dict lookup becomes O(1) but dict itself becomes memory pressure.
- Files: `auth/middleware.py:94-95`
- Cause: Designed for single-machine deployments. No cache eviction.
- Improvement path: Add explicit LRU cache. Move to database with indexed query. For distributed deployments, use Redis with TTL.

## Fragile Areas

**LazyMCPTools Initialization State Machine:**
- Files: `agents/utils/lazy_mcp.py:39-67`
- Why fragile: Multiple boolean flags (`_real_connected`, `_initialized`, `force` parameter) control a complex state transition. Stub replacement logic executes in multiple contexts (startup, first run, explicit retry). If headers become unavailable mid-run, fallback behavior is defensive but not well-tested.
- Safe modification: Write comprehensive state machine tests covering: startup without auth → startup with auth → auth becomes unavailable → auth restored. Mock header_provider to trigger edge cases. Add explicit state logging to debug state transitions.
- Test coverage: No tests found for state transitions. Stubs are functional but untested path.

**Auth Middleware Request Context Flow:**
- Files: `auth/middleware.py:134-220`
- Why fragile: Multi-stage context setup (API key → connection → MCP token) with multiple fallback paths. If any stage fails, subsequent stages may operate with stale or missing context. `request.state` mutations are not atomic across async boundaries.
- Safe modification: Add invariant assertions (e.g., "if connection_id set, token must be set"). Use explicit context scope helpers instead of setting request.state directly. Add integration tests for all auth mode combinations.
- Test coverage: Unit tests exist (`tests/test_auth.py`) but no integration tests for middleware + connection + token flow together.

**Credential Decryption in Hot Path:**
- Files: `auth/connections.py:59-68`, `auth/middleware.py:184-190`
- Why fragile: Credentials decrypted on every request in `get_connection_credentials()`. No caching. If decryption key rotated, all future requests fail immediately. Recovery requires stopping applications and re-encrypting all credentials.
- Safe modification: Add credential decryption caching with short TTL. Implement graceful key rotation window where old and new keys both work. Test key rotation scenario end-to-end.
- Test coverage: No test for key rotation scenario. Decryption failures silently return `***` which could mask issues.

**MCP Tool Stub Replacement Race:**
- Files: `agents/utils/lazy_mcp.py:108-134`
- Why fragile: Stub entrypoint can be called concurrently with stub replacement. If tool is called while real connection is being established, race condition could cause stub to run on partially-initialized functions dict.
- Safe modification: Use asyncio.Lock to serialize stub replacement and execution. Add explicit "not ready" state that blocks stubs until real connection complete. Test concurrent tool calls during initialization.
- Test coverage: No concurrency tests for LazyMCPTools.

## Scaling Limits

**Unbounded In-Memory State:**
- Current capacity: Rate limiter dict unbounded; max 1000 connection touch entries (soft limit)
- Limit: At 100K+ active connections, rate limiter will consume significant memory (assuming ~100 bytes per key). At 10K req/sec, lock contention will exceed CPU budget.
- Scaling path: Move rate limiting to Redis. Implement sharded in-memory cache with LRU eviction. For multi-machine deployments, use centralized session store.

**Single OpenSearch Index:**
- Current capacity: Configured for single index with no sharding strategy mentioned
- Limit: As document corpus grows beyond 100GB, single index will slow. No data retention policy visible.
- Scaling path: Implement index sharding by document type or time. Add index lifecycle management (ILM) policy to archive old indexes. Consider multi-index search for historical queries.

**RAG API Embedding Batch Size:**
- Current capacity: No explicit batching. Single-threaded embedding inference.
- Limit: At >100 req/sec for new documents, embedding service becomes bottleneck. GPU memory not utilized efficiently.
- Scaling path: Implement configurable batch size (default 32). Add async queue for embedding tasks. Implement model serving layer (vLLM, Ray Serve) for better resource utilization.

**Database Queries with String Interpolation:**
- Current capacity: SQLAlchemy text() queries in `auth/connections.py` use parametrized queries (safe) but a few concatenate table names (see line 165 comment `noqa: S608`)
- Limit: Not a scaling limit but correctness risk. Cannot easily add derived tables or CTEs without manual string construction.
- Scaling path: Refactor to use SQLAlchemy ORM for core queries. Use text() only for complex raw SQL. This also improves portability and type safety.

## Dependencies at Risk

**agno Framework::**
- Risk: `agents/base.py`, `agents/tools/`, and most agent implementations depend on agno. Framework is imported from local fork or pip. Version not pinned in codebase.
- Impact: Breaking API changes in agno (tool definitions, agent lifecycle, MCP integration) would require widespread refactoring. No vendoring or lock file visible.
- Migration plan: If agno becomes unmaintained or incompatible, extract tool/MCP abstractions into internal wrappers. Decouple agent implementation from agno Team/Agent classes.

**opensearchpy Client:**
- Risk: OpenSearch client is direct dependency. Uses deprecated SSL settings. No explicit version pinning visible.
- Impact: Major version updates could change connection parameters or search syntax. Security fixes may require upgrades incompatible with current hardened setup.
- Migration plan: Abstract OpenSearch client behind internal `OpenSearchClient` class (already done in retrieval.py). Isolate version-specific code. Add integration tests to catch API breakage early.

**cryptography (Fernet):**
- Risk: Encryption key generation and decryption rely on `cryptography.fernet.Fernet`. Algorithm fixed to AES-128-CBC + HMAC (no algorithm agility).
- Impact: If Fernet is compromised, all stored credentials become insecure. Key rotation requires re-encrypting entire database.
- Migration plan: Implement credential migration framework supporting multiple encryption schemes. Abstract encryption behind service interface. Plan for AES-256-GCM migration if regulations change.

## Missing Critical Features

**Credential Rotation:**
- Problem: No built-in mechanism to rotate IBM i system passwords without manual intervention. Updating a connection password requires deleting and recreating.
- Blocks: Can't implement automated password rotation policies. Security audits will flag lack of rotation support.
- Implementation: Add update_connection_credentials() method to ConnectionsService. Implement versioned credential storage. Add audit trail for all credential changes.

**Multi-Encryption Key Management:**
- Problem: Single `AUTH_ENCRYPTION_KEY` env var. No key versioning, rotation, or rollback.
- Blocks: Can't rotate encryption keys without coordinated container restart and database re-encryption.
- Implementation: Implement envelope encryption with key encryption keys (KEK). Store encrypted data with key ID. Support multiple active keys during rotation period.

**Audit Logging for Security Events:**
- Problem: No centralized audit trail for authentication failures, authorization denials, API key usage, credential access, or configuration changes.
- Blocks: Compliance requirements (SOC 2, PCI-DSS) require audit logging. Post-incident forensics will be difficult.
- Implementation: Create `audit_log` table. Log all auth events (success/failure), API key rotations, connection credential access. Add retention policy. Export to external logging service (Datadog, Splunk).

**Connection Health Monitoring:**
- Problem: No periodic health checks for registered IBM i connections. Stale/invalid connections won't be detected until tool execution fails.
- Blocks: Can't provide real-time connection status to users. Broken connections cause user-facing errors instead of being caught proactively.
- Implementation: Implement background task to periodically test all connections. Store health status and last-test timestamp. Expose via new `/connections/{id}/health` endpoint.

**Rate Limit Exemptions:**
- Problem: Global rate limit applies to all API keys equally. No way to exempt internal services or raise limits for specific use cases.
- Blocks: Can't support bursty workloads (data imports, migrations). High-volume legitimate users hit rate limits.
- Implementation: Add `rate_limit_quota` column to API keys. Support per-endpoint rate limits. Implement quota usage tracking and warnings.

## Test Coverage Gaps

**LazyMCPTools Stub Lifecycle:**
- What's not tested: Stub registration, upgrade during agent run, concurrent tool calls during initialization, header provider failures, token revocation mid-run
- Files: `agents/utils/lazy_mcp.py`
- Risk: Stubs are defensive fallback that should never execute but have no tests. Stub-to-real transition untested. If state machine breaks, users won't know until production.
- Priority: High - core to multi-user auth system

**Auth Middleware State Flow:**
- What's not tested: API key validation → connection resolution → token acquisition flow end-to-end. Fallback paths when connection missing. Context variable propagation across async boundaries. Header injection.
- Files: `auth/middleware.py`
- Risk: Multi-stage initialization has complex fallback logic. Missing test for "connection found but credentials fail to decrypt" scenario.
- Priority: High - blocks every request

**Rate Limiter Under Concurrency:**
- What's not tested: Concurrent check() calls from multiple threads. Lock contention behavior. Cleanup() correctness when dict is actively being modified.
- Files: `auth/rate_limit.py`
- Risk: Lock-based implementation untested under realistic concurrency. Production deployments with 10+ threads will behave differently than test suite.
- Priority: Medium - affects scalability

**OpenSearch Retries and Circuit Breaking:**
- What's not tested: Behavior when OpenSearch is unavailable. Retry policies (exponential backoff timing). Connection timeout handling. Partial index unavailability.
- Files: `services/rag-api/app/retrieval.py:140-144`
- Risk: Retries configured but no tests verify actual behavior. Server might get stuck in retry loop if OpenSearch partition occurs.
- Priority: Medium - production resilience

**Credential Decryption Failure Paths:**
- What's not tested: Behavior when AUTH_ENCRYPTION_KEY changes or is invalid. Decryption failure recovery. Silent `***` masking in responses. Key rotation scenarios.
- Files: `auth/connections.py`, `auth/encryption.py`
- Risk: No tests for key mismatch or corruption. Current code returns `***` silently which could mask real issues. Key rotation would break all connections.
- Priority: High - affects data integrity and security

---

*Concerns audit: 2026-04-11*
