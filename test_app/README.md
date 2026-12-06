# test_app (legacy console UI)

초기 AWS Context 테스트 콘솔입니다.  
직접 API 탭(Search / ExecuteSql / AgenticRetrieve / Status)과 얇은 MCP Chat을 제공합니다.

정식 Agent UI는 `../application` (`rag-managed-kb`와 동일 스택)을 사용하세요.

```bash
# 정식 UI (권장) — http://localhost:8502
cd .. && ./run_local.sh

# 이 콘솔 — http://localhost:8503
./run_local.sh
```
