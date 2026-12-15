"""Register an HTTP policy with the unmodified MobileGym CLI, including spawn workers."""

import json
import os
from pathlib import Path
import sys

from bench_env import factory, run
from bench_env.agent import GenericAgentV2, register_agent
from bench_env.config import RunnerConfig
from bench_env.env.base import Action, ActionType

from mobilebench.client import AgentClient


class HttpAgent(GenericAgentV2):
    @property
    def name(self):
        return "http_agent"

    def __init__(self, llm, config=None):
        super().__init__(llm, config)
        self.client = AgentClient()

    def reset(self, task):
        super().reset(task)
        self.client.reset(task)

    def act(self, obs):
        action = self.client.act(obs.get_screenshot_bytes())
        data = {k: v for k, v in action.items() if k != "action"}
        return Action(ActionType(action["action"]), data, raw_response=json.dumps(action, ensure_ascii=False))

    def reset_history(self):
        self.client.close()
        super().reset_history()


register_agent("http_agent", HttpAgent)


def arguments(plan):
    cfg = plan["config"]
    args = [
        "--agent",
        "http_agent",
        "--model-base-url",
        plan["agent_url"],
        "--model-name",
        plan["agent_name"],
        "--device",
        "sim",
        "--eval-mode",
        "grounded",
        "--judge-mode",
        "auto",
        "--headless",
        "--isolation",
        "pages",
        "--runs-dir",
        str(Path(plan["run"]) / "native"),
    ]
    for key, value in cfg.items():
        if value is not None:
            args.extend(["--" + key.replace("_", "-"), str(value)])
    if plan["tasks"]:
        args.extend(["--task-ids", ",".join(plan["tasks"])])
    return args


def main():
    if sys.argv[1] == "--list-instances":
        args = run.create_parser().parse_args(arguments(json.load(sys.stdin)))
        tasks = factory.load_tasks(RunnerConfig.from_args(args))
        print(json.dumps([t.id for t in tasks]))
        return 0
    plan = json.loads(Path(sys.argv[1]).read_text())
    args = arguments(plan)
    args.extend(["--env-url", os.environ["MOBILEBENCH_ENV_URL"]])
    if plan["resume"]:
        metas = list((Path(plan["run"]) / "native").glob("*/meta.json"))
        if metas:
            (meta,) = metas
            args.extend(["--resume", str(meta.parent)])
    return run.main(args)


if __name__ == "__main__":
    sys.exit(main())
