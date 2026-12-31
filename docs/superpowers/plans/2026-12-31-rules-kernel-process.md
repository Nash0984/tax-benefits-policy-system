# Rules kernel process Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Run the pinned rules jawn release in a local Node process that Python can ask for answers.

**Architecture:** `pin-rules-jawn` packs the engine, catalogs and rules of the locked commit into one
hashed archive. Python verifies and unpacks it, starts `server.mjs`, and exchanges one JSON object
per line on stdin and stdout. No page uses the kernel in this plan.

**Tech Stack:** Python 3.12 standard library, Node 22 built-in modules only (no npm install).

**Spec:** `docs/superpowers/specs/2026-12-31-task-first-rebuild-design.md` (order of work, step 1).

## Global Constraints

- Node 22 or newer. Runs on any host, so no `select` on pipes and no Unix-only calls.
- The kernel opens no port, calls no network, calls no AI, reads no household data from disk.
- The kernel refuses to start on any hash mismatch.
- If the process dies, restart it once. After that report unavailable. Never substitute an answer.
- Locked commit stays `1826d6a01d961bcfd7597fb4cd83c33ccb74c6fb`.
- ASCII only. No Python module over 1000 lines. Household facts are never logged.
- Checks before each commit: `ruff check src tests`, `mypy --strict src`, `pytest`.

## Review Focus

- Two requests at once: each caller gets its own answer, matched by request id (Task 3).
- A hung engine: the call fails after the timeout and the process is replaced (Task 3).
- A fact value containing newlines or non-ASCII text: the line protocol stays intact (Task 3).
- A tampered or truncated archive, or a path such as `../x` inside it: nothing is unpacked (Task 1).
- Node missing from the host: a clear unavailable error, and the web app still starts (Task 4).

## Files

| File | Job |
|---|---|
| `src/policy_system/kernel/__init__.py` | exports `Kernel`, `KernelError`, `KernelUnavailable` |
| `src/policy_system/kernel/pack.py` | write, verify and unpack the release archive |
| `src/policy_system/kernel/server.mjs` | line protocol over the rules jawn library |
| `src/policy_system/kernel/client.py` | start, ask, restart, stop |
| `rules-jawn/pack.tar.gz` | the archive for the locked commit, about 6 MB |

---

### Task 1: Release archive

**Files:** Create `kernel/__init__.py`, `kernel/pack.py`, `tests/test_rules_kernel_pack.py`.

**Interfaces:**
- Consumes: `RulesJawnLockError` from `persistence.rules_jawn_figures`.
- Produces: `write_pack(checkout: Path, out_path: Path) -> dict[str, str]` returning keys
  `path`, `sha256`, `engine_sha256`; and
  `unpack_pack(lock: Mapping[str, Any], lock_dir: Path, dest: Path) -> Path` returning the root.
- Archive members: `rules/`, `catalogs/*.json`, `rule-engine/*.js`, `rule-engine/*.py`,
  `rule-lookup/*.js`, `rule-publishing/manifest.js`, `package.json`. No `*.test.js`.
- Members are sorted, with mtime, uid and gid 0 and gzip mtime 0, so the hash is repeatable.
- `engine_sha256` is the SHA-256 of `"<sha256> <path>\n"` lines for the `rule-engine` and
  `rule-lookup` members in path order.

- [ ] **Step 1: Write the failing tests** (build a tiny fake checkout in `tmp_path`)

```python
def test_pack_is_repeatable(tmp_path, checkout):
    a, b = write_pack(checkout, tmp_path / "a.tgz"), write_pack(checkout, tmp_path / "b.tgz")
    assert a["sha256"] == b["sha256"]

def test_unpack_refuses_hash_mismatch(tmp_path, checkout):
    info = write_pack(checkout, tmp_path / "pack.tar.gz")
    (tmp_path / "pack.tar.gz").write_bytes(b"changed")
    with pytest.raises(RulesJawnLockError):
        unpack_pack({"pack": info}, tmp_path, tmp_path / "out")
    assert not (tmp_path / "out").exists()

def test_unpack_refuses_path_outside_root(tmp_path, evil_pack_info):
    with pytest.raises(RulesJawnLockError):
        unpack_pack({"pack": evil_pack_info}, tmp_path, tmp_path / "out")

def test_unpack_without_pack_entry(tmp_path):
    with pytest.raises(RulesJawnLockError):
        unpack_pack({}, tmp_path, tmp_path / "out")
```

