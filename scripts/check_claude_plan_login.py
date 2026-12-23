"""Check that patched uni-robot-agent passes a Claude plan login to Claude Code.

Run it with the Python of an environment where uni-robot-agent is installed at its pinned commit,
with the first patch in patches/uni-robot-agent/ (Keep a Claude plan login) applied.

    python scripts/check_claude_plan_login.py --offline
        No network, no token. Replaces the Claude SDK with a stub and checks the environment
        that uni-robot-agent would give the Claude Code process.

    python scripts/check_claude_plan_login.py --live
        Needs CLAUDE_CODE_OAUTH_TOKEN (from `claude setup-token`) in the environment and no
        ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN / UNI_ROBOT_AGENT_API_KEY. Runs uni-robot-agent's
        real Claude agent through its real provider gateway to https://api.anthropic.com with a
        one-line prompt and no robot tools. Uses a few plan messages.

The token is never printed; only its length is.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
import types
from pathlib import Path

TOKEN = "CLAUDE_CODE_OAUTH_TOKEN"
CONFLICTING = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "UNI_ROBOT_AGENT_API_KEY")
UPSTREAM = "https://api.anthropic.com"


class NoTools:
    def get_tool_schemas(self):
        return []


def prompt(text: str):
    return types.SimpleNamespace(system="You are a test.", user=text, images=[])


def offline() -> int:
    import claude_agent_sdk as sdk
    from uni_robot_agent.agents.claude_code.agent import ClaudeCodeAgent

    captured = {}

    def fake_query(*, prompt, options):
        captured["env"] = dict(options.env)

        async def gen():
            return
            yield

        return gen()

    sdk.query = fake_query
    fake_token = "x" * 40
    failures = []

    def run_once(api_key):
        captured.clear()
        os.environ[TOKEN] = fake_token
        agent = ClaudeCodeAgent(model="claude-sonnet-5-5", api_key=api_key)
        with tempfile.TemporaryDirectory() as d:
            agent.run(
                prompt=prompt("hi"),
                task="hi",
                toolkit=None,
                executor=NoTools(),
                session_dir=Path(d),
                model_endpoint="http://127.0.0.1:9/v1",
            )
        # The SDK starts the CLI with {**os.environ, **options.env} (subprocess_cli.py).
        return {**os.environ, **captured["env"]}

    env = run_once(api_key=None)
    if env.get(TOKEN) != fake_token:
        failures.append("plan token is not passed to Claude Code when no API key is set")
    if env.get("ANTHROPIC_BASE_URL") != "http://127.0.0.1:9":
        failures.append("ANTHROPIC_BASE_URL does not point at the gateway")

    env = run_once(api_key="sk-test")
    if env.get(TOKEN) != "":
        failures.append("plan token is not cleared when an API key is given")
    if env.get("ANTHROPIC_AUTH_TOKEN") != "sk-test":
        failures.append("API key path changed")

    os.environ.pop(TOKEN, None)
    for f in failures:
        print("FAIL:", f)
    print("offline check:", "PASS" if not failures else "FAIL")
    return 1 if failures else 0


def live() -> int:
    if not os.environ.get(TOKEN):
        print(f"{TOKEN} is not set. Run `claude setup-token` and export it first.")
        return 2
    present = [k for k in CONFLICTING if os.environ.get(k)]
    if present:
        print("Unset these first, they would override the plan login:", ", ".join(present))
        return 2
    print(f"{TOKEN} is set (length {len(os.environ[TOKEN])}).")

    from uni_robot_agent.agents.claude_code.agent import ClaudeCodeAgent
    from uni_robot_agent.provider import ProviderGateway

    model = os.environ.get("CHECK_MODEL", "claude-sonnet-5-5")
    agent = ClaudeCodeAgent(model=model, timeout_s=180)
    runtime = agent.model_runtime("passthrough.messages")
    with tempfile.TemporaryDirectory() as d:
        gateway = ProviderGateway(
            UPSTREAM,
            adapter=runtime.adapter,
            protocol=runtime.protocol,
            trace_dir=None,  # traces need the session ArtifactStore; a reply is all we check
            model_binding=runtime.binding,
        )
        endpoint = gateway.start()
        try:
            result = agent.run(
                prompt=prompt("Reply with the single word OK."),
                task="Reply with the single word OK.",
                toolkit=None,
                executor=NoTools(),
                max_turns=2,
                session_dir=Path(d),
                model_endpoint=endpoint,
            )
        finally:
            gateway.stop()
    print("model:", model)
    print("error:", result.error)
    print("message:", (result.message or "")[:200])
    ok = not result.error and "OK" in (result.message or "")
    print("live check:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


def main() -> None:
    p = argparse.ArgumentParser()
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--offline", action="store_true")
    g.add_argument("--live", action="store_true")
    args = p.parse_args()
    sys.exit(offline() if args.offline else live())


if __name__ == "__main__":
    main()
