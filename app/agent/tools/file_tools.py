from langchain_community.agent_toolkits import FileManagementToolkit

file_manager_toolkit = FileManagementToolkit(
    root_dir=r"D:\Jeluc\code_assistant\app\agent"
)
file_tools = file_manager_toolkit.get_tools()
