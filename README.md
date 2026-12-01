# nam-map

NAM A2 앰프 프로파일(`.nam`)의 품질을 재고, 목표 톤(아키타입)에 가까운 프로파일을 추천하는 로컬 도구다.

## 시작

```
uv sync
uv run nam-map evaluate <프로파일 폴더>
uv run nam-map gate0 calibrate
uv run nam-map qtech calibrate
uv run nam-map set-reference-ir <캐비넷 IR wav>
uv run nam-map set-di <DI 클립 wav>
uv run nam-map serve
```

`serve` 뒤 http://127.0.0.1:8766/guide 를 연다. 누가 무엇을 어느 순서로 하는지와 용어는 그 화면에 있다.

- 명령 목록: `uv run nam-map --help`
- 모델·IR·모델별 결과는 `local/`에만 둔다(커밋하지 않는다).
