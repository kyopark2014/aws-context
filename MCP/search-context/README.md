# search-context MCP (Skills over MCP)

AWS Context Agent Context를 조회하는 MCP 서버입니다.  
`rag-managed-kb` Managed KB + Glue `businfo`/`businfo_parquet` 데이터를 도구로 노출합니다.

## Skills over MCP

SEP-2640 `io.modelcontextprotocol/skills` 확장을 선언합니다.  
패턴은 [`ob-note/MCP/use-vault`](../../../ob-note/MCP/use-vault/README.md)와 동일합니다.

| 항목 | 값 |
|------|-----|
| Skill 본문 | [`skills/search-context/SKILL.md`](skills/search-context/SKILL.md) |
| Extension | [`context_skills.py`](context_skills.py) |
| 등록 | `MCPServer(..., extensions=[skills])` |
| `directoryRead` | `false` (정적 번들) |

```text
Host                          search-context MCP
  │  server/discover
  │◄──────────────────────────┤  extensions[skills]
  │  skills/list              │
  │──────────────────────────►│  메타만
  │  resources/read(skill://) │  (필요 시)
  │──────────────────────────►│  SKILL.md
  │  tools/call context_*     │
  │──────────────────────────►│  AWS Context API
```

## Tools

| Tool | AWS API | 설명 |
|------|---------|------|
| `context_status` | GetAgentContext / GetConnection | 상태·ARN |
| `context_search` | SearchAgentContext | 그래프 검색 |
| `context_traverse` | TraverseAgentContext | 이웃 탐색 |
| `context_execute_sql` | ExecuteSql | Glue SQL (`businfo_parquet`) |
| `context_agentic_retrieve` | AgenticRetrieve | 자연어 통합 질의 |

## Config

프로젝트 루트 `aws-context/config.json`을 읽습니다 (`installer.py` 산출물).

```bash
export AWS_CONTEXT_CONFIG=/path/to/aws-context/config.json  # optional override
```

## Run (stdio)

```bash
cd aws-context/MCP/search-context
pip install -r requirements.txt
python mcp_server_search_context.py
```

Claude Code 예시:

```bash
claude mcp add search-context -- python /path/to/aws-context/MCP/search-context/mcp_server_search_context.py
```

## Application 등록

`aws-context/application/mcp_config.py`에서 `search-context` stdio 서버로 등록되어  
Chat 에이전트가 MCP 도구로 호출합니다.
