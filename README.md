# AWS Context — 에이전트용 지식 그래프 서비스

## 개요

**AWS Context**는 조직 내 흩어진 데이터(DB, 문서 등)의 관계를 자동으로 **지식 그래프(Conversation Map)**로 매핑하고, AI 에이전트가 런타임에 검색·탐색할 수 있게 하는 **거버넌스가 적용된 컨텍스트 레이어**입니다.

이 프로젝트는 Managed Knowledge Base(비정형 문서)와 `analytics-for-bus-schedule` Glue `businfo`(정형 버스 도착 데이터)를 하나의 **Agent Context**에 연결하고, FastAPI + React Agent UI와 **search-context MCP**(Skills over MCP / AgentCore Runtime)로 조회합니다. 에이전트마다 별도 RAG 파이프라인을 두지 않고, 공유 그래프 위에서 Search·Traverse·ExecuteSql·AgenticRetrieve를 사용합니다.

문서 경로는 **Documents UI**가 담당합니다. Managed KB Smart Parsing의 **한국어 OCR 한계**를 피하기 위해, 업로드 시 멀티모달로 OCR한 뒤 **markdown**을 KB 데이터 소스로 넣고, sidecar `metadata.json`에 **원본 파일 `original_url`**을 기록합니다. Context 조회 결과(Reference)에서는 markdown(검색·인용용)과 원본 문서(열람용)를 함께 보여 줍니다. 자세한 흐름은 [Documents → multimodal OCR → 원본 문서 표시](#documents--multimodal-ocr--원본-문서-표시)를 참고하세요.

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
9. [Ontology 적용](#ontology-적용)
10. [Documents → multimodal OCR → 원본 문서 표시](#documents--multimodal-ocr--원본-문서-표시)
11. [권한 제어와 신원 기반 접근 제한](#권한-제어와-신원-기반-접근-제한)
12. [설치 및 테스트 UI](#설치-및-테스트-ui)
13. [대표 사용 사례](#대표-사용-사례)
14. [대상 사용자](#대상-사용자)
15. [관련 AWS 서비스](#관련-aws-서비스)
16. [코드 예제 — 데이터 넣기](#코드-예제--데이터-넣기)
17. [코드 예제 — 검색하기](#코드-예제--검색하기)
18. [API 선택 가이드](#api-선택-가이드)
19. [참고 자료](#참고-자료)

## 시스템 아키텍처

```mermaid
flowchart TB
  subgraph UI["React SPA + FastAPI (application/server.py :8501)"]
    DOC[Documents 업로드 / Sync]
    CFG[Config / MCP / Skills]
    CHAT[Agent Chat SSE]
    REF[Reference: markdown + 원본 문서]
  end

  subgraph DocsPipe["Documents 전처리 (한국어 OCR 우회)"]
    OCR[pdf2text multimodal OCR]
    MD["markdown/ + .md.metadata.json<br/>original_url → docs/"]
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
    KC[KB Connection<br/>Managed KB]
    GRAPH[Context Graph<br/>ontology + entities]
  end

  subgraph Sources["Data Sources"]
    MKB[Bedrock Managed KB]
    GLUE[(Glue DB businfo)]
    PQ[businfo_parquet<br/>Athena CTAS snapshot]
    S3B[(S3 businfo-...)]
    S3DOC[("S3 {user}/documents/<br/>docs/ + markdown/")]
  end

  DOC --> OCR --> MD
  MD --> S3DOC
  S3DOC -->|KB DS: markdown/ only| MKB
  CHAT --> RLA --> MCPC --> SC
  MCPC --> KB
  SC -->|Runtime URL 있으면| SCR
  SC -->|없으면 로컬 stdio| AC
  SCR --> AC
  AC --> GC
  AC --> KC
  GC --> GRAPH
  KC --> GRAPH
  GC --> PQ
  PQ --> S3B
  GLUE --> S3B
  KC --> MKB
  SC -->|sources + original_url| REF
  CHAT --> REF
```

### 데이터 흐름 요약

| 경로 | 설명 |
|------|------|
| 문서 업로드(Documents) | 원본 → `docs/` 저장 + 멀티모달 OCR → `markdown/` + `{stem}.md.metadata.json`(`original_url`) → per-user KB data source sync |
| 문서 조회(Context) | KB Connection → `AgenticRetrieve` / Search → MCP가 `original_url` 복원 → UI Reference에 **markdown 링크 + [원본 문서]** |
| 버스 데이터(정형) | Firehose JSON `businfo` → installer가 Athena CTAS로 `businfo_parquet` → Glue Connection → `ExecuteSql` / Search |
| Agent UI | LangGraph가 `search-context` MCP 도구(`context_*`)를 호출해 Context API를 사용 |

원본 `businfo` 파이프라인은 **이 프로젝트가 만들지 않습니다**(사전 조건). Managed KB는 Documents sync가 per-user data source를 붙이거나, 기존 `rag-managed-kb`를 재사용할 수 있습니다. 문서 품질의 핵심은 **KB Smart Parsing에 맡기지 않고 Documents에서 먼저 markdown화**하는 점입니다.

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
| Docs S3 | `s3://storage-for-aws-context-262976740991-us-west-2/` — `{user}/documents/docs/`(원본) · `{user}/documents/markdown/`(KB 인제스트) |
| CloudFront (재사용) | `E3JDPI9KDXGKCH` (`https://d2o5dvd6brbwot.cloudfront.net`) — Reference·원본 PDF 공개 URL |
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
├── application/                 # 정식 Agent UI
│   ├── server.py
│   ├── api/
│   ├── web/                     # Documents 모달, Reference 렌더링
│   ├── services/
│   │   ├── documents_service.py # 업로드·OCR·markdown·metadata.json·S3
│   │   ├── documents_kb.py      # per-user KB data source (markdown/ prefix)
│   │   └── rag_service.py       # KB metadataAttributes 헬퍼
│   ├── documents/pdf2text.py    # PDF → 멀티모달 OCR → markdown
│   ├── viewer_html.py           # markdown 미리보기 HTML
│   ├── chat.py                  # Reference: markdown URL + original_url
│   ├── langgraph_agent.py       # 답변 말미 ### Reference / [원본 문서]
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
│   ├── context_client.py        # AgenticRetrieve 결과에서 original_url 복원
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

본 프로젝트의 비정형 문서는 위 Data Sources 레이어에 **미리 정제된 markdown**으로 들어갑니다. Managed KB가 스캔 PDF를 직접 OCR하지 않도록 Documents가 앞단에서 변환하고, Context 조회 UI는 KB 청크와 함께 **원본 파일**을 열어 볼 수 있게 합니다(다음 절).

## Ontology 적용

온톨로지는 Agent Context가 데이터에 적용하는 **공유 어휘**(클래스·관계·SHACL/OWL 규칙)입니다. 설정은 **얻기 → (필요하면 검토·게시) → Agent Context에 연결** 순서로 진행합니다.

자세한 절차·제한·API는 **[ontology.md](./ontology.md)**를 참고하세요.

### 확보 방법 3가지

| 방법 | 요약 | 상태 |
|------|------|------|
| **Built-in** | `data`(Glue 등 구조화), `enterprise` / `business-process`(Managed KB) | 항상 Published, 수정 불가 |
| **BYO** | OWL을 Turtle(`.ttl`)로 업로드 | 검증 통과 시 즉시 Published |
| **Induction** | 정책·용어집 등 문서로 초안 생성 | `DRAFT` → 검토 후 Publish |

### Agent Context 연결

Published 온톨로지는 두 경로로 씁니다.

1. **KB Data mapping** — 문서 엔티티 추출 시 클래스 타입 지정(Ingestion + Import). Managed KB당 온톨로지 최대 10개. 커스텀은 KB 연결에만 매핑 가능.
2. **Associate ontologies** — 커스텀 온톨로지를 import한 뒤 테이블·컬럼 **Grounding** 제안 생성·승인. Built-in은 Grounding에 사용 불가.

Import되면 Neptune Analytics 그래프에 용어·규칙이 반영되고, Agentic Retrieval이 질문의 온톨로지 용어에 대해 동의어·상하위·규칙 전문을 함께 활용합니다.

## Documents → multimodal OCR → 원본 문서 표시

### 왜 필요한가

Bedrock Managed Knowledge Base의 **Smart Parsing**은 스캔·이미지 위주 PDF, 특히 **한국어 OCR**에서 품질이 불안정합니다. 같은 KB 청크를 Context `AgenticRetrieve`와 Bedrock `Retrieve`가 공유하므로, Context를 붙인다고 OCR이 고쳐지지는 않습니다.

| 관측 | 설명 |
|------|------|
| 청크 동일 | Context와 Bedrock Retrieve는 같은 Managed KB 인덱스를 봄 |
| Smart Parsing 한계 | 이미지 PDF 한국어가 깨지면 그래프·인용도 같은 깨진 텍스트를 씀 |
| Glue SQL | `businfo_parquet` 등 구조화 경로는 OCR과 무관 |

대응: **Documents에서 업로드 시점에** Bedrock 멀티모달로 OCR → markdown을 KB에 넣고, 원본은 별도 보관 + metadata로 연결합니다.

### 업로드·동기화 흐름

```mermaid
sequenceDiagram
  actor User
  participant UI as Documents UI
  participant DS as documents_service
  participant OCR as pdf2text (multimodal)
  participant S3 as S3 documents/
  participant KB as Managed KB DS
  participant Ctx as Agent Context

  User->>UI: 파일 업로드 (PDF 등)
  UI->>DS: sync / parse
  DS->>S3: docs/{원본파일}
  DS->>OCR: PDF → 페이지 이미지 → Bedrock multimodal
  OCR-->>DS: markdown body
  DS->>S3: markdown/{stem}.md
  DS->>S3: markdown/{stem}.md.metadata.json (original_url)
  DS->>KB: StartIngestionJob (prefix: {user}/documents/markdown/)
  KB-->>Ctx: KB Connection 경유 그래프/청크 갱신
```

로컬·S3 레이아웃:

```
{user}/documents/
  docs/                              # 원본 (PDF 등) — 열람·다운로드용
  markdown/
    {stem}.md                        # KB가 인제스트하는 텍스트
    {stem}.md.metadata.json          # Bedrock KB sidecar metadata
  json/                              # 추출 메타(페이지 수, FMP 여부 등)
  document_list.json
```

`{stem}.md.metadata.json` 핵심 필드(요지):

```json
{
  "metadataAttributes": {
    "owner": { "value": { "type": "STRING_LIST", "stringListValue": ["user"] } },
    "original_url": {
      "value": {
        "type": "STRING",
        "stringValue": "s3://…/{user}/documents/docs/{원본파일명}"
      },
      "includeForEmbedding": false
    }
  }
}
```

- KB data source는 **`markdown/` prefix만** 봅니다 (`documents_kb.py` → `{project}-{user}-s3`).
- 원본 PDF는 임베딩 대상이 아니며, `original_url`로만 연결됩니다.
- Foundation Model Parser(멀티모달)는 Documents 설정(`documents_foundation_model_parser_enabled`)으로 켭니다. 끄면 pdfplumber/pypdf 고전 추출로 폴백합니다.
- 네이티브 `.md`/`.markdown`은 OCR 없이 그대로 `markdown/`에 등록합니다.

### 조회·표시 흐름

```mermaid
sequenceDiagram
  actor User
  participant Chat as Agent UI / LangGraph
  participant MCP as search-context
  participant CC as context_client
  participant Ctx as AWS Context API

  User->>Chat: 문서 관련 질문
  Chat->>MCP: context_agentic_retrieve / context_search
  MCP->>Ctx: AgenticRetrieve / Search
  Ctx-->>CC: retrievedContext + NODE attributes
  CC->>CC: NODE.attributes.original_url → DOCUMENT에 매핑
  CC-->>Chat: sources[{url=markdown, original_url=원본 s3://…}]
  Chat->>Chat: s3:// → CloudFront (sharing_url)
  Chat-->>User: 답변 + Reference (markdown + 원본 문서)
```

역할 분담:

| 단계 | 모듈 | 동작 |
|------|------|------|
| OCR·저장 | `application/services/documents_service.py`, `documents/pdf2text.py` | 원본·markdown·sidecar 생성 및 S3 업로드 |
| KB sync | `application/services/documents_kb.py` | per-user DS + ingestion |
| Context 조회 | `MCP/search-context/context_client.py` | 그래프 NODE의 `attributes.original_url`을 청크/citation에 부착 |
| UI Reference | `application/chat.py`, `langgraph_agent.py` | 주 링크 = markdown(검색 문서), 말미 `[원본 문서](…)` = PDF 등 |

Reference 한 줄 예:

```text
1. [error_code.md](https://…/markdown/error_code.md), …요약… [원본 문서](https://…/docs/error_code.pdf)
```

- **markdown 링크**: KB·Context가 실제로 본 텍스트(인용·미리보기).
- **원본 문서 링크**: 사용자가 스캔 PDF/오피스 원본을 그대로 확인. `s3://`는 `sharing_url`(CloudFront)로 변환합니다.

### 설계 요약

| 구분 | Managed KB Smart Parsing만 쓸 때 | Documents multimodal 경로 |
|------|----------------------------------|---------------------------|
| 인제스트 대상 | 원본 PDF를 KB가 직접 파싱 | OCR된 **markdown** |
| 한국어 스캔 PDF | 깨진 청크 → Context도 실패 | 업로드 시 멀티모달로 텍스트화 |
| 사용자 열람 | 청크/추출본 위주 | Reference에서 **원본 파일** 동시 제공 |
| 메타데이터 | (옵션) | `original_url`로 docs ↔ markdown 연결 |

구현 진입점: Documents UI → Sync → Agent Chat에서 `search-context`로 질의 → 답변 하단 Reference.

## 권한 제어와 신원 기반 접근 제한

AWS Context는 데이터를 Agent Context 안으로 복사해 자체 ACL을 두지 않습니다. **호출 시점의 신원**과 **원본 소스 권한**(Lake Formation / Managed KB 문서 ACL)으로 조회 결과를 스코핑합니다. “Context API를 호출할 수 있는가”와 “그 사용자가 원본 데이터를 볼 수 있는가”는 **별개 레이어**입니다.

공식 문서: [Governing access](https://docs.aws.amazon.com/context/latest/userguide/governing-access.html) · [User-level access with TIP](https://docs.aws.amazon.com/context/latest/userguide/identity-user-level-access.html) · [Pass user identity](https://docs.aws.amazon.com/context/latest/userguide/pass-user-identity-through-to-context.html)

### 1. 두 가지 거버넌스 (혼동 주의)

| 제어 | 하는 일 | 하지 않는 일 |
|------|---------|--------------|
| **IAM** (및 Agent Context 리소스 정책) | 사람·에이전트가 Context에 **도달**할 수 있는지, 어떤 API(`Search` / `ExecuteSql` 등)를 쓸 수 있는지 | 그래프에 무엇이 들어가는지 |
| **Curation Policy** | 그래프 **변경**을 자동 적용 / 리뷰 / 폐기로 심사 | 누가 조회할 수 있는지 |

관리자가 IAM으로 Context 접근을 줘도 curation 권한이 생기지는 않고, 반대로 curation 리뷰만으로 데이터 조회 권한이 생기지도 않습니다.

### 2. 조회 시 권한 평가 흐름

```
호출자 자격증명 (IAM 세션 ± TIP 사용자 신원)
        │
        ▼
① Agent Context API 인가
   context:SearchAgentContext / Traverse / AgenticRetrieve / ExecuteSql …
        │
        ▼
② Connection data access role assume
   context.amazonaws.com → sts:AssumeRole (+ sts:SetContext 로 사용자 신원 부착)
        │
        ▼
③ 소스별 필터
   Glue  → Lake Formation (사용자/그룹 또는 role 권한)
   KB    → 문서 ACL (이메일 매칭) / ACL 미수집 문서는 “공개”
```

요청을 서명하는 주체에게 해당 Context ARN에 대한 IAM 액션이 있어야 하고([Retrieving context](https://docs.aws.amazon.com/context/latest/userguide/retrieving-context.html)), Quick·AgentCore 등이 **사용자를 대신해** 호출할 때 TIP로 사용자 신원이 실리면 Context가 그 신원을 connection까지 전파합니다.

### 3. Connection 유형별 사용자 제한

| Connection | 신원 요구 | 접근 제한 |
|------------|-----------|-----------|
| **AWS Glue Data Catalog** | IAM Identity Center 또는 IAM federation 사용자 | **Lake Formation**이 사용자·그룹에 부여한 DB/테이블/컬럼·행 권한 |
| **Bedrock Managed Knowledge Base** | **이메일** (IdC primary email, 또는 federation Subject / `email` claim). Subject type은 `user` | 인제스트 시 crawl된 **문서 ACL**. ACL을 안 모은 문서는 Context를 호출할 수 있는 전원에게 공개 |
| **Databricks / Snowflake** | 사용자 신원 + 카탈로그 로그인 | 카탈로그 쪽 계정 권한 |

Trusted identity source: Agent Context와 **같은 계정의** IdC identity store / IAM IdP는 기본 신뢰. **다른 계정**이면 `CreateAgentContext` / `UpdateAgentContext`의 `trustedIdentitySources`에 ARN을 등록합니다.

### 4. Data access role vs caller credentials

Glue(및 동등) connection을 만들 때 읽기 방식을 고릅니다 ([Glue Data Catalog source](https://docs.aws.amazon.com/context/latest/userguide/glue-data-catalog-source.html)).

| 방식 | 설정 | 동작 |
|------|------|------|
| **Caller credentials** | `accessConfig` 생략 | 호출자 본인 IAM + Lake Formation으로 읽음 → 사용자별 제한에 유리 |
| **Data access role** | `accessConfig.iamRole.roleArn` | Context가 그 role로 모든 호출을 읽음. Quick 연동 시 권장. **생성 후 role 추가는 불가**(삭제 후 재생성) |

사용자 신원을 role 세션에 붙이려면 trust에 `sts:AssumeRole`과 함께 **`sts:SetContext`**가 필요합니다(레거시 TIP 등). 신원 부착이 실패해도 API가 항상 에러를 내지 않습니다.

- Glue: `AgenticRetrieve`는 소스 스킵, `ExecuteSql`은 **role의** Lake Formation 권한으로 실행
- KB: ACL이 없는(공개) 문서만 반환되는 등 **조용히 축소**

문서 권고: data access role에는 **모든 호출자가 봐도 되는 데이터만** 부여하고, Lake Formation의 `IAMAllowedPrincipals` 광역 권한은 사용자별 통제 전에 축소하세요.

### 5. Managed KB ACL을 켜려면

[Managed KB ACLs](https://docs.aws.amazon.com/context/latest/userguide/mkb-acls.html) · [Document ACLs](https://docs.aws.amazon.com/context/latest/userguide/unstructured-acls.html)

1. KB data source **생성 시** ACL 활성화 (이후 on/off 불가)
2. Agent Context에 KB connection
3. data access role(또는 caller)에 `bedrock:Retrieve`, `bedrock:GetDocumentContent`
4. role trust에 `sts:SetContext`
5. 호출 자격증명에 **사용자 신원(이메일 포함)** 전파 — 소스 ACL의 이메일이 같아야 함(별칭 해석 없음)

### 6. 본 프로젝트(`installer.py`)가 만드는 IAM

`create_iam_roles()`가 Glue/KB 각각 **ingestion** + **data-access** 역할을 만듭니다. 조회 경로의 핵심은 data-access role의 trust입니다.

**Glue / KB data access role trust** — Context 서비스가 assume 하고, TIP용 `sts:SetContext`를 허용:

```python
# installer.py — glue_access / kb_access 공통 패턴
{
    "Sid": "AllowAWSContextToAssumeRole",
    "Effect": "Allow",
    "Principal": {"Service": "context.amazonaws.com"},
    "Action": ["sts:AssumeRole", "sts:SetContext"],
    "Condition": {
        "StringEquals": {"aws:SourceAccount": account_id},
        "ArnLike": {
            "aws:SourceArn": f"arn:aws:context:{region}:{account_id}:*"
        },
    },
}
```

**Glue data access inline policy** — Catalog 메타데이터·S3 객체·Lake Formation 데이터 액세스:

```python
# installer.py — context-glue-data-access (요약)
Action: glue:GetDatabase|GetTable|GetPartition|…
Resource: catalog / database/{businfo} / table/{businfo}/*

Action: s3:ListBucket, s3:GetObject
Resource: arn:aws:s3:::{bucket}, …/*

Action: lakeformation:GetDataAccess
Resource: "*"
```

**KB data access inline policy** — Retrieve + 문서 ACL 검사용 `GetDocumentContent`:

```python
# installer.py — context-kb-data-access
Action: bedrock:Retrieve, bedrock:GetDocumentContent, bedrock:GetKnowledgeBase
Resource: {knowledge_base_arn}
```

Connection 생성 시 **공유 data access role**을 `accessConfig`로 고정합니다 (`businfo` DB로 scope 제한 + KB ARN):

```python
# installer.py — create_glue_connection / create_kb_connection
context.create_connection(
    ...,
    accessConfig={"iamRole": {"roleArn": roles["glue_access_role_arn"]}},  # 또는 kb_access
    ingestionConfig={"roleArn": roles["glue_ingestion_role_arn"]},
)
```

역할 ARN은 `config.json`의 `glue_access_role_arn`, `kb_access_role_arn` 등에 저장됩니다.

### 7. search-context MCP 호출 권한

AgentCore Runtime이 Context API를 호출할 때 쓰는 IAM은 `MCP/search-context/installer.py`의 `inline_policy_document()`입니다. **Context를 호출할 수 있는 권한(1차)**만 부여하며, 엔드유저 TIP는 포함하지 않습니다.

```python
# MCP/search-context/installer.py — ContextApis
"Action": [
    "context:GetAgentContext",
    "context:GetConnection",
    "context:SearchAgentContext",
    "context:TraverseAgentContext",
    "context:ExecuteSql",
    "context:AgenticRetrieve",
    "context:ListConnections",
],
"Resource": [agent_context_arn, glue_conn, kb_conn, …],
```

MCP 서버는 기본 자격증명으로 boto3 `context` 클라이언트를 만듭니다 (`context_client.py`). 즉 **서비스(SigV4) 세션**으로 Context를 치며, 현재 Agent UI → search-context 경로에는 **엔드유저 신원 전파(TIP)가 없습니다.**

```python
# MCP/search-context/context_client.py
def context_client(region: str | None = None):
    return boto3.client("context", region_name=region or …)
```

### 8. 현재 데모의 실제 접근 모델 vs 사용자별 제한

| 항목 | 본 프로젝트 현황 |
|------|------------------|
| API 호출 | search-context Runtime role이 Context API 허용 |
| 원본 읽기 | Glue/KB **공유** data access role (`accessConfig`) |
| TIP / IdC | **미연결** — 호출자마다 다른 Lake Formation·문서 ACL이 적용되지 않음 |
| 결과 | Context를 호출할 수 있으면 **role이 볼 수 있는 전체** `businfo`·KB 문서 범위 |

사용자별 제한을 켜려면 (문서 기준 체크리스트):

1. IAM Identity Center(또는 federation) + **Trusted Identity Propagation**으로 호출 세션에 사용자 신원 실기  
2. AgentCore / Quick 등 consumer가 그 신원을 Context까지 전달하는지 확인  
3. Glue: Lake Formation에서 사용자·그룹에 테이블 권한 부여 (`IAMAllowedPrincipals` 축소)  
4. KB: data source ACL crawl 활성화 + 신원에 소스와 동일한 이메일  
5. 필요 시 `trustedIdentitySources`에 타 계정 IdC/IdP ARN 등록  
6. data access role trust의 `sts:SetContext` 유지(본 installer는 이미 포함)

요약하면, installer는 **TIP를 받을 수 있는 role 골격(`sts:SetContext` + GetDocumentContent + Lake Formation)**까지는 맞춰 두었고, **엔드유저 신원 전달과 소스 ACL/LF 부여**는 아직 운영 설정 단계입니다.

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

### 4. Documents로 한국어 문서 넣기 (권장)

Managed KB Smart Parsing만으로 스캔·한국어 PDF를 넣으면 OCR이 깨질 수 있습니다. **Agent UI Documents**에서 업로드·Sync하면:

1. 멀티모달 OCR → `markdown/` 인제스트  
2. `metadata.json`의 `original_url`로 원본 `docs/` 연결  
3. Context 조회 Reference에 markdown + **[원본 문서]** 표시  

자세한 아키텍처·시퀀스는 [Documents → multimodal OCR → 원본 문서 표시](#documents--multimodal-ocr--원본-문서-표시)를 참고하세요. Smart Parsing 한계·재현 예시는 [`rag-managed-kb` README](../rag-managed-kb/README.md#bedrock-retrieve-vs-aws-context-agenticretrieve)에도 남아 있습니다.

## 대표 사용 사례

| 사용 사례 | 예시 |
|-----------|------|
| 엔터프라이즈 지식 기반 응답 | 은행 어시스턴트가 계좌 이력과 정책 문서 속 규정을 연결해 수수료 면제 자격을 알려줍니다. |
| 멀티스텝 워크플로 자동화 | 제조업에서 부품 공급 지연 시 영향받는 수리 주문·가동정지 일정을 플래그 처리합니다. |
| 설명 가능·감사 가능한 의사결정 | 보험 청구 승인 시 근거가 된 정책 조항·보증서를 정확히 인용합니다. |
| 조직 전문지식 재사용 | IT 운영에서 새벽 장애 시, 작년 동일 원인의 조치 이력을 찾아 적용합니다. |
| 부서 간 통합 질의 | 리테일에서 지역 매출 하락 원인을 판매·재고·프로모션 캘린더 연결로 설명합니다. |
| 본 프로젝트 데모 | Documents multimodal markdown + 원본 PDF Reference + 버스 도착(`businfo_parquet`)을 한 Agent Context에서 질의 |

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

- [Ontology 설정 가이드 (ontology.md)](./ontology.md) — Built-in / BYO / Induction, Grounding, 제한
- [What is AWS Context](https://docs.aws.amazon.com/context/latest/userguide/what-is-service.html)
- [Overview and value proposition](https://docs.aws.amazon.com/context/latest/userguide/what-is-overview.html)
- [Architecture layers and end-to-end flow](https://docs.aws.amazon.com/context/latest/userguide/how-it-works-architecture-flow.html)
- [Retrieving context](https://docs.aws.amazon.com/context/latest/userguide/retrieving-context.html)
- [Governing access](https://docs.aws.amazon.com/context/latest/userguide/governing-access.html)
- [User-level access with trusted identity propagation](https://docs.aws.amazon.com/context/latest/userguide/identity-user-level-access.html)
- [Pass user identity through to Context](https://docs.aws.amazon.com/context/latest/userguide/pass-user-identity-through-to-context.html)
- [Configure identity](https://docs.aws.amazon.com/context/latest/userguide/configure-identity.html)
- [Amazon Bedrock Managed Knowledge Bases ACLs](https://docs.aws.amazon.com/context/latest/userguide/mkb-acls.html)
- [Document ACLs from your connectors](https://docs.aws.amazon.com/context/latest/userguide/unstructured-acls.html)
- [AWS Glue tables and S3 tables](https://docs.aws.amazon.com/context/latest/userguide/glue-data-catalog-source.html)
- [Search and traverse an Agent context](https://docs.aws.amazon.com/context/latest/userguide/search-and-traverse.html)
- [Agentic retrieval](https://docs.aws.amazon.com/context/latest/userguide/agentic-retrieval.html)
- [Query tables with ExecuteSql](https://docs.aws.amazon.com/context/latest/userguide/query-tables-with-executesql.html)
- [Connecting data sources](https://docs.aws.amazon.com/context/latest/userguide/connecting-data-sources.html)
- [CreateAgentContext API Reference](https://docs.aws.amazon.com/context/latest/APIReference/API_CreateAgentContext.html)
- [`rag-managed-kb` README](../rag-managed-kb/README.md) — Managed KB / Smart Parsing / OCR 한계
- 본 README — [Documents multimodal OCR · original_url · 원본 문서 Reference](#documents--multimodal-ocr--원본-문서-표시)
- [`MCP/search-context/README.md`](MCP/search-context/README.md) — Skills over MCP 배포
- Caylent Blog: AWS Context: AWS's Automated Conversation Map for AI Agents
- AWS Machine Learning Blog: Context intelligence for your data and AI agents at scale

### Context Window Management

긴 대화·거대 도구 결과(문서 fetch 등)를 처리하기 위하여 [runtime_agent/langgraph/langgraph_agent.py](./application/langgraph_agent.py)는 **두 계층**으로 컨텍스트를 관리합니다. 도구 출력 크기를 제한하고, 토큰이 임계치 이상이면 Codex처럼 compaction을 수행합니다. checkpointer·UI의 전체 대화는 유지하고, **모델에 넣는 입력만** 줄입니다.

```text
call_model 파이프라인
  sanitize (Bedrock용)
    → Tool Result Cap          # Codex: ~10k tok, head+tail
    → thinking sanitize
    → Codex Compaction         # 토큰 90% 임계치 + handoff 요약
    → system + messages → LLM
```

| 계층 | 역할 | 기준 |
|------|------|------|
| **Tool Result Cap** | 개별 도구 출력 크기 억제 | **~10k tokens**, head+tail middle truncate, **LLM 요약 없음** |
| **Conversation Compaction** | 대화가 길어질 때 오래된 구간을 handoff 요약으로 접기 | tokens (window의 90%), Codex local 스타일 |

#### Tool Result Cap (Codex local)

Compaction만으로는 **한 턴 안의 거대 `ToolMessage`**(예: `web_fetch`의 `get_raw_text`, MCP 조회 JSON)를 막지 못합니다. OpenAI Codex와 같이 **토큰 예산 + 가운데 truncate(head+tail)** 로 자릅니다. **LLM으로 도구 결과를 요약하지 않습니다.**

참고: [Codex truncate.rs](https://github.com/openai/codex/blob/main/codex-rs/utils/string/src/truncate.rs), 기본 `tool_output_token_limit` ≈ 10,000 tokens.

**기본값**

| 항목 | 상수 | 값 |
|------|------|-----|
| 도구 결과 1개 | `TOOL_RESULT_MAX_TOKENS` | **10,000** tokens |
| 토큰 추정 | `approx_tokens_from_text` | UTF-8 bytes / 4 |
| 자르기 | `truncate_middle_with_token_budget` | head 50% + tail 50%, 가운데 삭제 |
| 턴 합산 budget | (없음) | Codex와 같이 **결과마다 독립** cap |

**초과 시 형태**

```text
Warning: truncated tool output (original token count: N)
<head>…M tokens truncated…<tail>
```

마커/`Warning` 헤더는 retained text 예산 바깥에 붙습니다(Codex와 동일).

**삽입 위치**

1. **`_action_node`** — `ToolNode.ainvoke` 직후, state/checkpointer에 넣기 **전** (`_cap_tool_node_result`)
2. **`call_model`** — Bedrock용 메시지 정규화 후 `cap_tool_messages` 재적용 (옛 체크포인트 방어)

UI/SSE의 `truncate_for_stream`(약 8k)과 **별개**입니다. `tool_call_id`는 유지됩니다.

```python
# runtime_agent/langgraph/langgraph_agent.py
TOOL_RESULT_MAX_TOKENS = 10_000

def truncate_middle_with_token_budget(content, *, max_tokens=10_000) -> str: ...
def cap_tool_messages(messages, *, per_result_max_tokens=10_000) -> list: ...
def _cap_tool_node_result(result) -> dict: ...
```

단위 테스트: [runtime_agent/langgraph/test_tool_result_cap.py](./application/test_tool_result_cap.py)  
(head+tail 보존, 결과별 독립 cap, 요약 헬퍼 부재, 뒤 턴 본문 보존)

#### Conversation Compaction (Codex local)

OpenAI Codex **로컬** compaction을 LangGraph/`call_model`에 맞게 이식했습니다. 대화가 모델 context window의 **약 90%**에 이르면 오래된 구간을 handoff 요약으로 접고, 최근 사용자 발화와 **현재 턴**만 자세히 남깁니다.

참고 모델: [Codex Book — Compaction](https://xjli1972.github.io/the-codex-book-public/ch08-compaction.html), [codex compact.rs](https://github.com/openai/codex/blob/main/codex-rs/core/src/compact.rs)

**기본값**

| 항목 | 상수 | 값 |
|------|------|-----|
| 트리거 | `COMPACTION_TRIGGER_FRACTION` | context window의 **90%** |
| Hard cap | `COMPACTION_HARD_FRACTION` | **95%** (초과 시 retain user 예산 축소) |
| 최근 user 유지 | `COMPACTION_RETAIN_USER_TOKENS` | **20,000** tokens (newest-first) |
| 토큰 추정 | `approx_tokens_from_text` | UTF-8 bytes / 4 (Codex `APPROX_BYTES_PER_TOKEN`) |
| 요약 목표 | `COMPACTION_SUMMARY_TARGET_CHARS` | **8,000** chars |
| 기본 window | `COMPACTION_DEFAULT_CONTEXT_WINDOW` | **200,000** |

`get_model_context_window(model_id, model_type)`가 모델별로 window를 고릅니다. 예: Claude 1M급 ID → 1,000,000, OpenAI/GPT → 272,000, Nova/Ergo → 300,000, 그 외 → 200,000.

**State 필드** (모델 입력용 메타; UI 메시지 삭제 아님)

| 필드 | 의미 |
|------|------|
| `conversation_summary` | 지금까지 접힌 구간의 handoff 요약 텍스트 |
| `conversation_summary_through` | `messages`에서 이미 요약에 포함된 선두 인덱스 (증분 요약용) |

**모델 입력 레이아웃 (compaction 후)**

1. `[conversation summary]` — Codex식 checkpoint (Progress/Decisions, Constraints, Next steps, Critical data)
2. 최근 **HumanMessage**들 — ≤20k tokens, newest-first. 오래된 assistant/tool 본문은 verbatim으로 두지 않고 요약에 흡수
3. **마지막 HumanMessage → 끝까지** (`current_turn_tail`) — 해당 턴의 `AIMessage` / `ToolMessage` 쌍을 **그대로** 유지

3번은 Codex 원본(최근 user만 유지)과 다른 **필수 적응**입니다. Bedrock/LangGraph는 미해결 `tool_calls`↔`ToolMessage` 쌍이 필요하므로, 방금 받은 `use-context` 등 현재 턴 도구 결과를 요약만으로 대체하면 API 오류나 “본문을 못 봤다” 응답이 납니다.

**동작 단계**

1. `estimate_model_input_tokens` — 가능하면 최근 `AIMessage.usage_metadata`를 앵커로 쓰고, 그 이후 메시지만 bytes/4로 가산. 없으면 summary + uncovered tail을 bytes/4로 추정.
2. `tokens <= 90% * window` — 추가 compact 없이, 이미 요약이 있으면 `summary + retained users + tail` 뷰 유지.
3. 초과 시 — `conversation_summary_through`부터 **마지막 Human 직전**까지를 `summarize_conversation_segment`로 증분 요약.
4. `_retain_recent_user_messages` — 마지막 Human 이전의 실제 사용자 발화를 newest-first로 최대 20k tokens 복원.
5. `through`를 마지막 Human 인덱스로 갱신해 다음 호출에서 같은 구간을 재요약하지 않음.
6. 요약 실패 시 — 새 summary 없이 retained users + current-turn tail만 유지 (fallback).
7. 뷰가 95% hard cap을 넘으면 retain user 예산을 줄여 재구성.

```python
# runtime_agent/langgraph/langgraph_agent.py
COMPACTION_TRIGGER_FRACTION = 0.90
COMPACTION_HARD_FRACTION = 0.95
COMPACTION_RETAIN_USER_TOKENS = 20_000

def approx_tokens_from_text(text) -> int: ...
def get_model_context_window(model_id=None, model_type=None) -> int: ...
def estimate_model_input_tokens(messages, *, prior_summary="", prior_through=0) -> int: ...
def compact_messages_for_model(messages, *, prior_summary="", prior_through=0, context_window=...) -> tuple[list, str, int]: ...
def summarize_conversation_segment(messages, *, prior_summary="", target_chars=...) -> str | None: ...
```

단위 테스트: [runtime_agent/langgraph/test_conversation_compaction.py](./application/test_conversation_compaction.py)  
(트리거 미달 no-op, current-turn tool pair 보존, 증분 요약, fallback, retain user 예산, window 분기)

**Session Storage와의 관계**

- checkpointer(SQLite)에는 **전체 대화 이력**이 남습니다. Codex처럼 `replace_compacted_history`로 UI/롤아웃을 물리 교체하지 않습니다.
- compaction·cap은 LLM 컨텍스트 관리용이며, 화면 타임라인의 tool 결과 표시와는 별개입니다(SSE는 별도 truncate).

**CloudWatch 로그 키워드**

| 로그 | 의미 |
|------|------|
| `tool result truncated (codex middle):` | Tool Result Cap (head+tail) 적용 |
| `compacted conversation (codex-local):` | 대화 요약 성공 후 모델 뷰 재구성 |
| `compaction fallback without new summary (codex-local):` | 대화 요약 실패, users+tail만 유지 |

#### 두 계층의 관계 / 업계 대비

| 보호 | 무엇을 줄이는가 | 무엇을 못 막는가 |
|------|-----------------|------------------|
| Tool Result Cap (Codex middle) | **개별** tool 결과 크기 (~10k tok) | 오래된 대화 턴 자체 |
| Conversation Compaction | 오래된 **대화** (요약 + 최근 user) | 한 턴 안의 거대 tool 결과 |

**정상 구성 = Tool Result Cap + Codex Compaction.** 둘 다 `call_model` 경로에서 순서대로 동작합니다. 도구 결과에는 LLM 요약을 쓰지 않고, 대화가 길어질 때만 compaction 요약을 씁니다.

| | Codex (참고) | aws-context (현재) |
|--|--------------|---------------------|
| 대화 압축 트리거 | window **90%** tokens | 동일 |
| 대화 압축 후 유지 | 최근 user ≤20k tok + summary | 동일 + **current-turn tail** (Bedrock용) |
| Tool 출력 | ~10k tok, **head+tail**, 요약 없음 | **동일** |
| History | compaction 시 세션 history 교체 가능 | checkpointer/UI **유지**, 모델 뷰만 압축 |

## Context Graph

아래와 같이 Glue와 Managed Knowledge Base의 검색시 Graph를 활용합니다.

<img width="1057" height="691" alt="image" src="https://github.com/user-attachments/assets/ef66567f-cc95-4ac8-bde4-cb08867be112" />
