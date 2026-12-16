"""batch_runner writes trajectories to the exported dataset; secrets must be redacted (#108495)."""

import json
import os

import pytest

from agent.trajectory import redact_trajectory_value

from batch_runner import BatchRunner, _append_jsonl, _process_batch_worker, _resume_path

SECRET = "sk-" + "proj-batchrunner-secret-1234567890"


def test_batch_worker_redacts_trajectory_before_append(tmp_path, monkeypatch):
    prompt = f"use api_key={SECRET}"
    result = {
        "success": True,
        "trajectory": [
            {"from": "human", "value": prompt},
            {"from": "gpt", "value": '<tool_call>{"name":"terminal","arguments":{"command":"curl -H \'Authorization: Bearer ' + SECRET + '\'"}}</tool_call>'},
        ],
        "reasoning_stats": {"has_any_reasoning": True},
        "tool_stats": {},
        "metadata": {},
        "completed": True,
        "api_calls": 1,
        "toolsets_used": [],
    }
    monkeypatch.setattr("batch_runner._process_single_prompt", lambda *a, **kw: result)

    _process_batch_worker((1, [(0, {"prompt": prompt})], tmp_path, set(), {"verbose": False}))

    raw = (tmp_path / "batch_1.jsonl").read_text(encoding="utf-8")
    assert SECRET not in raw
    rows = [json.loads(line) for line in raw.splitlines() if line.strip()]
    assert [t["from"] for t in rows[0]["conversations"]] == ["human", "gpt"]


def test_resume_still_skips_prompt_saved_in_redacted_form(tmp_path, monkeypatch):
    prompt = f"use api_key={SECRET}"
    runner = BatchRunner.__new__(BatchRunner)
    runner.output_dir = tmp_path
    runner.dataset = [{"prompt": prompt}, {"prompt": "other"}]
    result = {
        "success": True,
        "trajectory": [{"from": "human", "value": prompt}],
        "reasoning_stats": {"has_any_reasoning": True},
        "tool_stats": {}, "metadata": {}, "completed": True, "api_calls": 1, "toolsets_used": [],
    }
    monkeypatch.setattr("batch_runner._process_single_prompt", lambda *a, **kw: result)
    _process_batch_worker((1, [(0, runner.dataset[0])], tmp_path, set(), {"verbose": False}))

    remaining, skipped = runner._filter_dataset_by_completed(runner._scan_completed_prompts_by_content())

    assert skipped == [0]
    assert [idx for idx, _ in remaining] == [1]


def test_resume_distinguishes_prompts_with_identical_redactions(tmp_path, monkeypatch):
    first = f"use api_key={SECRET}"
    second = first + "other"
    assert redact_trajectory_value(first) == redact_trajectory_value(second)
    runner = BatchRunner.__new__(BatchRunner)
    runner.output_dir = tmp_path
    runner.batch_size = 1
    runner.dataset = [{"prompt": first}, {"prompt": second}]

    def process(index, entry, *args):
        return {
            "success": True, "trajectory": [{"from": "human", "value": entry["prompt"]}],
            "reasoning_stats": {"has_any_reasoning": bool(index)}, "tool_stats": {},
            "metadata": {}, "completed": True, "api_calls": 1, "toolsets_used": [],
        }

    monkeypatch.setattr("batch_runner._process_single_prompt", process)
    _process_batch_worker((1, [(0, runner.dataset[0])], tmp_path, set(), {}))
    assert runner._apply_resume()
    assert runner.batches == [[(1, runner.dataset[1])]]
    _process_batch_worker((1, runner.batches[0], tmp_path, set(), {}))
    assert not runner._apply_resume()
    raw = (tmp_path / "batch_1.jsonl").read_text()
    assert SECRET not in raw
    rows = [json.loads(line) for line in raw.splitlines()]
    assert all("prompt_fingerprint" not in row for row in rows)
    assert all(row["prompt_redacted"] for row in rows)
    assert runner._combine_batch_files() == (1, 1)
    assert "prompt_fingerprint" not in (tmp_path / "trajectories.jsonl").read_text()


def _disk_runner(tmp_path, prompts):
    runner = BatchRunner.__new__(BatchRunner)
    runner.output_dir = tmp_path
    runner.batch_size = 1
    runner.dataset_file = tmp_path / "input.jsonl"
    if prompts is not None:
        runner.dataset_file.write_text("".join(json.dumps({"prompt": p}) + "\n" for p in prompts))
    runner.dataset = runner._load_dataset()
    return runner


def _row(prompt, version="first"):
    return {"prompt_index": 0, "conversations": [{"from": "human", "value": prompt}], "version": version}


