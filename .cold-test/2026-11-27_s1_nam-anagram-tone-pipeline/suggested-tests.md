# Suggested Tests

## Summary

12 proposals: 🔴 4 / 🟠 5 / 🟡 3. 전부 기존 합성 라이브러리(`pipeline_fixtures.build_library`)와 `httpx.MockTransport`로 돌고, 실제 추론·네트워크가 필요 없다. 기존 테스트와 겹치는 갭(R3·R4·R5·R8~R11)은 제안하지 않았다.
⚠️ 자동 적용 아님 — 이 문서는 `/cold-test`가 쓴 제안이고, 수정 단계가 이를 출발점으로 직접 작성한다.

## [🔴] read_nam — 읽을 수 없는 경로
Target: `src/nam_map/nam_file.py::read_nam`, `runner.evaluate_batch`
Gap: `*.nam` 이름의 디렉터리·권한 없음이 `OSError`로 배치 전체를 중단. 요구사항 R2 (실패 처리).
Why: 스펙 인수 조건 "읽을 수 없는 .nam이 섞인 배치가 중단 없이 끝나고 '실패(사유)'". 기존 테스트는 내용 문제만 다룬다.

```python
def test_directory_named_like_nam_is_failed_not_exception(tmp_path):
    d = tmp_path / "tone" / "dir.nam"
    d.mkdir(parents=True)
    nf = read_nam(d, tmp_path)
    assert nf.admission.status is AdmissionStatus.FAILED
    assert nf.admission.reason.startswith("읽기 실패: IsADirectoryError")
    assert nf.profile_id == hashlib.sha256(str(d).encode()).hexdigest()  # 내용을 못 읽어 경로 해시
```
Suggested location: `tests/test_nam_file.py`

## [🔴] evaluate_batch — 워커 사망
Target: `src/nam_map/runner.py::evaluate_batch`
Gap: 워커가 죽으면(`os._exit`) `BrokenProcessPool`이 `fut.result()`에서 전파돼 배치 중단. R2.
Why: 이전 리뷰 RUN-1이 올렸으나 테스트가 없다. 실제 실패 의미(예외가 아니라 프로세스 소멸)를 쓴다.

```python
def _measure_or_die(marker_dir, nf):
    if nf.path.name == "die.nam":
        os._exit(1)  # OOM·세그폴트처럼 예외 없이 프로세스가 사라진다
    return _measure(marker_dir, nf)


def test_worker_death_fails_only_its_window_and_batch_finishes(tmp_path):
    lib_root, markers = tmp_path / "lib", tmp_path / "markers"
    markers.mkdir()
    paths = [
        write_nam(lib_root, a2_dict(metadata=AMP_META, seed=s), tone_id=f"t{s}", name=f"{n}.nam")
        for s, n in enumerate(["a", "die", "z"])
    ]
    store = Store(root=tmp_path / "local")
    recs = _by_name(
        evaluate_batch(paths, lib_root, store, partial(_measure_or_die, markers), workers=1)
    )
    assert recs["die"].admission.status is AdmissionStatus.FAILED
    assert recs["die"].admission.reason.startswith("워커 비정상 종료")
    assert [store.has_result(recs[n].file.profile_id) for n in ("a", "z")] == [True, True]
    assert store.has_result(recs["die"].file.profile_id) is False
```
Suggested location: `tests/test_runner.py`

## [🔴] T3kClient — 전송 오류 재시도, 항목만 실패
Target: `src/nam_map/t3k.py::T3kClient.get`, `_download_tone`
Gap: `httpx` 타임아웃·연결 오류는 응답이 아니라 **예외**. `download()` 전체가 중단. 5xx는 재시도 없음. R16.
Why: 스펙 "오류는 대기 후 재시도하고, 계속 실패하면 그 항목만 실패". 기존 목은 상태 코드만 돌려줘 이 경로가 없다(§4.5).

