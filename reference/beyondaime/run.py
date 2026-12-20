"""Proposed BeyondAIME reference evaluation from the original Parquet rows."""

import argparse
import asyncio
import hashlib
import io
import json
import re
import stat
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.request import urlopen

import pyarrow.parquet as pq

REVISION = "c705198ae1043810b1e1693bd879250b51a7a523"
URL = f"https://huggingface.co/datasets/ByteDance-Seed/BeyondAIME/resolve/{REVISION}/data/test.parquet"
SHA256 = "969750458ae4796e783b6b5ae004cf48587f10683bd5b5ac00220c50561e1df6"
SANDBOX = Path(__file__).resolve().parent / "environment"
OUTPUT = "/app/answer.txt"


def load_rows(source: Path | None) -> list[dict]:
    if source is None:
        with urlopen(URL, timeout=60) as response:
            raw = response.read()
    else:
        raw = source.read_bytes()
    if hashlib.sha256(raw).hexdigest() != SHA256:
        raise ValueError(f"Expected data/test.parquet at {REVISION}")
    rows = pq.read_table(io.BytesIO(raw), columns=["problem", "answer"]).to_pylist()
    if len(rows) != 100:
        raise ValueError("Expected all 100 test rows")
    return rows


def instruction(problem: str) -> str:
    return (
        problem
        + "\n\nWrite your final answer to `/app/answer.txt` as a single positive "
        "integer. Use ASCII digits only, with no commas, LaTeX, reasoning or other text.\n"
    )


def correct(path: Path, answer: int) -> bool:
    """Independent host-side scorer. Do not parse expressions or reasoning."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(info.st_mode) or info.st_size > 4096:
        return False
    match = re.fullmatch(rb"\s*([0-9]+)\s*", path.read_bytes())
    return match is not None and int(match[1]) == answer


@asynccontextmanager
async def sandbox(directory: Path):
    from harbor.environments.docker.docker import DockerEnvironment
    from harbor.models.task.config import EnvironmentConfig, NetworkPolicy
    from harbor.models.trial.paths import TrialPaths

    paths = TrialPaths(trial_dir=directory)
    paths.mkdir()
    env = DockerEnvironment(
        environment_dir=SANDBOX,
        environment_name="math",
        session_id=f"math-{uuid.uuid4().hex[:16]}",
        trial_paths=paths,
        task_env_config=EnvironmentConfig(
            cpus=1, memory_mb=2048, storage_mb=10240, gpus=0, network_mode="public"
        ),
        network_policy=NetworkPolicy(network_mode="public"),
        phase_network_policies=[NetworkPolicy(network_mode="no-network")],
    )
    try:
        await asyncio.wait_for(env.start(force_build=False), timeout=600)
        await env.run_healthcheck()
        await env.ensure_dirs(["/logs/agent", "/logs/verifier", "/logs/artifacts"])
        with env.with_default_user("solver"):
            yield env
    finally:
        await env.stop(delete=True)


@asynccontextmanager
async def offline_solving(env):
    """Match the agent phase in Harbor's trial network policy."""
    from harbor.models.task.config import NetworkPolicy

    baseline = env.network_policy
    await env.set_network_policy(NetworkPolicy(network_mode="no-network"))
    try:
        yield
    finally:
        await env.set_network_policy(baseline)


async def collect(env, destination: Path) -> None:
    probe = await env.exec(
        command=f"test -f {OUTPUT} && test ! -L {OUTPUT}", user="root"
    )
    if probe.return_code == 1:
        return
    if probe.return_code != 0:
        raise RuntimeError(f"Cannot inspect answer file: {probe.stderr}")
    await env.download_file(OUTPUT, destination)


async def evaluate(directory: Path, prompt: str, model: str) -> dict:
    from harbor.agents.terminus_2.terminus_2 import Terminus2
    from harbor.models.agent.context import AgentContext

    context = AgentContext()
    async with sandbox(directory) as env:
        agent = Terminus2(logs_dir=directory / "agent", model_name=model)
        await asyncio.wait_for(
            agent.setup(env), timeout=agent.DEFAULT_SETUP_TIMEOUT_SEC
        )
        async with offline_solving(env):
            await agent.set_web_tools_disabled(True, env)
            deadline = asyncio.timeout(1800)
            try:
                async with deadline:
                    await agent.run(
                        instruction=prompt, environment=env, context=context
                    )
            except TimeoutError:
                if not deadline.expired():
                    raise
        # A timeout still permits a previously written answer, as in Harbor 0.30.
        await collect(env, directory / "answer.txt")
    return {
        "agent": f"terminus-2@{agent.version()}",
        "model": model,
        "timeout": deadline.expired(),
        "usage": context.model_dump(
            include={"n_input_tokens", "n_output_tokens", "cost_usd"}
        ),
    }


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source", type=Path, help="Optional pinned local test.parquet"
    )
    parser.add_argument("--ids", type=int, nargs="+", help="One-based row numbers")
    parser.add_argument(
        "--dry-run", action="store_true", help="Only check data and prompts"
    )
    parser.add_argument(
        "--model", help="Dated provider/model ID for a coordinated comparison"
    )
    parser.add_argument("--out", type=Path, help="New, empty output path for one pass")
    args = parser.parse_args()
    ids = args.ids or list(range(1, 101))
    if len(set(ids)) != len(ids) or not all(1 <= i <= 100 for i in ids):
        parser.error("Use distinct row numbers in 1..100")
    if not args.dry_run and not (args.model and args.out):
        parser.error("Supply --dry-run or both --model and --out")
    rows = load_rows(args.source)
    if args.dry_run:
        for i in ids:
            print(
                i,
                hashlib.sha256(
                    instruction(rows[i - 1]["problem"]).encode()
                ).hexdigest(),
            )
        return
    args.out.mkdir(parents=True, exist_ok=False)
    results = []
    for i in ids:
        row = rows[i - 1]
        directory = args.out / f"row-{i:03d}"
        prompt = instruction(row["problem"])
        record = await evaluate(directory, prompt, args.model)
        record.update(
            row=i,
            revision=REVISION,
            prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest(),
            reward=int(correct(directory / "answer.txt", row["answer"])),
        )
        (directory / "result.json").write_text(json.dumps(record, indent=2) + "\n")
        results.append(record)
    summary = {
        "n": len(results),
        "accuracy": sum(r["reward"] for r in results) / len(results),
    }
    (args.out / "result.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(summary)


if __name__ == "__main__":
    asyncio.run(main())
