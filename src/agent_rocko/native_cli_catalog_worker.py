"""Read the SDK initialize response only; never call query or receive_response."""
import asyncio
import json
import sys


async def models(cli_path, sdk=None):
    if sdk is None:
        import claude_agent_sdk as sdk
    options = sdk.ClaudeAgentOptions(
        cli_path=cli_path, tools=[], allowed_tools=[], mcp_servers={}, strict_mcp_config=True,
        permission_mode="dontAsk", setting_sources=[], skills=[], plugins=[],
        system_prompt="", max_turns=1,
        extra_args={"no-session-persistence": None, "disable-slash-commands": None, "safe-mode": None},
        env={"DISABLE_AUTOUPDATER": "1", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
             "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1"})
    async with sdk.ClaudeSDKClient(options=options) as client:
        info = await client.get_server_info()
        return (info or {}).get("models")


if __name__ == "__main__":
    print(json.dumps(asyncio.run(models(sys.argv[1])), allow_nan=False))