```python
def raising(api, path, exc_type, times):
    left = {"n": times}

    def handler(request):
        if request.url.path == path and left["n"] > 0:
            left["n"] -= 1
            raise exc_type("boom", request=request)
        return api(request)

    return handler


def test_transport_error_is_retried_with_backoff_then_succeeds(tmp_path, token_path, approved):
    cand, approvals = approved
    clock = FakeClock()
    client, _ = make_client(
        raising(FakeApi(TONES), "/api/v1/tones/102", httpx.ConnectTimeout, 2), token_path, clock
    )
    results = t3k.download(client, cand, approvals, root=tmp_path / "t3k")
    assert [r.status for r in results] == ["downloaded"] * 3
    assert clock.sleeps == [t3k.RETRY_BACKOFF_S * 2**n for n in range(2)]


def test_persistent_transport_error_fails_only_that_item(tmp_path, token_path, approved):
    cand, approvals = approved
    clock = FakeClock()
    client, rec = make_client(
        raising(FakeApi(TONES), "/api/v1/tones/102", httpx.ReadTimeout, 99), token_path, clock
    )
    results = t3k.download(client, cand, approvals, root=tmp_path / "t3k")
    assert results == [
        t3k.ItemResult(tone_id=101, status="downloaded"),
        t3k.ItemResult(tone_id=102, status="failed", reason="전송 오류: ReadTimeout"),
        t3k.ItemResult(tone_id=103, status="downloaded"),
    ]
    assert rec.paths.count("/api/v1/tones/102") == t3k.MAX_ERROR_RETRIES + 1
    assert clock.sleeps == [t3k.RETRY_BACKOFF_S * 2**n for n in range(t3k.MAX_ERROR_RETRIES)]


def test_5xx_is_retried_then_fails_item_with_status(tmp_path, token_path, approved):
    cand, approvals = approved
    api = FakeApi(TONES)
    api.overrides["/api/v1/models/1021/download"] = [httpx.Response(503)] * (t3k.MAX_ERROR_RETRIES + 1)
    clock = FakeClock()
    client, _ = make_client(api, token_path, clock)
    results = t3k.download(client, cand, approvals, root=tmp_path / "t3k")
    assert results[1] == t3k.ItemResult(tone_id=102, status="failed", reason="HTTP 503")
    assert len(clock.sleeps) == t3k.MAX_ERROR_RETRIES
```
Suggested location: `tests/test_t3k.py` (기존 `test_other_failures_fail_only_that_item`의 `500` 케이스는 위 마지막 테스트로 대체)

## [🔴] 리포트 행 1 — 부분 데이터·조정용 절반
Target: `src/nam_map/report.py::_row1`
Gap: `half`·`n_missing`을 무시하고 근거에 "채점용"을 고정 표기. R6.
Why: 측정이 일부만 끝났거나 조정용 절반이어도 "통과"를 주장한다.

```python
@pytest.mark.parametrize("override", [{"n_missing": 1}, {"half": "calibration"}])
def test_row1_is_not_passed_on_partial_or_calibration_half(built, monkeypatch, override):
    store, _, tmp = built
    monkeypatch.setattr(verify, "defect_rates", lambda s, d: {**_full_rates(), **override})
    rows = dict(_rows(report.render(report.collect(store, W, tmp / "defects"))))
    assert rows[1] == VerificationStatus.FAILED.value
```
Suggested location: `tests/test_report.py`

## [🟠] 낡은 블라인드 grade
Target: `src/nam_map/recommend.py::_blind_passes`, `verify.blind_grade`
Gap: 새 시행을 만들어도 이전 시행의 통과가 검증 상태로 남는다. R14.

```python
def test_new_trial_set_voids_earlier_blind_grade(lib, monkeypatch):
    store, _ = lib
    monkeypatch.setattr(recommend, "hidden_golden", _fake_hidden(10, 0.7))
    ts = verify.blind_make(store, "baseline", 5, W)
    verify.blind_grade(store, "baseline", [t.recommendation for t in ts.trials])
    hidden = _fake_hidden(10, 0.7)(None, None)
    assert recommend.verdicts(hidden, store)["baseline"].status is VerificationStatus.PASSED
    verify.blind_make(store, "baseline", 6, W)  # 다른 시행 → 이전 grade는 이 시행의 것이 아니다
    assert recommend.verdicts(hidden, store)["baseline"].status is VerificationStatus.NEEDS_USER
```
Suggested location: `tests/test_verify_listening.py`

