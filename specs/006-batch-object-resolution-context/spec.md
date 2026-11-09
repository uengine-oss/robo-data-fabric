# Feature Specification: 참조 기반 batch object metadata

**Status**: Draft  
**Created**: 2026-08-10  
**Consumers**: robo-data-catalog, robo-data-analyzer

## 문제

현행 discovery는 datasource 전체 table을 열거한 뒤 각 table에 schema와 sample을 요청한다.
분석 코드가 실제 참조한 객체 수와 무관하게 최대 2,001 provider call이 발생하며, remote
database link·schema·column 신원도 입력으로 받지 않는다.

## 계약

- POST `/api/datasources/{name}/object-resolution-context`는 최대 1,000개 dedup reference를
  한 요청으로 받는다.
- datasource table 목록은 batch당 한 번 조회한다. exact local candidate만 schema를 조회하고,
  requested qualified column이 실제 schema에 없으면 confirmed로 만들지 않는다.
- database link/synonym metadata를 provider가 입증하지 못하면 unresolved로 반환한다. 이름
  유사도는 자동 확정 근거가 아니다.
- sample은 confirmed direct-use object에만 bounded limit로 조회한다. unresolved candidate에는
  sample을 조회하지 않는다.
- provider call 수와 elapsed를 응답 metrics로 반환한다. 부분 실패는 reference별 reason으로
  표면화한다.
- DML/DDL/procedure 실행, SELECT FOR UPDATE, 전체 count/dump는 허용하지 않는다.

## 성공 기준

- 5/100/1000 reference에서 HTTP 요청 1회, provider list 1회, schema/sample은 exact 후보에만
  bounded concurrency로 실행된다.
- schema 중복, database link, column mismatch를 guessed confirmation 없이 unresolved로 보존한다.
- 기존 browse API와 datasource registry에 무회귀가 있다.