def test_only_input_metadata_is_persisted_and_only_in_private_journal(tmp_path):
    prompt = f"use api_key={SECRET}"
    r = _disk_runner(tmp_path, [prompt])
    batch = tmp_path / "batch_1.jsonl"
    _append_jsonl(batch, _row(prompt), original_prompt=prompt, dataset_stamp=r._dataset_stamp)
    # A previous release exports all matching files verbatim.
    exported = "".join(p.read_text() for p in tmp_path.glob("batch_*.jsonl"))
    assert json.loads(exported) == {**redact_trajectory_value(_row(prompt)), "prompt_redacted": True}
    journal = _resume_path(batch)
    assert json.loads(journal.read_text()) == {"offset": 0, "index": 0, "dataset": r._dataset_stamp}
    if os.name == "posix":
        assert journal.stat().st_mode & 0o777 == 0o600
    restarted = _disk_runner(tmp_path, None)
    restarted.run(resume=True)
    assert json.loads((tmp_path / "trajectories.jsonl").read_text()) == redact_trajectory_value(_row(prompt))

    # Same visible prompt and index, changed input.
    assert _disk_runner(tmp_path, [prompt + "new"])._apply_resume()


@pytest.mark.parametrize("kind", [
    "missing", "corrupt", pytest.param("symlink", marks=pytest.mark.require_symlinks), "hardlink",
])
def test_invalid_journal_retries_even_with_old_checkpoint(tmp_path, kind):
    prompt = f"use api_key={SECRET}"
    r = _disk_runner(tmp_path, [prompt])
    batch = tmp_path / "batch_1.jsonl"
    _append_jsonl(batch, _row(prompt), original_prompt=prompt, dataset_stamp=r._dataset_stamp)
    journal = _resume_path(batch)
    target = tmp_path / "outside"
    journal.rename(target)
    before = target.read_bytes()
    if kind == "corrupt":
        journal.write_text("partial")
    elif kind == "symlink":
        journal.symlink_to(target)
    elif kind == "hardlink":
        journal.hardlink_to(target)
    r._resumed_indices = {0}
    assert r._apply_resume()
    assert r._resumed_indices == set()
    if kind in {"symlink", "hardlink"}:
        with pytest.raises(OSError):
            _append_jsonl(batch, _row(prompt), original_prompt=prompt, dataset_stamp=r._dataset_stamp)
        assert target.read_bytes() == before
        assert len(batch.read_text().splitlines()) == 1


@pytest.mark.parametrize("fail_at", [1, 2])
def test_interrupted_publication_cannot_mark_prompt_complete(tmp_path, monkeypatch, fail_at):
    prompt = f"use api_key={SECRET}"
    r = _disk_runner(tmp_path, [prompt])
    batch = tmp_path / "batch_1.jsonl"
    with monkeypatch.context() as patch:
        calls = 0

        def fail(fd):
            nonlocal calls
            calls += 1
            if calls == fail_at:
                raise OSError("sync failed")

        patch.setattr(os, "fsync", fail)
        with pytest.raises(OSError, match="sync failed"):
            _append_jsonl(batch, _row(prompt), original_prompt=prompt, dataset_stamp=r._dataset_stamp)
    assert batch.read_bytes() == b""
    assert r._apply_resume()
    _append_jsonl(batch, _row(prompt), original_prompt=prompt, dataset_stamp=r._dataset_stamp)
    assert not r._apply_resume()


def test_legacy_masked_completion_requires_unique_index_and_unchanged_input(tmp_path):
    prompt = f"use api_key={SECRET}"
    r = _disk_runner(tmp_path, [prompt])
    batch = tmp_path / "batch_1.jsonl"
    batch.write_text(json.dumps(redact_trajectory_value(_row(prompt))) + "\n")
    assert not r._apply_resume()
    os.utime(batch, ns=(1, 1))
    assert _disk_runner(tmp_path, [prompt + "new"])._apply_resume()


@pytest.mark.parametrize("retry", ["success", "discarded", "failed", "invalid"])
def test_ambiguous_legacy_replay_reconciles_only_successful_replacements(tmp_path, retry):
    prompt = f"use api_key={SECRET}"
    r = _disk_runner(tmp_path, [prompt, prompt + "other"])
    batch = tmp_path / "batch_9.jsonl"
    batch.write_text(json.dumps(redact_trajectory_value(_row(prompt))) + "\n")
    assert r._apply_resume()
    assert [i for b in r.batches for i, _ in b] == [0, 1]

    row = _row(prompt, "retry")
    if retry == "discarded":
        row = dict(prompt_index=0, prompt=prompt, discarded="no_reasoning")
    elif retry == "failed":
        row["failed"] = True
    elif retry == "invalid":
        row["tool_stats"] = {"unrecognized tool": {}}
    _append_jsonl(tmp_path / "batch_1.jsonl", row, original_prompt=prompt, dataset_stamp=r._dataset_stamp)
    r._combine_batch_files()
    merged = [json.loads(line) for line in (tmp_path / "trajectories.jsonl").read_text().splitlines()]
    versions = [item["version"] for item in merged]
    assert versions == {"success": ["retry"], "discarded": [], "failed": ["first"], "invalid": ["first"]}[retry]


