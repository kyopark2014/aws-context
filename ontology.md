# AWS Context — Ontology 설정 가이드

온톨로지는 Agent Context가 연결된 데이터에 적용하는 **공유 어휘**입니다. 비즈니스 개념(클래스), 관계, 제약 규칙(SHACL·OWL 등)을 정의하며, Agentic Retrieval이 용어·규칙을 함께 활용해 답변합니다.

설정은 **얻기 → (필요하면 검토·게시) → Agent Context에 연결** 순서로 진행합니다. 본 문서는 [Defining ontologies](https://docs.aws.amazon.com/context/latest/userguide/defining-ontologies.html) 장을 기준으로 정리했습니다.

## 목차

1. [전체 흐름](#1-전체-흐름)
2. [온톨로지를 얻는 3가지 방법](#2-온톨로지를-얻는-3가지-방법)
3. [Built-in 온톨로지](#3-built-in-온톨로지)
4. [BYO: .ttl 파일 업로드](#4-byo-ttl-파일-업로드)
5. [Induction: 문서로 초안 생성](#5-induction-문서로-초안-생성)
6. [Agent Context에 적용하기](#6-agent-context에-적용하기)
7. [설정 후 동작](#7-설정-후-동작)
8. [업로드 제한](#8-업로드-제한)
9. [프로젝트 참고](#9-프로젝트-참고)
10. [참고 문서](#10-참고-문서)

---

## 1. 전체 흐름

```mermaid
flowchart TD
    A[온톨로지 확보] --> A1[① Built-in 사용]
    A --> A2[② BYO: .ttl 업로드]
    A --> A3[③ Induction: 문서로 초안 생성]
    A3 --> R[초안 검토·편집 후 Publish]
    A1 --> P[Published 상태]
    A2 --> P
    R --> P
    P --> M1[KB 연결 매핑 시 선택<br/>= Ingestion + Import]
    P --> M2[Associate ontologies<br/>= 테이블 Grounding]
    M1 --> G[Agent Context 그래프에 반영<br/>Neptune Analytics]
    M2 --> G
    G --> Q[Agentic Retrieval에서 용어·규칙 활용]
```

커스텀 온톨로지는 Agent Context에 **네 지점**으로 들어갑니다 ([Entry points at a glance](https://docs.aws.amazon.com/context/latest/userguide/ontology-entry-points.html)).

| 진입점 | 역할 |
| --- | --- |
| **Induction** | 문서로 초안 생성. Publish 전까지 Agent Context는 변하지 않음 |
| **Ingestion (Data mapping)** | KB 연결 매핑 시 온톨로지 선택 → 문서에서 엔티티 추출·타입 지정 |
| **Import** | 클래스·속성·관계·규칙이 Neptune Analytics 그래프 노드·엣지로 들어감 |
| **Retrieval** | 질문에 온톨로지 용어가 나오면 규칙·동의어·상하위 관계를 에이전트에 전달 |

한 진입점만 써도 됩니다. 예: 테이블 Grounding만 하고 문서 추출에는 쓰지 않을 수 있습니다.

---

## 2. 온톨로지를 얻는 3가지 방법

| 방법 | 설명 | 상태 |
| --- | --- | --- |
| **① Built-in** | AWS가 제공하는 3종(`data`, `enterprise`, `business-process`)을 그대로 사용 | 항상 Published. 수정·삭제·다운로드 불가 |
| **② Bring your own (BYO)** | 이미 관리하는 OWL 온톨로지를 Turtle(`.ttl`)로 업로드 | 검증 통과 시 초안 없이 바로 Published |
| **③ Induction** | 정책서·용어집·명세서 등을 읽고 초안 생성 (콘솔: *generating*) | 처음은 `DRAFT`. 검토 후 Publish해야 사용 가능 |

---

## 3. Built-in 온톨로지

| Ontology | API ID | 모델링 대상 | 주로 쓰는 Connection |
| --- | --- | --- | --- |
| **Data** | `data` | 카탈로그·DB·테이블·컬럼, 비즈니스 메타데이터, lineage | Glue, Snowflake, Databricks Unity Catalog |
| **Enterprise** | `enterprise` | 사람·조직·소유·의사결정·사건 등 문서가 말하는 업무 | Bedrock Managed Knowledge Base |
| **Business Process** | `business-process` | 워크플로·절차·작업·규칙·의사결정 근거 | Bedrock Managed Knowledge Base |

- 구조화 소스는 **Data** 온톨로지로 스키마를 인제스트합니다.
- Bedrock Managed KB 연결에는 온톨로지를 **최대 10개**까지 고를 수 있습니다. Enterprise, Business Process, **내가 Publish한 커스텀**을 섞을 수 있습니다.
- Built-in은 공통 엔티티 타입(비즈니스 개념, 메트릭, 질문 패턴, 검증된 SQL 예 등)을 공유해, 서로 다른 온톨로지에서 나온 엔티티가 한 Agent Context에서 연결됩니다.
- Built-in을 Induction의 template으로 확장할 수 **없습니다**.

---

## 4. BYO: .ttl 파일 업로드

조직이 이미 Protégé 등으로 OWL 온톨로지를 관리하거나, schema.org·산업 표준 어휘를 그대로(또는 확장해) 쓸 때 사용합니다. 검증을 통과하면 **즉시 Published**되며 draft 단계는 없습니다.

### 파일 준비 규칙

- `owl:Class` 또는 `rdfs:Class`로 클래스를 **1개 이상** 선언합니다.
- 속성마다 `rdfs:domain`(또는 `schema:domainIncludes`)을 지정합니다.
- **한 파일**에 모든 용어를 담습니다. `owl:imports`를 쓴 파일은 업로드할 수 없습니다.
- 소유한 네임스페이스를 쓰고, 클래스·속성 이름은 중복되지 않게 합니다.
- 각 클래스에 `customerId`나 `id` 같은 **식별 속성**을 둡니다. 없으면 `id`가 자동 추가되며, 이 ID는 업로드 후 바꿀 수 없습니다.

### 품질을 높이는 팁 (Retrieval 친화)

- `IC01`보다 `InsuranceClaim`처럼 **실제 질문에 쓰이는 이름**을 씁니다.
- `rdfs:comment`나 `skos:definition`으로 정의를 쓰고, 약어·별칭도 함께 적습니다. (`rdfs:label`, `skos:prefLabel`, `skos:altLabel`은 질문에서 용어를 인식하는 데 도움)
- 관련 용어는 표준 술어로 연결합니다.
  - `owl:equivalentClass` / `owl:equivalentProperty` / `owl:sameAs` / `skos:exactMatch`: 동의어
  - `skos:closeMatch`: 서로 대체 가능
  - `dcterms:replaces` / `dcterms:isReplacedBy`: 이름이 바뀐 용어
  - `rdfs:subClassOf` / `rdfs:subPropertyOf` / `skos:broader` / `skos:narrower`: 상하위
- 비즈니스 규칙은 해당 클래스에 **SHACL shape** 또는 **OWL restriction**으로 씁니다. 질문에 그 용어가 나오면 검색 에이전트가 규칙 전문을 함께 받습니다.
- 온톨로지 하나는 **한 업무 영역**에 집중시킵니다.
- 온톨로지 노드에는 문서 ACL이 없습니다. **일부 사용자만 볼 정보**는 온톨로지에 넣지 마세요.

### 콘솔에서 업로드

1. **Ontologies** 페이지에서 **Import ontology**를 선택합니다.
2. 이름과 설명(선택)을 입력하고 `.ttl` 파일을 선택합니다.
3. 태그(선택)를 추가한 뒤 **Import**를 선택합니다.

### API로 업로드

```text
CreateOntology
  clientToken:  <고유 토큰>   # 1~64자, 공백 없음 (SDK/CLI는 자동 생성)
  name:         Claims ontology
  sourceFormat: TURTLE
  source:       <.ttl 파일 내용>
  description:  <선택>
```

응답에 `id`, `arn`, 경고(`validationIssues`)가 들어옵니다.

Publish된 온톨로지의 **클래스·관계**를 바꾸려면 새 Induction(해당 온톨로지를 template으로)을 돌리거나, 편집본을 **새 온톨로지**로 다시 업로드합니다. 이름·설명만 `UpdateOntology`로 수정할 수 있습니다.

---

## 5. Induction: 문서로 초안 생성

정책·명세서·용어집·프로세스 설명 등 **문서만 있고 정식 온톨로지가 없을 때** 사용합니다. 결과는 항상 **새 온톨로지**이며, template을 써도 기존 Agent Context는 바뀌지 않습니다.

### 입력

| 입력 | 필수 | 설명 |
| --- | --- | --- |
| 문서 | 예 | 1개 이상. Connection에서 읽지 않고 Induction 요청 시 직접 제공 |
| Template ontology | 아니오 | 이미 Publish한 **커스텀** 온톨로지 (`seedOntologyId`). Built-in 불가 |
| Prompt | 아니오 | 집중할 개념 안내 (콘솔: Requirements) |

지원 `contentType`: `PDF`, `TXT`, `MARKDOWN`, `CSV`, `JSON`, `YAML`, `DOC`, `DOCX`, `HTML`  
문서 수 1~100, 문서 합계·개별 최대 10 MiB. 스캔 PDF는 OCR이 없어 텍스트가 비면 건너뜁니다.

### 절차

1. 문서(및 선택적으로 template·prompt)를 고릅니다.
2. Induction을 시작합니다. 백그라운드에서 실행되며 진행 상황을 모니터링할 수 있습니다.
3. 결과는 `DRAFT` 온톨로지입니다. Graph/Entities 뷰로 검토하고, 필요하면 TTL을 내려받아 편집합니다.
4. **Publish**합니다.
   - 콘솔: Ontologies → induction 열기 → **Publish**
   - API:

```text
UpdateOntology
  ontologyId: <draft ontologyId>
  revisionId: <현재 revisionId>
  status:     PUBLISHED
```

### Publish 이후 제약

- Publish하면 버전 **1.0.0**이 되고, `DRAFT`로 되돌릴 수 없습니다.
- 클래스·관계를 바꾸려면 그 온톨로지를 **template으로 새 Induction**을 돌린 뒤 새 온톨로지를 Publish합니다.
- 이름·설명만 `UpdateOntology`로 수정할 수 있습니다.

---

## 6. Agent Context에 적용하기

Published 온톨로지는 아래 두 경로로 연결합니다.

### (a) Knowledge Base 연결 매핑 (Data mapping) — Ingestion + Import

- 문서에서 엔티티를 추출할 때 온톨로지 클래스로 타입을 지정합니다. 각 엔티티는 해당 클래스 노드가 되고, 출처 문서와 연결됩니다.
- Bedrock Managed KB 연결: 온톨로지 **최대 10개** (Enterprise, Business Process, 커스텀 혼합 가능).
- **커스텀 온톨로지는 KB 연결에서만** 매핑에 쓸 수 있습니다. Glue 등 카탈로그 연결은 Built-in **Data**로 처리됩니다.
- KB 매핑에 온톨로지를 고르면 해당 커스텀 온톨로지가 Agent Context로 **Import**됩니다.

### (b) 구조화 데이터 Grounding — Associate ontologies

카탈로그 테이블·컬럼을 온톨로지 클래스에 연결하는 제안(Grounding)을 시작합니다. Built-in은 Grounding에 쓸 수 **없습니다**. Publish된 **커스텀**만 가능합니다.

**콘솔**

1. **Agent context** → 내 Agent Context
2. **Actions** → **Customize context**
3. **Associate ontologies** 카드 → 온톨로지 선택 → **Associate ontologies**
4. **Curation** 탭의 *Customization tasks*에서 진행 상황 확인 (타입: Ontology association)

목록에는 Publish된 커스텀만 나오며, 이미 associate된 온톨로지도 목록에 남을 수 있습니다. 동일 온톨로지를 같은 Agent Context에 **한 번만** import할 수 있습니다 (`ONTOLOGY_ALREADY_IMPORTED`).

**API**

```text
StartTask
  agentContextId: <agent-context-id>
  inputConfiguration:
    importOntology:
      ontologies:
        - ontologyId: <ontology-id>   # 1~10개, 나열한 순서대로 import
          # ontologyVersion: 1.0.0    # 선택. 생략 시 기본 버전
  accessControlConfig:
    accessControlList:
      - access: ALLOW
        principalId: "*"
  # description, clientToken 선택

GetTask
  agentContextId: <agent-context-id>
  taskId: <task-id>
```

| `GetTask` status | 의미 |
| --- | --- |
| `PENDING` | 대기 |
| `IN_PROGRESS` | import 중 |
| `COMPLETED` | 전부 import 성공 |
| `FAILED` | 중단 또는 일부 실패 (`statusReasonCode` / `statusMessage`) |
| `CANCELLING` / `CANCELLED` | 취소 중 / 취소됨 |

`COMPLETED`, `FAILED`, `CANCELLED`가 최종 상태입니다. 일부만 성공해도 `FAILED`일 수 있습니다.

### Curation 정책과 승인

- 기본 정책이면 import가 **바로 적용**될 수 있습니다.
- 검토 대기면 제안이 `PENDING_REVIEW`로 잡힙니다.

```text
ListCurationProposals
  agentContextId: <agent-context-id>
  status: PENDING_REVIEW

AcceptCurationProposal
  agentContextId: <agent-context-id>
  curationProposalId: <proposal-id>
  revisionId: <revision-id>
```

- import 제안: `generatedBy` = `IMPORT_ONTOLOGY_TASK`
- import 적용 후 Grounding이 돌면: `generatedBy` = `ONTOLOGY_GROUNDING` 제안이 Curation 탭에 올라옵니다. 검토 후 승인합니다.
- 대용량 카탈로그는 Grounding 제안이 **배치로** 도착할 수 있습니다.

---

## 7. 설정 후 동작

- Import된 커스텀 온톨로지의 클래스·속성·관계·규칙은 Neptune Analytics 그래프의 노드·엣지가 되고, 용어는 이름·정의로 검색 가능합니다.
- Built-in은 추출 엔티티를 **타입**하는 데 쓰이며, 커스텀처럼 용어 노드로 Import되지는 않습니다.
- Agentic Retrieval에서 질문에 온톨로지 용어(및 label)가 나오면 에이전트에 다음이 함께 전달됩니다.
  - 해당 용어의 **규칙 전문**(SHACL, OWL restriction, 상속 규칙 등 — 부모 최대 3단계)
  - 표준 링크로 연결된 **동의어·개명·상하위** 의미
- 에이전트는 테이블명뿐 아니라 **비즈니스 개념 → Grounding된 테이블** 경로로 데이터를 찾을 수 있습니다.

---

## 8. 업로드 제한

[Limits for an uploaded ontology](https://docs.aws.amazon.com/context/latest/userguide/ontology-byo-limits.html)

### Agent Context에서 사용

| 항목 | 최대 |
| --- | --- |
| 파일 크기 | 2 MB |
| 클래스 | 2,048 |
| 클래스당 속성(상속 포함) | 128 |
| 온톨로지 전체 속성 | 7,952 |
| 트리플(statements) | 200,000 |
| IRI 길이 | 1,024자 |
| 계정당 온톨로지 | 400 |

### Bedrock Managed KB 문서 추출 매핑에도 쓸 때 (더 엄격)

| 항목 | 최대 |
| --- | --- |
| 파일 크기 | 400 KB |
| 클래스 | 128 |
| 클래스당 속성(상속 포함) | 49 |
| 온톨로지 전체 속성 | 2,000 |

초과 시에도 Agent Context용으로는 업로드·사용이 가능하지만, `MAPPING_LIMITS_EXCEEDED` 경고가 뜨고 KB 연결 매핑에는 쓸 수 없습니다. Induction **template**으로 쓰려면 소스도 **400 KB 이하**여야 합니다.

IAM(Ontology owner policy) 상세는 [Ontology owner policy](https://docs.aws.amazon.com/context/latest/userguide/security-iam.html) 관련 문서를 확인하세요.

---

## 9. 프로젝트 참고

현재 Agent Context(`ac-9f0d81c2…`)에 "Ontology Learning", "Context Ontology Accelerator" 같은 노드가 보이면, vault의 `AI/Knowledge Graph/Ontology.md`, `AWS COA (Context Ontology Accelerator).md` 노트가 KB로 수집되어 **엔티티로 추출된 것**일 가능성이 큽니다. 이는 커스텀 온톨로지 Import와는 별개입니다.

커스텀 온톨로지를 쓰려면 위 절차대로 `.ttl` 업로드 또는 Induction → Publish 후, KB 매핑 및/또는 **Associate ontologies**로 Agent Context에 연결해야 합니다.

---

## 10. 참고 문서

- [Defining ontologies](https://docs.aws.amazon.com/context/latest/userguide/defining-ontologies.html)
- [Entry points at a glance](https://docs.aws.amazon.com/context/latest/userguide/ontology-entry-points.html)
- [Built-in ontologies](https://docs.aws.amazon.com/context/latest/userguide/ontology-built-in.html)
- [Bring your own ontology](https://docs.aws.amazon.com/context/latest/userguide/ontology-byo.html)
- [Limits for an uploaded ontology](https://docs.aws.amazon.com/context/latest/userguide/ontology-byo-limits.html)
- [Induce an ontology from documents](https://docs.aws.amazon.com/context/latest/userguide/ontology-induce.html)
- [Choose documents, a template ontology, and a prompt](https://docs.aws.amazon.com/context/latest/userguide/ontology-induce-inputs.html)
- [Publish a draft ontology](https://docs.aws.amazon.com/context/latest/userguide/ontology-draft-publish.html)
- [Start grounding by associating an ontology](https://docs.aws.amazon.com/context/latest/userguide/ontology-grounding-start.html)
- [How a custom ontology is used in agentic retrieval](https://docs.aws.amazon.com/context/latest/userguide/agentic-retrieval-custom-ontology.html)
