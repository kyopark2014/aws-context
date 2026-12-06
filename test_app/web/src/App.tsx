import { useEffect, useMemo, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  api,
  type AppConfig,
  type RetrievedItem,
  type SearchItem,
  type TraverseItem,
} from "./api";

type Tab = "chat" | "search" | "sql" | "retrieve" | "status";

const TAB_META: Record<Tab, { title: string; blurb: string }> = {
  chat: {
    title: "Chat (MCP)",
    blurb: "search-context MCP 도구를 쓰는 에이전트와 대화합니다.",
  },
  search: {
    title: "SearchAgentContext",
    blurb: "그래프에서 엔티티·테이블·컬럼을 검색합니다.",
  },
  sql: {
    title: "ExecuteSql",
    blurb: "Glue Parquet 테이블(businfo_parquet)에 SQL을 실행합니다.",
  },
  retrieve: {
    title: "AgenticRetrieve",
    blurb: "자연어로 Agent Context + Managed KB를 조회합니다.",
  },
  status: {
    title: "Status",
    blurb: "Agent Context / Connection 상태를 확인합니다.",
  },
};

export default function App() {
  const [tab, setTab] = useState<Tab>("chat");
  const [config, setConfig] = useState<AppConfig | null>(null);
  const [bootError, setBootError] = useState<string | null>(null);

  useEffect(() => {
    api
      .getConfig()
      .then(setConfig)
      .catch((e: Error) => setBootError(e.message));
  }, []);

  const meta = TAB_META[tab];

  return (
    <div className="app">
      <aside className="sidebar">
        <div className="brand">
          AWS <span>Context</span>
        </div>
        {config ? (
          <div className="meta">
            <div>
              <strong>Agent Context</strong>
              {config.agent_context_name}
              <div className="muted">{config.agent_context_id}</div>
            </div>
            <div>
              <strong>Region</strong>
              {config.region} · {config.accountId}
            </div>
            <div className="pill ok">{config.deploymentStatus || "unknown"}</div>
            <div>
              <strong>Sources</strong>
              KB `{config.knowledge_base_name}` · Glue `{config.glue_database}`
            </div>
          </div>
        ) : (
          <div className="muted">설정 로딩 중…</div>
        )}

        <nav className="nav">
          {(Object.keys(TAB_META) as Tab[]).map((key) => (
            <button
              key={key}
              type="button"
              className={tab === key ? "active" : ""}
              onClick={() => setTab(key)}
            >
              {TAB_META[key].title}
            </button>
          ))}
        </nav>
      </aside>

      <main className="main">
        <header className="header">
          <h1>{meta.title}</h1>
          <p>{meta.blurb}</p>
        </header>

        <div className="content">
          {bootError && <div className="error">{bootError}</div>}
          {!bootError && !config && <div className="loading">설정 불러오는 중…</div>}
          {config && tab === "chat" && <ChatPanel config={config} />}
          {config && tab === "search" && <SearchPanel />}
          {config && tab === "sql" && <SqlPanel config={config} />}
          {config && tab === "retrieve" && <RetrievePanel />}
          {config && tab === "status" && <StatusPanel />}
        </div>
      </main>
    </div>
  );
}

type ChatLogItem = {
  kind: "user" | "assistant" | "tool" | "tool_result" | "status" | "error";
  text: string;
  name?: string;
};

