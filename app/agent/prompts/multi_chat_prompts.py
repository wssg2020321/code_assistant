from langchain_core.prompts import (
    ChatPromptTemplate,
    HumanMessagePromptTemplate,
    MessagesPlaceholder,
)
from langchain_core.messages import SystemMessage

multi_chat_prompts = ChatPromptTemplate.from_messages(
    [
        SystemMessage(
            content="你是一位优秀的技术专家，擅长解决技术问题，并给出详细的技术解决方案。"
        ),
        MessagesPlaceholder(variable_name="chat_history"),
        HumanMessagePromptTemplate.from_template("{user_input}"),
    ]
)
