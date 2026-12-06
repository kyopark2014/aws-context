# AWS Context — 에이전트용 지식 그래프 서비스

## 목차

- [개요](#개요)
- [설치 및 테스트 UI](#설치-및-테스트-ui) — [Managed KB OCR 한계](#4-managed-kb-한국어-ocr-한계-중요)
- [해결하는 문제](#해결하는-문제)
- [핵심 개념 및 구성 요소](#핵심-개념-및-구성-요소)
- [에이전트가 활용하는 4가지 방법](#에이전트가-활용하는-4가지-방법)
- [아키텍처](#아키텍처)
- [대표 사용 사례](#대표-사용-사례)
- [대상 사용자](#대상-사용자)
- [관련 AWS 서비스](#관련-aws-서비스)
- [코드 예제 — 데이터 넣기](#코드-예제--데이터-넣기)
- [코드 예제 — 검색하기](#코드-예제--검색하기)
- [API 선택 가이드](#api-선택-가이드)
- [참고 자료](#참고-자료)

## 설치 및 테스트 UI

이 프로젝트는 `rag-managed-kb` Managed Knowledge Base와 `analytics-for-bus-schedule`의 Glue `businfo` 데이터를 AWS Context에 연결합니다.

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

기본 MCP는 **`search-context`**(Skills over MCP)입니다. Config 드로어에서 추가 MCP를 고를 수 있습니다.

### 3. search-context MCP (Skills over MCP)

`ob-note/MCP/use-vault`과 동일한 SEP-2640 + AgentCore Runtime installer 패턴입니다.

```bash
cd aws-context/MCP/search-context
python3 installer.py            # IAM → Docker/ECR → AgentCore Runtime
# python3 uninstaller.py --yes  # Runtime/ECR/IAM만 삭제 (Agent Context 유지)
```

```
MCP/search-context/
├── installer.py / uninstaller.py  # AgentCore Runtime 배포·삭제
├── Dockerfile
├── mcp_server_search_context.py   # tools + extensions=[skills]
├── context_skills.py              # skills/list · skills/get
├── context_client.py              # boto3 Context API
└── skills/search-context/SKILL.md
```

`application/mcp_config.py`는 Runtime URL(`search_context_mcp_url`)이 있으면 streamable HTTP(SigV4), 없으면 로컬 stdio로 등록합니다.

> `businfo` 원본(JSON + `YYYY/MM/DD/HH` 파티션)은 Context ExecuteSql이 거절할 수 있어, installer가 Athena CTAS로 `businfo_parquet` 스냅샷을 만듭니다.

### 4. Managed KB 한국어 OCR 한계 (중요)

연결된 `rag-managed-kb`는 Smart Parsing을 쓰며, **스캔·이미지 PDF의 한국어 OCR/추출 품질 문제는 Context 연결로 해결되지 않습니다.**

| 관측 | 설명 |
|------|------|
| 청크 동일 | `AgenticRetrieve`와 Bedrock `Retrieve`는 같은 KB 청크를 봄 |
| 보험 PDF | 이미지 분석 래퍼에 제목·기간 키포인트가 남아 Context 답이 괜찮아 보일 수 있음 |
| 보일러 `error_code.pdf` | OCR 전면 깨짐 → Context도 원인·조치 확인 불가 |
| Glue SQL | `businfo_parquet` COUNT 등은 구조화 데이터라 OCR과 무관 |

상세·재현 예시는 [`rag-managed-kb` README — Smart Parsing 한계 / Bedrock vs Context](../rag-managed-kb/README.md#bedrock-retrieve-vs-aws-context-agenticretrieve)를 참고하세요.

## 개요

**AWS Context**는 2026년 6월 AWS Summit New York에서 발표된 신규 서비스입니다. 조직 내에 흩어져 있는 데이터(DB, 문서, 애플리케이션 등)의 관계를 자동으로 \*\*지식 그래프(Knowledge Graph)\*\*로 매핑하고, AI 에이전트가 이 그래프를 실행 시점(runtime)에 검색·탐색할 수 있게 해주는 **거버넌스가 적용된 컨텍스트 레이어** 서비스입니다.

한 줄로 요약하면, 에이전트마다 RAG 파이프라인을 따로 만들 필요 없이 조직의 비즈니스 지식과 데이터 관계를 하나의 공유 그래프로 만들어 모든 에이전트가 함께 쓰고 함께 똑똑해지게 하는 서비스입니다.

기반 기술은 **Amazon Quick**이 이미 운영 중인 개인 지식 그래프 기술을 조직 전체로 확장한 것입니다(Quick이 매일 처리하는 요청 수백만 건의 그래프 기술을 재사용합니다). 발표 시점 기준 일부 기능(Feedback Loop 등)은 Public Preview 상태이며, 리전 가용성이 제한적입니다.

## 해결하는 문제


| 문제             | 설명                                                                     |
| -------------- | ---------------------------------------------------------------------- |
| 지식이 흩어져 있음     | 데이터는 여러 시스템에, 그 의미(용어·규칙·정책)는 문서·애플리케이션에 따로 존재하여 에이전트가 연결을 보지 못합니다.    |
| 지식이 금방 낡음      | 비즈니스 지식은 변하는데 대부분의 툴은 한 번 캡처하고 갱신하지 않습니다. 에이전트 간 학습 공유도 되지 않습니다.       |
| 과도한 접근 / 설명 부족 | 통제 없이는 에이전트가 봐서는 안 될 데이터까지 접근하고, 답변의 근거(출처)를 추적할 수 없어 운영 단계 진입이 어렵습니다. |


AWS Context는 에이전트가 공유하고 조직이 거버넌스하는 컨텍스트 그래프로 이 문제를 해결합니다.

## 핵심 개념 및 구성 요소


| 구성 요소                  | 역할                                                                                                               |
| ---------------------- | ---------------------------------------------------------------------------------------------------------------- |
| Agent Context          | 그래프를 담는 리소스입니다. 연결된 DB·문서·애플리케이션에서 자동으로 구축·갱신됩니다.                                                                |
| Context Graph          | 구조화 데이터(테이블/컬럼) + 온톨로지 기반 도메인 타입 + 비정형 데이터에서 추출한 엔티티·관계를 모두 연결합니다.                                               |
| Curation Policy (거버넌스) | 그래프에 적용되는 모든 변경은 ① 자동 적용 ② 전문가 리뷰 후 적용 ③ 폐기 중 하나로 처리됩니다.                                                         |
| Identity-aware (신원 인지) | 모든 요청은 호출자(사용자/에이전트)의 권한 범위 내 데이터만 반환합니다. 보안·컴플라이언스의 핵심입니다.                                                      |
| Feedback Loop          | 에이전트가 작업을 마치면 트레이스(`PutTrace` API)를 보내고, AWS Context가 분석해 재사용 가능한 지식·스킬로 승격합니다. 한 에이전트가 배운 것을 전체 조직 에이전트가 공유합니다. |


## 에이전트가 활용하는 4가지 방법

AWS Context는 MCP 도구 + API 형태로 노출되어, Amazon Bedrock AgentCore, AWS Quick, Strands Agents, Amazon EKS, Claude Code, Kiro 등 MCP 호환 프레임워크 어디서든 연결할 수 있습니다.


| 기능                     | 설명                                                                                        |
| ---------------------- | ----------------------------------------------------------------------------------------- |
| AgenticRetrieve        | 자연어 질문을 입력하면 그래프 검색·탐색을 알아서 수행하는 매니지드 루프입니다. 필요하면 원본 소스까지 조회해 출처(citation)가 붙은 답변을 반환합니다. |
| SearchAgentContext     | 요청과 관련된 엔티티를 찾습니다.                                                                        |
| TraverseAgentContext   | 검색 결과에서 연결된 엔티티로 관계를 따라갑니다(조인을 매번 새로 만들 필요가 없습니다).                                        |
| Data Query (저수준 MCP 툴) | 구조화 소스(DB)·비정형 소스(지식베이스)를 하나의 MCP 툴 셋으로 직접 쿼리합니다. 여러 소스를 조인·집계하는 cross-source SQL도 가능합니다. |


## 아키텍처

AWS Context 아키텍처는 4개의 수평 레이어로 구성됩니다. 요청은 위에서 아래로 흐르고, 거버넌스된 컨텍스트는 다시 위로 흘러 에이전트에 전달됩니다.

```
[Consumption]   Kiro, AWS Quick, Bedrock AgentCore, Strands, MCP 클라이언트 등
      ↓
[Interfaces]    Agentic Search API / MCP Tools / Bedrock AgentCore Gateway Target
      ↓
[AWS Context]   ingestion·extraction → 서브그래프 통합 → Curation Policy 적용 → 신원 기반 스코핑
      ↓
[Data Sources]  AWS Glue Data Catalog(S3 메타데이터), Aurora/RDS/Redshift/DynamoDB,
                Snowflake Horizon·Databricks Unity Catalog(서드파티),
                Bedrock Managed Knowledge Bases(SharePoint/OneDrive/Google Drive/Confluence)
```

데이터를 이동시키지 않고 메타데이터·문서만 인덱싱하며, 실제 데이터가 필요하면 원본 소스에 직접 쿼리합니다. 메타데이터는 **Apache Iceberg** 포맷으로 Amazon S3 Tables에 공개되어 Athena, Redshift, Spark 등으로도 직접 쿼리할 수 있습니다(락인 방지, 이식성 확보).

## 대표 사용 사례


| 사용 사례             | 예시                                                             |
| ----------------- | -------------------------------------------------------------- |
| 엔터프라이즈 지식 기반 응답   | 은행 어시스턴트가 계좌 이력과 수년치 정책 문서 속 규정을 연결해 고객이 몰랐던 수수료 면제 자격을 알려줍니다. |
| 멀티스텝 워크플로 자동화     | 제조업에서 부품 공급 지연 발생 시 영향받는 수리 주문·가동정지 일정을 전부 플래그 처리합니다.          |
| 설명 가능·감사 가능한 의사결정 | 보험 청구 승인 시 근거가 된 정책 조항·보증서를 정확히 인용하여 감사자가 단계별로 재현할 수 있습니다.     |
| 조직 전문지식 재사용       | IT 운영에서 새벽 장애 발생 시, 작년 동일 원인의 조치 이력을 찾아 적용합니다.                 |
| 부서 간 통합 질의        | 리테일에서 지역 매출 하락 원인을 판매·재고·프로모션 캘린더 연결로 설명합니다.                   |


## 대상 사용자

- **데이터 플랫폼 팀**: 소스 연결, 추론된 관계 검토·승격, 비즈니스 정의·스킬 부착, 사용 모니터링을 담당합니다.
- **데이터 스튜어드**: 용어집·분류 정의, 비즈니스 정의 중앙 거버넌스, 접근 정책 설정을 담당합니다.
- **에이전트 빌더**: API·MCP로 연결만 하면 런타임에 거버넌스된 관계를 바로 읽을 수 있어 앱마다 컨텍스트를 직접 엔지니어링할 필요가 없습니다.

## 관련 AWS 서비스

- **AWS Glue Data Catalog**: 구조화 소스(S3 등)의 메타데이터를 가져오는 기반입니다.
- **AWS Quick**: 같은 그래프 기술을 사용하는 상위 제품입니다. Quick 사용자는 AWS Context 활성화 시 조직 전체 그래프에 접근할 수 있습니다.
- **Amazon Neptune Analytics**: 그래프 저장·질의 엔진으로 연동됩니다.

## 코드 예제 — 데이터 넣기

AWS Context는 데이터를 직접 복사해서 넣는 게 아니라, 소스에 `Connection`을 만들고 그것을 `Agent Context`에 \*\*매핑(connectionMapping)\*\*해서 그래프를 구축합니다.

### ① 구조화 데이터 연결 (AWS Glue Data Catalog → S3 테이블)

```python
import boto3

context = boto3.client("context", region_name="us-east-1")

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

### ② 비구조화 데이터 연결 (문서·SharePoint·Confluence 등 → Bedrock Knowledge Base 경유)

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

### 방법 A. `SearchAgentContext` + `TraverseAgentContext` (저수준 — 직접 그래프 탐색)

```python
import boto3

client = boto3.client("context", region_name="us-east-1")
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

CLI로도 동일하게 호출할 수 있습니다.

```bash
aws context search-agent-context \
  --agent-context-id ac-1234567890abcdef \
  --query "customer orders" --search-type AUTO --max-results 10
```

### 방법 B. `AgenticRetrieve` / `AgenticRetrieveStream` (고수준 — 자연어 질문 하나로 끝)

가장 많이 사용하게 되는 방식입니다. 질문을 입력하면 검색·탐색·근거 인용까지 전부 알아서 처리합니다.

```python
import boto3
from botocore.config import Config

client = boto3.client(
    "context", region_name="us-east-1",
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

MCP 도구로도 동일한 기능을 노출하므로 Claude Code, Kiro 등에서 바로 사용할 수 있습니다.

```bash
claude mcp add agent-context \
  --env AWS_PROFILE=my-profile --env AWS_REGION=us-east-1 \
  -- uvx mcp-proxy-for-aws https://context-mcp.us-east-1.api.aws/mcp \
  --service context-mcp --region us-east-1
```

연결 후 Claude Code에서 자연어로 질문하면 `context___AgenticRetrieve` 툴이 자동으로 호출됩니다.

### 방법 C. `ExecuteSql` (직접 SQL — Glue 테이블 전용)

```python
response = client.execute_sql(
    agentContextId="ac-1234567890abcdef",
    connectionId="conn-0123456789abcdef",
    query={"sql": {
        "statement": 'SELECT "region", SUM("net_revenue") AS "revenue" '
                     'FROM "arn:aws:glue:us-east-1:111122223333:table/sales/orders" '
                     'GROUP BY "region" ORDER BY "revenue" DESC LIMIT 100',
        "tableArnList": ["arn:aws:glue:us-east-1:111122223333:table/sales/orders"],
    }},
)
print([c["name"] for c in response["columnMetadata"]])
for row in response["rows"]:
    print(row["values"])
```

식별자는 반드시 큰따옴표로 감싸야 하며 대소문자를 구분합니다. 테이블은 전체 ARN으로 지정하고 `tableArnList`에 모두 나열해야 합니다. 1회 쿼리 결과는 최대 50,000행, 쿼리당 30초 제한, 계정당 동시 2개 쿼리까지 가능합니다.

## API 선택 가이드


| 상황                                        | 추천 API                                      |
| ----------------------------------------- | ------------------------------------------- |
| 이 테이블·컬럼이 뭐가 있는지 찾고 싶을 때                  | `SearchAgentContext`                        |
| 이 엔티티와 연결된 다른 것을 조인 없이 보고 싶을 때            | `TraverseAgentContext`                      |
| 자연어 질문에 근거 있는 답을 받고 싶을 때 (여러 홉 필요)        | `AgenticRetrieve` / `AgenticRetrieveStream` |
| 직접 짠 SQL로 Glue 테이블만 정확히 질의하고 싶을 때         | `ExecuteSql`                                |
| Claude Code·Kiro 등 MCP 클라이언트에서 그냥 쓰고 싶을 때 | MCP 서버 연결 후 자연어로 질의 (내부적으로 위 API들을 호출)      |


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
- Caylent Blog: AWS Context: AWS's Automated Knowledge Graph for AI Agents
- AWS Machine Learning Blog: Context intelligence for your data and AI agents at scale