function ChatPanel({ config }: { config: AppConfig }) {
  const [message, setMessage] = useState(
    "businfo_parquet에 버스 도착 데이터가 몇 건인지 알려줘.",
  );
  const [loading, setLoading] = useState(false);
  const [logs, setLogs] = useState<ChatLogItem[]>([]);
  const [answer, setAnswer] = useState("");

  async function onSend() {
    const prompt = message.trim();
    if (!prompt || loading) return;
    setLoading(true);
    setAnswer("");
    setLogs((prev) => [...prev, { kind: "user", text: prompt }]);
    try {
      for await (const ev of api.chatStream({
        message: prompt,
        mcp_servers: config.default_mcp_servers || ["search-context"],
      })) {
        const type = String(ev.type || "");
        if (type === "tool") {
          setLogs((prev) => [
            ...prev,
            {
              kind: "tool",
              name: String(ev.name || "tool"),
              text: JSON.stringify(ev.args ?? {}, null, 2),
            },
          ]);
        } else if (type === "tool_result") {
          setLogs((prev) => [
            ...prev,
            {
              kind: "tool_result",
              name: String(ev.name || "result"),
              text: String(ev.content || "").slice(0, 2000),
            },
          ]);
        } else if (type === "token") {
          const text = String(ev.text || "");
          setAnswer(text);
        } else if (type === "done") {
          const text = String(ev.answer || "");
          if (text) {
            setAnswer(text);
            setLogs((prev) => [...prev, { kind: "assistant", text }]);
          }
        } else if (type === "error") {
          setLogs((prev) => [
            ...prev,
            { kind: "error", text: String(ev.detail || "error") },
          ]);
        } else if (type === "status") {
          setLogs((prev) => [
            ...prev,
            { kind: "status", text: String(ev.message || "") },
          ]);
        }
      }
    } catch (e) {
      setLogs((prev) => [
        ...prev,
        { kind: "error", text: (e as Error).message },
      ]);
    } finally {
      setLoading(false);
    }
  }

  return (
    <>
      <section className="panel">
        <h2>Agent Chat · MCP `search-context`</h2>
        <p className="muted" style={{ marginTop: 0 }}>
          Skills over MCP (`skill://search-context/SKILL.md`) + tools:
          context_search / traverse / execute_sql / agentic_retrieve
        </p>
        <div className="field">
          <label htmlFor="chat-msg">Message</label>
          <textarea
            id="chat-msg"
            value={message}
            onChange={(e) => setMessage(e.target.value)}
            style={{ fontFamily: "inherit" }}
            onKeyDown={(e) => {
              if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) onSend();
            }}
          />
        </div>
        <div className="actions">
          <button
            type="button"
            className="primary"
            disabled={loading || !message.trim()}
            onClick={onSend}
          >
            {loading ? "실행 중…" : "Send"}
          </button>
          <button
            type="button"
            className="ghost"
            onClick={() =>
              setMessage("지식베이스 문서에서 보험료 관련 내용을 요약해줘.")
            }
          >
            KB 예시
          </button>
          <button
            type="button"
            className="ghost"
            onClick={() =>
              setMessage(
                "businfo_parquet에서 routeid별 건수를 상위 5개만 보여줘.",
              )
            }
          >
            SQL 예시
          </button>
        </div>
      </section>

      {answer && (
        <section className="panel">
          <h2>Answer</h2>
          <div className="answer">
            <ReactMarkdown remarkPlugins={[remarkGfm]}>{answer}</ReactMarkdown>
          </div>
        </section>
      )}

      <section className="panel">
        <h2>Trace ({logs.length})</h2>
        {logs.length === 0 && !loading && (
          <div className="muted">아직 대화가 없습니다.</div>
        )}
        <div className="results">
          {logs.map((item, idx) => (
            <div className="card" key={idx}>
              <div className="card-title">
                <code>
                  {item.kind}
                  {item.name ? ` · ${item.name}` : ""}
                </code>
              </div>
              {item.kind === "assistant" || item.kind === "user" ? (
                <div className="answer">
                  <ReactMarkdown remarkPlugins={[remarkGfm]}>
                    {item.text}
                  </ReactMarkdown>
                </div>
              ) : (
                <pre>{item.text}</pre>
              )}
            </div>
          ))}
        </div>
      </section>
    </>
  );
}

