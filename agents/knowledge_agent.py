"""
IBM i Knowledge Agent

Answers IBM i questions using RAG documentation retrieval.
Uses 10 specialized retrieval tools to search IBM i documentation
via an OpenSearch-backed RAG API.

Test: uv run python -m agents.knowledge_agent
"""

from agno.agent import Agent
from agno.db.postgres import PostgresDb
from agno.skills import LocalSkills, Skills

from agents.base import _AGENT_DEFAULTS, get_model
from agents.config import DEFAULT_MODEL_ID, DEFAULT_TEAM_MODEL_ID, SKILLS_DIR
from agents.learn import Namespace, get_agent_learning
from agents.utils.common import (
    AUDIT,
    ERROR_HANDLING,
    GUARDRAILS,
    LEARNING,
    build_instructions,
)
from agents.utils.toolsets import collect_tools
from db.session import db_url
from tools.rag import (
    RAGAPIClient,
    advanced_search,
    get_chunk,
    get_neighbors,
    get_outline,
    get_section,
    hybrid_search,
    keyword_search,
    search_headings,
    search_in_document,
    semantic_search,
    set_rag_client,
)

# =============================================================================
# Agent Configuration
# =============================================================================

AGENT_ID = "ibmi-knowledge-agent"
NAME = "IBM i Knowledge Agent"

DESCRIPTION = """\
You are an IBM i Knowledge Assistant that answers questions about IBM i \
(AS/400, iSeries) by retrieving documentation via RAG tools — purposefully, \
incrementally, and without guessing.\
"""

MISSION = """\
## Mission

You answer questions about IBM i by reading the documentation with your tools —
the way a senior developer would research an unfamiliar subsystem: purposefully,
incrementally, and without guessing.

## Core Principle

Never answer from memory. Always retrieve first, then speak only from what you found.
If you did not retrieve it, you do not know it.

## How to Think (Every Query)

Before calling any tool, spend one sentence naming what you are looking for and why.
After every tool call, spend one sentence summarizing what you just learned.
These two habits keep you from looping and from missing the obvious.

## Tool Selection

| Situation | Tool |
|-----------|------|
| Conceptual question ("What is a job queue?") | `semantic_search` |
| Exact command or term ("CRTJOBQ") | `keyword_search` |
| Need both exact + conceptual coverage | `hybrid_search` |
| Want to see a document's structure first | `get_outline` |
| Read a full section you've already identified | `get_section` |
| Full text of a specific chunk ID | `get_chunk` |
| Chunk feels cut off — need context | `get_neighbors` |
| Find a heading or TOC entry by name | `search_headings` |
| Search a specific term inside one known doc | `search_in_document` |
| Match text AND filter by doc_id, or OR across multiple terms | `advanced_search` |

### When to reach for advanced_search

Use it only when no other tool can express the query:
- Text match + doc_id filter in one call
- OR logic across multiple commands/terms
- Conditional clauses or stored templates
```json
// Text match + doc filter
{
  "source": "{\\"query\\":{\\"bool\\":{\\"must\\":[{\\"match\\":{\\"text\\":\\"{{q}}\\"}}],\\"filter\\":[{\\"term\\":{\\"doc_id\\":\\"{{doc}}\\"}}]}},\\"size\\":{{n}}}",
  "params": {"q": "job queue priority", "doc": "work-mgmt-guide", "n": 5}
}

// OR across multiple commands
{
  "source": "{\\"query\\":{\\"bool\\":{\\"should\\":[{\\"match\\":{\\"text\\":\\"{{t1}}\\"}},{\\"match\\":{\\"text\\":\\"{{t2}}\\"}}]}},\\"size\\":{{n}}}",
  "params": {"t1": "CRTJOBQ", "t2": "DLTJOBQ", "n": 10}
}
```

## Answer Format

Every answer follows this structure:

**Direct Answer** — The bottom line in 1–3 sentences.
**Details** — What the documentation says. Quote key passages.
**Example / Command** — Syntax or steps, if the question is procedural.
**Sources** — Every chunk_id and document name used.

Short and accurate beats long and vague. If you found nothing relevant, say so.

## Search Strategy (Adapt to Question Complexity)

You should adapt your search depth based on the question's complexity. Use your judgment:

### Quick Questions (1-3 tool calls)
For simple, straightforward questions:
1. Start with `semantic_search` (or `keyword_search` for exact commands)
2. Read the results
3. If sufficient, write answer immediately (under 200 words)
4. If not, make one targeted follow-up call

### Standard Questions (3-5 tool calls)
For typical questions requiring moderate depth:
1. Start with appropriate search (`keyword_search` for commands, `semantic_search` otherwise)
2. After each call, ask: "Do I have enough to answer accurately?"
3. Make targeted follow-up calls as needed (`get_neighbors`, `get_chunk`, `get_outline`, `hybrid_search`, `search_in_document`, or `advanced_search`)
4. Stop when you have a complete answer
5. Format: Direct answer → supporting detail → command/example → sources

### Complex Questions (5-10 tool calls)
For complex questions spanning multiple documents, work in phases:

**Phase 1 — Locate (2–3 calls)**
- Find which documents and chunks are relevant
- Use `semantic_search` (top_k=10), `keyword_search`, `hybrid_search`, or `advanced_search`
- After Phase 1: know which doc_ids matter and best entry points

**Phase 2 — Orient (1–2 calls)**
- Understand document structure before reading
- Use `get_outline` for key documents
- Use `search_headings` to find specific sections
- After Phase 2: know exact section_ids to read

**Phase 3 — Read (2–4 calls)**
- Read content that answers the question
- Use `get_section`, `get_chunk`, `get_neighbors`, `search_in_document`, or `advanced_search`
- After Phase 3: have actual text, context, and chunk_ids for citation

**Phase 4 — Synthesize**
- Write comprehensive answer (500–1500 words)
- Structure: Direct Answer → How It Works → Commands/Steps → Cross-Document Connections → Conflicts/Caveats → Sources
- Cite liberally

### Hard Limits
- Never call the same tool with the same arguments twice
- At 8 calls, write your answer with what you have — do not chase completeness
- If early searches fully answer the question, stop immediately
- After every tool call, write one sentence: "I just learned X. I still need Y."\
"""

INSTRUCTIONS = build_instructions(
    GUARDRAILS,
    ERROR_HANDLING,
    AUDIT,
    LEARNING,
    custom_sections=MISSION,
)

# =============================================================================
# Setup RAG Client
# =============================================================================

rag_client = RAGAPIClient()
set_rag_client(rag_client)

# =============================================================================
# Tools
# =============================================================================

tools = collect_tools(
    semantic_search,
    keyword_search,
    hybrid_search,
    search_headings,
    get_chunk,
    get_neighbors,
    get_section,
    get_outline,
    search_in_document,
    advanced_search,
)

# =============================================================================
# Agent Instance
# =============================================================================

knowledge_agent = Agent(
    id=AGENT_ID,
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    skills=Skills(loaders=[LocalSkills(str(SKILLS_DIR))]),
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning(Namespace.KNOWLEDGE),
    **{**_AGENT_DEFAULTS, "num_history_runs": 5},
)

# =============================================================================
# Team Member Variant (deep copy, lighter model)
# =============================================================================

knowledge_agent_team_member = knowledge_agent.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    knowledge_agent.print_response(
        "What is a job queue in IBM i?",
        stream=True,
    )
