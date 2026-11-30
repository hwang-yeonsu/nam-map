import threading

import pytest
from pipeline_fixtures import write_retired_leftovers

from nam_map.listening import append_listening
from nam_map.store import Store

IR = "a" * 64


def test_append_listening_keeps_ir_sha256_on_every_record(tmp_path):
    store = Store(root=tmp_path / "local")
    play = {"profile_id": "c" * 64, "ir_sha256": IR, "di_sha256": "b" * 64}
    decision = {"profile_id": "c" * 64, "decision": "pass", "ir_sha256": IR}
    append_listening(store, "play", play)
    append_listening(store, "gate0_decision", decision)
    saved = store.read_state("listening")
    assert [r["kind"] for r in saved] == ["play", "gate0_decision"]
    assert [r["ir_sha256"] for r in saved] == [IR, IR]
    assert saved[0] == {"kind": "play", **play}


def test_append_listening_keeps_records_of_retired_kinds(tmp_path):
    store = Store(root=tmp_path / "local")
    old, _ = write_retired_leftovers(store)  # 없어진 블라인드 채점 기록이 든 파일
    append_listening(store, "play", {"ir_sha256": IR})
    assert store.read_state("listening") == [*old, {"kind": "play", "ir_sha256": IR}]


def test_append_listening_loses_no_record_under_threads(tmp_path):
    store = Store(root=tmp_path / "local")
    n_threads, per = 8, 15

    def work(k: int) -> None:
        for j in range(per):
            append_listening(store, "play", {"ir_sha256": IR, "k": k, "j": j})

    threads = [threading.Thread(target=work, args=(k,)) for k in range(n_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    got = sorted((r["k"], r["j"]) for r in store.read_state("listening"))
    assert got == sorted((k, j) for k in range(n_threads) for j in range(per))


@pytest.mark.parametrize("record", [{"rho": 0.5}, {"ir_sha256": "xyz"}])
def test_append_listening_rejects_record_without_valid_ir_sha256(tmp_path, record):
    store = Store(root=tmp_path / "local")
    append_listening(store, "spearman", {"ir_sha256": IR, "rho": 0.1})
    with pytest.raises(ValueError, match="ir_sha256"):
        append_listening(store, "spearman", record)
    assert store.read_state("listening") == [{"kind": "spearman", "ir_sha256": IR, "rho": 0.1}]