def test_retry_recovers_torn_batch_and_journal_records(tmp_path):
    prompt = f"use api_key={SECRET}"
    r = _disk_runner(tmp_path, [prompt])
    batch = tmp_path / "batch_1.jsonl"
    batch.write_bytes(b'{"prompt_index":')
    _resume_path(batch).write_bytes(b'{"offset":')
    assert r._apply_resume()
    _append_jsonl(batch, _row(prompt), original_prompt=prompt, dataset_stamp=r._dataset_stamp)
    assert not _disk_runner(tmp_path, None)._apply_resume()
    assert r._combine_batch_files() == (1, 1)


def test_completed_resume_refuses_linked_export(tmp_path):
    runner = _disk_runner(tmp_path, ["example"])
    (tmp_path / "batch_1.jsonl").write_text(json.dumps(_row("example")))
    target = tmp_path / "outside"
    target.write_text("unchanged")
    (tmp_path / "trajectories.jsonl").hardlink_to(target)
    with pytest.raises(OSError):
        runner.run(resume=True)
    assert target.read_text() == "unchanged"


def test_transitional_records_resume_exactly_and_merge_without_identifier(tmp_path):
    from agent.fingerprints import persistent_digest

    prompt = f"use api_key={SECRET}"
    r = _disk_runner(tmp_path, [prompt, prompt + "other"])
    row = redact_trajectory_value(_row(prompt))
    row["prompt_fingerprint"] = persistent_digest(prompt, purpose="batch-resume-v1")
    (tmp_path / "batch_1.jsonl").write_text(json.dumps(row) + "\n")
    assert r._apply_resume()
    assert r.batches == [[(1, r.dataset[1])]]
    assert r._combine_batch_files() == (1, 1)
    assert json.loads((tmp_path / "trajectories.jsonl").read_text()) == redact_trajectory_value(_row(prompt))


def test_transitional_collision_group_derives_each_identity_once(tmp_path, monkeypatch):
    prompts = [f"use api_key={SECRET}{i}" for i in range(257)]
    r = _disk_runner(tmp_path, prompts)
    displayed = redact_trajectory_value(prompts[0])
    assert all(redact_trajectory_value(text) == displayed for text in prompts)
    calls = []
    identities = {text: str(i) for i, text in enumerate(prompts)}

    def digest(text, *, purpose):
        assert purpose == "batch-resume-v1"
        calls.append(text)
        return identities[text]

    monkeypatch.setattr("agent.fingerprints.persistent_digest", digest)
    for batch in range(2):
        with (tmp_path / f"batch_{batch}.jsonl").open("w") as out:
            for index in range(batch, len(prompts), 2):
                out.write(json.dumps(dict(prompt=displayed, prompt_index=index, prompt_fingerprint=str(index))) + "\n")
    assert r._scan_completed_prompts_by_content() == set(prompts)
    assert len(calls) == len(prompts)


@pytest.mark.parametrize("discarded", [True, False])
def test_unrelated_append_never_promotes_old_batch_row(tmp_path, discarded):
    prompt = f"use api_key={SECRET}"
    r = _disk_runner(tmp_path, ["first", prompt, "third"])
    old = tmp_path / "batch_1.jsonl"
    row = dict(_row(prompt), prompt_index=1)
    if discarded:
        row = dict(prompt_index=1, prompt=prompt, discarded="no_reasoning")
    _append_jsonl(old, row, original_prompt=prompt, dataset_stamp=r._dataset_stamp)
    _resume_path(old).unlink()
    retry = tmp_path / "batch_0.jsonl"
    _append_jsonl(retry, dict(_row(prompt, "retry"), prompt_index=1),
                  original_prompt=prompt, dataset_stamp=r._dataset_stamp)
    _append_jsonl(old, dict(_row("third"), prompt_index=2), original_prompt="third")
    os.utime(old, ns=(old.stat().st_atime_ns, retry.stat().st_mtime_ns + 1000000000))
    assert prompt in r._scan_completed_prompts_by_content()
    assert r._combine_batch_files() == (2, 2)
    merged = [json.loads(line) for line in (tmp_path / "trajectories.jsonl").read_text().splitlines()]
    assert [row["version"] for row in merged if row["prompt_index"] == 1] == ["retry"]


