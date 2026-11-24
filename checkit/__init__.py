"""PeekIt CheckIt 판정 엔진.

계획에 쓴 외부 정보의 버전을 먼저 보고(Peek), 바뀐 것만 다시 읽어 계획의 조건을 다시 계산한 뒤(Check),
KEEP, REFRESH, REPLAN, BLOCK 가운데 하나로 판정한다.

- env: 항목과 버전, 변경, 조건(require), 고르는 기준(choose), 도구 계약
- peekit: 의존관계 기록, Peek, Check, 판정
"""

__version__ = "0.3.0"
