# AWS Context — 에이전트용 지식 그래프 서비스

## 개요

**AWS Context**는 조직 내 흩어진 데이터(DB, 문서 등)의 관계를 자동으로 **지식 그래프(Knowledge Graph)**로 매핑하고, AI 에이전트가 런타임에 검색·탐색할 수 있게 하는 **거버넌스가 적용된 컨텍스트 레이어**입니다.

이 프로젝트는 `rag-managed-kb` Managed Knowledge Base(비정형 문서)와 `analytics-for-bus-schedule` Glue `businfo`(정형 버스 도착 데이터)를 하나의 **Agent Context**에 연결하고, FastAPI + React Agent UI와 **search-context MCP**(Skills over MCP / AgentCore Runtime)로 조회합니다. 에이전트마다 별도 RAG 파이프라인을 두지 않고, 공유 그래프 위에서 Search·Traverse·ExecuteSql·AgenticRetrieve를 사용합니다.

기반 기술은 **Amazon Quick**이 운영 중인 개인 지식 그래프를 조직 단위로 확장한 것입니다. 발표 시점 기준 일부 기능(Feedback Loop 등)은 Public Preview이며, 리전 가용성이 제한적입니다. 본 프로젝트 기본 리전은 **`us-west-2`**(Managed KB와 동일)입니다.

## 목차

