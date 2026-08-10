from langchain.agents import create_agent
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.redis import RedisSaver

from app.agent.model.deepseek import llm_deepseek
from app.agent.tools.file_tools import file_tools

memory = RedisSaver(redis_url="redis://localhost:6379")
memory.setup()

agent = create_agent(
    model=llm_deepseek,
    tools=file_tools,
    checkpointer=memory,
    debug=True,
)

config = {"configurable": {"thread_id": "1"}}
response = agent.invoke(
    input={"messages": [HumanMessage(content="你好，我是小明")]}, config=config
)
print(response)

response = agent.invoke(
    {"messages": [HumanMessage(content="你有哪些工具可以使用？")]}, config=config
)
print(response)

response = agent.invoke(
    {"messages": [HumanMessage(content="你好，我是谁？")]}, config=config
)
print(response)

response = agent.invoke(
    {"messages": [HumanMessage(content="我刚才问了你哪些问题？")]}, config=config
)
print(response)
