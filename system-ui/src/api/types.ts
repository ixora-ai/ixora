export interface MeResponse {
  id: string;
  name: string;
  key_prefix: string;
  scopes: string[];
  is_active: boolean;
  created_at: string;
  expires_at: string | null;
  last_used_at: string | null;
}

export interface KeyResponse {
  id: string;
  name: string;
  key_prefix: string;
  scopes: string[];
  is_active: boolean;
  created_at: string;
  expires_at: string | null;
  revoked_at: string | null;
  last_used_at: string | null;
  connection_count: number;
}

export interface CreateKeyResponse extends KeyResponse {
  key: string;
}

export interface ConnectionResponse {
  id: string;
  api_key_id: string;
  name: string;
  host: string;
  port: number;
  ibmi_user: string;
  is_default: boolean;
  is_active: boolean;
  created_at: string;
  updated_at: string | null;
  last_connected: string | null;
}

export interface AdminConnectionResponse extends ConnectionResponse {
  api_key_name: string | null;
}

export interface CreateConnectionRequest {
  name: string;
  host: string;
  port: number;
  user: string;
  password: string;
  is_default: boolean;
}

export interface UpdateConnectionRequest {
  name?: string;
  host?: string;
  port?: number;
  user?: string;
  password?: string;
}

export interface TestConnectionResponse {
  success: boolean;
  message: string;
}

export interface CreateKeyRequest {
  name: string;
  scopes?: string[];
  expires_at?: string;
}
