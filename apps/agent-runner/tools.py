"""Load an MCP server's tools as LangChain tools."""

from typing import Any

from langchain_core.tools import BaseTool, StructuredTool
from mcp import Client
from mcp.types import CallToolResult, Tool


async def load_tools(client: Client) -> list[BaseTool]:
    """Return every tool the MCP server offers, from all pages of its list."""
    tools: list[BaseTool] = []
    cursor: str | None = None
    while True:
        page = await client.list_tools(cursor=cursor)
        tools.extend(_to_langchain_tool(client, tool) for tool in page.tools)
        cursor = page.next_cursor
        if cursor is None:
            return tools


def _to_langchain_tool(client: Client, tool: Tool) -> BaseTool:
    async def call(**arguments: Any) -> str:
        result = await client.call_tool(tool.name, arguments)
        text = _result_text(result)
        # Returned instead of raised, so the model can read the error and recover.
        return f"Error: {text}" if result.is_error else text

    return StructuredTool.from_function(
        coroutine=call,
        name=tool.name,
        description=tool.description or "",
        args_schema=tool.input_schema,
    )


def _result_text(result: CallToolResult) -> str:
    return "\n".join(block.text for block in result.content if block.type == "text")