## [🟠] 시행·표본 생성 뒤 IR 교체
Target: `verify.blind_answer`/`blind_grade`/`qtech_spearman`, `web.blind_audio`/`qtech_audio`
Gap: 기록되는 IR/DI가 실제 재생에 쓰인 것이 아닐 수 있다. R13·R15.

```python
def test_blind_answer_refuses_after_reference_ir_changed(lib, tmp_path, monkeypatch):
    store, _ = lib
    monkeypatch.setattr(recommend, "hidden_golden", _fake_hidden(10, 0.7))
    verify.blind_make(store, "baseline", 5, W)
    other = tmp_path / "ir2.wav"
    sf.write(other, np.r_[0.5, np.zeros(99)].astype(np.float32), 48000)
    render.set_reference_ir(store, other)
    with pytest.raises(ValueError, match="기준 IR"):
        verify.blind_answer(store, "baseline", 0, 0)


def test_spearman_refuses_after_reference_ir_changed(lib, tmp_path):
    store, _ = lib
    sample = verify.qtech_sample(store, seed=3)
    other = tmp_path / "ir2.wav"
    sf.write(other, np.r_[0.5, np.zeros(99)].astype(np.float32), 48000)
    render.set_reference_ir(store, other)
    with pytest.raises(ValueError, match="기준 IR"):
        verify.qtech_spearman(store, list(range(1, len(sample) + 1)))
```
웹 쪽: 같은 시나리오에서 `GET /blind-audio?...`가 409(본문에 "기준 IR")인지 확인한다 → `tests/test_web.py`.
Suggested location: `tests/test_verify_listening.py`, `tests/test_web.py`

## [🟠] listening.json 동시 기록
Target: `src/nam_map/listening.py::append_listening`
Gap: 잠금 없는 읽기-수정-쓰기. 스레드 서버에서 기록 유실 → grade가 사라지면 검증이 "미검증"으로 되돌아간다. I1.

```python
def test_append_listening_loses_no_record_under_threads(tmp_path):
    store = Store(root=tmp_path / "local")
    n_threads, per = 8, 15

    def work(k):
        for j in range(per):
            append_listening(store, "play", {"ir_sha256": IR, "k": k, "j": j})

    threads = [threading.Thread(target=work, args=(k,)) for k in range(n_threads)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    got = sorted((r["k"], r["j"]) for r in store.read_state("listening"))
    assert got == sorted((k, j) for k in range(n_threads) for j in range(per))
```
Suggested location: `tests/test_listening.py`

## [🟠] blind_make — 다른 아키타입의 낡은 골든
Target: `src/nam_map/verify.py::blind_make`
Gap: `lb.index(gids)`가 낡은 골든 하나에 예외 → 무관한 아키타입의 시행 생성이 막힌다. `_hidden_golden`은 이미 허용한다. I3.

```python
def test_blind_make_ignores_goldens_that_left_the_library(lib, monkeypatch):
    store, goldens = lib
    lb = recommend.load_library(store, W)
    group = {p.profile_id: p.group_key for p in pipeline.list_profiles(store)}
    others = [i for i in lb.ids if group[i] != group[goldens[0]]][:2]
    for g in others:
        archetypes.set_golden(store, "Vintage_Plexi_Roar", g)
    store.write_state("labels", {others[0]: "pedal"})  # 지정 뒤 라이브러리에서 빠짐
    monkeypatch.setattr(recommend, "hidden_golden", _fake_hidden(10, 0.7))
    ts = verify.blind_make(store, "baseline", 5, W)
    assert {t.archetype for t in ts.trials} == {"Blues_EoB_Vocal"}
```
Suggested location: `tests/test_verify_listening.py`

## [🟠] Store — 스칼라만 읽기
Target: `src/nam_map/store.py`, `pipeline.rank_measurement`/`qtech_scores`
Gap: 점수·특징 호출이 npz 배열까지 읽는다. I4(성능).

