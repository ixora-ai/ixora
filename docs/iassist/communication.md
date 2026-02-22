# Communication & Network Agent — iAssist SQL Services

## Overview

- **Agent ID:** `ibmi-communication`
- **Name:** IBM i Communication & Network
- **Domain:** Communication / Networking
- **Learning Namespace:** `comm`
- **Toolsets:** `communication_services` + `service_discovery`
- **Service Category:** `COMMUNICATION` (from `QSYS2.SERVICES_INFO`)

## Architecture: Curated + Discovery

The communication agent follows the iAssist factory pattern:

1. **8 curated YAML tools** — highest-value, pre-optimized read-only operations
2. **Service discovery tool** — queries `QSYS2.SERVICES_INFO` for the COMMUNICATION category
3. **Dynamic SQL capability** — `execute_sql` / `validate_query` / `describe_sql_object` pipeline
4. **Instructions with precedence**: curated tools -> discovery -> custom SQL

## Service Catalog

21 services exist in the COMMUNICATION category. We curate 8 as read-only tools.

Query to discover all services in this category:

```sql
SELECT SERVICE_NAME, SERVICE_SCHEMA_NAME, SQL_OBJECT_TYPE, EXAMPLE
  FROM QSYS2.SERVICES_INFO
  WHERE SERVICE_CATEGORY = 'COMMUNICATION'
  ORDER BY SQL_OBJECT_TYPE, SERVICE_NAME
```

### Curated Tools (8)

| # | Tool Name | Source Service | SQL Type | Purpose |
|---|-----------|---------------|----------|---------|
| 1 | `get_netstat_info` | `QSYS2.NETSTAT_INFO` | VIEW | Active network connections with traffic stats |
| 2 | `get_netstat_interface_info` | `QSYS2.NETSTAT_INTERFACE_INFO` | VIEW | TCP/IP interface configuration and status |
| 3 | `get_netstat_job_info` | `QSYS2.NETSTAT_JOB_INFO` | VIEW | Network jobs associated with connections |
| 4 | `get_netstat_route_info` | `QSYS2.NETSTAT_ROUTE_INFO` | VIEW | TCP/IP routing table entries |
| 5 | `get_http_server_info` | `QSYS2.HTTP_SERVER_INFO` | VIEW | HTTP server instances and status |
| 6 | `get_tcpip_info` | `QSYS2.TCPIP_INFO` | VIEW | TCP/IP stack configuration and hostname |
| 7 | `get_network_attribute_info` | `QSYS2.NETWORK_ATTRIBUTE_INFO` | VIEW | System network attributes and DNS settings |
| 8 | `get_time_protocol_info` | `QSYS2.TIME_PROTOCOL_INFO` | VIEW | NTP/SNTP time server configuration |

### Not Curated (available via discovery + dynamic SQL)

- **QSYS2.DNS_LOOKUP** — Table function for hostname resolution. Useful but requires specific input; agent discovers and uses via dynamic SQL.
- **SYSTOOLS.PING** — Table function for connectivity verification. Requires specific target; agent discovers and uses via dynamic SQL.
- **QSYS2.DNS_LOOKUP_IP** — Scalar function for reverse DNS lookup. Requires specific IP input.
- **QSYS2.ACTIVE_DB_CONNECTIONS** — Table function for DRDA/DDM connections. Requires job name input.
- **SYSIBMADM.ENV_SYS_INFO** — OS-level environment info. Covered partially by TCPIP_INFO.
- **QSYS2.OBJECTCONNECT_INFO** — ObjectConnect over IP server info (VIEW). Niche use case.
- **QSYS2.RDB_ENTRY_INFO** — Remote database entries and authentication config (VIEW). Niche use case.
- **QSYS2.SERVER_SBS_CONFIGURATION** — Server subsystem routing by IP (VIEW). Admin configuration.
- **QSYS2.SERVER_SBS_ROUTING** — Server subsystem routing by user/group (VIEW). Admin configuration.
- **QSYS2.ADD_TIME_SERVER** — Write operation (adds NTP server). Agent generates CALL for user review.
- **QSYS2.REMOVE_TIME_SERVER** — Write operation (removes NTP server). Agent generates CALL for user review.
- **QSYS2.CHANGE_OBJECTCONNECT** — Write operation (start/stop ObjectConnect). Agent generates CALL for user review.
- **QSYS2.SET_SERVER_SBS_ROUTING** — Write operation (configure subsystem routing). Agent generates CALL for user review.

## Tool Precedence

1. **Curated tools** — pre-optimized, guardrailed, always prefer these
2. **Service discovery** — `list_sql_services('COMMUNICATION')` for additional services
3. **Dynamic SQL** — `validate_query` -> `execute_sql` as last resort
4. **Write operations** — generate SQL and present to user for confirmation

## Workflow

```
1. Network overview
   get_tcpip_info -> get_network_attribute_info

2. Connection analysis
   get_netstat_info -> get_netstat_job_info

3. Interface & routing
   get_netstat_interface_info -> get_netstat_route_info

4. Server monitoring
   get_http_server_info

5. Time sync
   get_time_protocol_info

6. Advanced operations
   list_sql_services('COMMUNICATION') -> validate_query -> execute_sql
```

## Files

| File | Purpose |
|------|---------|
| `tools/communication.yaml` | 8 curated tool definitions |
| `tools/service-discovery.yaml` | Shared discovery tool |
| `agents/communication_agent.py` | Agent + team member |
| `tests/test_communication_tools.py` | Communication-specific tests |
| `docs/iassist/communication.md` | This documentation |

## Usage Examples

```bash
# CLI one-shot
uv run python cli.py --agent communication --prompt "Show me the active network connections with the most traffic"

# Interactive REPL
uv run python cli.py --agent communication

# Discovery test
uv run python cli.py --agent communication --prompt "What other communication services are available beyond your built-in tools?"
```
