---
name: sql-service-discovery
description: >
  Procedure for finding the right IBM i SQL Service for a user's question.
  Load when the user asks "what SQL Service does X?", "how do I query Y on
  IBM i?", "is there a QSYS2 view for Z?", or needs to discover available
  SQL Services by category or name.
---

# SQL Service Discovery Procedure

How to find and learn about IBM i SQL Services (QSYS2 views, table functions,
procedures, and SYSTOOLS utilities) when the user needs a service beyond the
agent's curated tool set.

## Quick Dispatch

| Question | Tool | Toolset |
|----------|------|---------|
| "What SQL Service does X?" | `search_services_by_name` | sysadmin_search |
| "What categories of services exist?" | `list_service_categories` | sysadmin_discovery |
| "What services are in the SECURITY category?" | `list_services_by_category` | sysadmin_browse |
| "What services does QSYS2 provide?" | `list_services_by_schema` | sysadmin_browse |
| "Show me how to use SERVICE_X" | `get_service_example` | sysadmin_search |
| "Find services related to keyword X" | `search_examples_for_keyword` | sysadmin_search |
| "Where is SERVICE_X?" (schema, type) | `where_is_service` | sysadmin_search |
| "How many services are in each schema?" | `count_services_by_schema` | sysadmin_discovery |

## Procedure

### Step 1: Understand what the user needs

Determine whether the user:
- **Knows the service name** but needs usage details --> go to Step 3
- **Knows the category** (security, performance, spool, etc.) --> go to Step 2b
- **Has a vague question** ("how do I check X on IBM i?") --> go to Step 2a

### Step 2a: Search by name or keyword

If the user describes a capability:
1. Extract keywords from their question (e.g., "check disk space" --> "DISK",
   "STORAGE", "ASP")
2. Call `search_services_by_name` with the most specific keyword
3. If no results, try broader keywords or synonyms
4. If still no results, call `search_examples_for_keyword` to search within
   the example SQL snippets -- sometimes the example text mentions concepts
   the service name doesn't

### Step 2b: Browse by category

If the user wants to explore a domain:
1. Call `list_service_categories` to show all available categories with counts
2. Once the user picks a category (or you infer it), call
   `list_services_by_category` with that category name
3. Review the results and highlight services most relevant to the user's need

### Step 3: Get usage details

Once you've identified the right service:
1. Call `get_service_example` with the schema name and service name to get
   the example SQL
2. Present the example to the user with explanation of what it does
3. If the example is insufficient, call `where_is_service` to get the full
   metadata (schema, SQL object type, earliest release, etc.)

### Step 4: Research if needed

If the service is unfamiliar or the example doesn't fully answer the question:
1. Call `web_search_exa` with the service name + "IBM i" to find IBM Knowledge
   Center documentation, blog posts, or community examples
2. Present the findings with source URLs
3. If the user wants to run the service, help them build the SQL following the
   SQL Execution Protocol

## Common Discovery Patterns

### "I need to check X but don't know which view"

1. `search_services_by_name` with keywords from X
2. If multiple matches, help the user pick the right one based on SQL object
   type (VIEW for simple queries, TABLE FUNCTION for parameterized queries)
3. `get_service_example` for the chosen service

### "What can SQL Services tell me about Y?"

1. `list_service_categories` to see if Y maps to a category
2. `list_services_by_category` for that category
3. Summarize the available services and their purposes

### "I found SERVICE_X mentioned online, how do I use it?"

1. `where_is_service` to locate it (schema, type, release requirement)
2. `get_service_example` for the usage example
3. Check the `earliest_possible_release` -- the service may not be available
   on older IBM i releases

## Critical Gotchas

- Service names in `QSYS2.SERVICES_INFO` are uppercase. The search tools
  handle case-insensitive matching, but `get_service_example` requires the
  correct schema and service name.
- `earliest_possible_release` and `latest_db2_group_level` indicate version
  requirements. A service may exist in the catalog but not function if the
  system is on an older release or missing PTFs.
- The EXAMPLE column can be NULL for some services. If `get_service_example`
  returns no example, use `web_search_exa` to find usage documentation.
- Services span multiple schemas: QSYS2 (most common), SYSTOOLS (utilities),
  and occasionally others. Always note the schema when presenting a service
  to the user.