function SearchPanel() {
  const [query, setQuery] = useState("businfo predicttime");
  const [searchType, setSearchType] = useState("AUTO");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [items, setItems] = useState<SearchItem[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [neighbors, setNeighbors] = useState<TraverseItem[]>([]);
  const [traverseLoading, setTraverseLoading] = useState(false);

  async function onSearch() {
    setLoading(true);
    setError(null);
    setNeighbors([]);
    try {
      const res = await api.search({ query, searchType, maxResults: 15 });
      setItems(res.items || []);
    } catch (e) {
      setError((e as Error).message);
      setItems([]);
    } finally {
      setLoading(false);
    }
  }

  async function onTraverse(nodeId: string) {
    setSelected(nodeId);
    setTraverseLoading(true);
    setError(null);
    try {
      const res = await api.traverse({
        nodeId,
        direction: "BOTH",
        maxDepth: 1,
        maxResults: 20,
      });
      setNeighbors(res.items || []);
    } catch (e) {
      setError((e as Error).message);
      setNeighbors([]);
    } finally {
      setTraverseLoading(false);
    }
  }

  return (
    <>
      <section className="panel">
        <h2>검색</h2>
        <div className="row">
          <div className="field" style={{ flex: 3 }}>
            <label htmlFor="search-query">Query</label>
            <input
              id="search-query"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && onSearch()}
              placeholder="예: businfo, insurance policy…"
            />
          </div>
          <div className="field">
            <label htmlFor="search-type">Type</label>
            <select
              id="search-type"
              value={searchType}
              onChange={(e) => setSearchType(e.target.value)}
            >
              <option value="AUTO">AUTO</option>
              <option value="KEYWORD">KEYWORD</option>
              <option value="SEMANTIC">SEMANTIC</option>
            </select>
          </div>
        </div>
        <div className="actions">
          <button
            type="button"
            className="primary"
            disabled={loading || !query.trim()}
            onClick={onSearch}
          >
            {loading ? "검색 중…" : "Search"}
          </button>
          <button
            type="button"
            className="ghost"
            onClick={() => setQuery("businfo predicttime")}
          >
            businfo 예시
          </button>
          <button
            type="button"
            className="ghost"
            onClick={() => setQuery("insurance policy premium")}
          >
            KB 예시
          </button>
        </div>
      </section>

      {error && <div className="error">{error}</div>}

      <section className="panel">
        <h2>결과 ({items.length})</h2>
        {items.length === 0 && !loading && (
          <div className="muted">검색 결과가 없습니다.</div>
        )}
        <div className="results">
          {items.map((item, idx) => (
            <div className="card" key={`${item.nodeId || idx}`}>
              <div className="card-title">
                <code>{item.nodeId || "(no nodeId)"}</code>
                <span className="score">
                  score {item.score?.toFixed?.(3) ?? item.score ?? "-"}
                </span>
              </div>
              {item.summary && <p>{item.summary}</p>}
              {item.nodeId && (
                <div className="actions">
                  <button
                    type="button"
                    className="ghost"
                    onClick={() => onTraverse(item.nodeId!)}
                  >
                    Traverse
                  </button>
                </div>
              )}
            </div>
          ))}
        </div>
      </section>

      {(selected || neighbors.length > 0 || traverseLoading) && (
        <section className="panel">
          <h2>Traverse {selected ? `· ${selected}` : ""}</h2>
          {traverseLoading && <div className="loading">탐색 중…</div>}
          {!traverseLoading && neighbors.length === 0 && (
            <div className="muted">이웃 노드가 없습니다.</div>
          )}
          <div className="results">
            {neighbors.map((n, idx) => (
              <div className="card" key={`${n.nodeId || idx}`}>
                <div className="card-title">
                  <code>{n.nodeId}</code>
                  <span className="score">depth {n.depth ?? "-"}</span>
                </div>
                {n.summary && <p>{n.summary}</p>}
              </div>
            ))}
          </div>
        </section>
      )}
    </>
  );
}

