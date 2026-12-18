# BeyondAIME reference comparison

This is a proposed reference runner for [Harbor PR #126](https://github.com/harbor-index/adapters/pull/126).
ByteDance-Seed publishes [100 Parquet rows](https://huggingface.co/datasets/ByteDance-Seed/BeyondAIME/tree/c705198ae1043810b1e1693bd879250b51a7a523)
without a harness or answer extractor. This runner is maintained in the contributor's
fork. The model and execution budget are pending coordination with Harbor.

## Reference protocol

The runner checks the original Parquet SHA-256 and reads one-based row IDs in the
frozen test split. It builds each instruction directly from the problem and the
agreed submission convention. It never reads a generated task or imports the adapter.
It uses Harbor 0.30.0 as a library for the same Docker sandbox and Terminus-2 agent.
Only the prompt reaches the agent. Each attempt runs as `solver` in a fresh,
offline Python 3.12 container with one CPU, 2 GiB of RAM and a 30-minute agent
timeout. The Dockerfile matches the [adapter image definition at f7a760c](https://github.com/jayaraopratik/adapters/blob/f7a760c395428078d42a0ddbce043402c3ce94a1/src/beyondaime/src/beyondaime/task-template/environment/Dockerfile).

After execution the runner collects `/app/answer.txt`, stops the environment
and compares the captured answer against the row's integer on the host. The
independent parser accepts at most 4 KiB of ASCII decimal digits with optional
surrounding ASCII whitespace and leading zeros. Missing or invalid answers score
zero. Agent timeouts still allow grading a submitted file. Other execution errors
interrupt the pass so a partial run cannot be reported as a full accuracy score.

## Checks without model access

From this directory, use Python 3.12 and uv. The dry run prints the row number
and SHA-256 of each complete agent instruction. Add `--source /path/to/test.parquet`
to work offline with the pinned file.

```bash
uv sync --locked
uv run --locked python -m unittest -v
uv run --locked python run.py --dry-run
```

## Proposed paired runs

Use the same dated model ID, agent defaults and task IDs on each side. Set
`MODEL` and configure its credentials on the host only after coordinating with
Harbor. From this directory, the reference command for the first five rows is

```bash
uv run --locked python run.py --model "$MODEL" --ids 1 2 3 4 5 \
    --out ../../jobs/beyondaime/reference-pilot
```

From the [adapter checkout](https://github.com/harbor-index/adapters/pull/126)
root, the corresponding Harbor commands are

```bash
mkdir -p datasets
root=$(mktemp -d "$PWD/datasets/pilot-XXXXXXXX")
(cd src/beyondaime && uv run --locked beyondaime --limit 5 --output-dir "$root/beyondaime")
harbor run -p "$root/beyondaime" -a terminus-2 -m "$MODEL" -n 1
```

Inspect pilot trajectories and errors. For the full test split omit both
`--ids 1 2 3 4 5` and `--limit 5`, regenerate in a new directory and use
a new output directory on every reference pass. Check one full pair before
scaling to three per side. Keep the run accuracies and report the mean, sample
SEM and range overlap. An oracle run alone does not establish model parity.
