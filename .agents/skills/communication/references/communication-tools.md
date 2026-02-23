# Communication & Network Tools

Curated tool definitions extracted from `tools/communication.yaml`. Each tool queries a QSYS2 SQL service for network and communication information.

---

## get_netstat_info

**Description:** List active network connections with bytes sent/received, local and remote addresses, ports, and connection state. Use this to monitor network traffic and identify the busiest connections.

**Domain:** communication
**Category:** network-connections

### Parameters

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `limit` | integer | 100 | Maximum number of connections to return |

### SQL Statement

```sql
SELECT LOCAL_ADDRESS, LOCAL_PORT, REMOTE_ADDRESS, REMOTE_PORT,
       CONNECTION_STATE, BYTES_SENT_REMOTELY, BYTES_RECEIVED_LOCALLY,
       TCP_STATE, CONNECTION_TYPE, BOUND_USER
  FROM QSYS2.NETSTAT_INFO
  ORDER BY BYTES_SENT_REMOTELY + BYTES_RECEIVED_LOCALLY DESC
  FETCH FIRST :limit ROWS ONLY
```

---

## get_netstat_interface_info

**Description:** List TCP/IP network interfaces with IP addresses, subnet masks, line descriptions, and interface status. Use this to review how the system's network interfaces are configured.

**Domain:** communication
**Category:** network-interfaces

### Parameters

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `limit` | integer | 100 | Maximum number of interfaces to return |

### SQL Statement

```sql
SELECT INTERNET_ADDRESS, NETWORK_ADDRESS, SUBNET_MASK,
       INTERFACE_LINE_TYPE, LINE_DESCRIPTION, INTERFACE_STATUS,
       INTERFACE_TYPE, CONFIGURED_MTU
  FROM QSYS2.NETSTAT_INTERFACE_INFO
  ORDER BY INTERFACE_STATUS, INTERNET_ADDRESS
  FETCH FIRST :limit ROWS ONLY
```

---

## get_netstat_job_info

**Description:** List network jobs associated with TCP/IP connections, including job name, remote address, local port, and server type. Use this to identify which jobs are handling network traffic from specific IP addresses.

**Domain:** communication
**Category:** network-jobs

### Parameters

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `limit` | integer | 100 | Maximum number of network job entries to return |

### SQL Statement

```sql
SELECT JOB_NAME, REMOTE_ADDRESS, REMOTE_PORT, LOCAL_PORT,
       LOCAL_PORT_NAME, CONNECTION_TYPE, BYTES_SENT,
       BYTES_RECEIVED, CONNECTION_STATE
  FROM QSYS2.NETSTAT_JOB_INFO
  ORDER BY BYTES_SENT + BYTES_RECEIVED DESC
  FETCH FIRST :limit ROWS ONLY
```

---

## get_netstat_route_info

**Description:** List TCP/IP routing table entries with route destination, subnet mask, next hop, route type, and route precedence. Use this to review network routing configuration.

**Domain:** communication
**Category:** network-routes

### Parameters

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `limit` | integer | 100 | Maximum number of routes to return |

### SQL Statement

```sql
SELECT ROUTE_DESTINATION, SUBNET_MASK, NEXT_HOP,
       ROUTE_TYPE, ROUTE_PRECEDENCE, ROUTE_STATUS,
       MTU, INTERFACE_LINE_TYPE
  FROM QSYS2.NETSTAT_ROUTE_INFO
  ORDER BY ROUTE_PRECEDENCE
  FETCH FIRST :limit ROWS ONLY
```

---

## get_http_server_info

**Description:** List HTTP server instances with server name, status, listening port, document root, and server type. Use this to monitor web server configurations and their current state.

**Domain:** communication
**Category:** http-servers

### Parameters

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `limit` | integer | 100 | Maximum number of HTTP servers to return |

### SQL Statement

```sql
SELECT SERVER_NAME, SERVER_TYPE, SERVER_STATUS,
       LISTENING_PORT, SERVER_ROOT_DIRECTORY,
       SERVER_DESCRIPTION, AUTOSTART
  FROM QSYS2.HTTP_SERVER_INFO
  ORDER BY SERVER_STATUS, SERVER_NAME
  FETCH FIRST :limit ROWS ONLY
```

---

## get_tcpip_info

**Description:** Retrieve TCP/IP stack configuration including local hostname, domain name, IBM i OS version, client IP address, and DNS server settings. Use this for basic network identity and configuration checks.

**Domain:** communication
**Category:** tcp-configuration

### Parameters

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `limit` | integer | 10 | Maximum number of rows to return |

### SQL Statement

```sql
SELECT LOCAL_HOST_NAME, LOCAL_DOMAIN_NAME, HOST_VERSION,
       CLIENT_IP_ADDRESS, DNS_SEARCH_ORDER, TCP_STATE
  FROM QSYS2.TCPIP_INFO
  ORDER BY LOCAL_HOST_NAME
  FETCH FIRST :limit ROWS ONLY
```

---

## get_network_attribute_info

**Description:** Retrieve system network attributes including system name, default local domain, DNS configuration, DDNS settings, and network authentication parameters. Use this for a comprehensive view of network-level system settings.

**Domain:** communication
**Category:** network-attributes

### Parameters

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `limit` | integer | 10 | Maximum number of rows to return |

### SQL Statement

```sql
SELECT *
  FROM QSYS2.NETWORK_ATTRIBUTE_INFO
  ORDER BY 1
  FETCH FIRST :limit ROWS ONLY
```

---

## get_time_protocol_info

**Description:** List registered time protocol (NTP/SNTP) servers with server address, protocol type, polling interval, and synchronization status. Use this to verify time synchronization configuration.

**Domain:** communication
**Category:** time-protocol

### Parameters

| Name | Type | Default | Description |
|------|------|---------|-------------|
| `limit` | integer | 100 | Maximum number of time servers to return |

### SQL Statement

```sql
SELECT TIME_SERVER, PROTOCOL, POLL_INTERVAL,
       SERVER_AUTHENTICATION, SERVER_STATUS,
       LAST_KNOWN_DIFFERENCE
  FROM QSYS2.TIME_PROTOCOL_INFO
  ORDER BY TIME_SERVER
  FETCH FIRST :limit ROWS ONLY
```
