---
name: network-security
description: >
  Procedures for assessing IBM i network security exposure. Load when:
  (1) auditing exit points and exit programs, (2) checking TCP/IP
  service exposure and HTTP server configurations, (3) reviewing
  network connections, DDM settings, and remote access controls.
---

# Network Security Assessment

Procedures for evaluating IBM i network exposure: registered exit
points, active network services, HTTP server configurations, open
connections, and remote access controls.

## Quick Dispatch

| Check | MCP Tool / SQL | Key Table |
|-------|----------------|-----------|
| Exit programs | `list_exit_programs` | QSYS2.EXIT_PROGRAM_INFO |
| HTTP servers | `get_http_server_info` | QSYS2.HTTP_SERVER_INFO |
| Active connections | `get_netstat_info` | QSYS2.NETSTAT_INFO |
| Network interfaces | `get_netstat_interface_info` | QSYS2.NETSTAT_INTERFACE_INFO |
| Routes | `get_netstat_route_info` | QSYS2.NETSTAT_ROUTE_INFO |
| TCP/IP config | `get_tcpip_info` | QSYS2.TCPIP_INFO |
| Network attributes | `get_network_attribute_info` | QSYS2.NETWORK_ATTRIBUTE_INFO |
| Exit point registry | Ad-hoc SQL | QSYS2.EXIT_POINT_INFO |

## Investigation Procedures

### 1. Exit Point & Exit Program Audit

Exit programs are IBM i's detective control mechanism — they intercept
network access (FTP, ODBC, DDM, REXEC, etc.) and can allow or deny
connections. Missing exit programs mean no monitoring or control.

**Step 1:** List registered exit programs:
```
Call MCP tool: list_exit_programs
```

**Step 2:** Check for unprotected exit points (no programs registered):
```sql
SELECT EXIT_POINT_NAME, EXIT_POINT_FORMAT_NAME,
       MAX_EXIT_PROGRAMS, REGISTERED_EXIT_PROGRAMS
FROM QSYS2.EXIT_POINT_INFO
WHERE REGISTERED_EXIT_PROGRAMS = 0
ORDER BY EXIT_POINT_NAME
FETCH FIRST 100 ROWS ONLY
```

**Critical exit points that SHOULD have programs:**
- `QIBM_QTMF_SVR_LOGON` — FTP server logon
- `QIBM_QTMF_SVR_CTRL` — FTP server request validation
- `QIBM_QDB_OPEN` — Database file open (ODBC/JDBC)
- `QIBM_QZDA_*` — ODBC/JDBC data access
- `QIBM_QRQ_SQL` — Remote SQL
- `QIBM_QZRC_RMT` — Remote command (REXEC)
- `QIBM_QTG_DEVINIT` — Telnet device init

**Severity:**
- CRITICAL if FTP/ODBC/DDM exit points have no programs and services are active
- HIGH if remote command (REXEC) exit points are unprotected
- MEDIUM if Telnet exit points lack programs

### 2. Active Network Services

Identify which TCP/IP servers are running and whether they should be.

**Step 1:** `get_http_server_info` — list HTTP server instances
**Step 2:** `get_tcpip_info` — TCP/IP configuration
**Step 3:** `get_netstat_info` — active connections

Check for:
- FTP server active when not needed (should be disabled or exit-program protected)
- Telnet server active on production (prefer SSH via PASE)
- SMTP relay open
- DDM/DRDA without password requirement
- HTTP servers with default configurations

**Severity:**
- HIGH if FTP active without exit programs
- HIGH if DDM accepting connections without passwords
- MEDIUM if Telnet active on production without exit programs

### 3. Network Attribute Review

**Step:** `get_network_attribute_info`

Key attributes to check:
- `DDMACC` — DDM request access: should be *REJECT or exit-program controlled
- `PCSACC` — Client Access data access: should be *REJECT or exit-program controlled
- `ALWANYNET` — AnyNet support: *NO unless explicitly needed

**Severity:**
- HIGH if DDMACC = *OBJAUT (allows DDM without exit program check)
- MEDIUM if PCSACC = *OBJAUT

### 4. Remote Connection Analysis

Review `get_netstat_info` results for:
- Unexpected remote IP addresses
- Connections from non-standard ports
- Long-running sessions from unknown sources
- Connections to sensitive ports (446/DDM, 449/AS400 signon, 8470-8476/navigator)

**Severity:**
- HIGH if unexpected external IPs have active connections to data ports
- MEDIUM if internal connections from unexpected subnets

## Gotchas

- Exit point coverage varies by IBM i release — newer releases have more
  exit points. Don't assume all exit points listed above exist on older systems.
- `QSYS2.EXIT_POINT_INFO` may not exist on all TR levels — fall back to
  `WRKREGINF` command output if needed.
- HTTP server count includes both active and stopped instances — filter by
  status to find running servers only.
- DDM connections may be legitimate (HA replication, application data sharing) —
  flag but don't auto-classify as threats.
