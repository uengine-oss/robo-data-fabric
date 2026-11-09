# ROBO Data Fabric

Robo 플랫폼에서 **실제 운영 데이터베이스에 닿는 유일한 경계**입니다. 데이터소스 연결을
등록·검증·삭제하고, MindsDB를 통해 대상 DB에 **읽기 전용** SQL을 실행하며, 테이블 목록·스키마·
샘플 행을 제공합니다.

접속 비밀번호는 어디에도 저장하지 않습니다 — 요청에서 MindsDB 등록으로만 흘러가고, registry와
API 응답, 애플리케이션 로그에는 비밀정보가 들어가지 않습니다.

---

## 목차

1. [무엇을 하는 서비스인가](#1-무엇을-하는-서비스인가)
2. [시스템 안에서의 위치](#2-시스템-안에서의-위치)
3. [보안 설계](#3-보안-설계)
4. [아키텍처](#4-아키텍처)
5. [데이터소스 등록 흐름](#5-데이터소스-등록-흐름)
6. [쿼리 실행 흐름](#6-쿼리-실행-흐름)
7. [읽기 전용 SQL 정책](#7-읽기-전용-sql-정책)
8. [registry 그래프](#8-registry-그래프)
9. [API](#9-api)
10. [MindsDB 연동 계약](#10-mindsdb-연동-계약)
11. [설정](#11-설정)
12. [프로젝트 구조](#12-프로젝트-구조)
13. [실행](#13-실행)
14. [테스트](#14-테스트)
15. [문제 해결](#15-문제-해결)

---

## 1. 무엇을 하는 서비스인가

| 책임 | 내용 |
|---|---|
| **연결 registry** | 데이터소스 이름·엔진·호스트 등 **비밀이 아닌 식별 정보**를 Neo4j에 저장 |
| **연결 검증** | credential을 저장하지 않고 임시 커넥터로 실제 접속 가능 여부를 확인 |
| **읽기 전용 쿼리** | 단일 `SELECT`/`WITH` 문만 허용하고 행 수를 강제로 제한해 MindsDB로 위임 |
| **테이블 브라우징** | 테이블 목록, 컬럼 스키마, 샘플 행 |
| **보상 트랜잭션** | MindsDB 커넥터와 registry 노드를 하나의 작업으로 묶고, 부분 실패 시 정리 |

이 서비스가 **하지 않는 일** — 메타데이터를 Neo4j의 Schema/Table/Column으로 추출·적재하지
않고(그건 Analyzer와 Catalog의 일), 검색·보강·리니지를 제공하지 않으며, 쓰기 SQL을 실행하지
않고, 대상 DB에 직접 커넥션을 열지 않습니다(전량 MindsDB 경유).
materialized table · model · job · knowledge-base 엔드포인트도 제공하지 않습니다.

별도의 웹 프론트엔드가 없습니다 — 중앙 `robo-data-frontend`가 이 API를 사용합니다.

---

## 2. 시스템 안에서의 위치

```mermaid
flowchart LR
    FE[robo-data-frontend]
    GW[api-gateway<br/>:9000]
    CAT[robo-data-catalog<br/>:5503]
    EL[robo-architect<br/>Electron]

    FAB[robo-data-fabric<br/>:8404]

    MDB[MindsDB<br/>:47334]
    N4[(Neo4j<br/>DataSource registry)]
    DB1[(PostgreSQL)]
    DB2[(MySQL · Oracle · …)]

    FE --> GW
    GW -->|/data-fabric/** · /api/gateway/data-fabric/**| FAB
    CAT -->|POST /api/query<br/>GET /api/query/status| FAB
    EL -.->|X-Neo4j-* 헤더| FAB

    FAB --> N4
    FAB -->|/api/sql/query · /api/databases/| MDB
    MDB --> DB1
    MDB --> DB2
```

| 상대 | 방향 | 내용 |
|---|---|---|
| `api-gateway` | 인바운드 | `/data-fabric/**`와 `/api/gateway/data-fabric/**`가 이 서비스로 라우팅됩니다 |
| `robo-data-catalog` | 인바운드 (**게이트웨이 미경유**) | 설명 보강·FK 추론·샘플 컨텍스트에서 `POST /api/query`, `GET /api/query/status`를 직접 호출합니다 |
| `robo-data-frontend` | 게이트웨이 경유 | 데이터소스 등록·목록·테이블 탐색 UI |
| `robo-architect` (Electron) | 인바운드 | `X-Neo4j-*` 헤더로 요청별 registry DB 선택(옵션이 켜져 있을 때만) |
| `MindsDB` | 아웃바운드 | 커넥터 관리와 SQL 실행 |
| `Neo4j` | 아웃바운드 | `graph_owner="data-fabric"`인 `DataSource` 노드만 |
| `antlr-code-parser` · `robo-data-analyzer` | 없음 | 이 저장소가 직접 호출하는 코드가 없습니다 |

---

## 3. 보안 설계

```mermaid
flowchart LR
    REQ["요청 parameters<br/>host · port · database<br/>user · password"] --> RW["network_rewrite<br/>mindsdb_parameters()"]
    REQ --> AL["allowlist<br/>registry_parameters()"]
    RW --> MDB["MindsDB 커넥터<br/>(비밀정보 보관 주체)"]
    AL --> N4["Neo4j DataSource 노드<br/>host · port · database · user 만"]

    style MDB fill:#fee,stroke:#c33
    style N4 fill:#efe,stroke:#3a3
```

| 장치 | 동작 |
|---|---|
| **credential allowlist** | registry에 저장할 수 있는 키는 `host` · `port` · `database` · `user` · `username` · `display_name` **여섯 개뿐**입니다. `password`는 애초에 통과하지 못합니다 |
| **비밀 비영속** | 비밀번호는 요청 → MindsDB 등록 경로로만 흐르고, registry의 Cypher 파라미터·노드 속성·API 응답 어디에도 들어가지 않습니다 |
| **식별자 검증** | 커넥터 이름 `^[A-Za-z_][A-Za-z0-9_-]{0,127}$`, 엔진 `^[A-Za-z_][A-Za-z0-9_-]*$`. DB·테이블 이름은 백틱으로 인용하고 내부 백틱은 이중화하며, 길이 255 초과나 제어문자(코드포인트 32 미만)는 거부 |
| **읽기 전용 강제** | 단일 `SELECT`/`WITH`만 허용. 31개 금지 키워드, 다중 문 금지, 실행 가능 주석(`/*!`) 금지 (§7) |
| **행 수 강제** | 서버가 조립하는 native query에 `LIMIT`을 바깥에서 씌워 클라이언트가 우회할 수 없음. 1~1000 |
| **소유자 범위** | registry 조회·삭제가 `graph_owner="data-fabric"`으로 제한되어 Analyzer·Architect 노드를 건드리지 않음 |
| **헤더 override 기본 차단** | `X-Neo4j-*`가 온 요청은 `DATA_FABRIC_ALLOW_NEO4J_HEADER_OVERRIDE=true`가 아니면 `403` |
| **오류 메시지 비노출** | MindsDB의 원문 오류를 그대로 돌려주지 않고 일반화된 메시지로 바꿔 응답합니다 |

> SQL 검증기는 **방어 계층이지 DB 권한을 대신하지 않습니다.** 운영 datasource 계정에도
> read-only·최소 권한을 부여해야 합니다.

---

## 4. 아키텍처

```mermaid
flowchart TB
    subgraph api[api — HTTP 경계]
        DS[datasources.py<br/>등록·조회·삭제·헬스]
        TB[tables.py<br/>테이블·스키마·샘플]
        QY[query.py<br/>SQL 실행·상태]
        GC[graph_connection.py<br/>Depends: X-Neo4j-* override]
    end

    CON[contracts/<br/>DataSourceCreate · TestConnectionRequest<br/>DataSourceResponse · QueryRequest<br/>QueryResponse · MindsDBStatus]

    subgraph cred[credentials/]
        AL[allowlist.py<br/>registry 저장 허용 키]
        NR[network_rewrite.py<br/>localhost → 컨테이너 호스트]
    end

    subgraph q[queries/]
        POL[policy.py<br/>read-only 검증]
        BLD[builder.py<br/>bounded native query 조립]
    end

    subgraph md[mindsdb/]
        TR[transport.py<br/>HTTP + Gateway 합성]
        AD[admin.py<br/>커넥터 생성·삭제·점검]
        TBL[tables.py<br/>SHOW TABLES · COLUMNS · 샘플]
        QU[quoting.py<br/>식별자 검증·인용]
    end

    subgraph reg[registry/]
        RDS[datasources.py<br/>DatasourceRegistry]
        RC[connection.py<br/>요청별 override contextvar]
        RD[driver.py<br/>Neo4jConfig]
        RS[scope.py<br/>graph_owner · workspace]
    end

    SET[shared/config/settings.py]

    MDB[MindsDB]
    N4[(Neo4j)]

    api --> CON
    api --> GC
    DS --> AL
    DS --> NR
    DS --> TR
    DS --> RDS
    TB --> TR
    TB --> RDS
    QY --> BLD --> POL
    QY --> TR
    QY --> RDS
    TR --> AD
    TR --> TBL
    AD --> QU
    TBL --> QU
    TR --> MDB
    RDS --> RC
    RDS --> RD
    RDS --> RS
    RDS --> N4
    api --> SET
    md --> SET
```

**레이어 규칙**

| 레이어 | 규칙 |
|---|---|
| `api/` | HTTP 경계. 모든 라우터가 `Depends(apply_neo4j_override)`를 갖고 `/api` 접두 아래 등록됨 |
| `contracts/` | Pydantic 검증(길이·패턴·범위)이 여기서 완결 |
| `credentials/` | 무엇을 저장하고 무엇을 다시 쓰는지의 정책. 각각 함수 하나 |
| `queries/` | SQL 안전성. `policy`가 검증하고 `builder`가 경계를 씌움 |
| `mindsdb/` | `transport`는 HTTP만, `admin`/`tables`는 정책, `quoting`은 식별자. **transport는 커넥터·테이블 정책을 모릅니다** |
| `registry/` | Neo4j 접근. 비밀정보를 다루지 않음 |

**기술 스택** — FastAPI · uvicorn · httpx · pydantic 2 · neo4j 5 · python-dotenv. 버전 2.0.0.

---

## 5. 데이터소스 등록 흐름

MindsDB 커넥터 생성과 Neo4j registry 저장은 **하나의 보상 가능한 작업**입니다. 어느 쪽이
실패해도 반쪽 상태가 남지 않습니다.

```mermaid
sequenceDiagram
    autonumber
    participant C as 클라이언트
    participant API as api/datasources
    participant REG as DatasourceRegistry
    participant MDB as MindsDB

    C->>API: POST /api/datasources {name, engine, parameters}
    API->>REG: 같은 이름 존재?
    alt 이미 있음
        API-->>C: 409 already exists
    end

    API->>API: mindsdb_parameters() — localhost 재작성
    API->>MDB: POST /api/databases/ (커넥터 생성)
    alt 생성 실패
        API->>MDB: inspect_database(name)
        alt 고아 커넥터 존재
            API->>MDB: DROP DATABASE (고아 정리)
            API->>MDB: 재생성
        else
            API-->>C: 400 데이터베이스 연결 등록에 실패했습니다
        end
    end

    API->>MDB: inspect_database(name) — 실제 접속 검증
    alt 검증 실패
        API->>MDB: DROP DATABASE (보상)
        API-->>C: 400 대상 데이터베이스에 연결할 수 없습니다
    end

    API->>API: registry_parameters() — allowlist 축소
    API->>REG: CREATE (:DataSource {...})
    alt registry 저장 실패
        API->>MDB: DROP DATABASE (보상)
        API-->>C: 500 연결 registry 저장에 실패했습니다
    end
    API-->>C: 200 DataSourceResponse
```

**보상 정리까지 실패하면** `502`를 반환합니다 — 정리 실패를 성공으로 숨기지 않습니다.
정리 실패는 커넥터 이름과 작업명을 담아 로그로도 남습니다.

**연결 테스트**(`POST /api/datasources/test-connection`)는 `robo_probe_<uuid>` 이름의 임시
커넥터를 만들어 검증한 뒤 `finally`에서 반드시 삭제합니다. 삭제에 실패하면 `502`입니다.

**고아 커넥터 복구** — registry 노드 없이 MindsDB에만 남은 커넥터가 발견되면 경고 로그를
남기고 삭제한 뒤 다시 만듭니다.

---

## 6. 쿼리 실행 흐름

```mermaid
sequenceDiagram
    autonumber
    participant C as Catalog / 프론트
    participant API as api/query
    participant REG as registry
    participant BLD as queries/builder
    participant POL as queries/policy
    participant MDB as MindsDB
    participant DB as 대상 DB

    C->>API: POST /api/query {datasource, query, max_rows}
    API->>REG: 등록된 datasource인가?
    alt 미등록
        API-->>C: 404 DataSource not found
    end
    API->>BLD: build_mindsdb_read_query(datasource, query, max_rows)
    BLD->>BLD: datasource 식별자 패턴 검사
    BLD->>POL: validate_read_only_query(query)
    POL->>POL: 리터럴·인용식별자·주석 마스킹
    POL->>POL: 다중 문 · 첫 키워드 · 금지어 검사
    alt 위반
        POL-->>API: ReadOnlyQueryError
        API-->>C: 400 (사유 포함)
    end
    BLD->>BLD: max_rows 1~1000 검사
    BLD-->>API: 경계가 씌워진 native query
    API->>MDB: POST /api/sql/query
    MDB->>DB: 네이티브 전달
    DB-->>MDB: rows
    MDB-->>API: {type, column_names, data}
    API-->>C: QueryResponse {type, columns, data, row_count, error, execution_time}
```

조립되는 native query 형태:

```sql
SELECT * FROM `<datasource>` (
  SELECT * FROM (<검증된 원문 SQL>) AS robo_bounded_query LIMIT <max_rows>
)
```

원문 SQL이 무엇이든 **바깥에서 `LIMIT`이 씌워지므로** 클라이언트가 행 수 제한을 우회할 수
없습니다.

---

## 7. 읽기 전용 SQL 정책

`queries/policy.py`가 단독으로 책임집니다.

### 검사 순서

1. 문자열 타입·비어있지 않음 확인
2. `/*!` (실행 가능 주석) 포함 시 거부
3. 끝의 세미콜론 하나는 제거
4. **가시 SQL 추출** — 리터럴·인용 식별자·주석을 공백으로 마스킹
5. 가시 SQL에 `;`가 남아 있으면 다중 문으로 거부
6. 첫 단어가 `SELECT` 또는 `WITH`가 아니면 거부
7. 금지 키워드가 하나라도 있으면 거부

### 마스킹 대상

| 구문 | 처리 |
|---|---|
| `'...'` · `"..."` · `` `...` `` | 리터럴/인용 식별자로 마스킹. 백슬래시 이스케이프와 동일 문자 이중화(`''`) 처리. 닫히지 않으면 오류 |
| `[...]` | 대괄호 인용 식별자 |
| `$tag$...$tag$` · `$$...$$` | 달러 인용. 닫히지 않으면 오류 |
| `-- ...` · `# ...` | 라인 주석 |
| `/* ... */` | 블록 주석. 닫히지 않으면 오류 |
| `(` `)` | 균형 검사 — 불균형이면 오류 |

마스킹 덕분에 `SELECT 'DROP TABLE x'`처럼 **문자열 안의 키워드는 오탐하지 않고**,
`SELECT 1; DROP TABLE x`처럼 실제 구조상의 위반만 잡습니다.

### 금지 키워드

```
ALTER · ANALYZE · ATTACH · CALL · COMMENT · COPY · CREATE · DELETE · DETACH · DO
DROP · EXEC · EXECUTE · GRANT · INSERT · INSTALL · INTO · LOAD · MERGE · PRAGMA
REINDEX · REPLACE · RESET · REVOKE · SET · TRUNCATE · UNLOAD · UPDATE · UPSERT
USE · VACUUM
```

`INTO`가 포함되어 있어 `SELECT ... INTO` 형태의 쓰기도 차단됩니다.

### 오류

모든 위반은 `ReadOnlyQueryError`이며 API는 사유를 담아 `400`으로 변환합니다.

| 메시지 | 조건 |
|---|---|
| `query is empty` | 공백만 |
| `executable comments are not allowed` | `/*!` 포함 |
| `multiple statements are not allowed` | 가시 SQL에 `;` |
| `only SELECT or WITH queries are allowed` | 첫 단어 불일치 |
| `query contains blocked operation: X` | 금지어 |
| `unterminated quoted value` · `unterminated dollar-quoted value` · `unterminated block comment` | 닫히지 않은 구문 |
| `unbalanced parentheses` | 괄호 불균형 |
| `invalid datasource identifier` | datasource 패턴 위반 |
| `max_rows must be between 1 and 1000` | 범위 초과 |

---

## 8. registry 그래프

```mermaid
flowchart LR
    subgraph 공유 Neo4j
        DSN["(:DataSource)<br/>graph_owner = 'data-fabric'"]
        OTH["Analyzer · Architect 노드<br/>다른 graph_owner"]
    end
    FAB[Data Fabric] -->|CREATE · MATCH · DETACH DELETE| DSN
    FAB -.->|접근 안 함| OTH
```

### `DataSource` 노드 속성

| 속성 | 설명 |
|---|---|
| `datasource_id` | `randomUUID()` |
| `registry_key` | `data-fabric:<name>` — 소유자 접두가 붙은 유일 키 |
| `graph_owner` | `"data-fabric"` 고정 |
| `workspace_id` | 요청 헤더 `X-Workspace-Id` (없으면 `"default"`) |
| `name` · `engine` · `display_name` | 연결 식별 |
| `host` · `port` · `database` · `user` | allowlist를 통과한 비밀 아닌 접속 정보 |
| `created_at` · `updated_at` | `datetime()` |

### 제약

앱 시작 시 `ensure_constraints()`가 실행됩니다.

| 문 | 목적 |
|---|---|
| `DROP CONSTRAINT datasource_name IF EXISTS` | 모든 서비스의 `DataSource.name`을 전역 유일로 묶던 옛 제약 제거 |
| `CREATE CONSTRAINT data_fabric_datasource_registry_key … ds.registry_key IS UNIQUE` | 소유자 접두 키로 교체 |
| `CREATE CONSTRAINT datasource_id … ds.datasource_id IS UNIQUE` | UUID 유일성 |

### 삭제 범위

`delete_datasource`는 `DataSource` 노드 **하나만** `DETACH DELETE` 합니다. Data Fabric은 더
이상 추출된 스키마·테이블 노드를 소유하지 않으므로, 하위 트리를 따라 지우면 Analyzer나
Architect와 공유하는 노드를 파괴할 수 있습니다. 메타데이터 정리는 그것을 소유한 서비스의
책임입니다.

### 드라이버 캐시

registry는 `(uri, user, password)` 조합별로 Neo4j 드라이버를 캐시합니다. 요청별 override가
있으면 그 조합으로, 없으면 설정 기본값으로 연결합니다.

---

## 9. API

모든 도메인 경로의 접두는 `/api`입니다. Swagger는 `/docs`.

### 헬스

| 메서드 | 경로 | 응답 |
|---|---|---|
| `GET` | `/` | `{"message": "Robo Data Fabric API", "docs": "/docs", "version": "2.0.0"}` |
| `GET` | `/health` | `{"status": "healthy"}` |

### 데이터소스

| 메서드 | 경로 | 설명 |
|---|---|---|
| `GET` | `/api/datasources` | 등록 목록 (비밀정보 없음) |
| `POST` | `/api/datasources` | 등록 — MindsDB 커넥터 + registry 노드 |
| `POST` | `/api/datasources/test-connection` | 저장 없이 임시 커넥터로 접속 검증 |
| `GET` | `/api/datasources/{name}` | 단건 조회 |
| `GET` | `/api/datasources/{name}/health` | 연결 상태 |
| `POST` | `/api/datasources/{name}/test` | 등록된 연결 재검증 |
| `DELETE` | `/api/datasources/{name}` | MindsDB 커넥터 + registry 노드 삭제 |

**`DataSourceCreate`**

| 필드 | 제약 |
|---|---|
| `name` | 1~128자, `^[A-Za-z_][A-Za-z0-9_-]*$` |
| `engine` | 1자 이상, `^[A-Za-z_][A-Za-z0-9_-]*$` (MindsDB 엔진명) |
| `parameters` | 임시 연결 파라미터 dict. 이 중 allowlist에 든 것만 registry에 남습니다 |

요청 헤더 `X-Workspace-Id`로 워크스페이스를 지정할 수 있습니다(기본 `default`).

**`TestConnectionRequest`** — `engine`(필수, 1~128자), `host`(≤255자), `port`(1~65535),
`user`(≤512자), `password`(≤4096자), `database`(≤512자).

**`DataSourceResponse`** — `name`, `engine`, `datasource_id`, `graph_owner`, `workspace_id`,
`display_name`, `host`, `port`, `database`, `user`, `created_at`, `tables`.

**상태 코드**

| 코드 | 조건 |
|---|---|
| `409` | 같은 이름의 데이터소스가 이미 있음 |
| `400` | 커넥터 생성 실패 또는 대상 DB 접속 불가 |
| `404` | 없는 데이터소스 조회·테스트·삭제 |
| `500` | registry 저장 실패(보상 정리는 성공) |
| `502` | MindsDB 커넥터 삭제 실패 또는 보상 정리 실패 |

`GET /{name}/health`는 없는 데이터소스에 대해 404가 아니라
`{"status": "not_found", "db_connected": false, "mindsdb_connected": false}`를 반환합니다.

### 테이블 브라우징

| 메서드 | 경로 | 파라미터 | 응답 |
|---|---|---|---|
| `GET` | `/api/datasources/{name}/tables` | | `{"tables": [{"name": "..."}]}` |
| `GET` | `/api/datasources/{name}/tables/{table}/schema` | | `{"table": "...", "columns": [{"name","type","nullable","key"}]}` |
| `GET` | `/api/datasources/{name}/tables/{table}/sample` | `limit` 1~1000 (기본 10) | `{"columns": [...], "data": [[...]], "total_rows": N}` |

목록·스키마 조회가 MindsDB에서 실패하면 `502`, 샘플 조회 실패는 `400`입니다.

### 쿼리

| 메서드 | 경로 | 설명 |
|---|---|---|
| `POST` | `/api/query` | 읽기 전용 SQL 실행 |
| `GET` | `/api/query/status` | MindsDB 연결 상태 |

**`QueryRequest`**

| 필드 | 제약 | 기본 |
|---|---|---|
| `datasource` | 1~128자, `^[A-Za-z_][A-Za-z0-9_-]*$` | — |
| `query` | 1~100,000자 | — |
| `max_rows` | 1~1000 | 100 |

**`QueryResponse`** — `type`(`table`/`ok`/`error`), `columns`, `data`, `row_count`, `error`,
`execution_time`.

**`MindsDBStatus`** — `connected`, `version`, `error`. Catalog가 보강 전에 이 엔드포인트로
가용성을 확인합니다.

### 요청별 Neo4j override

모든 라우터에 공통으로 걸립니다.

| 헤더 | 설명 |
|---|---|
| `X-Neo4j-Uri` | 있어야 override 발동 |
| `X-Neo4j-User` · `X-Neo4j-Password` · `X-Neo4j-Database` | 나머지. `database` 미지정 시 설정 기본 DB |

형식이 잘못되면 `400`, `DATA_FABRIC_ALLOW_NEO4J_HEADER_OVERRIDE`가 `true`가 아닌데 헤더가
오면 `403`입니다.

---

## 10. MindsDB 연동 계약

| 작업 | MindsDB 호출 |
|---|---|
| SQL 실행 | `POST <base>/api/sql/query` — `{"query": "..."}` |
| 커넥터 생성 | `POST <base>/api/databases/` — `{"database": {"name", "engine", "parameters"}}` |
| 커넥터 삭제 | SQL ``DROP DATABASE IF EXISTS `name` `` |
| 커넥터 점검 | SQL ``SELECT * FROM `name` (SELECT 1 AS robo_connection_probe)`` — 결과가 정확히 `[[1]]`이어야 성공 |
| 버전 확인 | SQL `SELECT VERSION()` |
| 테이블 목록 | SQL ``SHOW TABLES FROM `db` `` |
| 컬럼 스키마 | SQL ``SHOW COLUMNS FROM `db`.`table` `` |
| 샘플 | SQL ``SELECT * FROM `db`.`table` LIMIT N`` (1~1000) |

### 응답 정규화

transport는 MindsDB 응답을 항상 같은 형태로 바꿉니다.

```json
{"type": "table|ok|error", "columns": [], "data": [], "row_count": 0,
 "error": null, "execution_time": 0.0}
```

| 상황 | `type` | `error` |
|---|---|---|
| 표 응답 | `table` | `null` |
| 성공했으나 표가 아님 | `ok` | `null` |
| MindsDB가 거부 | `error` | `"MindsDB query failed"` |
| 타임아웃 | `error` | `"Query timeout - operation may still be running"` |
| HTTP·파싱 실패 | `error` | `"MindsDB request failed"` |

MindsDB의 원문 오류 메시지는 응답으로 전달하지 않고 로그에만 남깁니다.
`column_names`/`data`가 리스트가 아니면 형식 오류로 처리합니다.

### base URL 결정 순서

1. 생성자에 넘긴 `base_url`
2. `MINDSDB_URL`
3. `http://<MINDSDB_HOST>:<MINDSDB_API_PORT>`

### localhost 재작성

MindsDB가 컨테이너에서 돌 때 `host: localhost` / `127.0.0.1`은 컨테이너 자신을 가리키므로,
**MindsDB로 보내는 요청에서만** `MINDSDB_REPLACE_LOCALHOST`(기본 `host.docker.internal`)로
바꿉니다. registry에는 원본 값이 저장됩니다.

---

## 11. 설정

`.env`가 자동 로드됩니다. 기준은 `env.example`입니다.

| 변수 | 기본값 | 범위·설명 |
|---|---|---|
| `DATA_FABRIC_HOST` | `0.0.0.0` | |
| `DATA_FABRIC_PORT` | `8404` | 1~65535 |
| `DATA_FABRIC_CORS_ORIGINS` | `http://localhost:3000,http://127.0.0.1:3000,http://localhost:3003,http://127.0.0.1:3003` | 쉼표 구분 |
| `DATA_FABRIC_QUERY_TIMEOUT_SECONDS` | `30.0` | 0.1~300.0 |
| `DATA_FABRIC_ALLOW_NEO4J_HEADER_OVERRIDE` | `false` | `true`/`false`만 허용 |
| `NEO4J_URI` | `bolt://localhost:7687` | |
| `NEO4J_USER` | `neo4j` | |
| `NEO4J_PASSWORD` | `neo4j` | |
| `NEO4J_DATABASE` | `neo4j` | `system` 금지 |
| `MINDSDB_URL` | (없음) | 있으면 host/port보다 우선 |
| `MINDSDB_HOST` | `127.0.0.1` | |
| `MINDSDB_API_PORT` | `47334` | 1~65535 |
| `MINDSDB_REPLACE_LOCALHOST` | `host.docker.internal` | 빈 문자열이면 재작성 안 함 |

범위를 벗어나거나 불리언이 `true`/`false`가 아니면 부팅 시 오류가 납니다.

**대상 DB의 비밀번호를 위한 환경변수는 없습니다** — 요청으로만 들어오고 MindsDB에만
남습니다.

---

## 12. 프로젝트 구조

```
robo-data-fabric/
├── main.py                        FastAPI 앱 · CORS · 라우터 등록 · 헬스체크
├── api/
│   ├── datasources.py             등록·조회·삭제·헬스·연결테스트 + 보상 트랜잭션
│   ├── tables.py                  테이블 목록·스키마·샘플
│   ├── query.py                   읽기 전용 SQL 실행 · MindsDB 상태
│   └── graph_connection.py        X-Neo4j-* override dependency
├── contracts/
│   ├── datasources.py             DataSourceCreate · TestConnectionRequest
│   │                              DataSourceResponse · DataSourceList
│   └── query.py                   QueryRequest · QueryResponse · MindsDBStatus
├── credentials/
│   ├── allowlist.py               registry 저장 허용 키 6종
│   └── network_rewrite.py         localhost → 컨테이너 호스트 (요청 전용)
├── queries/
│   ├── policy.py                  read-only 검증 · 리터럴/주석 마스킹
│   └── builder.py                 bounded native query 조립
├── mindsdb/
│   ├── transport.py               HTTP 경계 + MindsDBGateway 합성 · 응답 정규화
│   ├── admin.py                   커넥터 생성·삭제·점검·버전
│   ├── tables.py                  SHOW TABLES/COLUMNS · 샘플
│   └── quoting.py                 식별자 검증·백틱 인용
├── registry/
│   ├── datasources.py             DatasourceRegistry (Neo4j CRUD · 제약 · 드라이버 캐시)
│   ├── connection.py              Neo4jOverride contextvar
│   ├── driver.py                  Neo4jConfig
│   └── scope.py                   graph_owner · 기본 workspace
├── shared/config/settings.py      FabricSettings (범위 검증)
├── tests/
│   ├── unit/                      registry · gateway · neo4j context
│   │                              read-only SQL · settings · 런타임 경계
│   └── contract/                  데이터소스 생성 · HTTP 표면 · 등록 경계
├── requirements.txt · Dockerfile · env.example
```

---

## 13. 실행

### 요구사항

Python(컨테이너 기준 3.11), Neo4j, **MindsDB**(기본 `127.0.0.1:47334`).

### 단독 실행

```powershell
cd D:\work\robo\project\robo-data-fabric
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item env.example .env      # NEO4J_*, MINDSDB_* 설정
$env:PYTHONPATH='.'
.\.venv\Scripts\python.exe -m uvicorn main:app --host 0.0.0.0 --port 8404
```

```bash
# 또는 진입점 직접 실행 (설정의 host/port 사용)
python main.py
```

- Swagger: `http://localhost:8404/docs`
- 헬스: `GET /health`

### 형제 서비스와 함께

```cmd
cd robo-workspace
robo.cmd up analyzer
```

### Docker

베이스는 `python:3.11-slim`, 노출 포트 `8404`, 실행은
`uvicorn main:app --host 0.0.0.0 --port 8404`입니다. MindsDB가 별도 컨테이너면
`MINDSDB_URL`을 그 주소로 주고, 대상 DB가 호스트에 있으면 `MINDSDB_REPLACE_LOCALHOST`가
필요합니다.

### 사용 예

```bash
# MindsDB 상태
curl http://localhost:8404/api/query/status

# 저장 없이 접속 검증
curl -X POST http://localhost:8404/api/datasources/test-connection \
  -H 'Content-Type: application/json' \
  -d '{"engine":"postgres","host":"127.0.0.1","port":5432,"user":"app","password":"***","database":"shop"}'

# 등록
curl -X POST http://localhost:8404/api/datasources \
  -H 'Content-Type: application/json' -H 'X-Workspace-Id: default' \
  -d '{"name":"shopmall","engine":"postgres","parameters":{"host":"127.0.0.1","port":5432,"user":"app","password":"***","database":"shop","display_name":"쇼핑몰 운영계"}}'

# 테이블 목록 · 스키마 · 샘플
curl http://localhost:8404/api/datasources/shopmall/tables
curl http://localhost:8404/api/datasources/shopmall/tables/orders/schema
curl 'http://localhost:8404/api/datasources/shopmall/tables/orders/sample?limit=5'

# 읽기 전용 쿼리
curl -X POST http://localhost:8404/api/query \
  -H 'Content-Type: application/json' \
  -d '{"datasource":"shopmall","query":"SELECT * FROM public.orders","max_rows":50}'

# 삭제
curl -X DELETE http://localhost:8404/api/datasources/shopmall
```

---

## 14. 테스트

```powershell
cd D:\work\robo\project\robo-data-fabric
$env:PYTHONPATH='.'
.\.venv\Scripts\python.exe -m unittest discover -s tests -t . -p "test_*.py"
```

| 테스트 | 검증 대상 |
|---|---|
| `unit/test_read_only_sql.py` | 읽기 전용 정책 — 마스킹, 다중 문, 금지어 |
| `unit/test_datasource_registry.py` | registry CRUD와 소유자 범위 |
| `unit/test_mindsdb_gateway.py` | 게이트웨이 응답 정규화·오류 처리 |
| `unit/test_neo4j_context.py` | 요청별 override contextvar |
| `unit/test_settings.py` | 설정 범위 검증 |
| `unit/test_runtime_boundaries.py` | 런타임 경계 |
| `contract/test_datasource_creation.py` | 등록 보상 트랜잭션 전 경로 |
| `contract/test_http_surface.py` | HTTP 표면 계약 |
| `contract/test_registered_datasource_boundary.py` | 등록된 데이터소스만 접근 가능한 경계 |

---

## 15. 문제 해결

| 증상 | 원인 | 조치 |
|---|---|---|
| `/api/query/status`가 `connected: false` | MindsDB 미기동 또는 주소 오류 | `MINDSDB_URL` 또는 `MINDSDB_HOST`/`MINDSDB_API_PORT` 확인 |
| 등록이 `400 데이터베이스 연결 등록에 실패했습니다` | MindsDB가 커넥터 생성을 거부 | 엔진명·파라미터 확인. 원문 오류는 MindsDB 로그 |
| 등록이 `400 대상 데이터베이스에 연결할 수 없습니다` | 커넥터는 만들어졌으나 실제 DB 접속 실패 | 호스트·포트·계정 확인. 컨테이너면 `MINDSDB_REPLACE_LOCALHOST` |
| 등록이 `502` | MindsDB 보상 정리(DROP)까지 실패 | MindsDB에 남은 커넥터를 수동 정리 후 재시도 |
| `409 already exists` | 같은 이름의 registry 노드 존재 | 다른 이름 사용 또는 기존 삭제 |
| 쿼리가 `400 only SELECT or WITH queries are allowed` | 첫 키워드가 SELECT/WITH가 아님 | 읽기 쿼리로 변경 |
| 쿼리가 `400 query contains blocked operation` | 금지 키워드 포함 (문자열 안이 아니라 실제 구조에) | 해당 키워드 제거 |
| 쿼리가 `400 multiple statements are not allowed` | 세미콜론으로 분리된 다중 문 | 한 문장만 |
| 쿼리 결과가 항상 잘림 | 서버가 `LIMIT`을 강제 | `max_rows`를 최대 1000까지 상향 |
| 테이블 목록이 `502` | MindsDB가 `SHOW TABLES`에 실패 | `GET /api/datasources/{name}/health`로 커넥터 상태 확인 |
| `403 Neo4j header override is disabled` | `X-Neo4j-*` 헤더가 왔는데 옵션이 꺼짐 | `DATA_FABRIC_ALLOW_NEO4J_HEADER_OVERRIDE=true` (Electron 로컬 한정) |
| 삭제 후에도 스키마 노드가 남음 | registry 노드만 지우는 것이 설계 | 메타데이터 정리는 소유 서비스(Analyzer·Catalog) 책임 |
| 부팅 시 설정 오류 | 범위 밖 숫자 또는 잘못된 불리언 | 오류 메시지의 변수명 확인 |