def test_unindexed_unique_legacy_avoids_retry_and_reconciles_indexed_replay(tmp_path):
    prompt = f"use api_key={SECRET}"
    r = _disk_runner(tmp_path, [prompt])
    row = redact_trajectory_value(_row(prompt))
    del row["prompt_index"]
    (tmp_path / "batch_9.jsonl").write_text(json.dumps(row) + "\n")
    assert not r._apply_resume()
    _append_jsonl(tmp_path / "batch_0.jsonl", _row(prompt, "retry"),
                  original_prompt=prompt, dataset_stamp=r._dataset_stamp)
    r.run(resume=True)
    assert json.loads((tmp_path / "trajectories.jsonl").read_text())["version"] == "retry"


def test_new_generations_share_resume_and_export_winner(tmp_path, monkeypatch):
    prompt = f"use api_key={SECRET}"
    dataset = tmp_path / "input.jsonl"
    dataset.write_text(json.dumps({"prompt": prompt}) + "\n")
    monkeypatch.chdir(tmp_path)
    r = BatchRunner(str(dataset), batch_size=1, run_name="generations", num_workers=1)

    def publish(version, *, discard=False):
        result = {
            "success": True, "trajectory": [{"from": "human", "value": prompt}],
            "reasoning_stats": {"has_any_reasoning": not discard}, "tool_stats": {},
            "metadata": {"version": version}, "completed": True, "api_calls": 1, "toolsets_used": [],
        }
        monkeypatch.setattr("batch_runner._process_single_prompt", lambda *a: result)
        args = (0, r.batches[0], r.output_dir, set(), r._worker_config())
        _process_batch_worker(args)
        with pytest.raises(FileExistsError):
            _process_batch_worker(args)

    publish("first")
    first = r.output_dir / "batch_0_g1.jsonl"
    first_bytes = first.read_bytes()
    publish("second", discard=True)
    first.touch()
    assert first.read_bytes() == first_bytes
    assert not r._apply_resume()
    assert r._combine_batch_files() == (0, 2)

    # The current discard lacks proof. A prior completed row cannot stand in for it.
    _resume_path(r.output_dir / "batch_0_g2.jsonl").unlink()
    assert r._apply_resume()
    publish("third")
    # Simulate an older client appending a discard in an unversioned batch.
    _append_jsonl(r.output_dir / "batch_0.jsonl",
                  dict(prompt=prompt, prompt_index=0, discarded="no_reasoning"),
                  original_prompt=prompt, dataset_stamp=r._dataset_stamp)
    r.run(resume=True)
    exported = json.loads((r.output_dir / "trajectories.jsonl").read_text())
    assert exported["metadata"] == {"version": "third"}


def test_unindexed_legacy_collision_cannot_complete_either_input(tmp_path):
    prompt = f"use api_key={SECRET}"
    r = _disk_runner(tmp_path, [prompt, prompt + "other"])
    row = redact_trajectory_value(_row(prompt))
    del row["prompt_index"]
    (tmp_path / "batch_1.jsonl").write_text(json.dumps(row) + "\n")
    assert r._scan_completed_prompts_by_content() == set()
    _append_jsonl(tmp_path / "batch_0_g1.jsonl", _row(prompt, "retry"),
                  original_prompt=prompt, dataset_stamp=r._dataset_stamp)
    assert r._scan_completed_prompts_by_content() == {prompt}
    assert r._combine_batch_files() == (2, 2)


def test_unverified_pre_generation_discard_cannot_hide_legacy_trajectory(tmp_path):
    prompt = f"use api_key={SECRET}"
    r = _disk_runner(tmp_path, [prompt])
    (tmp_path / "batch_2.jsonl").write_text(json.dumps(redact_trajectory_value(_row(prompt))) + "\n")
    old = tmp_path / "batch_1.jsonl"
    _append_jsonl(old, dict(prompt=prompt, prompt_index=0, discarded="no_reasoning"),
                  original_prompt=prompt, dataset_stamp=r._dataset_stamp)
    _resume_path(old).unlink()
    assert not r._apply_resume()
    assert r._combine_batch_files() == (1, 2)


def test_short_row_write_rolls_back_even_when_full_json_was_written(tmp_path, monkeypatch):
    r = _disk_runner(tmp_path, ["<tool_call>[1,2]</tool_call>"])
    batch = tmp_path / "batch_0_g1.jsonl"
    original = os.write
    fail = False

    def short_write(fd, data):
        nonlocal fail
        if fail:
            raise OSError("no space for newline")
        if b'"prompt_redacted"' in bytes(data):
            fail = True
            return original(fd, data[:-1])
        return original(fd, data)

    with monkeypatch.context() as patch:
        patch.setattr(os, "write", short_write)
        with pytest.raises(OSError, match="no space"):
            _append_jsonl(batch, _row("<tool_call>[1,2]</tool_call>"), original_prompt="<tool_call>[1,2]</tool_call>", dataset_stamp=r._dataset_stamp)
    assert batch.read_bytes() == b""
    assert r._apply_resume()
    with monkeypatch.context() as patch:
        patch.setattr(os, "write", lambda fd, data: original(fd, data[:7]))
        _append_jsonl(batch, _row("<tool_call>[1,2]</tool_call>"), original_prompt="<tool_call>[1,2]</tool_call>", dataset_stamp=r._dataset_stamp)
    assert not r._apply_resume()


