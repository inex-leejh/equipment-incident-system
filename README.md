# 장비 이상 처리 내역 전산시스템 (Prototype)

요구하신 티켓 흐름과 필수 필드를 반영한 **경량 API 프로토타입**입니다.
외부 패키지 없이 Python 표준 라이브러리(`sqlite3`, `http.server`)만으로 동작합니다.

## 지원하는 티켓 상태 흐름

1. `NEW` (접수)
2. `TRIAGE_ASSIGNED` (분류/할당)
3. `IN_PROGRESS` (처리중)
4. `ON_HOLD` (대기: `PARTS_WAIT` / `CUSTOMER_WAIT` / `SITE_WAIT`)
5. `RESOLVED`, `CLOSED` (완료)
6. `REOPENED` (재오픈)

허용 전이는 `ticketing.py`의 `ALLOWED_TRANSITIONS`로 관리합니다.

## 핵심 모델

- `tickets`: 사례 본문(필수 필드 포함)
- `ticket_actions`: 조치 타임라인(누가/언제/무슨 작업/결과/다음조치)
- `attachments`: 첨부 파일 메타데이터(사진/로그/캡처)
- `tags`, `ticket_tags`: 검색용 태그
- `audit_logs`: 상태 전이/필드 변경 감사 로그

## 실행

```bash
python3 ticketing.py --init-db
python3 ticketing.py --serve --host 0.0.0.0 --port 8080
```

## 주요 API

### 1) 티켓 접수 (New)

```http
POST /tickets
Content-Type: application/json
```

```json
{
  "occurred_at": "2026-02-23T10:30:00",
  "site": "서울강남점",
  "equipment_category": "POS",
  "equipment_id": "POS-10.0.1.21",
  "symptom_summary": "결제 승인 지연",
  "symptom_detail": "카드 승인 응답이 15초 이상 지연",
  "priority": "HIGH",
  "assignee": "kim.ops",
  "tags": ["결제", "지연"]
}
```

### 2) 분류/할당(Triage/Assign)

```http
PATCH /tickets/{ticket_no}/triage
Content-Type: application/json
```

```json
{
  "equipment_category": "POS",
  "priority": "CRITICAL",
  "assignee": "park.field"
}
```

### 3) 조치내역 추가 (타임라인)

```http
POST /tickets/{ticket_no}/actions
Content-Type: application/json
```

```json
{
  "actor": "park.field",
  "work_detail": "라우터 재기동 및 링크 상태 점검",
  "result": "WAN 인터페이스 flap 확인",
  "next_action": "통신사 회선 점검 요청",
  "new_status": "ON_HOLD",
  "hold_reason": "PARTS_WAIT",
  "cause_category": "NETWORK"
}
```

### 4) 티켓 조회/검색

- `GET /tickets/{ticket_no}`
- `GET /tickets?status=IN_PROGRESS&site=서울강남점&tag=결제`

## 테스트

```bash
python3 -m unittest -v
```


## 윈도우 EXE 파일 받기 (자동 첨부)

이 저장소에는 Windows EXE를 빌드하고 **GitHub Release에 자동 첨부**하는 워크플로우가 포함되어 있습니다.

### A. 태그 푸시로 자동 릴리즈 + EXE 첨부

1. `v1.0.0` 형식 태그를 푸시
2. **Build Windows EXE** 워크플로우가 실행됨
3. `EquipmentIncidentSystem.exe`가 Release 자산으로 자동 첨부됨

### B. 수동 실행으로 릴리즈 + EXE 첨부

1. GitHub 저장소의 **Actions** 탭 이동
2. **Build Windows EXE** 수동 실행 (`workflow_dispatch`)
3. `release_tag` 입력 (예: `v1.0.1`)
4. 완료 후 해당 Release에서 `EquipmentIncidentSystem.exe` 바로 다운로드

> `release_tag`를 비워서 실행하면 기존처럼 Artifact만 업로드됩니다.

실행 시 자동으로 로컬 DB(`tickets.db`)를 초기화/사용하고,
브라우저에서 `http://127.0.0.1:8080/tickets` 주소를 엽니다.

### 로컬 Windows에서 직접 빌드

PowerShell에서:

```powershell
./scripts/build_windows_exe.ps1
```

빌드 결과물:

- `dist/EquipmentIncidentSystem.exe`
