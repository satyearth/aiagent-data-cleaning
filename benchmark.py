"""Reproducible local measurements using generated CSVs and Streamlit AppTest."""

from statistics import median
from time import perf_counter

from streamlit.testing.v1 import AppTest

from cleaner.cleaning import Action
from cleaner.exporting import export_dataset
from cleaner.loading import load_dataset
from cleaner.planning import commit, prepare
from cleaner.session import Session


def synthetic(rows: int, columns: int, sparse: bool) -> bytes:
    headers = ["amount", *(f"label_{i}" for i in range(1, columns))]
    lines = [",".join(headers)]
    for i in range(rows):
        value = str(i % 120 + 1) if i % 5 else ""
        row = ["" if sparse and (i + j) % 10 else "North" for j in range(1, columns)]
        lines.append(",".join([value, *row]))
    return "\n".join(lines).encode()


def measure(name: str, rows: int, columns: int, sparse: bool = False) -> None:
    raw = synthetic(rows, columns, sparse)
    begin = perf_counter()
    frame = load_dataset("benchmark.csv", raw)
    parsed = perf_counter()
    session = Session(frame)
    profiled = perf_counter()
    plan = prepare(session)
    planned = perf_counter()
    commit(session, plan, approved=True)
    applied = perf_counter()
    export_dataset(session.working, "csv")
    exported = perf_counter()
    session.apply(session.propose(Action(operation="undo", reason="Benchmark")), approved=True)
    undone = perf_counter()
    if not session.working.equals(session.original):
        raise RuntimeError("Undo mismatch.")
    app = AppTest.from_file("streamlit_app.py", default_timeout=90).run()
    started = perf_counter()
    app.file_uploader[0].upload("benchmark.csv", raw).run()
    uploaded = perf_counter()
    if app.exception or app.session_state["dataset"].stats.rows != rows:
        raise RuntimeError("Upload failed.")
    reruns = []
    for _ in range(3):
        t = perf_counter()
        app.run()
        reruns.append(perf_counter() - t)
        if app.exception:
            raise RuntimeError("Rerender failed.")
    print(
        name,
        rows,
        columns,
        len(plan.steps),
        *(
            round(1000 * x, 1)
            for x in (
                uploaded - started,
                parsed - begin,
                profiled - parsed,
                planned - profiled,
                applied - planned,
                undone - exported,
                exported - applied,
                median(reruns),
            )
        ),
        flush=True,
    )


if __name__ == "__main__":
    print("shape rows cols steps upload_total parse profile plan commit undo export rerun_ms")
    measure("wide", 80, 250)
    measure("sparse", 10000, 12, True)
    measure("tall", 100000, 3)
