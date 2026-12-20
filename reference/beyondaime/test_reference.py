import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from harbor.models.task.config import NetworkPolicy

from run import correct, evaluate, instruction


class ReferenceTests(unittest.TestCase):
    def test_integer_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "answer.txt"
            self.assertFalse(correct(path, 7))
            for raw in (b"7", b"  007\n", b"0" * 4095 + b"7"):
                path.write_bytes(raw)
                self.assertTrue(correct(path, 7))
            path.write_bytes(b"33124147")
            self.assertTrue(correct(path, 33124147))
            path.write_bytes(b"33,124,147")
            self.assertFalse(correct(path, 33124147))
            for raw in (
                b"",
                b"6",
                b"7 7",
                b"7.0",
                b"+7",
                rb"\boxed{7}",
                b"7\xff",
                b"0" * 4096 + b"7",
            ):
                path.write_bytes(raw)
                self.assertFalse(correct(path, 7))
            path.unlink()
            os.mkfifo(path)
            self.assertFalse(correct(path, 7))
            path.unlink()
            target = path.with_name("target")
            target.write_text("7")
            path.symlink_to(target)
            self.assertFalse(correct(path, 7))


class ProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def test_network_phases(self):
        phases = []
        public = NetworkPolicy(network_mode="public")
        offline = NetworkPolicy(network_mode="no-network")

        async def switch(policy):
            env.network_policy = policy
            phases.append(policy)

        async def setup(environment):
            self.assertEqual(environment.network_policy, public)

        async def solve(*, instruction, environment, context):
            self.assertEqual(environment.network_policy, offline)
            self.assertIn("ASCII digits only, with no commas, LaTeX", instruction)

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("harbor.environments.docker.docker.DockerEnvironment") as docker,
            patch("harbor.agents.terminus_2.terminus_2.Terminus2") as terminus,
            patch("run.collect", new_callable=AsyncMock) as collect,
        ):
            env = docker.return_value
            env.network_policy = public
            env.set_network_policy = switch
            env.start = AsyncMock()
            env.run_healthcheck = AsyncMock()
            env.ensure_dirs = AsyncMock()
            env.stop = AsyncMock()
            agent = terminus.return_value
            agent.DEFAULT_SETUP_TIMEOUT_SEC = 10
            agent.setup = setup
            agent.run = solve
            agent.set_web_tools_disabled = AsyncMock()
            await evaluate(Path(tmp), instruction("Problem"), "test-model")
            config = docker.call_args.kwargs
            self.assertEqual(config["network_policy"], public)
            self.assertEqual(
                config["task_env_config"].network_mode, public.network_mode
            )
            self.assertEqual(config["phase_network_policies"], [offline])
            self.assertEqual(phases, [offline, public])
            agent.set_web_tools_disabled.assert_awaited_once_with(True, env)
            collect.assert_awaited_once_with(env, Path(tmp) / "answer.txt")
            env.stop.assert_awaited_once_with(delete=True)
