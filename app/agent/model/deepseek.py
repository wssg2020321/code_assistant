from dotenv import load_dotenv
from langchain_deepseek import ChatDeepSeek

load_dotenv(verbose=True)

llm_deepseek = ChatDeepSeek(model="deepseek-v4-flash", streaming=True)