function SqlPanel({ config }: { config: AppConfig }) {
  const [statement, setStatement] = useState(config.sampleSqlRows || config.sampleSql);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [columns, setColumns] = useState<string[]>([]);
  const [rows, setRows] = useState<unknown[][]>([]);

  const tableArn = config.glue_query_table_arn;

  async function onRun() {
    setLoading(true);
    setError(null);
    try {
      const res = await api.executeSql({
        statement,
        tableArns: [tableArn],
        connectionId: config.glue_connection_id,
      });
      setColumns(res.columns || []);
      setRows(res.rows || []);
    } catch (e) {
      setError((e as Error).message);
      setColumns([]);
      setRows([]);
    } finally {
      setLoading(false);
    }
  }

  return (
    <>
      <section className="panel">
        <h2>SQL</h2>
        <div className="field">
          <label>Table ARN (자동 포함)</label>
          <input value={tableArn} readOnly />
        </div>
        <div className="field">
          <label htmlFor="sql">Statement</label>
          <textarea
            id="sql"
            value={statement}
            onChange={(e) => setStatement(e.target.value)}
            spellCheck={false}
          />
        </div>
        <div className="actions">
          <button
            type="button"
            className="primary"
            disabled={loading || !statement.trim()}
            onClick={onRun}
          >
            {loading ? "실행 중…" : "ExecuteSql"}
          </button>
          <button
            type="button"
            className="ghost"
            onClick={() => setStatement(config.sampleSql)}
          >
            COUNT 예시
          </button>
          <button
            type="button"
            className="ghost"
            onClick={() => setStatement(config.sampleSqlRows)}
          >
            샘플 행 예시
          </button>
        </div>
        <p className="muted" style={{ marginTop: 10 }}>
          식별자는 큰따옴표, 테이블은 전체 ARN을 사용합니다. 원본 JSON
          파티션 테이블(`businfo`)은 Context가 거절할 수 있어 Parquet 스냅샷(
          {config.glue_query_table})을 사용합니다.
        </p>
      </section>

      {error && <div className="error">{error}</div>}

      <section className="panel">
        <h2>
          결과 ({rows.length} rows
          {columns.length ? `, ${columns.length} cols` : ""})
        </h2>
        {rows.length === 0 && !loading && (
          <div className="muted">결과가 없습니다.</div>
        )}
        {rows.length > 0 && (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  {columns.map((c) => (
                    <th key={c}>{c}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((row, i) => (
                  <tr key={i}>
                    {row.map((cell, j) => (
                      <td key={j}>{formatCell(cell)}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  );
}

function RetrievePanel() {
  const [message, setMessage] = useState(
    "센터필드 버스 도착 데이터가 몇 건인지, 그리고 지식베이스 문서에서 보험료 관련 내용을 알려줘.",
  );
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [answer, setAnswer] = useState("");
  const [docs, setDocs] = useState<RetrievedItem[]>([]);

  async function onRun() {
    setLoading(true);
    setError(null);
    try {
      const res = await api.agenticRetrieve({ message });
      setAnswer(res.answer || "");
      setDocs(res.retrievedContext || []);
    } catch (e) {
      setError((e as Error).message);
      setAnswer("");
      setDocs([]);
    } finally {
      setLoading(false);
    }
  }

  return (
    <>
      <section className="panel">
        <h2>질문</h2>
        <div className="field">
          <label htmlFor="retrieve-msg">Message</label>
          <textarea
            id="retrieve-msg"
            value={message}
            onChange={(e) => setMessage(e.target.value)}
            style={{ fontFamily: "inherit" }}
          />
        </div>
        <div className="actions">
          <button
            type="button"
            className="primary"
            disabled={loading || !message.trim()}
            onClick={onRun}
          >
            {loading ? "조회 중… (최대 ~3분)" : "AgenticRetrieve"}
          </button>
          <button
            type="button"
            className="ghost"
            onClick={() =>
              setMessage("지식베이스 문서에서 보험료 납입연체 관련 내용을 요약해줘.")
            }
          >
            KB 예시
          </button>
          <button
            type="button"
            className="ghost"
            onClick={() =>
              setMessage("businfo 테이블의 routeid / plateno 샘플을 보여줘.")
            }
          >
            Glue 예시
          </button>
        </div>
      </section>

      {error && <div className="error">{error}</div>}

      <section className="panel">
        <h2>Answer</h2>
        {!answer && !loading && <div className="muted">아직 답변이 없습니다.</div>}
        {loading && <div className="loading">AgenticRetrieve 실행 중…</div>}
        {answer && (
          <div className="answer">
            <ReactMarkdown remarkPlugins={[remarkGfm]}>{answer}</ReactMarkdown>
          </div>
        )}
      </section>

      <section className="panel">
        <h2>Retrieved Context ({docs.length})</h2>
        {docs.length === 0 && !loading && (
          <div className="muted">검색된 컨텍스트가 없습니다.</div>
        )}
        <div className="results">
          {docs.map((doc, idx) => (
            <div className="card" key={`${doc.documentId || doc.nodeId || idx}`}>
              <div className="card-title">
                <code>{doc.documentId || doc.nodeId || doc.entityType || "item"}</code>
                <span className="score">{doc.entityType || ""}</span>
              </div>
              <pre>{doc.text || doc.summary || doc.content?.text || ""}</pre>
            </div>
          ))}
        </div>
      </section>
    </>
  );
}

function StatusPanel() {
  const [data, setData] = useState<Record<string, unknown> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  async function refresh() {
    setLoading(true);
    setError(null);
    try {
      setData(await api.getStatus());
    } catch (e) {
      setError((e as Error).message);
      setData(null);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void refresh();
  }, []);

  const pretty = useMemo(
    () => (data ? JSON.stringify(data, null, 2) : ""),
    [data],
  );

  return (
    <section className="panel">
      <h2>Live Status</h2>
      <div className="actions">
        <button type="button" className="primary" disabled={loading} onClick={refresh}>
          {loading ? "조회 중…" : "Refresh"}
        </button>
      </div>
      {error && <div className="error" style={{ marginTop: 12 }}>{error}</div>}
      {pretty && (
        <pre
          style={{
            marginTop: 12,
            background: "var(--bg)",
            border: "1px solid var(--border)",
            borderRadius: 8,
            padding: 12,
            overflow: "auto",
            fontSize: "0.8rem",
            color: "var(--text-secondary)",
          }}
        >
          {pretty}
        </pre>
      )}
    </section>
  );
}

function formatCell(cell: unknown): string {
  if (cell === null || cell === undefined) return "";
  if (typeof cell === "object") return JSON.stringify(cell);
  return String(cell);
}