1. [개요](#개요)
2. [시스템 아키텍처](#시스템-아키텍처)
3. [공유 인프라](#공유-인프라)
4. [프로젝트 구조](#프로젝트-구조)
5. [해결하는 문제](#해결하는-문제)
6. [핵심 개념 및 구성 요소](#핵심-개념-및-구성-요소)
7. [에이전트가 활용하는 4가지 방법](#에이전트가-활용하는-4가지-방법)
8. [AWS Context 레이어 아키텍처](#aws-context-레이어-아키텍처)
9. [설치 및 테스트 UI](#설치-및-테스트-ui) — [Managed KB OCR 한계](#4-managed-kb-한국어-ocr-한계-중요)
10. [대표 사용 사례](#대표-사용-사례)
11. [대상 사용자](#대상-사용자)
12. [관련 AWS 서비스](#관련-aws-서비스)
13. [코드 예제 — 데이터 넣기](#코드-예제--데이터-넣기)
14. [코드 예제 — 검색하기](#코드-예제--검색하기)
15. [API 선택 가이드](#api-선택-가이드)
16. [참고 자료](#참고-자료)

## 시스템 아키텍처

```mermaid
flowchart TB
  subgraph UI["React SPA + FastAPI (application/server.py :8501)"]
    CFG[Config / MCP / Skills]
    CHAT[Agent Chat SSE]
  end

  subgraph Agent["LangGraph ReAct Agent"]
    RLA[run_langgraph_agent]
    MCPC[MultiServerMCPClient]
  end

  subgraph MCPServers["MCP Servers"]
    SC[search-context]
    KB[kb-retrieve]
    AWS[aws_documentation]
    WF[web_fetch]
    TE[text_extraction]
  end

  subgraph AgentCore["Bedrock AgentCore Runtime"]
    SCR[search_context Runtime<br/>streamable HTTP + SigV4]
  end

  subgraph AWSContext["AWS Context — Agent Context"]
    AC[aws-context Agent Context]
    GC[Glue Connection<br/>businfo]
    KC[KB Connection<br/>rag-managed-kb]
    GRAPH[Context Graph<br/>ontology + entities]
  end

  subgraph Sources["Data Sources (reuse, not created here)"]
    MKB[Bedrock Managed KB<br/>BTIOGQQUUE]
    GLUE[(Glue DB businfo)]
    PQ[businfo_parquet<br/>Athena CTAS snapshot]
    S3B[(S3 businfo-...)]
    S3D[(S3 docs/rag-managed-kb/)]
  end

  CHAT --> RLA --> MCPC --> SC
  MCPC --> KB
  SC -->|Runtime URL 있으면| SCR
  SC -->|없으면 로컬 stdio| GC
  SCR --> AC
  AC --> GC
  AC --> KC
  GC --> GRAPH
  KC --> GRAPH
  GC --> PQ
  PQ --> S3B
  GLUE --> S3B
  KC --> MKB
  MKB --> S3D
```

### 데이터 흐름 요약

| 경로 | 설명 |
|------|------|
| 문서(비정형) | `rag-managed-kb` S3 업로드 → Managed KB sync → Context KB Connection → `AgenticRetrieve` / Search |
| 버스 데이터(정형) | Firehose JSON `businfo` → installer가 Athena CTAS로 `businfo_parquet` → Glue Connection → `ExecuteSql` / Search |
| Agent UI | LangGraph가 `search-context` MCP 도구(`context_*`)를 호출해 Context API를 사용 |

Managed KB·원본 `businfo` 파이프라인은 **이 프로젝트가 만들지 않습니다.** 사전 조건으로 이미 ACTIVE여야 합니다.

## 공유 인프라

`installer.py`가 생성·연결하는 리소스와, 의존하는 외부 리소스입니다. 실제 ID는 `config.json`에 저장됩니다.

| 리소스 | 값 / 이름 |
|--------|-----------|
| Region | `us-west-2` |
| Account | `262976740991` |
| Agent Context | `aws-context` (`ac-57c02554c41b4d4788668e87916b7e1a`) |
| Glue Connection | `aws-context-glue-businfo` |
| KB Connection | `aws-context-managed-kb` |
| Managed KB (재사용) | `rag-managed-kb` / `BTIOGQQUUE` |
| Glue DB / 원본 테이블 | `businfo` / `businfo` |
| ExecuteSql용 테이블 | `businfo_parquet` (비파티션 Parquet 스냅샷) |
| businfo S3 | `s3://businfo-262976740991-us-west-2/businfo/` |
| parquet S3 | `s3://businfo-262976740991-us-west-2/businfo_parquet/` |
| Docs S3 (재사용) | `s3://storage-for-rag-project-262976740991-us-west-2/docs/rag-managed-kb/` |
| CloudFront (재사용) | `E3JDPI9KDXGKCH` (`https://d2o5dvd6brbwot.cloudfront.net`) |
| Ontologies | `data` (Glue) · `enterprise` + `business-process` (KB) |
| search-context MCP | AgentCore Runtime `search_context` + ECR `search_context` |
| IAM (Context) | `role-context-glue-ingestion/access-for-aws-context`, `role-context-kb-ingestion/access-for-aws-context` |
| IAM (MCP) | `role-search-context-mcp-for-aws-context-us-west-2` |

> `businfo` 원본(JSON + `YYYY/MM/DD/HH` 파티션)은 Context `ExecuteSql`이 거절할 수 있어, installer가 Athena CTAS로 `businfo_parquet` 스냅샷을 만듭니다.

## 프로젝트 구조

```
aws-context/
├── README.md
├── requirements.txt
├── run_local.sh                 # Agent UI :8501
├── config.json                  # Agent Context / Connection / MCP Runtime URL
├── installer.py                 # Context + IAM + parquet + search-context 배포
├── uninstaller.py               # MCP + Agent Context 삭제 (KB/원본 businfo 유지)
├── application/                 # 정식 Agent UI (rag-managed-kb와 동일 스택)
│   ├── server.py
│   ├── api/
│   ├── web/
│   ├── services/rag_service.py
│   ├── chat.py
│   ├── langgraph_agent.py
│   ├── mcp_config.py            # search-context Remote(SigV4) / 로컬 stdio
│   ├── mcp_retrieve.py          # 선택적 kb-retrieve (Managed KB 직접 Retrieve)
│   ├── mcp_server_retrieve.py
│   ├── skill.py / skills/
│   └── config.json
├── MCP/search-context/          # Skills over MCP (SEP-2640)
│   ├── installer.py / uninstaller.py
│   ├── Dockerfile
│   ├── mcp_server_search_context.py
│   ├── context_skills.py
│   ├── context_client.py
│   ├── config.json
│   └── skills/search-context/SKILL.md
└── test_app/                    # 초기 콘솔 UI (Search/SQL/Retrieve 직접 호출) :8503
    ├── server.py
    ├── run_local.sh
    └── web/
```

### search-context MCP 도구

| Tool | AWS API | 설명 |
|------|---------|------|
| `context_status` | GetAgentContext / GetConnection | 상태·ARN |
| `context_search` | SearchAgentContext | 그래프 검색 |
| `context_traverse` | TraverseAgentContext | 이웃 탐색 |
| `context_execute_sql` | ExecuteSql | Glue SQL (`businfo_parquet` 권장) |
| `context_agentic_retrieve` | AgenticRetrieve | 자연어 통합 질의 |

상세는 [`MCP/search-context/README.md`](MCP/search-context/README.md)를 참고하세요.

## 해결하는 문제

| 문제 | 설명 |
|------|------|
| 지식이 흩어져 있음 | 데이터는 여러 시스템에, 의미(용어·규칙·정책)는 문서·앱에 따로 있어 에이전트가 연결을 보지 못합니다. |
| 지식이 금방 낡음 | 비즈니스 지식은 변하는데 대부분의 툴은 한 번 캡처하고 갱신하지 않습니다. 에이전트 간 학습 공유도 안 됩니다. |
| 과도한 접근 / 설명 부족 | 통제 없이는 에이전트가 봐서는 안 될 데이터까지 접근하고, 답변 근거(출처)를 추적하기 어렵습니다. |

AWS Context는 에이전트가 공유하고 조직이 거버넌스하는 컨텍스트 그래프로 이 문제를 해결합니다.

## 핵심 개념 및 구성 요소

| 구성 요소 | 역할 |
|-----------|------|
| Agent Context | 그래프를 담는 리소스. 연결된 DB·문서에서 자동 구축·갱신 |
| Context Graph | 구조화 데이터(테이블/컬럼) + 온톨로지 도메인 타입 + 비정형에서 추출한 엔티티·관계 |
| Curation Policy | 그래프 변경은 ① 자동 적용 ② 전문가 리뷰 후 적용 ③ 폐기 중 하나로 처리 |
| Identity-aware | 호출자(사용자/에이전트) 권한 범위 내 데이터만 반환 |
| Feedback Loop | `PutTrace`로 트레이스를 보내면 재사용 가능한 지식·스킬로 승격 (에이전트 간 공유) |

## 에이전트가 활용하는 4가지 방법

AWS Context는 MCP 도구 + API로 노출되어 Bedrock AgentCore, AWS Quick, Strands Agents, EKS, Claude Code, Kiro 등 MCP 호환 프레임워크에서 연결할 수 있습니다.

| 기능 | 설명 |
|------|------|
| AgenticRetrieve | 자연어 질문을 그래프 검색·탐색하는 매니지드 루프. 필요 시 원본까지 조회해 citation 포함 답변 |
| SearchAgentContext | 요청 관련 엔티티 검색 |
| TraverseAgentContext | 검색 결과에서 연결된 엔티티로 관계 탐색 (매번 조인 재구성 불필요) |
| Data Query (저수준) | 구조화·비정형 소스를 MCP 툴로 직접 쿼리. cross-source SQL 가능 |

## AWS Context 레이어 아키텍처

서비스 자체의 4개 수평 레이어입니다. 요청은 위에서 아래로, 거버넌스된 컨텍스트는 다시 위로 흘러 에이전트에 전달됩니다.

```
[Consumption]   Kiro, AWS Quick, Bedrock AgentCore, Strands, MCP 클라이언트 등
      ↓
[Interfaces]    Agentic Search API / MCP Tools / Bedrock AgentCore Gateway Target
      ↓
[AWS Context]   ingestion·extraction → 서브그래프 통합 → Curation Policy → 신원 기반 스코핑
      ↓
[Data Sources]  AWS Glue Data Catalog(S3 메타데이터), Aurora/RDS/Redshift/DynamoDB,
                Snowflake Horizon·Databricks Unity Catalog(서드파티),
                Bedrock Managed Knowledge Bases(SharePoint/OneDrive/Google Drive/Confluence)
```

데이터를 이동시키지 않고 메타데이터·문서만 인덱싱하며, 실제 데이터가 필요하면 원본 소스에 직접 쿼리합니다. 메타데이터는 **Apache Iceberg** 포맷으로 Amazon S3 Tables에 공개되어 Athena, Redshift, Spark 등으로도 직접 쿼리할 수 있습니다.

## 설치 및 테스트 UI

### 1. 인프라

사전 조건: `rag-managed-kb` Managed KB가 ACTIVE이고, Glue DB `businfo`가 있어야 합니다.

```bash
cd aws-context
python3 installer.py                 # Agent Context + search-context MCP Runtime
# python3 installer.py --search-context-only   # MCP만 재배포
# python3 installer.py --skip-search-context   # Agent Context만
# python3 uninstaller.py --yes                 # MCP + Agent Context 삭제 (KB/원본 businfo 유지)
# python3 uninstaller.py --search-context-only --yes
```

installer가 하는 일:

1. Glue `businfo` / Managed KB 존재 확인
2. Athena CTAS로 `businfo_parquet` 스냅샷 생성·갱신
3. IAM ingestion / data-access 역할 생성
4. Glue·KB Connection + Agent Context 생성 (ACTIVE 대기)
5. smoke test (Search / ExecuteSql / AgenticRetrieve)
6. `MCP/search-context/installer.py`로 AgentCore Runtime 배포

### 2. Agent UI (`rag-managed-kb`와 동일 스택)

```bash
cd aws-context
pip3 install -r requirements.txt
./run_local.sh
# Open http://localhost:8501
```

| 경로 | 설명 | 포트 |
|------|------|------|
| `application/` | 정식 Agent UI (tasks / SSE chat / MCP / skills) | **8501** |
| `test_app/` | 초기 콘솔 UI (Search/SQL/Retrieve 직접 호출) | 8503 (`test_app/run_local.sh`) |

기본 MCP는 **`search-context`**(Skills over MCP)입니다. Config 드로어에서 `kb-retrieve`, `aws_documentation`, `web_fetch` 등을 추가로 고를 수 있습니다.

### 3. search-context MCP (Skills over MCP)

`ob-note/MCP/use-vault`과 동일한 SEP-2640 + AgentCore Runtime installer 패턴입니다.

```bash
cd aws-context/MCP/search-context
python3 installer.py            # IAM → Docker/ECR → AgentCore Runtime
# python3 uninstaller.py --yes  # Runtime/ECR/IAM만 삭제 (Agent Context 유지)
```

`application/mcp_config.py`는 Runtime URL(`search_context_mcp_url`)이 있으면 streamable HTTP(SigV4), 없으면 로컬 stdio로 등록합니다.

로컬 stdio 개발:

```bash
cd aws-context/MCP/search-context
pip install -r requirements.txt
MCP_TRANSPORT=stdio python mcp_server_search_context.py
```

### 4. Managed KB 한국어 OCR 한계 (중요)

연결된 `rag-managed-kb`는 Smart Parsing을 쓰며, **스캔·이미지 PDF의 한국어 OCR/추출 품질 문제는 Context 연결로 해결되지 않습니다.**

| 관측 | 설명 |
|------|------|
| 청크 동일 | `AgenticRetrieve`와 Bedrock `Retrieve`는 같은 KB 청크를 봄 |
| 보험 PDF | 이미지 분석 래퍼에 제목·기간 키포인트가 남아 Context 답이 괜찮아 보일 수 있음 |
| 보일러 `error_code.pdf` | OCR 전면 깨짐 → Context도 원인·조치 확인 불가 |
| Glue SQL | `businfo_parquet` COUNT 등은 구조화 데이터라 OCR과 무관 |

상세·재현 예시는 [`rag-managed-kb` README — Smart Parsing 한계 / Bedrock vs Context](../rag-managed-kb/README.md#bedrock-retrieve-vs-aws-context-agenticretrieve)를 참고하세요.

## 대표 사용 사례

| 사용 사례 | 예시 |
|-----------|------|
| 엔터프라이즈 지식 기반 응답 | 은행 어시스턴트가 계좌 이력과 정책 문서 속 규정을 연결해 수수료 면제 자격을 알려줍니다. |
| 멀티스텝 워크플로 자동화 | 제조업에서 부품 공급 지연 시 영향받는 수리 주문·가동정지 일정을 플래그 처리합니다. |
| 설명 가능·감사 가능한 의사결정 | 보험 청구 승인 시 근거가 된 정책 조항·보증서를 정확히 인용합니다. |
| 조직 전문지식 재사용 | IT 운영에서 새벽 장애 시, 작년 동일 원인의 조치 이력을 찾아 적용합니다. |
| 부서 간 통합 질의 | 리테일에서 지역 매출 하락 원인을 판매·재고·프로모션 캘린더 연결로 설명합니다. |
| 본 프로젝트 데모 | 문서(Managed KB) + 버스 도착(`businfo_parquet`)을 한 Agent Context에서 질의 |

## 대상 사용자

- **데이터 플랫폼 팀**: 소스 연결, 추론된 관계 검토·승격, 비즈니스 정의·스킬 부착, 사용 모니터링
- **데이터 스튜어드**: 용어집·분류 정의, 비즈니스 정의 중앙 거버넌스, 접근 정책 설정
- **에이전트 빌더**: API·MCP로 연결만 하면 런타임에 거버넌스된 관계를 바로 읽을 수 있음

## 관련 AWS 서비스

- **AWS Glue Data Catalog**: 구조화 소스(S3 등) 메타데이터 기반
- **Amazon Bedrock Managed Knowledge Base**: 비정형 문서 Connection 경로
- **Amazon Bedrock AgentCore**: search-context MCP Runtime 호스팅
- **Amazon Athena**: `businfo` → `businfo_parquet` CTAS
- **AWS Quick**: 같은 그래프 기술을 쓰는 상위 제품
- **Amazon Neptune Analytics**: 그래프 저장·질의 엔진 연동

## 코드 예제 — 데이터 넣기

AWS Context는 데이터를 직접 복사해서 넣는 게 아니라, 소스에 `Connection`을 만들고 그것을 `Agent Context`에 **매핑(connectionMapping)**해서 그래프를 구축합니다.

### ① 구조화 데이터 연결 (AWS Glue Data Catalog → S3 테이블)

```python
import boto3

context = boto3.client("context", region_name="us-west-2")

# Glue Data Catalog를 가리키는 Connection 생성
connection = context.create_connection(
    name="sales-glue-connection",
    type="GLUE_DATA_CATALOG",
    dataSourceConfig={
        "glueDataCatalog": {
            "catalogId": "111122223333",
            # databaseNames 등으로 범위 제한 가능
        }
    },
    ingestionConfig={"roleArn": "arn:aws:iam::111122223333:role/ContextIngestionRole"},
    # 선택: 모든 호출자가 같은 권한으로 읽게 하려면 데이터 액세스 롤 지정
    # accessConfig={"iamRole": {"roleArn": "arn:aws:iam::111122223333:role/ContextDataAccessRole"}},
)
connection_id = connection["connectionId"]
```

### ② 비구조화 데이터 연결 (문서 → Bedrock Knowledge Base 경유)

```python
# 먼저 Amazon Bedrock에서 Knowledge Base를 만든 뒤, 그 KB를 가리키는 Connection 생성
kb_connection = context.create_connection(
    name="support-docs-kb-connection",
    type="BEDROCK_KNOWLEDGE_BASE",
    dataSourceConfig={
        "bedrockKnowledgeBase": {"knowledgeBaseId": "ABCD1234EF"}
    },
)
```

### ③ Agent Context 생성 — 여러 Connection을 온톨로지와 함께 매핑

```python
response = context.create_agent_context(
    name="sales-agent-context",
    description="판매·주문·고객 데이터 + 정책 문서 그래프",
    connectionMappings=[
        {
            "connectionId": connection_id,            # Glue 구조화 데이터
            "ontologyMappings": [{"ontologyId": "builtin-data-ontology"}],
        },
        {
            "connectionId": kb_connection["connectionId"],  # 문서(비구조화)
            "ontologyMappings": [{"ontologyId": "builtin-enterprise-ontology"}],
        },
    ],
)
agent_context_id = response["agentContextId"]   # 예: "ac-1234567890abcdef"

# 생성은 비동기이므로 상태를 polling합니다.
status = context.get_agent_context(agentContextId=agent_context_id)["status"]
print(status)  # CREATING → ACTIVE
```

> 구조화 소스는 스키마 그대로 테이블·컬럼 노드로 들어가며(추출 불필요), 비구조화 소스(문서)는 온톨로지 기반 추출을 거쳐 엔티티·관계로 변환됩니다. 실제 데이터는 이동하지 않고 메타데이터만 인덱싱되며, 쿼리 시점에 원본을 직접 조회합니다.

## 코드 예제 — 검색하기

### 방법 A. `SearchAgentContext` + `TraverseAgentContext` (저수준)

```python
import boto3

client = boto3.client("context", region_name="us-west-2")
agent_context_id = "ac-1234567890abcdef"

# 1) 검색 (키워드/의미/자동 중 선택)
search = client.search_agent_context(
    agentContextId=agent_context_id,
    query="customer orders",
    searchType="AUTO",   # KEYWORD | SEMANTIC | AUTO
    maxResults=10,
)
for item in search["items"]:
    print(item["score"], item["nodeId"], item.get("summary"))

# 2) 첫 결과에서 관계를 따라가며 탐색 (1~3 hop)
if search["items"]:
    neighbors = client.traverse_agent_context(
        agentContextId=agent_context_id,
        nodeId=search["items"][0]["nodeId"],
        traversalStrategy={"direction": "BOTH", "maxDepth": 1},
    )
    for n in neighbors["items"]:
        print(n["depth"], n["nodeId"],
              [e["properties"].get("edgeType") for e in n["pathEdges"]])
```

CLI:

```bash
aws context search-agent-context \
  --agent-context-id ac-1234567890abcdef \
  --query "customer orders" --search-type AUTO --max-results 10
```

### 방법 B. `AgenticRetrieve` / `AgenticRetrieveStream` (고수준)

질문을 입력하면 검색·탐색·근거 인용까지 처리합니다.

```python
import boto3
from botocore.config import Config

client = boto3.client(
    "context", region_name="us-west-2",
    config=Config(read_timeout=120),  # 기본 60초는 너무 짧습니다.
)

response = client.agentic_retrieve_stream(
    agentContextId="ac-1234567890abcdef",
    messages=[{"role": "USER", "content": "지난 분기 지역별 순매출은 얼마였나요?"}],
)

final = None
for event in response["stream"]:
    if "traceEvent" in event:
        a = event["traceEvent"]["attributes"]
        print(f"[{a['step']}/{a['status']}] {a['message']}")   # 진행 상황
    elif "responseEvent" in event:
        print(event["responseEvent"]["text"], end="", flush=True)  # 답변 토큰
    elif "result" in event:
        final = event["result"]

if final:
    print("\n인용 수:", len(final.get("citations", [])))
```

MCP(공식 Context MCP 프록시)로도 동일 기능을 쓸 수 있습니다.

```bash
claude mcp add agent-context \
  --env AWS_PROFILE=my-profile --env AWS_REGION=us-west-2 \
  -- uvx mcp-proxy-for-aws https://context-mcp.us-west-2.api.aws/mcp \
  --service context-mcp --region us-west-2
```

본 프로젝트 Agent UI에서는 `search-context` MCP의 `context_agentic_retrieve`를 사용합니다.

### 방법 C. `ExecuteSql` (직접 SQL — Glue 테이블)

```python
response = client.execute_sql(
    agentContextId="ac-1234567890abcdef",
    connectionId="conn-0123456789abcdef",
    query={"sql": {
        "statement": 'SELECT "region", SUM("net_revenue") AS "revenue" '
                     'FROM "arn:aws:glue:us-west-2:111122223333:table/sales/orders" '
                     'GROUP BY "region" ORDER BY "revenue" DESC LIMIT 100',
        "tableArnList": ["arn:aws:glue:us-west-2:111122223333:table/sales/orders"],
    }},
)
print([c["name"] for c in response["columnMetadata"]])
for row in response["rows"]:
    print(row["values"])
```

식별자는 반드시 큰따옴표로 감싸야 하며 대소문자를 구분합니다. 테이블은 전체 ARN으로 지정하고 `tableArnList`에 모두 나열해야 합니다. 1회 쿼리 결과는 최대 50,000행, 쿼리당 30초 제한, 계정당 동시 2개 쿼리까지 가능합니다.

본 프로젝트에서는 **`businfo_parquet`** 테이블 ARN을 사용하세요.

## API 선택 가이드

| 상황 | 추천 API |
|------|----------|
| 이 테이블·컬럼이 뭐가 있는지 찾고 싶을 때 | `SearchAgentContext` / `context_search` |
| 이 엔티티와 연결된 다른 것을 조인 없이 보고 싶을 때 | `TraverseAgentContext` / `context_traverse` |
| 자연어 질문에 근거 있는 답을 받고 싶을 때 | `AgenticRetrieve` / `context_agentic_retrieve` |
| 직접 짠 SQL로 Glue 테이블만 정확히 질의하고 싶을 때 | `ExecuteSql` / `context_execute_sql` |
| Claude Code·Kiro·본 Agent UI에서 쓰고 싶을 때 | `search-context` MCP 연결 후 자연어 질의 |

## 참고 자료

- [What is AWS Context](https://docs.aws.amazon.com/context/latest/userguide/what-is-service.html)
- [Overview and value proposition](https://docs.aws.amazon.com/context/latest/userguide/what-is-overview.html)
- [Architecture layers and end-to-end flow](https://docs.aws.amazon.com/context/latest/userguide/how-it-works-architecture-flow.html)
- [Retrieving context](https://docs.aws.amazon.com/context/latest/userguide/retrieving-context.html)
- [Search and traverse an Agent context](https://docs.aws.amazon.com/context/latest/userguide/search-and-traverse.html)
- [Agentic retrieval](https://docs.aws.amazon.com/context/latest/userguide/agentic-retrieval.html)
- [Query tables with ExecuteSql](https://docs.aws.amazon.com/context/latest/userguide/query-tables-with-executesql.html)
- [Connecting data sources](https://docs.aws.amazon.com/context/latest/userguide/connecting-data-sources.html)
- [CreateAgentContext API Reference](https://docs.aws.amazon.com/context/latest/APIReference/API_CreateAgentContext.html)
- [`rag-managed-kb` README](../rag-managed-kb/README.md) — Managed KB / Smart Parsing / OCR 한계
- [`MCP/search-context/README.md`](MCP/search-context/README.md) — Skills over MCP 배포
- Caylent Blog: AWS Context: AWS's Automated Knowledge Graph for AI Agents
- AWS Machine Learning Blog: Context intelligence for your data and AI agents at scale
