from langchain_mcp_adapters.client import MultiServerMCPClient


async def create_mcp_client(name, params):
    """
    Create a MCP client for the given name and parameters
    """
    connection = {"transport": "stdio", **params}
    config = {name: connection}
    print(config)
    client = MultiServerMCPClient(config)
    tools = await client.get_tools()
    return client, tools