```python
def test_load_scalars_does_not_read_the_arrays(tmp_path):
    store = Store(root=tmp_path)
    pid = "a" * 64
    store.save_result(pid, {"x": 1}, {"big": np.zeros(10)})
    (store.results_dir / f"{pid}.npz").unlink()
    assert store.load_scalars(pid) == {"x": 1}


def test_qtech_scores_work_without_the_array_files(tmp_path):
    store, _ = build_library(tmp_path)
    write_gate0_thresholds(store)
    pipeline.calibrate_qtech(store)
    want = pipeline.qtech_scores(store, pipeline.list_profiles(store))
    for p in store.results_dir.glob("*.npz"):
        p.unlink()
    assert pipeline.qtech_scores(store, pipeline.list_profiles(store)) == want
```
Suggested location: `tests/test_store.py`, `tests/test_pipeline.py`

## [🟡] 숨긴 골든 — 미스 케이스
Target: `src/nam_map/recommend.py::_hidden_golden`
Gap: 기존 테스트는 `hits == n`만 본다. 항상 적중으로 세는 구현도 통과. R12.

```python
def test_hidden_golden_counts_a_miss_when_the_hidden_one_is_far(lib):
    store, entries = lib
    lb = recommend.load_library(store, W)
    tones = sorted({e.spec.tone for e in entries if e.spec.gear_type == "amp"})
    a, b = _tone_members(store, entries, tones[0])[0], _tone_members(store, entries, tones[-1])[0]
    res = recommend.hidden_golden(lb, {"mixed": [a, b]})  # 서로 다른 톤 → 숨긴 쪽이 상위 5 밖
    for method in recommend.METHODS:
        assert (res[method]["trials"], res[method]["hits"], res[method]["rate"]) == (2, 0, 0.0)
```
Suggested location: `tests/test_recommend.py` (실제 값은 실행해서 확인한 뒤 고정한다)

## [🟡] 리포트 행 8·근거 인용
Target: `src/nam_map/report.py::rows`
Gap: amp_cab 라벨 파일의 Gate 0 판정이 리포트에 없고(R1), 근거가 인용한 테스트 파일이 있는지 확인되지 않는다(I2).

```python
def test_row8_reports_cab_labelled_files_and_their_gate0_verdicts(built):
    store, _, tmp = built
    data = report.collect(store, W, tmp / "defects")
    n = sum(c for k, c in data["gate0_verdicts"].items() if k.startswith("amp_cab/"))
    section = report.render(data).split("### 8.")[1].split("### 9.")[0]
    assert f"amp_cab 라벨 {n}개" in section


def test_every_test_file_cited_as_evidence_exists(built):
    store, _, tmp = built
    md = report.render(report.collect(store, W, tmp / "defects"))
    cited = set(re.findall(r"test_\w+\.py", md))
    tests_dir = Path(__file__).parent
    assert cited
    assert [n for n in sorted(cited) if not (tests_dir / n).is_file()] == []
```
Suggested location: `tests/test_report.py`

## [🟡] CLI·웹 입력 경계
Target: `cli.main`, `web.make_server`
Gap: `OSError`(디렉터리를 파일로 지정 등)가 트레이스백, `Content-Length: abc`가 무응답, 아키타입 이름의 `&`·공백이 링크를 깬다. B-13.

```python
def test_oserror_is_a_domain_error_exit_1(tmp_path, capsys):
    assert cli.main(["--root", str(tmp_path), "set-di", str(tmp_path)]) == 1  # 디렉터리
    assert "오류" in capsys.readouterr().err


def test_malformed_content_length_is_400(app):
    conn = http.client.HTTPConnection("127.0.0.1", int(app[2].rsplit(":", 1)[1]))
    conn.putrequest("POST", "/golden")
    conn.putheader("Content-Length", "abc")
    conn.endheaders()
    assert conn.getresponse().status == 400


def test_archetype_link_is_url_encoded(app):
    store, _, base, _ = app
    archetypes.add(store, "A B&C", "x")
    assert "/recommend?archetype=A%20B%26C" in _get(base + "/archetypes")[2].decode()
```
Suggested location: `tests/test_cli.py`, `tests/test_web.py`

## How to Apply
검토 → 조정 → 해당 테스트 파일에 복사 → 먼저 실패(red)를 확인 → 구현 → 전체 스위트 실행.
⚠️ 이 문서의 코드는 자동 적용되지 않는다. 일부 값(미스 케이스의 `(2, 0, 0.0)`)은 실행해서 확인한 뒤 고정한다.
