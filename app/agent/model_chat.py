import uuid

from langchain_community.agent_toolkits.file_management import FileManagementToolkit
from langchain_community.chat_message_histories import FileChatMessageHistory
from langchain_core.output_parsers import StrOutputParser
from langchain_core.runnables.history import RunnableWithMessageHistory

from app.agent.model.deepseek import llm_deepseek
from app.agent.prompts.multi_chat_prompts import multi_chat_prompts


def get_session_history(session_id: str):
    return FileChatMessageHistory(file_path=rf"D:\Jeluc\code_assistant\app\agent\{session_id}.json")


file_manager_toolkit = FileManagementToolkit(
    root_dir=r"D:\Jeluc\code_assistant\app\agent"
)
tools = file_manager_toolkit.get_tools()
llm_deepseek_with_tools = llm_deepseek.bind_tools(tools)

chain = multi_chat_prompts | llm_deepseek_with_tools | StrOutputParser()

chain_with_chat_history = RunnableWithMessageHistory(
    runnable=chain,
    history_messages_key="chat_history",
    input_messages_key="user_input",
    get_session_history=get_session_history,
)

# session_id = str(uuid.uuid4())
session_id = "17985bc2-7845-4eb2-be82-d8faa33483d4"
print(f"session_id: {session_id}")

while True:
    user_input = input("请输入: ")
    if user_input.lower() == "exit" or user_input.lower() == "quit":
        break
    iteration = chain_with_chat_history.stream(
        input={"user_input": user_input},
        config={"configurable": {"session_id": session_id}},
    )
    for chunk in iteration:
        print(chunk, end="", flush=True)
    print()