def test_malformed_conversations_never_interrupt_resume_or_export(tmp_path):
    r = _disk_runner(tmp_path, ["valid", "last"])
    rows = [
        {"prompt": "valid"}, {"conversations": 17},
        {"messages": [{"role": []}]}, {"conversations": [{"from": {}}]},
        {"messages": [{"role": "user", "content": "last"}]},
    ]
    (tmp_path / "batch_0.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    assert r._scan_completed_prompts_by_content() == {"valid", "last"}
    assert r._combine_batch_files() == (2, 1)
    assert [json.loads(line) for line in (tmp_path / "trajectories.jsonl").read_text().splitlines()] == [
        rows[0], rows[-1],
    ]


def test_rejected_bom_row_never_replaces_exportable_result(tmp_path):
    r = _disk_runner(tmp_path, ["<tool_call>[1,2]</tool_call>"])
    for version in (1, 2):
        batch = tmp_path / f"batch_0_g{version}.jsonl"
        _append_jsonl(batch, _row("<tool_call>[1,2]</tool_call>", version), original_prompt="<tool_call>[1,2]</tool_call>", dataset_stamp=r._dataset_stamp)
    batch.write_bytes(b"\xef\xbb\xbf" + batch.read_bytes())
    assert not r._apply_resume()
    assert r._combine_batch_files() == (1, 2)
    assert json.loads((tmp_path / "trajectories.jsonl").read_text())["version"] == 1


def test_unmarked_generation_row_matches_its_literal_prompt_despite_mask_collision(tmp_path):
    first, second = "<tool_call>[1,2]</tool_call>", "<tool_call>[1, 2]</tool_call>"
    r = _disk_runner(tmp_path, [first, second])
    assert redact_trajectory_value(first) == redact_trajectory_value(second) == second
    row = dict(_row(second), prompt_index=1)
    (tmp_path / "batch_0.jsonl").write_text(json.dumps(row) + "\n")
    assert r._scan_completed_prompts_by_content() == set()
    for version in (1, 2):
        batch = tmp_path / f"batch_0_g{version}.jsonl"
        _append_jsonl(batch, dict(row, version=version), original_prompt=second, dataset_stamp=r._dataset_stamp)
    assert r._scan_completed_prompts_by_content() == {second}
    assert r._combine_batch_files() == (1, 3)
    assert json.loads((tmp_path / "trajectories.jsonl").read_text())["version"] == 2


@pytest.mark.parametrize("damage", ["missing", "corrupt", "mismatched"])
def test_failed_retry_retains_earlier_export_and_dispatches_despite_checkpoint(tmp_path, monkeypatch, damage):
    prompt = "<tool_call>[1,2]</tool_call>"
    dataset = tmp_path / "input.jsonl"
    dataset.write_text(json.dumps({"prompt": prompt}) + "\n")
    monkeypatch.chdir(tmp_path)
    r = BatchRunner(str(dataset), batch_size=1, run_name="stale", num_workers=1)
    _append_jsonl(r.output_dir / "batch_0_g1.jsonl", _row(prompt),
                  original_prompt=prompt, dataset_stamp=r._dataset_stamp)
    newer = r.output_dir / "batch_0_g2.jsonl"
    _append_jsonl(newer, dict(prompt_index=0, prompt=prompt, discarded="no_reasoning"),
                  original_prompt=prompt, dataset_stamp=r._dataset_stamp)
    journal = _resume_path(newer)
    if damage == "missing":
        journal.unlink()
    elif damage == "corrupt":
        journal.write_text("invalid")
    else:
        journal.write_text(json.dumps(dict(offset=0, index=0, dataset=[])) + "\n")
    r._save_checkpoint(dict(r._empty_checkpoint(), completed_prompts=[0]))
    dispatched = []

    def pool(config, checkpoint, completed, lock):
        return [_process_batch_worker((0, r.batches[0], r.output_dir, completed, config))]

    def fail(index, *args):
        dispatched.append(index)
        return {"success": False}

    monkeypatch.setattr(r, "_run_pool", pool)
    monkeypatch.setattr("batch_runner._process_single_prompt", fail)
    r.run(resume=True)
    assert dispatched == [0]
    assert r._load_checkpoint()["completed_prompts"] == []
    assert r._apply_resume()
    assert json.loads((r.output_dir / "trajectories.jsonl").read_text())["version"] == "first"


def test_legacy_scan_classifies_each_display_bucket_once(tmp_path, monkeypatch):
    """Literal copies first force a per-row linear search to traverse the whole bucket."""
    import batch_runner

    literal = "<tool_call>[1, 2]</tool_call>"
    count = 128
    r = _disk_runner(tmp_path, [literal] * count + ["<tool_call>[1,2]</tool_call>"])
    (tmp_path / "batch_0.jsonl").write_text((json.dumps({"prompt": literal}) + "\n") * count)
    compared = 0

    class MeasuredText(str):
        def __ne__(self, other):
            nonlocal compared
            compared += 1
            return super().__ne__(other)

    extract = batch_runner._entry_prompt_text
    monkeypatch.setattr(batch_runner, "_entry_prompt_text", lambda row: MeasuredText(extract(row)))
    assert r._scan_completed_prompts_by_content() == set()
    assert compared <= len(r.dataset)


@pytest.mark.parametrize("prompt", ["plain", "<tool_call>[1,2]</tool_call>"])
def test_generation_requires_final_lf_but_legacy_eof_row_is_valid(tmp_path, prompt):
    runner = _disk_runner(tmp_path, [prompt, "legacy"])
    (tmp_path / "batch_0.jsonl").write_text(json.dumps({"prompt": "legacy"}))
    batch = tmp_path / "batch_1_g1.jsonl"
    _append_jsonl(batch, _row(prompt), original_prompt=prompt, dataset_stamp=runner._dataset_stamp)
    batch.write_bytes(batch.read_bytes()[:-1])
    with pytest.raises(OSError, match="fresh generation"):
        _append_jsonl(batch, _row(prompt), original_prompt=prompt, dataset_stamp=runner._dataset_stamp)
    assert runner._scan_completed_prompts_by_content() == {"legacy"}
    assert runner._combine_batch_files() == (1, 2)
    assert json.loads((tmp_path / "trajectories.jsonl").read_text()) == {"prompt": "legacy"}


@pytest.mark.parametrize("ambiguous", [False, True])
def test_plain_unindexed_legacy_replacement_requires_unique_input(tmp_path, ambiguous):
    runner = _disk_runner(tmp_path, ["plain"] * (2 if ambiguous else 1))
    (tmp_path / "batch_0.jsonl").write_text(json.dumps({"prompt": "plain"}))
    (tmp_path / "batch_0_g1.jsonl").write_text(
        json.dumps(dict(prompt_index=0, prompt="plain", discarded="no_reasoning")) + "\n"
    )
    assert runner._combine_batch_files() == (int(ambiguous), 2)


def test_deep_journal_record_does_not_hide_later_evidence(tmp_path, monkeypatch):
    prompts = ["<tool_call>[1,2]</tool_call>", "<tool_call>[3,4]</tool_call>"]
    runner = _disk_runner(tmp_path, prompts)
    batch = tmp_path / "batch_0_g1.jsonl"
    for index, prompt in enumerate(prompts):
        _append_jsonl(batch, dict(_row(prompt), prompt_index=index),
                      original_prompt=prompt, dataset_stamp=runner._dataset_stamp)
    journal = _resume_path(batch)
    second = journal.read_bytes().splitlines(keepends=True)[1]
    nested = b"[" * 2000 + b"]" * 2000 + b"\n"
    journal.write_bytes(nested + second)
    # The iterative decoder on newer interpreters can accept this depth.
    decode = json.loads

    def depth_limited(raw, **kwargs):
        if raw == nested:
            raise RecursionError("maximum decoding depth")
        return decode(raw, **kwargs)

    monkeypatch.setattr(json, "loads", depth_limited)
    assert runner._scan_completed_prompts_by_content() == {prompts[1]}
    assert runner._combine_batch_files() == (2, 1)


def test_unverified_fallback_is_visible_once_and_never_completes_the_prompt(tmp_path):
    prompt = "<tool_call>[1,2]</tool_call>"
    runner = _disk_runner(tmp_path, [prompt])
    for version in (1, 10, 11):
        batch = tmp_path / f"batch_0_g{version}.jsonl"
        row = _row(prompt, version) if version != 11 else dict(
            prompt=prompt, prompt_index=0, discarded="no_reasoning",
        )
        _append_jsonl(batch, row, original_prompt=prompt, dataset_stamp=runner._dataset_stamp)
        _resume_path(batch).unlink()
    assert runner._apply_resume()
    assert runner._combine_batch_files() == (1, 3)
    assert json.loads((tmp_path / "trajectories.jsonl").read_text())["version"] == 10


def test_export_derives_transitional_identities_only_for_competing_rows(tmp_path, monkeypatch):
    prompts = [f"use api_key={SECRET}{i}" for i in range(257)]
    runner = _disk_runner(tmp_path, prompts)
    row = redact_trajectory_value(_row(prompts[0]))
    row["prompt_fingerprint"] = "0"
    (tmp_path / "batch_0.jsonl").write_text(json.dumps(row) + "\n")
    calls = []

    def digest(text, *, purpose):
        calls.append(text)
        return str(prompts.index(text))

    monkeypatch.setattr("agent.fingerprints.persistent_digest", digest)
    assert runner._combine_batch_files() == (1, 1)
    assert calls == []
    assert runner._scan_completed_prompts_by_content() == {prompts[0]}
    assert len(calls) == len(prompts)
    calls.clear()
    competing = tmp_path / "batch_1_g1.jsonl"
    _append_jsonl(competing, _row(prompts[0], "later"), original_prompt=prompts[0],
                  dataset_stamp=runner._dataset_stamp)
    _resume_path(competing).unlink()
    assert runner._combine_batch_files() == (1, 2)
    assert len(calls) == len(prompts)
    assert json.loads((tmp_path / "trajectories.jsonl").read_text())["version"] == "first"


def test_unreadable_batch_aborts_resume_before_any_dispatch(tmp_path, monkeypatch):
    dataset = tmp_path / "input.jsonl"
    dataset.write_text(json.dumps({"prompt": "first"}) + "\n")
    monkeypatch.chdir(tmp_path)
    runner = BatchRunner(str(dataset), batch_size=1, run_name="unreadable", num_workers=1)
    (runner.output_dir / "batch_0_g1.jsonl").write_text(json.dumps(_row("first")) + "\n")
    runner._save_checkpoint(dict(runner._empty_checkpoint(), completed_prompts=[0]))
    runner._combine_batch_files()
    export = runner.output_dir / "trajectories.jsonl"
    before = export.read_bytes()
    # A directory is unreadable as a batch file even when running as root.
    blocked = runner.output_dir / "batch_1_g1.jsonl"
    blocked.mkdir()
    monkeypatch.setattr(runner, "_run_pool", lambda *args: pytest.fail("unnecessary dispatch"))
    with pytest.raises(OSError, match="resume"):
        runner.run(resume=True)
    assert runner._load_checkpoint()["completed_prompts"] == [0]
    assert export.read_bytes() == before
    blocked.rmdir()
    runner.run(resume=True)
    assert export.read_bytes() == before


def test_interrupted_export_keeps_previous_file(tmp_path, monkeypatch):
    from pathlib import Path

    runner = _disk_runner(tmp_path, ["plain"])
    source = tmp_path / "batch_0_g1.jsonl"
    source.write_text(json.dumps(_row("plain")) + "\n")
    output = tmp_path / "trajectories.jsonl"
    output.write_text("previous\n")
    real_open = Path.open
    reads = 0

    def interrupt(path, *args, **kwargs):
        nonlocal reads
        if path == source:
            reads += 1
            if reads == 2:
                raise OSError("second pass interrupted")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", interrupt)
    with pytest.raises(OSError, match="second pass"):
        runner._combine_batch_files()
    assert output.read_text() == "previous\n"
    assert not list(tmp_path.glob(".trajectories-*.tmp"))
    assert runner._combine_batch_files() == (1, 1)
    assert json.loads(output.read_text()) == _row("plain")


def test_unverified_fallback_does_not_override_verified_discard(tmp_path):
    prompt = "<tool_call>[1,2]</tool_call>"
    runner = _disk_runner(tmp_path, [prompt])
    _append_jsonl(tmp_path / "batch_0_g1.jsonl", dict(prompt=prompt, prompt_index=0, discarded="no_reasoning"),
                  original_prompt=prompt, dataset_stamp=runner._dataset_stamp)
    later = tmp_path / "batch_0_g2.jsonl"
    _append_jsonl(later, _row(prompt), original_prompt=prompt, dataset_stamp=runner._dataset_stamp)
    _resume_path(later).unlink()
    assert runner._apply_resume()
    assert runner._combine_batch_files() == (0, 2)


@pytest.mark.parametrize("indexed", [True, False])
def test_inferred_legacy_discard_resumes_but_never_hides_a_result(tmp_path, indexed):
    prompt = "<tool_call>[1,2]</tool_call>"
    shown = redact_trajectory_value(prompt)
    assert shown != prompt
    runner = _disk_runner(tmp_path, [prompt])
    batch = tmp_path / "batch_0.jsonl"
    discard = {"prompt": shown, "discarded": "no_reasoning"}
    if indexed:
        discard["prompt_index"] = 0
    batch.write_text(json.dumps(discard) + "\n")
    assert runner._scan_completed_prompts_by_content() == {prompt}
    visible = _row(shown)
    batch.write_text(json.dumps(visible) + "\n" + json.dumps(discard) + "\n")
    runner.run(resume=True)
    assert json.loads((tmp_path / "trajectories.jsonl").read_text()) == visible
    assert runner._combine_batch_files() == (1, 1)


@pytest.mark.parametrize("deferred", [False, True])
@pytest.mark.parametrize("matching", [False, True])
def test_transitional_discard_must_match_the_visible_input_index(tmp_path, monkeypatch, deferred, matching):
    first = f"use api_key={SECRET}"
    second = first + "other"
    shown = redact_trajectory_value(first)
    assert redact_trajectory_value(second) == shown
    runner = _disk_runner(tmp_path, [first, second])
    monkeypatch.setattr("agent.fingerprints.persistent_digest", lambda text, *, purpose: str([first, second].index(text)))
    discard = dict(prompt=shown, prompt_index=0, discarded="no_reasoning",
                   prompt_fingerprint="0" if matching else "1")
    rows = [discard, _row(shown)] if deferred else [_row(shown), discard]
    for number, row in enumerate(rows):
        (tmp_path / f"batch_{number}.jsonl").write_text(json.dumps(row) + "\n")
    assert runner._combine_batch_files() == (0 if matching else 1, 2)


@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize("indexed", [False, True])
def test_shared_prompt_does_not_collapse_independent_legacy_results(tmp_path, split, indexed):
    runner = _disk_runner(tmp_path, ["plain"])
    rows = []
    for i, answer in enumerate(("first answer", "second answer")):
        row = _row("plain", i)
        row["conversations"].append({"from": "gpt", "value": answer})
        if not indexed:
            del row["prompt_index"]
        rows.append(row)
        with (tmp_path / f"batch_{i if split else 0}.jsonl").open("a") as out:
            out.write(json.dumps(row) + "\n")

    runner.run(resume=True)
    export = tmp_path / "trajectories.jsonl"
    assert [json.loads(line) for line in export.read_text().splitlines()] == rows

    # A generation suffix alone does not identify which input was retried.
    unindexed = _row("plain", "no evidence")
    del unindexed["prompt_index"]
    (tmp_path / "batch_0_g1.jsonl").write_text(json.dumps(unindexed) + "\n")
    runner.run(resume=True)
    assert [json.loads(line) for line in export.read_text().splitlines()] == rows

    # These are actual indexed attempts from subsequent generations.
    retry = _row("plain", "replacement")
    (tmp_path / "batch_0_g2.jsonl").write_text(json.dumps(retry) + "\n")
    runner.run(resume=True)
    assert json.loads(export.read_text()) == retry
    discard = dict(prompt="plain", prompt_index=0, discarded="no_reasoning")
    (tmp_path / "batch_0_g3.jsonl").write_text(json.dumps(discard) + "\n")
    runner.run(resume=True)
    assert export.read_text() == ""


def test_unverified_masked_retry_cannot_replace_independent_legacy_results(tmp_path):
    prompt = f"use api_key={SECRET}"
    runner = _disk_runner(tmp_path, [prompt])
    rows = [redact_trajectory_value(_row(prompt, i)) for i in range(2)]
    del rows[0]["prompt_index"]
    (tmp_path / "batch_9.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    retry = tmp_path / "batch_0_g1.jsonl"
    _append_jsonl(retry, _row(prompt, "retry"), original_prompt=prompt, dataset_stamp=runner._dataset_stamp)
    journal = _resume_path(retry)
    evidence = journal.read_bytes()
    journal.unlink()
    assert runner._apply_resume()
    assert runner._combine_batch_files() == (2, 2)
    export = tmp_path / "trajectories.jsonl"
    assert [json.loads(line) for line in export.read_text().splitlines()] == rows
    journal.write_bytes(evidence)
    journal.chmod(0o600)
    runner.run(resume=True)
    assert json.loads(export.read_text())["version"] == "retry"
    assert SECRET not in export.read_text()


@pytest.mark.parametrize("deferred", [True, False])
def test_mismatched_fingerprint_cannot_collapse_legacy_results(tmp_path, monkeypatch, deferred):
    first = f"use api_key={SECRET}"
    second = first + "other"
    shown = redact_trajectory_value(first)
    runner = _disk_runner(tmp_path, [first, second])
    monkeypatch.setattr("agent.fingerprints.persistent_digest", lambda text, *, purpose: str([first, second].index(text)))
    rows = [_row(shown, i) for i in range(2)]
    (tmp_path / "batch_1.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    replay = tmp_path / ("batch_0.jsonl" if deferred else "batch_2.jsonl")
    retry = dict(_row(shown, "retry"), prompt_fingerprint="1")
    replay.write_text(json.dumps(retry) + "\n")
    assert runner._combine_batch_files() == (2, 2)
    export = tmp_path / "trajectories.jsonl"
    assert [json.loads(line) for line in export.read_text().splitlines()] == rows
    retry["prompt_fingerprint"] = "0"
    replay.write_text(json.dumps(retry) + "\n")
    assert runner._combine_batch_files() == (1, 2)
    assert json.loads(export.read_text()) == _row(shown, "retry")
