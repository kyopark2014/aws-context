export type AppConfig = {
  projectName: string;
  region: string;
  accountId: string;
  deploymentStatus: string;
  agent_context_id: string;
  agent_context_name: string;
  glue_connection_id: string;
  glue_connection_name: string;
  kb_connection_id: string;
  kb_connection_name: string;
  knowledge_base_id: string;
  knowledge_base_name: string;
  glue_database: string;
  glue_table: string;
  glue_query_table: string;
  glue_query_table_arn: string;
  glue_table_arn: string;
  businfo_s3_location: string;
  sampleSql: string;
  sampleSqlRows: string;
  mcp_servers?: string[];
  default_mcp_servers?: string[];
};

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers || {}),
    },
  });
  const text = await res.text();
  let data: unknown = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { detail: text };
  }
  if (!res.ok) {
    const detail =
      typeof data === "object" && data && "detail" in data
        ? String((data as { detail: unknown }).detail)
        : text || res.statusText;
    throw new Error(detail);
  }
  return data as T;
}

export const api = {
  getConfig: () => request<AppConfig>("/api/config"),
  getStatus: () => request<Record<string, unknown>>("/api/context/status"),
  search: (body: {
    query: string;
    searchType?: string;
    maxResults?: number;
  }) =>
    request<{ items: SearchItem[]; nextToken?: string }>("/api/context/search", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  traverse: (body: {
    nodeId: string;
    direction?: string;
    maxDepth?: number;
    maxResults?: number;
  }) =>
    request<{ items: TraverseItem[]; nextToken?: string }>(
      "/api/context/traverse",
      {
        method: "POST",
        body: JSON.stringify(body),
      },
    ),
  executeSql: (body: {
    statement: string;
    tableArns?: string[];
    connectionId?: string;
  }) =>
    request<{
      columns: string[];
      rows: unknown[][];
      raw?: unknown;
    }>("/api/context/execute-sql", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  agenticRetrieve: (body: { message: string; sessionId?: string }) =>
    request<{
      answer: string;
      citations: unknown[];
      retrievedContext: RetrievedItem[];
      authorizationRequired?: unknown;
    }>("/api/context/agentic-retrieve", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  chatStream: async function* (
    body: { message: string; mcp_servers?: string[] },
  ): AsyncGenerator<Record<string, unknown>> {
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!res.ok || !res.body) {
      const text = await res.text();
      throw new Error(text || res.statusText);
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const parts = buffer.split("\n\n");
      buffer = parts.pop() || "";
      for (const part of parts) {
        const line = part
          .split("\n")
          .find((l) => l.startsWith("data: "));
        if (!line) continue;
        try {
          yield JSON.parse(line.slice(6)) as Record<string, unknown>;
        } catch {
          // ignore malformed SSE chunks
        }
      }
    }
  },
};

export type SearchItem = {
  nodeId?: string;
  score?: number;
  summary?: string;
  properties?: Record<string, unknown>;
  [key: string]: unknown;
};

export type TraverseItem = {
  depth?: number;
  nodeId?: string;
  summary?: string;
  pathEdges?: Array<{ properties?: Record<string, unknown> }>;
  [key: string]: unknown;
};

export type RetrievedItem = {
  nodeId?: string;
  documentId?: string;
  entityType?: string;
  summary?: string;
  text?: string;
  content?: { text?: string; mimeType?: string };
  [key: string]: unknown;
};
