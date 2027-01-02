"""The local rules kernel. Expected values were checked against rules jawn at the locked commit."""

from __future__ import annotations

import sys
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from policy_system.decide_eligibility.kernel import Kernel, KernelError, KernelUnavailable
from policy_system.web_app.cli import main

RULE = "snap-abawd-medically-unfit-exception"
FACTS = {
    "receivesDisabilityBenefits": True,
    "obviouslyUnfitPerStateAgency": False,
    "hasMedicalPersonnelStatementOfUnfitness": False,
}
ON = "2026-12-30"


@pytest.fixture(scope="module")
def kernel() -> Iterator[Kernel]:
    running = Kernel()
    yield running
    running.close()


def test_evaluate_rule(kernel: Kernel) -> None:
    result = kernel.ask("evaluate_rule", {"id": RULE, "on": ON, "facts": FACTS})
    assert result["value"] is True and result["explanation"]["sources"]


def test_missing_facts(kernel: Kernel) -> None:
    assert kernel.ask("missing_facts", {"id": RULE, "on": ON, "facts": {}}) == sorted(FACTS)


@pytest.mark.parametrize(
    "op,args,status,code",
    [
        ("evaluate_rule", {"id": "nope", "on": ON}, 404, "unknown_rule"),
        ("evaluate_rule", {"id": RULE, "on": "12/30/2026"}, 400, "bad_day"),
        ("evaluate_rule", {"id": RULE, "on": ON, "facts": {}}, 422, "rule_refused"),
        ("missing_facts", {"id": "nope", "on": ON, "facts": {}}, 404, "unknown_rule"),
        ("shutdown", {}, 400, "unknown_op"),
    ],
)
def test_errors(kernel: Kernel, op: str, args: dict[str, object], status: int, code: str) -> None:
    with pytest.raises(KernelError) as caught:
        kernel.ask(op, args)
    assert (caught.value.status, caught.value.code) == (status, code)


def test_pa_snap_reports_partial_coverage(kernel: Kernel) -> None:
    result = kernel.ask(
        "evaluate_program", {"program": "snap", "jurisdiction": "PA", "on": ON, "facts": {}}
    )
    assert (result["status"], result["coverage"]) == ("needs_facts", "partial")


def test_release_names_commit_and_engine(kernel: Kernel) -> None:
    release = kernel.release()
    assert release["commit"].startswith("c11c49ca") and len(release["engine_sha256"]) == 64


def test_newlines_and_accents_keep_the_protocol(kernel: Kernel) -> None:
    with pytest.raises(KernelError):
        kernel.ask("evaluate_rule", {"id": "a\nb \u00e9 \u2028", "on": ON})
    assert kernel.release()["rules"] > 7000


def test_concurrent_calls_get_their_own_answers(kernel: Kernel) -> None:
    days = [f"2026-12-{day:02d}" for day in range(1, 21)]

    def answered_day(day: str) -> str:
        return str(kernel.ask("evaluate_rule", {"id": RULE, "on": day, "facts": FACTS})["day"])

    with ThreadPoolExecutor(8) as pool:
        assert list(pool.map(answered_day, days)) == days


def test_restarts_after_the_process_dies(kernel: Kernel) -> None:
    kernel.release()
    assert kernel._process is not None
    kernel._process.kill()
    kernel._process.wait()
    assert kernel.release()["name"] == "rules-jawn"


def test_hung_server_is_reported_unavailable(tmp_path: Path) -> None:
    script = tmp_path / "hung.py"
    script.write_text('import time\nprint(\'{"ready": true}\', flush=True)\ntime.sleep(60)\n')
    hung = Kernel(command=[sys.executable, str(script)], timeout=1)
    with pytest.raises(KernelUnavailable):
        hung.ask("release", {})
    assert hung._process is None


def test_check_kernel_reports_the_release(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check-kernel"]) == 0
    assert "c11c49ca" in capsys.readouterr().out


def test_missing_node_is_unavailable(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PATH", "")
    with pytest.raises(KernelUnavailable):
        Kernel().ask("release", {})
    assert main(["check-kernel"]) == 1
    assert capsys.readouterr().err.startswith("ERROR: ")


def test_hung_server_that_stops_reading_is_reported_unavailable(tmp_path: Path) -> None:
    script = tmp_path / "deaf.py"
    script.write_text('import time\nprint(\'{"ready": true}\', flush=True)\ntime.sleep(30)\n')
    deaf = Kernel(command=[sys.executable, str(script)], timeout=1)
    started = time.monotonic()
    with pytest.raises(KernelUnavailable):
        deaf.ask("release", {"padding": "x" * 1_000_000})
    assert time.monotonic() - started < 10


@pytest.mark.parametrize("number", [float("nan"), float("inf")])
def test_non_finite_number_is_a_bad_request_not_an_outage(kernel: Kernel, number: float) -> None:
    kernel.release()
    process = kernel._process
    with pytest.raises(KernelError) as caught:
        kernel.ask("evaluate_rule", {"id": RULE, "on": ON, "facts": {"income": number}})
    assert (caught.value.status, caught.value.code) == (400, "bad_facts")
    assert kernel._process is process