- [ ] **Step 2:** `pytest tests/test_rules_kernel_pack.py` fails on the missing module.
- [ ] **Step 3:** Implement both functions. Extract with `tarfile` `filter="data"`, and turn its errors into `RulesJawnLockError`.
- [ ] **Step 4:** The same command passes.
- [ ] **Step 5:** Commit `Add the hashed rules jawn release archive`.

### Task 2: Pin command and the real archive

**Files:** Modify `interfaces/cli.py` (`_pin_rules_jawn`). Create `rules-jawn/pack.tar.gz`.
Modify `rules-jawn/release-lock.json`. Test in `tests/test_rules_kernel_pack.py`.

**Interfaces:**
- Consumes: `write_pack`.
- Produces: lock key `"pack": {"path", "sha256", "engine_sha256"}`, written after
  `pin_rules_jawn_release` has written the rest of the lock.

- [ ] **Step 1: Write the failing test**

```python
def test_repository_lock_names_a_matching_pack():
    lock = read_lock()
    data = (RULES_JAWN_DIR / lock["pack"]["path"]).read_bytes()
    assert hashlib.sha256(data).hexdigest() == lock["pack"]["sha256"]
    assert lock["commit"] == "1826d6a01d961bcfd7597fb4cd83c33ccb74c6fb"
```

- [ ] **Step 2:** It fails with `KeyError: 'pack'`.
- [ ] **Step 3:** Extend `_pin_rules_jawn`. Then check out the locked commit and run the command:

```bash
git clone https://github.com/Nash0984/rules-jawn /tmp/rj && git -C /tmp/rj checkout 1826d6a01d961bcfd7597fb4cd83c33ccb74c6fb
policy-system pin-rules-jawn /tmp/rj
git diff --stat rules-jawn
```

Expected: `pack.tar.gz` added, `release-lock.json` gains `pack`, no record file changes.
- [ ] **Step 4:** `pytest tests/test_rules_kernel_pack.py tests/test_rules_jawn_figures.py` passes.
- [ ] **Step 5:** Commit `Pin the rules jawn release archive`.

### Task 3: Kernel process and client

**Files:** Create `kernel/server.mjs`, `kernel/client.py`, `tests/test_rules_kernel.py`.
Modify `pyproject.toml` (`package-data` gains `"kernel/*.mjs"`).

**Interfaces:**
- Consumes: `unpack_pack`.
- Protocol: server takes the unpacked root as `argv[2]`, prints `{"ready":true,"release":{...}}`,
  then answers `{"id","op","args"}` with `{"id","ok":true,"result"}` or
  `{"id","ok":false,"error":{"status","code","message"}}`. `console.log` goes to stderr.
- Ops: `release` -> `service.release()`; `evaluate_rule` -> `service.evaluateRule(args)`;
  `evaluate_program` -> `service.evaluateProgramDecision(args)`;
  `missing_facts` -> `RuleBook.missingFacts(args.id, args.facts, args.on)`.
  `service` is `loadRuleService({root})` from `rule-lookup/rule-library.js`.
- Produces:

```python
class KernelUnavailable(RuntimeError): ...
class KernelError(ValueError):  # .status: int, .code: str
class Kernel:
    def __init__(self, lock_path: Path = RELEASE_LOCK_PATH, node: str = "node", timeout: float = 20.0) -> None
    def ask(self, op: str, args: Mapping[str, Any]) -> Any
    def release(self) -> dict[str, Any]   # adds "commit" and "engine_sha256" from the lock
    def close(self) -> None
```

`ask` is thread safe (one lock). Replies are read by a reader thread into a queue. On a timeout or
a dead process it kills, restarts and resends once, then raises `KernelUnavailable`.

- [ ] **Step 1: Write the failing tests** (one `kernel` fixture shared by the module; values verified at the locked commit)

```python
RULE = "snap-abawd-medically-unfit-exception"
FACTS = {"receivesDisabilityBenefits": True, "obviouslyUnfitPerStateAgency": False,
         "hasMedicalPersonnelStatementOfUnfitness": False}

def test_evaluate_rule(kernel):
    r = kernel.ask("evaluate_rule", {"id": RULE, "on": "2026-12-30", "facts": FACTS})
    assert r["value"] is True and r["explanation"]["sources"]

def test_missing_facts(kernel):
    assert kernel.ask("missing_facts", {"id": RULE, "on": "2026-12-30", "facts": {}}) == sorted(FACTS)

@pytest.mark.parametrize("args,status,code", [
    ({"id": "nope", "on": "2026-12-30"}, 404, "unknown_rule"),
    ({"id": RULE, "on": "12/30/2026"}, 400, "bad_day"),
    ({"id": RULE, "on": "2026-12-30", "facts": {}}, 422, "rule_refused"),
])
def test_errors(kernel, args, status, code):
    with pytest.raises(KernelError) as e:
        kernel.ask("evaluate_rule", args)
    assert (e.value.status, e.value.code) == (status, code)

def test_pa_snap_is_not_modelled(kernel):
    r = kernel.ask("evaluate_program", {"program": "snap", "jurisdiction": "PA", "on": "2026-12-30", "facts": {}})
    assert (r["status"], r["coverage"]) == ("unsupported", "not_modelled")

def test_release_names_commit_and_engine(kernel):
    r = kernel.release()
    assert r["commit"].startswith("1826d6a") and len(r["engine_sha256"]) == 64

def test_newlines_and_accents_keep_the_protocol(kernel):
    with pytest.raises(KernelError):
        kernel.ask("evaluate_rule", {"id": "a\nb \u00e9", "on": "2026-12-30"})
    assert kernel.release()["rules"] > 7000

def test_concurrent_calls_get_their_own_answers(kernel):
    days = [f"2026-12-{d:02d}" for d in range(1, 21)]
    with ThreadPoolExecutor(8) as pool:
        got = pool.map(lambda d: kernel.ask("evaluate_rule", {"id": RULE, "on": d, "facts": FACTS})["day"], days)
    assert list(got) == days

def test_restarts_after_the_process_dies(kernel):
    kernel._process.kill()
    assert kernel.release()["name"] == "rules-jawn"

def test_hung_server_is_reported_unavailable(tmp_path):
    fake = tmp_path / "node"  # a script that prints the ready line, then sleeps
    ...
    with pytest.raises(KernelUnavailable):
        Kernel(node=str(fake), timeout=1).ask("release", {})
```

For the last test, give `Kernel.__init__` a `command: Sequence[str] | None = None` that replaces
`[node, server_path, root]`, and pass `[sys.executable, str(script)]` so it runs on any host.

- [ ] **Step 2:** `pytest tests/test_rules_kernel.py` fails on the missing module.
- [ ] **Step 3:** Implement `server.mjs` (`node:readline`, imports by `pathToFileURL` from the root) and `client.py`.
- [ ] **Step 4:** The same command passes, and `mypy --strict src` passes.
- [ ] **Step 5:** Commit `Add the local rules kernel process`.

### Task 4: Image, CI and a check command

**Files:** Modify `Dockerfile`, `.github/workflows/checks.yml`, `interfaces/cli.py`, `README.md`.
Test in `tests/test_rules_kernel.py`.

**Interfaces:**
- Produces: `policy-system check-kernel`, printing the release JSON and exit 0, or
  `ERROR: <reason>` on stderr and exit 1.

- [ ] **Step 1: Write the failing tests**

```python
def test_check_kernel_reports_the_release(capsys):
    assert main(["check-kernel"]) == 0
    assert "1826d6a" in capsys.readouterr().out

def test_missing_node_is_unavailable(monkeypatch, capsys):
    monkeypatch.setenv("PATH", "")
    with pytest.raises(KernelUnavailable):
        Kernel().ask("release", {})
    assert main(["check-kernel"]) == 1
```

- [ ] **Step 2:** `pytest tests/test_rules_kernel.py -k "check_kernel or missing_node"` fails.
- [ ] **Step 3:** Add the command. In `Dockerfile` copy `node` from `node:22-slim` into `/usr/local/bin/node`.
  In `checks.yml` make sure both jobs run `actions/setup-node`. State the Node 22 need in `README.md`.
- [ ] **Step 4:** All three checks pass. `docker build .` then `docker run --rm IMAGE policy-system check-kernel` exits 0 (CI or a host with Docker).
- [ ] **Step 5:** Commit `Ship Node with the app and add check-kernel`.
